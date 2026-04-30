"""
Full CSV -> DB sync utility for Fleet Manager.
- Adds any CSV user not yet in DB
- Force-resets password for ALL CSV users to: username + "123"
  (e.g. user 'komal' gets password 'komal123')
  Exception: pre-existing ADMIN accounts are NOT touched.
- No passwords are printed to console.

Run from FM_latest directory:
    python sync_csv_users_to_db.py
"""
import csv
import sys
import os
import sqlite3

sys.path.insert(0, os.path.dirname(__file__))

from data_manager.database import get_database_manager, PasswordManager, User

USERS_CSV = os.path.join(os.path.dirname(__file__), "data", "users.csv")

# Pre-existing admin accounts whose passwords we DO NOT touch
PROTECTED_ADMINS = {"igno@17"}  # add more as needed


def main():
    db = get_database_manager()

    try:
        with open(USERS_CSV, encoding="utf-8-sig") as f:
            csv_users = list(csv.DictReader(f))
    except FileNotFoundError:
        print(f"ERROR: {USERS_CSV} not found.")
        sys.exit(1)

    print(f"Found {len(csv_users)} users in users.csv\n")
    print(f"{'Username':<25} {'DB Role':<8} {'Active':<8} {'Status'}")
    print("-" * 60)

    results = []

    session = db.Session()
    try:
        for row in csv_users:
            username = row.get("username", "").strip()
            if not username:
                continue

            # Determine role
            raw_role = str(row.get("role", "") or "").strip().lower()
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
            new_password = username + "123"

            # Skip resetting protected admin passwords
            if username in PROTECTED_ADMINS:
                status = "SKIP (protected admin)"
                results.append((username, db_role, bool(is_active), status))
                print(f"  {username:<23} {db_role:<8} {bool(is_active)!s:<8} {status}")
                continue

            # Check if user exists in DB
            db_user = session.query(User).filter_by(username=username).first()

            if db_user:
                # Update role, active state, and password
                db_user.role = db_role
                db_user.is_active = is_active
                db_user.password_hash = PasswordManager.hash_password(new_password)
                status = "UPDATED"
            else:
                # Create new user in DB
                from datetime import datetime
                db_user = User(
                    username=username,
                    password_hash=PasswordManager.hash_password(new_password),
                    role=db_role,
                    email=row.get("email", "") or "",
                    employee_id=row.get("employee_id", "") or "",
                    is_active=is_active,
                    created_at=datetime.utcnow()
                )
                session.add(db_user)
                status = "ADDED"

            results.append((username, db_role, bool(is_active), status))
            print(f"  {username:<23} {db_role:<8} {bool(is_active)!s:<8} {status}")

        session.commit()
    except Exception as e:
        session.rollback()
        print(f"\nERROR during sync: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
    finally:
        session.close()

    added = sum(1 for r in results if r[3] == "ADDED")
    updated = sum(1 for r in results if r[3] == "UPDATED")
    skipped = sum(1 for r in results if r[3].startswith("SKIP"))

    print(f"\nDone. Added={added}, Updated={updated}, Skipped={skipped}")
    print("\nUse 'Reset Password' in User Management to set passwords.")


if __name__ == "__main__":
    main()
