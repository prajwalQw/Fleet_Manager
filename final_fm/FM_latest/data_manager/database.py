"""
Secure Database Management with Encryption
Handles user authentication, audit logs, and encrypted storage
"""

import os
import sqlite3
from pathlib import Path
from datetime import datetime
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, Column, Integer, String, DateTime, Text, func, or_
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
import bcrypt
from dotenv import load_dotenv
import sys
from utils.logger import setup_logger

# Get the application directory
# When frozen (PyInstaller EXE), __file__ points inside a temp extraction
# folder (_MEIPASS).  We need the directory where the .exe actually lives
# so we can find .env, data/, etc. next to the executable.
if getattr(sys, 'frozen', False):
    BASE_DIR = Path(sys.executable).parent
else:
    BASE_DIR = Path(__file__).parent.parent

# Load environment variables from .env file (must be before using getenv)
env_file = BASE_DIR / ".env"
if env_file.exists():
    load_dotenv(env_file)
else:
    load_dotenv()

DB_PATH = BASE_DIR / "data" / "fleet_manager.db"
FERNET_KEY = os.getenv("FERNET_KEY")
BOOTSTRAP_CREDENTIALS_MARKER = BASE_DIR / "data" / ".bootstrap_credentials_normalized"

DEFAULT_SUPERADMIN_USERNAME = os.getenv("SUPERADMIN_USERNAME", "superadmin")
DEFAULT_SUPERADMIN_PASSWORD = os.getenv("SUPERADMIN_PASSWORD", "superadmin123")

DEFAULT_ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
DEFAULT_ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin123")

DEFAULT_USER_USERNAME = os.getenv("USER_USERNAME", "operator")
DEFAULT_USER_PASSWORD = os.getenv("USER_PASSWORD", "operator123")

HAS_EXPLICIT_BOOTSTRAP_PASSWORDS = any(
    os.getenv(k)
    for k in ("SUPERADMIN_PASSWORD", "ADMIN_PASSWORD", "USER_PASSWORD")
)
# Create declarative base
Base = declarative_base()


class EncryptionManager:
    """Handles all encryption/decryption operations"""

    def __init__(self):
        if not FERNET_KEY:
            raise ValueError(
                "FERNET_KEY not found in environment. "
                "Generate one with: from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
            )
        self.cipher = Fernet(FERNET_KEY.encode() if isinstance(FERNET_KEY, str) else FERNET_KEY)

    def encrypt(self, data: str) -> str:
        """Encrypt data and return as string"""
        return self.cipher.encrypt(data.encode()).decode()

    def decrypt(self, encrypted_data: str) -> str:
        """Decrypt data and return as string"""
        return self.cipher.decrypt(encrypted_data.encode()).decode()


class PasswordManager:
    """Handles password hashing and verification"""

    @staticmethod
    def hash_password(password: str) -> str:
        """Hash password using bcrypt"""
        salt = bcrypt.gensalt()
        return bcrypt.hashpw(password.encode(), salt).decode()

    @staticmethod
    def verify_password(password: str, hashed: str) -> bool:
        """Verify password against hash"""
        return bcrypt.checkpw(password.encode(), hashed.encode())


class User(Base):
    """User model for SQLAlchemy"""

    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    username = Column(String(255), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)  # bcrypt hash
    role = Column(String(50), default="user", nullable=False)  # admin, user
    email = Column(String(255), nullable=True)  # User email address
    employee_id = Column(String(50), nullable=True)  # Employee ID
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    last_login = Column(DateTime)
    is_active = Column(Integer, default=1)  # 1=active, 0=inactive

    def __repr__(self):
        return f"<User(username='{self.username}', role='{self.role}')>"


class AuditLog(Base):
    """Audit log model for tracking user actions"""

    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True)
    action = Column(String(255), nullable=False)
    performed_by = Column(String(255), nullable=False)
    details = Column(Text)  # Additional details about the action
    timestamp = Column(DateTime, default=datetime.utcnow, index=True)

    def __repr__(self):
        return f"<AuditLog(action='{self.action}', by='{self.performed_by}', time='{self.timestamp}')>"


