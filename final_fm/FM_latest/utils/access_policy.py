"""
Access Policy Engine - Centralized Role-Based Access Control

Decision matrix for all actions based on user role.
Returns action type: "allow", "require_admin_auth", or "require_admin_confirmation"
"""

def can_execute(action: str, current_user: dict) -> str:
    """
    Centralized access decision logic.
    
    Args:
        action: Action identifier (e.g., "create_map", "delete_user", "edit_zone")
        current_user: Dictionary with keys {"username", "role"}
                     role: "user" or "admin"
    
    Returns:
        "allow": Action is allowed without additional auth
        "require_admin_auth": Regular user needs admin credentials
        "require_admin_confirmation": Even admin needs to confirm password
    
    Role Decision Matrix:
    ┌──────────────────┬──────────────────────────┬──────────────────────────┐
    │ Action           │ User                     │ Admin                    │
    ├──────────────────┼──────────────────────────┼──────────────────────────┤
    │ create_map       │ require_admin_auth       │ allow                    │
    │ select_map       │ require_admin_auth       │ allow                    │
    │ zone_manage      │ require_admin_auth       │ allow                    │
    │ create_user      │ require_admin_auth       │ allow                    │
    │ delete           │ require_admin_auth       │ allow                    │
    │ edit_zone        │ require_admin_auth       │ allow                    │
    │ robot_control    │ require_admin_auth       │ allow                    │
    │ create_task      │ allow                    │ allow                    │
    │ tasks            │ allow                    │ allow                    │
    │ products         │ allow                    │ allow                    │
    └──────────────────┴──────────────────────────┴──────────────────────────┘
    """
    
    role = current_user.get("role", "user")
    
    # SuperAdmin/Admin roles - ALL actions allowed without any dialogs
    if role in {"superadmin", "admin"}:
        return "allow"  # Direct access to everything
    
    # Regular user roles (user, operator, etc.) - restricted actions need admin auth
    # "user" and "operator" roles have same restrictions
    if role in ["user", "operator"]:
        restricted_actions = [
            "create_map",
            "select_map",
            "zone_manage",
            "edit_zone",
            "create_user",
            "delete",
            "robot_control"
        ]
        
        if action in restricted_actions:
            return "require_admin_auth"
        
        return "allow"
    
    # Unknown role - be restrictive
    return "require_admin_auth"


def get_user_badge(current_user: dict) -> str:
    """
    Get UI badge text for current user mode.
    
    Args:
        current_user: Dictionary with keys {"username", "role"}
    
    Returns:
        Badge text for UI display (e.g., "👤 User", "🛡️ Admin", "👨‍💼 Operator")
    """
    role = current_user.get("role", "user")
    username = current_user.get("username", "Unknown")
    
    if role == "superadmin":
        return f"SuperAdmin: {username}"
    if role == "admin":
        return f"Admin: {username}"
    if role == "operator":
        return f"Operator: {username}"
    return f"User: {username}"


def get_action_tooltip(action: str, current_user: dict) -> str:
    """
    Get tooltip text for a button based on access policy.
    
    Args:
        action: Action identifier
        current_user: Dictionary with keys {"username", "role"}
    
    Returns:
        Tooltip text describing what's required
    """
    decision = can_execute(action, current_user)
    
    if decision == "allow":
        return "Click to execute"
    elif decision == "require_admin_auth":
        return "Admin authorization required"
    elif decision == "require_admin_confirmation":
        return "Admin password confirmation required"
    
    return "Restricted action"

