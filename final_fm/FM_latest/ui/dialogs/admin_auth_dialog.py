"""
Admin Authentication Dialog
Used to request admin credentials when performing privileged operations
"""

from PyQt5.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, 
                             QLineEdit, QPushButton, QMessageBox)
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont

from data_manager.database import get_database_manager


class AdminAuthDialog(QDialog):
    """Dialog for requesting admin authentication"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.db = get_database_manager()
        self.authenticated = False
        self.admin_user = None
        self.setup_ui()

    def setup_ui(self):
        """Setup the dialog UI - matches fleet manager dark theme"""
        self.setWindowTitle("Admin Approval Required")
        self.setModal(True)
        self.setMinimumWidth(420)
        self.setStyleSheet("""
            QDialog {
                background-color: #1f1f1f;
                color: #ffffff;
            }
            QLabel {
                color: #ffffff;
                background: transparent;
            }
            QLabel#title {
                font-size: 16px;
                font-weight: bold;
                color: #ff6b35;
            }
            QLabel#desc {
                color: #aaaaaa;
                font-size: 12px;
            }
            QLineEdit {
                background-color: #353535;
                color: #ffffff;
                border: 1px solid #555555;
                padding: 8px 12px;
                border-radius: 4px;
                font-size: 13px;
            }
            QLineEdit:focus {
                border: 2px solid #ff6b35;
            }
            QLineEdit::placeholder {
                color: #777777;
            }
            QPushButton {
                background-color: #ff6b35;
                color: #ffffff;
                border: none;
                padding: 9px 20px;
                border-radius: 4px;
                font-weight: bold;
                font-size: 13px;
            }
            QPushButton:hover {
                background-color: #ff8452;
            }
            QPushButton:pressed {
                background-color: #e85a2a;
            }
            QPushButton#cancelBtn {
                background-color: #444444;
                color: #ffffff;
            }
            QPushButton#cancelBtn:hover {
                background-color: #555555;
            }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(25, 25, 25, 25)
        layout.setSpacing(12)

        # Title
        title = QLabel("🔐 Admin Approval Required")
        title.setObjectName("title")
        title.setFont(QFont("Arial", 15, QFont.Bold))
        layout.addWidget(title)

        # Description
        desc = QLabel("Please provide admin credentials to proceed.")
        desc.setObjectName("desc")
        layout.addWidget(desc)

        # Username field label
        user_label = QLabel("Admin Username")
        user_label.setStyleSheet("color: #cccccc; font-size: 12px; font-weight: bold; margin-top: 10px;")
        layout.addWidget(user_label)
        
        self.username_input = QLineEdit()
        self.username_input.setPlaceholderText("Enter admin username")
        self.username_input.returnPressed.connect(self.verify_credentials)
        layout.addWidget(self.username_input)

        # Password field label
        pass_label = QLabel("Admin Password")
        pass_label.setStyleSheet("color: #cccccc; font-size: 12px; font-weight: bold; margin-top: 10px;")
        layout.addWidget(pass_label)
        
        self.password_input = QLineEdit()
        self.password_input.setPlaceholderText("Enter admin password")
        self.password_input.setEchoMode(QLineEdit.Password)
        self.password_input.returnPressed.connect(self.verify_credentials)
        layout.addWidget(self.password_input)

        # Status label
        self.status_label = QLabel("")
        self.status_label.setStyleSheet("color: #ff6b35; margin-top: 8px; font-size: 12px;")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        # Buttons
        button_layout = QHBoxLayout()
        button_layout.setSpacing(10)
        button_layout.addStretch()

        cancel_btn = QPushButton("Cancel")
        cancel_btn.setObjectName("cancelBtn")
        cancel_btn.clicked.connect(self.reject)
        cancel_btn.setMinimumWidth(80)
        button_layout.addWidget(cancel_btn)

        verify_btn = QPushButton("Authorize")
        verify_btn.clicked.connect(self.verify_credentials)
        verify_btn.setMinimumWidth(80)
        button_layout.addWidget(verify_btn)

        layout.addSpacing(15)
        layout.addLayout(button_layout)

    def verify_credentials(self):
        """Verify admin credentials"""
        username = self.username_input.text().strip()
        password = self.password_input.text()

        if not username or not password:
            self.status_label.setText("❌ Please enter both username and password")
            return

        # Authenticate user
        user = self.db.authenticate_user(username, password)

        if not user:
            self.status_label.setText("❌ Invalid credentials")
            self.password_input.clear()
            return

        # Check if user is admin
        if user.get("role") != "admin":
            self.status_label.setText("❌ User is not an admin")
            self.password_input.clear()
            return

        # Success
        self.authenticated = True
        self.admin_user = user
        self.accept()

    def get_authenticated_user(self):
        """Get the authenticated admin user info"""
        return self.admin_user if self.authenticated else None

    @staticmethod
    def get_admin_credentials(parent=None) -> dict | None:
        """
        Show dialog and return authenticated admin user or None if cancelled
        
        Args:
            parent: Parent widget
            
        Returns:
            Admin user dictionary or None
        """
        dialog = AdminAuthDialog(parent)
        result = dialog.exec_()
        
        if result == QDialog.Accepted:
            return dialog.get_authenticated_user()
        return None