class DatabaseManager:
    """Manages database connections and operations"""

    def __init__(self):
        # Initialize logger
        self.logger = setup_logger('database')
        
        # Ensure data directory exists
        DB_PATH.parent.mkdir(exist_ok=True, parents=True)

        # Create encrypted database connection
        self.engine = create_engine(f"sqlite:///{DB_PATH}")
        Base.metadata.create_all(self.engine)

        # Create session factory
        self.Session = sessionmaker(bind=self.engine)

        # Initialize encryption manager
        self.encryption = EncryptionManager()
        self.password_manager = PasswordManager()
        
        # Migrate existing database schema if needed
        self._migrate_schema()
        self._ensure_superadmin_account()
        self._ensure_admin_account()
        self._ensure_user_account()
        self._normalize_bootstrap_credentials_once()
        # Auto-sync CSV users into the login DB so every user can log in
        self._sync_csv_users_to_db()
        # Reset admin/superadmin credentials if .env changed since last run
        self._reset_credentials_if_changed()

    def _reset_credentials_if_changed(self):
        """
        Renames and rehashes the superadmin and admin accounts to match the
        current values in .env on every startup. This ensures that when
        .env credentials are changed, the DB accounts are updated automatically.
        Only affects the single superadmin and single admin account — not
        regular users or operators.
        """
        try:
            sa_username = os.environ.get('SUPERADMIN_USERNAME', '').strip()
            sa_password = os.environ.get('SUPERADMIN_PASSWORD', '').strip()
            ad_username = os.environ.get('ADMIN_USERNAME', '').strip()
            ad_password = os.environ.get('ADMIN_PASSWORD', '').strip()

            with self.Session() as session:
                # --- Superadmin ---
                sa = session.query(User).filter(User.role == 'superadmin').first()
                if sa and sa_username and sa_password:
                    changed = False
                    if sa.username != sa_username:
                        # check new name isn't already taken by someone else
                        existing = session.query(User).filter(
                            User.username == sa_username,
                            User.id != sa.id
                        ).first()
                        if not existing:
                            self.logger.info(f"Renaming superadmin '{sa.username}' -> '{sa_username}'")
                            sa.username = sa_username
                            changed = True
                    # Always rehash password to match current .env
                    if not self.password_manager.verify_password(sa_password, sa.password_hash):
                        self.logger.info("Updating superadmin password hash")
                        sa.password_hash = self.password_manager.hash_password(sa_password)
                        changed = True
                    if changed:
                        session.commit()

                # --- Admin ---
                ad = session.query(User).filter(User.role == 'admin').first()
                if ad and ad_username and ad_password:
                    changed = False
                    if ad.username != ad_username:
                        existing = session.query(User).filter(
                            User.username == ad_username,
                            User.id != ad.id
                        ).first()
                        if not existing:
                            self.logger.info(f"Renaming admin '{ad.username}' -> '{ad_username}'")
                            ad.username = ad_username
                            changed = True
                    if not self.password_manager.verify_password(ad_password, ad.password_hash):
                        self.logger.info("Updating admin password hash")
                        ad.password_hash = self.password_manager.hash_password(ad_password)
                        changed = True
                    if changed:
                        session.commit()

        except Exception as e:
            self.logger.warning(f"_reset_credentials_if_changed failed (non-fatal): {e}")

    def _normalize_bootstrap_credentials_once(self):
        """
        One-time repair for builds that created random bootstrap passwords.
        If password env vars are not explicitly set, force known defaults once
        and drop a marker file to avoid resetting on every startup.
        """
        if HAS_EXPLICIT_BOOTSTRAP_PASSWORDS or BOOTSTRAP_CREDENTIALS_MARKER.exists():
            return

        session = self.Session()
        updated = 0
        try:
            targets = [
                (DEFAULT_SUPERADMIN_USERNAME, DEFAULT_SUPERADMIN_PASSWORD),
                (DEFAULT_ADMIN_USERNAME, DEFAULT_ADMIN_PASSWORD),
                (DEFAULT_USER_USERNAME, DEFAULT_USER_PASSWORD),
            ]
            for username, password in targets:
                user = session.query(User).filter_by(username=username).first()
                if not user:
                    continue
                user.password_hash = self.password_manager.hash_password(password)
                user.updated_at = datetime.utcnow()
                updated += 1

            session.commit()
            BOOTSTRAP_CREDENTIALS_MARKER.write_text(
                "normalized=true\n",
                encoding="utf-8",
            )
            if updated:
                self.log_action(
                    action="BOOTSTRAP_CREDENTIALS_NORMALIZED",
                    performed_by="system",
                    details="Default bootstrap credentials normalized to deterministic values.",
                )
        except Exception:
            session.rollback()
        finally:
            session.close()

    def _sync_csv_users_to_db(self):
        """Sync users from users.csv into fleet_manager.db.

        Any CSV user not already in the DB is created with password = username + '123'.
        Existing DB users are left untouched (passwords are NOT overwritten).
        This runs on every startup so newly-added CSV users can immediately log in.
        """
        import csv
        csv_path = BASE_DIR / "data" / "users.csv"
        if not csv_path.exists():
            return

        try:
            with open(csv_path, encoding="utf-8-sig") as f:
                csv_users = list(csv.DictReader(f))
        except Exception:
            return

        session = self.Session()
        added = 0
        try:
            for row in csv_users:
                username = (row.get("username") or "").strip()
                if not username:
                    continue

                # Skip if user already exists in DB
                existing = session.query(User).filter_by(username=username).first()
                if existing:
                    continue

                # Determine role from CSV (default to 'user')
                raw_role = (row.get("role") or "").strip().lower()
                if raw_role == "superadmin":
                    db_role = "superadmin"
                elif raw_role == "admin":
                    db_role = "admin"
                else:
                    db_role = "user"

                # Determine active state
                is_active_str = str(row.get("is_active", "true")).strip().lower()
                is_active = 1 if is_active_str in ("true", "1", "yes") else 0

                # Password = username + "123"
                password = username + "123"
                password_hash = self.password_manager.hash_password(password)

                user = User(
                    username=username,
                    password_hash=password_hash,
                    role=db_role,
                    email=row.get("email", "") or "",
                    employee_id=row.get("employee_id", "") or "",
                    is_active=is_active,
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow(),
                )
                session.add(user)
                added += 1

            if added:
                session.commit()
                self.log_action(
                    action="CSV_USERS_SYNCED",
                    performed_by="system",
                    details=f"Auto-synced {added} user(s) from users.csv into login DB."
                )
        except Exception as e:
            session.rollback()
        finally:
            session.close()

    def _migrate_schema(self):
        """Migrate existing database to add new columns if they don't exist"""
        try:
            import sqlite3
            conn = sqlite3.connect(str(DB_PATH))
            cursor = conn.cursor()
            
            # Check if email column exists
            cursor.execute("PRAGMA table_info(users)")
            columns = [column[1] for column in cursor.fetchall()]
            
            # Add email column if it doesn't exist
            if 'email' not in columns:
                cursor.execute("ALTER TABLE users ADD COLUMN email VARCHAR(255)")
                conn.commit()
            
            # Add employee_id column if it doesn't exist
            if 'employee_id' not in columns:
                cursor.execute("ALTER TABLE users ADD COLUMN employee_id VARCHAR(50)")
                conn.commit()

            # Add updated_at column if it doesn't exist
            if 'updated_at' not in columns:
                cursor.execute("ALTER TABLE users ADD COLUMN updated_at DATETIME")
                conn.commit()
            
            conn.close()
        except Exception as e:
            # Silently ignore migration errors (columns may already exist)
            pass

    def _ensure_superadmin_account(self):
        """Create a default superadmin account if one does not exist."""
        try:
            session = self.Session()
            existing_superadmin = session.query(User).filter_by(role="superadmin").first()
            if existing_superadmin:
                session.close()
                return

            password_hash = self.password_manager.hash_password(DEFAULT_SUPERADMIN_PASSWORD)
            superadmin_user = User(
                username=DEFAULT_SUPERADMIN_USERNAME,
                password_hash=password_hash,
                role="superadmin",
                is_active=1,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            )
            session.add(superadmin_user)
            session.commit()
            session.close()
            self.log_action(
                action="SUPERADMIN_BOOTSTRAPPED",
                performed_by="system",
                details=f"Default superadmin '{DEFAULT_SUPERADMIN_USERNAME}' created."
            )
            print("=" * 55)
            print("  SUPERADMIN ACCOUNT CREATED (first run)")
            print(f"  Username : {DEFAULT_SUPERADMIN_USERNAME}")
            print("  Password : ******** (see .env file)")
            print("=" * 55)
        except Exception as e:
            print(f"Error ensuring superadmin account: {e}")

    def _ensure_admin_account(self):
        """Create a default admin account if one does not exist."""
        try:
            session = self.Session()
            existing_admin = session.query(User).filter_by(username=DEFAULT_ADMIN_USERNAME).first()
            if existing_admin:
                session.close()
                return

            password_hash = self.password_manager.hash_password(DEFAULT_ADMIN_PASSWORD)
            admin_user = User(
                username=DEFAULT_ADMIN_USERNAME,
                password_hash=password_hash,
                role="admin",
                is_active=1,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            )
            session.add(admin_user)
            session.commit()
            session.close()
            self.log_action(
                action="ADMIN_BOOTSTRAPPED",
                performed_by="system",
                details=f"Default admin '{DEFAULT_ADMIN_USERNAME}' created."
            )
            print("=" * 55)
            print("  ADMIN ACCOUNT CREATED (first run)")
            print(f"  Username : {DEFAULT_ADMIN_USERNAME}")
            print("  Password : ******** (see .env file)")
            print("=" * 55)
        except Exception as e:
            print(f"Error ensuring admin account: {e}")

    def _ensure_user_account(self):
        """Create a default operator/user account if one does not exist."""
        try:
            session = self.Session()
            existing_user = session.query(User).filter_by(username=DEFAULT_USER_USERNAME).first()
            if existing_user:
                session.close()
                return

            password_hash = self.password_manager.hash_password(DEFAULT_USER_PASSWORD)
            user_account = User(
                username=DEFAULT_USER_USERNAME,
                password_hash=password_hash,
                role="user",
                is_active=1,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            )
            session.add(user_account)
            session.commit()
            session.close()
            self.log_action(
                action="USER_BOOTSTRAPPED",
                performed_by="system",
                details=f"Default user '{DEFAULT_USER_USERNAME}' created."
            )
            print("=" * 55)
            print("  USER ACCOUNT CREATED (first run)")
            print(f"  Username : {DEFAULT_USER_USERNAME}")
            print("  Password : ******** (see .env file)")
            print("=" * 55)
        except Exception as e:
            print(f"Error ensuring user account: {e}")

    def create_user(self, username: str, password: str, role: str = "user", email: str = None, employee_id: str = None) -> bool:
        """Create a new user with bcrypt-hashed password
        
        Args:
            username: Unique username for the user
            password: Plain-text password (will be hashed with bcrypt)
            role: User role (admin, user, operator, etc.)
            email: User email address (optional)
            employee_id: Employee ID (optional)
        
        Returns:
            bool: True if user created successfully, False otherwise
        """
        try:
            session = self.Session()

            # Check if user exists
            existing = session.query(User).filter_by(username=username).first()
            if existing:
                session.close()
                return False

            normalized_role = (role or "user").strip().lower()
            if normalized_role not in {"superadmin", "admin", "user", "operator"}:
                session.close()
                return False

            # Only one superadmin is allowed in this system bootstrap model.
            if normalized_role == "superadmin":
                existing_superadmin = session.query(User).filter_by(role="superadmin").first()
                if existing_superadmin:
                    session.close()
                    return False

            # Hash password using bcrypt
            password_hash = self.password_manager.hash_password(password)

            # Create user
            user = User(
                username=username,
                password_hash=password_hash,
                role=normalized_role,
                email=email,
                employee_id=employee_id,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            )
            session.add(user)
            session.commit()
            session.close()

            # Log user creation
            self.log_action(
                action="USER_CREATED",
                performed_by="system",
                details=f"New user '{username}' created with role '{normalized_role}'. Password hashed with bcrypt."
            )

            return True
        except Exception as e:
            print(f"Error creating user: {e}")
            return False

    def authenticate_user(self, username: str, password: str) -> dict | None:
        """Authenticate user with bcrypt password verification
        
        Args:
            username: Username to authenticate
            password: Plain-text password to verify
        
        Returns:
            dict: User info (id, username, role) if authentication succeeds, None otherwise
        """
        try:
            session = self.Session()
            identifier = (username or "").strip()
            secret = password or ""

            if not identifier or not secret:
                session.close()
                return None

            # Login supports either username OR email, case-insensitive.
            user = (
                session.query(User)
                .filter(
                    or_(
                        func.lower(User.username) == identifier.lower(),
                        func.lower(User.email) == identifier.lower(),
                    )
                )
                .first()
            )
            if not user:
                session.close()
                # Log failed authentication attempt
                self.log_action(
                    action="LOGIN_FAILED",
                    performed_by=identifier,
                    details="User not found"
                )
                return None

            # Block inactive users
            if not bool(user.is_active):
                session.close()
                self.log_action(
                    action="LOGIN_FAILED",
                    performed_by=identifier,
                    details="User is inactive"
                )
                return None

            # Verify password using bcrypt.
            # If an old plain-text value exists in DB, accept once and rehash.
            password_ok = False
            try:
                password_ok = self.password_manager.verify_password(secret, user.password_hash)
            except Exception:
                if user.password_hash == secret:
                    password_ok = True
                    user.password_hash = self.password_manager.hash_password(secret)
                    session.commit()

            if not password_ok:
                session.close()
                # Log failed authentication attempt
                self.log_action(
                    action="LOGIN_FAILED",
                    performed_by=identifier,
                    details="Invalid password"
                )
                return None

            # Update last login timestamp
            user.last_login = datetime.utcnow()
            session.commit()

            user_data = {"id": user.id, "username": user.username, "role": user.role}
            
            # Log successful authentication
            self.log_action(
                action="LOGIN_SUCCESS",
                performed_by=user.username,
                details=f"User '{username}' with role '{user.role}' logged in successfully"
            )
            
            session.close()

            return user_data
        except Exception as e:
            print(f"Error authenticating user: {e}")
            return None

    def user_exists(self, username: str) -> bool:
        """Check if user exists"""
        session = self.Session()
        exists = session.query(User).filter_by(username=username).first() is not None
        session.close()
        return exists

    def get_user(self, username: str) -> dict | None:
        """Get user info by username"""
        session = self.Session()
        user = session.query(User).filter_by(username=username).first()
        session.close()

        if user:
            return {"id": user.id, "username": user.username, "role": user.role}
        return None

    def get_all_users(self) -> list:
        """Get all users from database as list of dicts"""
        session = self.Session()
        users = session.query(User).all()
        session.close()

        return [
            {
                "id": user.id,
                "username": user.username,
                "email": user.email or "",
                "employee_id": user.employee_id or "",
                "role": user.role,
                "created_at": user.created_at.isoformat() if user.created_at else None,
                "last_login": user.last_login.isoformat() if user.last_login else None,
                "is_active": bool(user.is_active)
            }
            for user in users
        ]

    def delete_user(self, username: str) -> bool:
        """Delete a user from database"""
        try:
            session = self.Session()
            user = session.query(User).filter_by(username=username).first()
            
            if not user:
                session.close()
                return False

            if user.role == "superadmin":
                session.close()
                return False
            
            # Store user info before deletion for logging
            user_role = user.role
            session.delete(user)
            session.commit()
            session.close()
            
            # Log deletion
            self.log_action(
                action="USER_DELETED",
                performed_by="system",
                details=f"User '{username}' with role '{user_role}' has been deleted"
            )
            
            return True
        except Exception as e:
            print(f"Error deleting user: {e}")
            return False

    def update_user(self, username: str, email: str = None, employee_id: str = None, role: str = None, is_active: int = None) -> bool:
        """Update user information in database"""
        try:
            session = self.Session()
            user = session.query(User).filter_by(username=username).first()
            
            if not user:
                session.close()
                return False

            # Keep superadmin immutable from generic update paths.
            if user.role == "superadmin":
                session.close()
                return False
            
            # Update fields if provided
            if email is not None:
                user.email = email
            if employee_id is not None:
                user.employee_id = employee_id
            if role is not None:
                normalized_role = str(role).strip().lower()
                if user.role == "superadmin" and normalized_role != "superadmin":
                    session.close()
                    return False
                if normalized_role not in {"superadmin", "admin", "user", "operator"}:
                    session.close()
                    return False
                if normalized_role == "superadmin":
                    another_superadmin = session.query(User).filter(User.role == "superadmin", User.username != username).first()
                    if another_superadmin:
                        session.close()
                        return False
                user.role = normalized_role
            if is_active is not None:
                user.is_active = is_active
            user.updated_at = datetime.utcnow()
            
            session.commit()
            session.close()
            
            self.log_action(
                action="USER_UPDATED",
                performed_by="system",
                details=f"User '{username}' information updated"
            )
            
            return True
        except Exception as e:
            print(f"Error updating user: {e}")
            return False

    def get_users_by_role(self, role: str) -> list:
        """Return users for a specific role."""
        session = self.Session()
        users = session.query(User).filter_by(role=(role or "").strip().lower()).all()
        session.close()
        return [
            {
                "id": user.id,
                "username": user.username,
                "role": user.role,
                "is_active": bool(user.is_active),
            }
            for user in users
        ]

    def reset_admin_credentials(
        self,
        admin_id: int,
        new_username: str = None,
        new_password: str = None,
        performed_by: str = None
    ):
        """Reset admin username and/or password. Only targets role='admin' users."""
        try:
            session = self.Session()
            user = session.query(User).filter_by(id=admin_id).first()

            if not user:
                session.close()
                return False, "Admin user not found."

            if user.role != "admin":
                session.close()
                return False, "Only admin accounts can be reset."

            username_changed = False
            password_changed = False
            old_username = user.username

            normalized_username = (new_username or "").strip()
            if normalized_username and normalized_username != user.username:
                existing_username = (
                    session.query(User)
                    .filter(func.lower(User.username) == normalized_username.lower(), User.id != user.id)
                    .first()
                )
                if existing_username:
                    session.close()
                    return False, "Username already exists."
                user.username = normalized_username
                username_changed = True

            if new_password:
                user.password_hash = self.password_manager.hash_password(new_password)
                password_changed = True

            if not username_changed and not password_changed:
                session.close()
                return False, "No credential changes were provided."

            user.updated_at = datetime.utcnow()
            session.commit()
            session.close()

            actor = performed_by or "superadmin"
            self.log_action(
                action="ADMIN_CREDENTIALS_RESET",
                performed_by=actor,
                details=(
                    f"SuperAdmin {actor} reset credentials of Admin {old_username}. "
                    f"username_changed={username_changed}, password_changed={password_changed}"
                ),
            )
            return True, "Admin credentials reset successfully."
        except Exception as e:
            print(f"Error resetting admin credentials: {e}")
            return False, f"Reset failed: {e}"

    def log_action(self, action: str, performed_by: str, details: str = None) -> bool:
        """Log user action to audit log"""
        try:
            session = self.Session()
            log_entry = AuditLog(action=action, performed_by=performed_by, details=details)
            session.add(log_entry)
            session.commit()
            session.close()
            return True
        except Exception as e:
            print(f"Error logging action: {e}")
            return False

    def get_audit_logs(self, limit: int = 100) -> list:
        """Get recent audit logs"""
        session = self.Session()
        logs = (
            session.query(AuditLog)
            .order_by(AuditLog.timestamp.desc())
            .limit(limit)
            .all()
        )
        session.close()

        return [
            {
                "id": log.id,
                "action": log.action,
                "performed_by": log.performed_by,
                "details": log.details,
                "timestamp": log.timestamp.isoformat(),
            }
            for log in logs
        ]


# Singleton instance
_db_manager = None


def get_database_manager() -> DatabaseManager:
    """Get or create database manager singleton"""
    global _db_manager
    if _db_manager is None:
        _db_manager = DatabaseManager()
    return _db_manager

