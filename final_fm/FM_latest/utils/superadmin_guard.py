from PyQt5.QtWidgets import QApplication, QMessageBox


def require_superadmin(parent) -> bool:
    """Allow access only to the currently logged-in superadmin."""
    try:
        app = QApplication.instance()
        current_user = getattr(app, "current_user", None)
        if current_user and current_user.get("role") == "superadmin":
            return True
    except Exception:
        pass

    QMessageBox.warning(
        parent,
        "Access Denied",
        "Only SuperAdmin can perform this action.",
    )
    return False
