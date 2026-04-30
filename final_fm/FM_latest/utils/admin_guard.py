from PyQt5.QtWidgets import QDialog, QApplication
from ui.dialogs.admin_auth_dialog import AdminAuthDialog


def require_admin(parent) -> bool:
    """Check if current user is admin, or show AdminAuthDialog if not.

    This function:
    1. Checks if the current user is already admin (no dialog needed)
    2. If user is NOT admin, shows AdminAuthDialog to request admin credentials
    
    Args:
        parent: Parent widget for the dialog.

    Returns:
        True if user is admin OR admin credentials verified, False otherwise.
    """
    # Get current_user from application instance
    try:
        app = QApplication.instance()
        current_user = getattr(app, 'current_user', None)
        
        # If user is already admin/superadmin, return True immediately (no dialog)
        if current_user and current_user.get('role') in {'admin', 'superadmin'}:
            return True
    except Exception:
        pass
    
    # User is not admin, so show auth dialog
    dialog = AdminAuthDialog(parent)
    return dialog.exec_() == QDialog.Accepted
