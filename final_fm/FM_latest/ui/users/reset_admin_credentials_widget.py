from PyQt5.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QFrame,
    QComboBox,
    QLineEdit,
    QPushButton,
    QMessageBox,
)
from PyQt5.QtCore import Qt

from data_manager.database import get_database_manager
from utils.superadmin_guard import require_superadmin


class ResetAdminCredentialsWidget(QWidget):
    """SuperAdmin-only widget to reset admin credentials."""

    def __init__(self):
        super().__init__()
        self.db = get_database_manager()
        self.current_user = None
        self.admin_users = []
        self.setup_ui()
        self.load_current_user()
        self.refresh_admin_list()

    def setup_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(30, 25, 30, 25)
        main_layout.setSpacing(12)

        title = QLabel("Reset Admin Credentials")
        title.setStyleSheet("font-size: 20px; font-weight: bold; color: #ffffff;")
        main_layout.addWidget(title)

        subtitle = QLabel("SuperAdmin can reset admin username and/or password.")
        subtitle.setStyleSheet("color: #bfbfbf;")
        main_layout.addWidget(subtitle)

        card = QFrame()
        card.setStyleSheet(
            "QFrame { background-color: #303030; border: 1px solid #4a4a4a; border-radius: 8px; }"
        )
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(20, 20, 20, 20)
        card_layout.setSpacing(10)

        self.admin_dropdown = QComboBox()
        self.admin_dropdown.setStyleSheet("padding: 8px;")
        card_layout.addWidget(self._field("Select Admin", self.admin_dropdown))

        self.new_username_input = QLineEdit()
        self.new_username_input.setPlaceholderText("New username (optional)")
        card_layout.addWidget(self._field("New Username", self.new_username_input))

        self.new_password_input = QLineEdit()
        self.new_password_input.setEchoMode(QLineEdit.Password)
        self.new_password_input.setPlaceholderText("New password (optional)")
        card_layout.addWidget(self._field("New Password", self.new_password_input))

        self.confirm_password_input = QLineEdit()
        self.confirm_password_input.setEchoMode(QLineEdit.Password)
        self.confirm_password_input.setPlaceholderText("Confirm new password")
        card_layout.addWidget(self._field("Confirm Password", self.confirm_password_input))

        self.status_label = QLabel("")
        self.status_label.setStyleSheet("color: #ff6b35;")
        card_layout.addWidget(self.status_label)

        action_row = QHBoxLayout()
        action_row.addStretch()

        self.reset_button = QPushButton("Reset Credentials")
        self.reset_button.setStyleSheet(
            "QPushButton { background-color: #ff6b35; color: #fff; padding: 10px 16px; border: none; border-radius: 4px; font-weight: bold; }"
            "QPushButton:hover { background-color: #ff8452; }"
        )
        self.reset_button.clicked.connect(self.reset_credentials)
        action_row.addWidget(self.reset_button)
        card_layout.addLayout(action_row)

        main_layout.addWidget(card)
        main_layout.addStretch()

    def _field(self, label_text, widget):
        row = QWidget()
        layout = QVBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        label = QLabel(label_text)
        label.setStyleSheet("color: #d4d4d4; font-weight: bold;")
        layout.addWidget(label)
        layout.addWidget(widget)
        return row

    def load_current_user(self):
        try:
            from PyQt5.QtWidgets import QApplication

            app = QApplication.instance()
            self.current_user = getattr(app, "current_user", None)
        except Exception:
            self.current_user = None

    def refresh_admin_list(self):
        self.admin_dropdown.clear()
        self.admin_users = self.db.get_users_by_role("admin")
        if not self.admin_users:
            self.admin_dropdown.addItem("No admin users found", None)
            self.reset_button.setEnabled(False)
            return

        self.reset_button.setEnabled(True)
        for admin_user in self.admin_users:
            if admin_user.get("role") == "superadmin":
                continue
            label = f"{admin_user.get('username')} (id={admin_user.get('id')})"
            self.admin_dropdown.addItem(label, admin_user.get("id"))

    def _validate_password(self, password: str) -> bool:
        if len(password) < 8:
            return False
        has_upper = any(ch.isupper() for ch in password)
        has_lower = any(ch.islower() for ch in password)
        has_digit = any(ch.isdigit() for ch in password)
        has_special = any(not ch.isalnum() for ch in password)
        return has_upper and has_lower and has_digit and has_special

    def reset_credentials(self):
        if not require_superadmin(self):
            return

        selected_admin_id = self.admin_dropdown.currentData()
        if not selected_admin_id:
            self.status_label.setText("Please select a valid admin.")
            return

        new_username = self.new_username_input.text().strip()
        new_password = self.new_password_input.text()
        confirm_password = self.confirm_password_input.text()

        if not new_username and not new_password:
            self.status_label.setText("At least one field must be changed.")
            return

        if new_password:
            if new_password != confirm_password:
                self.status_label.setText("Passwords do not match.")
                return
            if not self._validate_password(new_password):
                self.status_label.setText(
                    "Password must be 8+ chars with upper, lower, number, and symbol."
                )
                return

        actor = (self.current_user or {}).get("username", "superadmin")
        success, message = self.db.reset_admin_credentials(
            admin_id=selected_admin_id,
            new_username=new_username or None,
            new_password=new_password or None,
            performed_by=actor,
        )
        if not success:
            self.status_label.setText(message)
            return

        self.status_label.setStyleSheet("color: #10B981;")
        self.status_label.setText(message)
        self.new_username_input.clear()
        self.new_password_input.clear()
        self.confirm_password_input.clear()
        self.refresh_admin_list()

        QMessageBox.information(self, "Success", message)
