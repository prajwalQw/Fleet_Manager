"""
Centralized Access Control Module
Implements RBAC (Role-Based Access Control) for Fleet Manager

Provides:
1. Access policy definitions (what actions require what role)
2. Access control decision logic (requires_admin_auth)
3. Admin authorization helper (prompts for credentials)
4. Audit logging for privileged actions
"""

from typing import Optional, Dict, Any
from enum import Enum
from functools import wraps
from PyQt5.QtWidgets import QMessageBox


class AccessAction(Enum):
    """Enumeration of all restricted actions in the system"""
    
    # Map management
    CREATE_MAP = "create_map"
    SELECT_MAP = "select_map"
    EDIT_MAP = "edit_map"
    DELETE_MAP = "delete_map"
    
    # Zone management
    ADD_ZONE = "add_zone"
    EDIT_ZONE = "edit_zone"
    DELETE_ZONE = "delete_zone"
    
    # User management
    CREATE_USER = "create_user"
    EDIT_USER = "edit_user"
    DELETE_USER = "delete_user"
    
    # Device management
    DELETE_DEVICE = "delete_device"
    CONTROL_ROBOT = "control_robot"
    
    # Task management (if needed)
    CREATE_TASK = "create_task"
    DELETE_TASK = "delete_task"
    
    # Generic delete
    DELETE = "delete"


class UserRole(Enum):
    """User role enumeration"""
    ADMIN = "admin"
    USER = "user"
    OPERATOR = "operator"


class AccessControlPolicy:
    """
    Defines the access control policy for the application
    
    Rules:
    - Admin: Full access immediately (except optional DELETE confirmation)
    - User/Operator: Restricted actions require admin authorization
    """
    
    # Actions restricted to admin (require admin password if user is not admin)
    RESTRICTED_ACTIONS = {
        AccessAction.CREATE_MAP,
        AccessAction.SELECT_MAP,
        AccessAction.EDIT_MAP,
        AccessAction.ADD_ZONE,
        AccessAction.EDIT_ZONE,
        AccessAction.DELETE_ZONE,
        AccessAction.CREATE_USER,
        AccessAction.EDIT_USER,
        AccessAction.CONTROL_ROBOT,
    }
    
    # Actions that require confirmation even for admins
    DELETE_ACTIONS = {
        AccessAction.DELETE_MAP,
        AccessAction.DELETE_ZONE,
        AccessAction.DELETE_USER,
        AccessAction.DELETE_DEVICE,
        AccessAction.DELETE_TASK,
        AccessAction.DELETE,
    }
    
    @staticmethod
    def requires_admin_auth(action: AccessAction, current_user: Dict[str, Any]) -> bool:
        """
        Determine if an action requires admin authentication
        
        Rules:
        1. If user is admin:
           - DELETE actions require confirmation (optional safety rule)
           - All other actions are allowed immediately
        2. If user is not admin:
           - All restricted actions require admin password
        
        Args:
            action: The action being performed
            current_user: Current user dict with 'username' and 'role'
            
        Returns:
            True if admin authentication is required, False otherwise
        """
        if not current_user:
            return True
        
        user_role = current_user.get("role", "user")
        
        # Admin users
        if user_role in {UserRole.ADMIN.value, "admin", "superadmin"}:
            # DELETE actions require confirmation even for admins (safety rule)
            if action in AccessControlPolicy.DELETE_ACTIONS:
                return True
            return False
        
        # Non-admin users (user, operator, etc.)
        # All restricted actions require admin credentials
        if action in AccessControlPolicy.RESTRICTED_ACTIONS:
            return True
        if action in AccessControlPolicy.DELETE_ACTIONS:
            return True
        
        return False
    
    @staticmethod
    def get_action_description(action: AccessAction) -> str:
        """Get a human-readable description of an action"""
        descriptions = {
            AccessAction.CREATE_MAP: "Create a new map",
            AccessAction.SELECT_MAP: "Select or change the active map",
            AccessAction.EDIT_MAP: "Edit map properties",
            AccessAction.DELETE_MAP: "Delete a map",
            AccessAction.ADD_ZONE: "Add a new zone",
            AccessAction.EDIT_ZONE: "Edit zone configuration",
            AccessAction.DELETE_ZONE: "Delete a zone",
            AccessAction.CREATE_USER: "Create a new user",
            AccessAction.EDIT_USER: "Edit user properties",
            AccessAction.DELETE_USER: "Delete a user",
            AccessAction.DELETE_DEVICE: "Delete a device",
            AccessAction.CONTROL_ROBOT: "Control robot movement",
            AccessAction.CREATE_TASK: "Create a new task",
            AccessAction.DELETE_TASK: "Delete a task",
            AccessAction.DELETE: "Delete item",
        }
        return descriptions.get(action, str(action))


def check_access(action: AccessAction, parent=None):
    """
    Decorator for checking access control before executing a method
    
    Usage:
        @check_access(AccessAction.CREATE_MAP)
        def create_map(self):
            # Action code here
            pass
    
    Args:
        action: The AccessAction being performed
        parent: Parent widget for dialogs
    """
    def decorator(func):
        @wraps(func)
        def wrapper(self, *args, **kwargs):
            # Get current_user from self if available
            current_user = getattr(self, 'current_user', None)
            
            # Check if authorization is required
            if AccessControlPolicy.requires_admin_auth(action, current_user):
                # Prompt for admin credentials
                from ui.dialogs.admin_auth_dialog import AdminAuthDialog
                
                parent_widget = parent if parent else getattr(self, 'parent', None)
                admin_user = AdminAuthDialog.get_admin_credentials(parent_widget)
                
                if not admin_user:
                    # Authorization denied
                    return None
            
            # Execute the function
            return func(self, *args, **kwargs)
        
        return wrapper
    return decorator


class AdminAuthorizationHelper:
    """
    Helper class for managing admin authorization in the application
    
    Provides:
    1. Centralized admin credentials prompting
    2. Action logging
    3. Session management (no privilege escalation)
    """
    
    def __init__(self, db_manager=None):
        """
        Initialize the authorization helper
        
        Args:
            db_manager: Database manager instance for logging
        """
        self.db = db_manager
    
    @staticmethod
    def prompt_for_admin_auth(
        parent=None,
        action: Optional[AccessAction] = None,
        reason: str = ""
    ) -> Optional[Dict[str, Any]]:
        """
        Prompt user for admin credentials
        
        Args:
            parent: Parent widget for dialog
            action: The action requiring authorization
            reason: Optional custom reason message
            
        Returns:
            Admin user dict if authorized, None if cancelled
        """
        from ui.dialogs.admin_auth_dialog import AdminAuthDialog
        
        dialog = AdminAuthDialog(parent)
        
        # Customize dialog message if action is provided
        if action:
            desc = AccessControlPolicy.get_action_description(action)
            custom_msg = f"Admin authorization required for:\n{desc}"
            if reason:
                custom_msg += f"\n\n{reason}"
            
            # Update dialog description if it has a description label
            if hasattr(dialog, 'status_label'):
                dialog.status_label.setText(custom_msg)
        
        result = dialog.exec_()
        
        if result == dialog.Accepted:
            admin_user = dialog.get_authenticated_user()
            return admin_user
        
        return None
    
    @staticmethod
    def is_action_restricted(action: AccessAction, current_user: Dict[str, Any]) -> bool:
        """
        Check if an action is restricted for the current user
        
        Args:
            action: The action to check
            current_user: Current user info
            
        Returns:
            True if action is restricted, False if allowed
        """
        return AccessControlPolicy.requires_admin_auth(action, current_user)
    
    @staticmethod
    def requires_confirmation(action: AccessAction, current_user: Dict[str, Any]) -> bool:
        """
        Check if an action requires confirmation (for DELETE operations)
        
        Args:
            action: The action to check
            current_user: Current user info
            
        Returns:
            True if confirmation required, False otherwise
        """
        return action in AccessControlPolicy.DELETE_ACTIONS
    
    @staticmethod
    def confirm_delete_action(
        parent=None,
        item_name: str = "",
        item_type: str = "item"
    ) -> bool:
        """
        Show a confirmation dialog for delete operations
        
        Args:
            parent: Parent widget
            item_name: Name of the item being deleted
            item_type: Type of item (e.g., "map", "zone", "user")
            
        Returns:
            True if user confirms deletion, False otherwise
        """
        title = f"Confirm {item_type.title()} Deletion"
        
        if item_name:
            message = f"Are you sure you want to delete '{item_name}'?\n\nThis action cannot be undone."
        else:
            message = f"Are you sure you want to delete this {item_type}?\n\nThis action cannot be undone."
        
        reply = QMessageBox.warning(
            parent,
            title,
            message,
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No  # Default to No (safer)
        )
        
        return reply == QMessageBox.Yes
    
    @staticmethod
    def log_action(
        action: AccessAction,
        username: str,
        success: bool = True,
        details: str = "",
        db_manager=None
    ):
        """
        Log an admin action for audit trail
        
        Args:
            action: The action performed
            username: Username who performed it
            success: Whether action succeeded
            details: Additional details about the action
            db_manager: Database manager for logging
        """
        if not db_manager:
            return
        
        try:
            status = "SUCCESS" if success else "FAILED"
            log_message = f"[{status}] {AccessControlPolicy.get_action_description(action)}"
            
            if details:
                log_message += f" - {details}"
            
            db_manager.log_action(log_message, username, log_message)
        except Exception as e:
            print(f"Error logging action: {e}")


# Convenience functions for common authorization checks

def is_admin(user: Optional[Dict[str, Any]]) -> bool:
    """
    Check if current user is admin
    
    Args:
        user: Current user dict
        
    Returns:
        True if user is admin, False otherwise
    """
    if not user:
        return False
    
    return user.get("role") in {"admin", "superadmin"}


def is_user(user: Optional[Dict[str, Any]]) -> bool:
    """
    Check if user has basic user access
    
    Args:
        user: Dictionary with 'role' key, or None
        
    Returns:
        True if user is authenticated, False otherwise
    """
    return user is not None


def check_permission(user: Optional[Dict[str, Any]], required_role: str) -> bool:
    """
    Check if user has required role
    
    Args:
        user: User dictionary
        required_role: Required role ('admin' or 'user')
        
    Returns:
        True if user has permission, False otherwise
    """
    if required_role == "admin":
        return is_admin(user)
    elif required_role == "user":
        return is_user(user)
    return False


def is_restricted_action(action: AccessAction, current_user: Optional[Dict[str, Any]]) -> bool:
    """
    Check if action is restricted for current user (requires admin auth)
    
    Args:
        action: The action to check
        current_user: Current user info
        
    Returns:
        True if action is restricted, False if allowed
    """
    return AccessControlPolicy.requires_admin_auth(action, current_user)


def ensure_admin_auth(action: AccessAction, current_user: Optional[Dict[str, Any]], parent=None) -> bool:
    """
    Ensure admin authentication before proceeding with restricted action
    
    Args:
        action: The action being performed
        current_user: Current user info
        parent: Parent widget for dialogs
        
    Returns:
        True if authorized to proceed, False otherwise
    """
    if not AccessControlPolicy.requires_admin_auth(action, current_user):
        return True
    
    # Prompt for admin credentials
    admin_user = AdminAuthorizationHelper.prompt_for_admin_auth(parent, action)
    
    return admin_user is not None

def require_admin(user: dict) -> bool:
    """Alias for is_admin for guard patterns"""
    return is_admin(user)
