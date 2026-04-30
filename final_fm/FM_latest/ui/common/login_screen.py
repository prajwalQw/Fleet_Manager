import sys
import os
from PyQt5.QtWidgets import (QApplication, QDialog, QWidget, QVBoxLayout, QHBoxLayout,
                             QLabel, QLineEdit, QPushButton, QCheckBox, QFrame, QMessageBox, QGraphicsDropShadowEffect)
from PyQt5.QtCore import Qt, pyqtSignal, QSize, QTimer
from PyQt5.QtGui import QFont, QIcon, QColor, QPixmap
from PyQt5.QtSvg import QSvgWidget

from data_manager.database import get_database_manager
from config.settings import RESOURCES_DIR

class ForgotPasswordDialog(QDialog):
    """A compact dialog for handling the forgot password functionality with inline validation."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Reset Password")
        self.setModal(True)
        self.setFixedSize(380, 180)
        self.setWindowFlag(Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)

        self.db = get_database_manager()

        self.init_ui()
        self.apply_stylesheet()

    def init_ui(self):
        self.container = QFrame(self)
        self.container.setObjectName("container")
        layout = QVBoxLayout(self.container)
        layout.setContentsMargins(25, 25, 25, 25)
        layout.setSpacing(12)

        title_label = QLabel("Forgot Your Password?")
        title_font = QFont()
        title_font.setPointSize(12)
        title_font.setBold(True)
        title_label.setFont(title_font)
        title_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(title_label)

        info_label = QLabel("Please contact Ignomagine to reset credentials.")
        info_label.setObjectName("infoLabel")
        info_label.setWordWrap(True)
        info_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(info_label)
        
        self.message_label = QLabel("")
        self.message_label.setObjectName("messageLabel")
        self.message_label.setAlignment(Qt.AlignCenter)
        self.message_label.setFixedHeight(15)
        #layout.addWidget(self.message_label)

        button_layout = QHBoxLayout()
        button_layout.setSpacing(10)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setCursor(Qt.PointingHandCursor)
        self.contact_button = QPushButton("Contact Ignomagine")
        self.contact_button.setCursor(Qt.PointingHandCursor)
        button_layout.addWidget(self.cancel_button)
        button_layout.addWidget(self.contact_button)
        layout.addLayout(button_layout)

        self.cancel_button.clicked.connect(self.reject)
        self.contact_button.clicked.connect(self.show_contact_info)
        
        dialog_layout = QVBoxLayout(self)
        dialog_layout.addWidget(self.container)
        self.setLayout(dialog_layout)

    def apply_stylesheet(self):
        self.setStyleSheet("""
            QFrame#container {
                background-color: #3a3a3a;
                color: #ffffff;
                border-radius: 8px;
            }
            QLabel {
                color: #f0f0f0; background: transparent;
            }
            QLabel#infoLabel {
                color: #a0a0a0; font-size: 13px;
            }
            QLabel#messageLabel {
                font-size: 13px;
            }
            QPushButton {
                height: 35px; border-radius: 4px; font-weight: bold;
            }
            QPushButton#cancel_button {
                background-color: #555555; color: #ffffff; border: none;
            }
            QPushButton#cancel_button:hover { background-color: #666666; }
            QPushButton#contact_button {
                background-color: #2f6f9f; color: #ffffff; border: none;
            }
            QPushButton#contact_button:hover { background-color: #3b84bb; }
        """)
        self.cancel_button.setObjectName("cancel_button")
        self.contact_button.setObjectName("contact_button")

    def show_message(self, message, is_error=True):
        self.message_label.setText(message)
        if is_error:
            self.message_label.setStyleSheet("color: #FF7A18;")
        else:
            self.message_label.setStyleSheet("color: #4CAF50;") # Green for success

    def show_contact_info(self):
        contact_email = "hr@ignomagine.com"
        self.show_message(f"Contact Ignomagine: {contact_email}", is_error=False)
        QMessageBox.information(self, "Contact Information", f"Please contact: {contact_email}")
        
class LoginScreen(QDialog):
    login_successful = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Fleet Manager Login")
        self.setModal(True)
        self.setWindowFlag(Qt.FramelessWindowHint)
        # Required for the background and shadow effects
        self.setAttribute(Qt.WA_TranslucentBackground)

        self.db = get_database_manager()
        self.init_ui()
        self.apply_stylesheet()
        self.center_on_screen()
        self.update_login_button_state()

    def init_ui(self):
        # The new outer container to match the image
        self.outer_background = QFrame(self)
        self.outer_background.setObjectName("outerBackground")
        self.outer_layout = QVBoxLayout(self.outer_background)
        self.outer_layout.setAlignment(Qt.AlignCenter)
        self.outer_layout.setContentsMargins(0, 0, 0, 0)
        
        # The main login card
        self.container = QFrame()
        self.container.setObjectName("container")
        self.main_layout = QVBoxLayout(self.container)
        self.main_layout.setContentsMargins(40, 30, 40, 30)
        self.main_layout.setSpacing(18) # Slightly increased spacing
        self.main_layout.setAlignment(Qt.AlignCenter)

        # Avatar and Logo Container
        self.logo_avatar_layout = QHBoxLayout()
        self.logo_avatar_layout.setSpacing(20)
        self.logo_avatar_layout.setAlignment(Qt.AlignCenter)

        # Company Logo
        self.logo_label = QLabel()
        self.logo_pixmap = QPixmap(str(RESOURCES_DIR / "logo.png")) # Assuming you save logo as logo.png
        # Resize to fit nicely, adjust as needed. Keep aspect ratio.
        # This part ensures the logo is properly scaled and displayed.
        self.scaled_logo = self.logo_pixmap.scaledToWidth(180, Qt.SmoothTransformation) # Scale width, keep aspect
        self.logo_label.setPixmap(self.scaled_logo) # Set the pixmap to the label
        self.logo_label.setAlignment(Qt.AlignCenter) # Center the logo content
        
        # User Avatar
        self.avatar_widget = QSvgWidget(str(RESOURCES_DIR / "default_avatar.svg"))
        self.avatar_widget.setFixedSize(60, 60) # Smaller than before to fit with logo
        self.avatar_widget.setObjectName("avatar")
        
        # Add shadow effect to the avatar
        avatar_shadow = QGraphicsDropShadowEffect()
        avatar_shadow.setBlurRadius(10)
        avatar_shadow.setOffset(0, 3)
        avatar_shadow.setColor(QColor(0, 0, 0, 80))
        self.avatar_widget.setGraphicsEffect(avatar_shadow)
        
        # Add elements to logo/avatar layout
        self.logo_avatar_layout.addWidget(self.logo_label)
        # You can add a stretch or spacer if you want some gap, or rely on spacing
        # self.logo_avatar_layout.addStretch() 
        # For now, let's keep them centered close to each other with spacing
        
        # You might choose one or the other based on the UI. For the requested look,
        # the logo itself is likely the focus, or the avatar is integrated differently.
        # To make it look "good clean" like the image, often you'd replace the avatar entirely
        # or place it below the brand name. Since the original avatar space is now empty
        # and has a shadow, let's replace it with the logo and style the logo area.
        
        # Let's clean it up: Remove the old avatar logic and put the logo in its place,
        # centering it, and apply a drop shadow.
 

        # Re-initialize logo_label separately
        self.logo_label = QLabel()
        self.logo_pixmap = QPixmap(str(RESOURCES_DIR / "logo.png"))
        self.scaled_logo = self.logo_pixmap.scaledToHeight(38, Qt.SmoothTransformation) # Scale to a nice height
        self.logo_label.setPixmap(self.scaled_logo)
        self.logo_label.setAlignment(Qt.AlignCenter)
        self.logo_label.setObjectName("logo_label")

        # Apply drop shadow to the logo
        logo_shadow = QGraphicsDropShadowEffect()
        logo_shadow.setBlurRadius(15)
        logo_shadow.setOffset(0, 4)
        logo_shadow.setColor(QColor(0, 0, 0, 100))
        self.logo_label.setGraphicsEffect(logo_shadow)

        # Original title and elements
        self.title_label = QLabel("Welcome Back")
        font = QFont("Segoe UI", 15)
        font.setWeight(QFont.DemiBold)
        self.title_label.setFont(font)
        self.title_label.setAlignment(Qt.AlignCenter)
        self.title_label.setObjectName("title_label")
        self.title_label.setGraphicsEffect(None)

        self.username_input = QLineEdit()
        self.username_input.setPlaceholderText("Username or Email")
        self.username_input.setFixedHeight(45) # Slightly increased height

        self.password_input = QLineEdit()
        self.password_input.setPlaceholderText("Password")
        self.password_input.setEchoMode(QLineEdit.Password)
        self.password_input.setFixedHeight(45)

        self.error_label = QLabel("")
        self.error_label.setObjectName("errorLabel")
        self.error_label.setAlignment(Qt.AlignCenter)
        self.error_label.setFixedHeight(20) # Slightly increased height
        self.error_label.hide()

        options_layout = QHBoxLayout()
        options_layout.setContentsMargins(0, 5, 0, 5)
        self.remember_me_checkbox = QCheckBox("Remember me")
        
        self.forgot_password_button = QPushButton("Forgot password?")
        self.forgot_password_button.setObjectName("forgotPasswordButton")
        self.forgot_password_button.setCursor(Qt.PointingHandCursor)
        
        options_layout.addWidget(self.remember_me_checkbox)
        options_layout.addStretch()
        options_layout.addWidget(self.forgot_password_button)

        self.login_button = QPushButton("LOGIN")
        self.login_button.setFixedHeight(50) # Increased height
        self.login_button.setCursor(Qt.PointingHandCursor)
      
        # Construct the layout
        self.main_layout.addSpacing(15)
        # Add the centered logo instead of avatar
        self.main_layout.addWidget(self.logo_label)
        self.main_layout.addSpacing(15) # Spacing below logo
        self.main_layout.addWidget(self.title_label)
        self.main_layout.addSpacing(15) # Increased spacing below title
        self.main_layout.addWidget(self.username_input)
        self.main_layout.addWidget(self.password_input)
        self.main_layout.addWidget(self.error_label)
        self.main_layout.addLayout(options_layout)
        self.main_layout.addWidget(self.login_button)
        self.main_layout.addSpacing(15)
        
        # Combine everything into the outer background layout
        self.outer_layout.addWidget(self.container)
        self.outer_layout.setAlignment(Qt.AlignCenter)
        
        dialog_layout = QVBoxLayout(self)
        dialog_layout.setContentsMargins(0, 0, 0, 0)
        dialog_layout.addWidget(self.outer_background)
        self.setLayout(dialog_layout)

        # Size of the entire window
        self.setFixedSize(500, 600)
        # Size of the inner login form container
        self.container.setFixedSize(400, 520)

        # Hook up signals
        self.login_button.clicked.connect(self.handle_login)
        self.password_input.returnPressed.connect(self.handle_login)
        self.username_input.returnPressed.connect(self.handle_login)
        self.forgot_password_button.clicked.connect(self.handle_forgot_password)
        self.username_input.textChanged.connect(self.update_login_button_state)
        self.password_input.textChanged.connect(self.update_login_button_state)

    def apply_stylesheet(self):
        self.setStyleSheet(f"""
            /* The whole background with the orange gradient */
            QFrame#outerBackground {{
                background-color: #2b2b2b; /* Fallback */
            }}
        """)
        
        bg_image_path = os.path.join(RESOURCES_DIR, 'bg_gradient.png').replace('\\', '/')
        if os.path.exists(os.path.join(RESOURCES_DIR, 'bg_gradient.png')):
            self.setStyleSheet(self.styleSheet() + f"""
                QFrame#outerBackground {{
                    background-image: url('{bg_image_path}');
                    background-repeat: no-repeat;
                    background-position: center;
                }}
            """)

        self.setStyleSheet(self.styleSheet() + """
            /* The semi-transparent login card (Glassmorphism effect) */
            QFrame#container {
                background-color: rgba(60, 60, 60, 180); /* Gray with alpha */
                border: 1px solid rgba(255, 255, 255, 30); /* Substantial border */
                border-radius: 20px; /* More rounded corners */
            }
            
            /* New Logo style - Transparency for clean look */
            QLabel#logo_label {
                background: transparent;
                border: none;
            }
            
            QLabel { color: #e0e0e0; background: transparent; font-family: 'Segoe UI', sans-serif; }
            
            /* Text label for the title */
            QLabel#title_label {
                color: rgba(255, 255, 255, 230);
                font-size: 15px;
                background: transparent;
                border: none;
            }
            
            QLabel#errorLabel { color: #FF7A18; font-size: 13px; }
            
            QLineEdit {
                background-color: rgba(40, 40, 40, 150);
                border: 1px solid rgba(100, 100, 100, 50);
                border-radius: 10px; padding: 0 15px;
                color: rgba(255, 255, 255, 200); font-size: 15px;
            }
            QLineEdit:focus { border: 1px solid #FF7A18; }
            QLineEdit::placeholder { color: #808080; }
            
            QCheckBox { color: rgba(220, 220, 220, 200); font-size: 14px; background: transparent; }
            QCheckBox::indicator {
                width: 16px; height: 16px; border: 1px solid rgba(100, 100, 100, 50);
                border-radius: 4px; background-color: rgba(40, 40, 40, 150);
            }
            QCheckBox::indicator:checked { background-color: #FF7A18; border: 1px solid #FF7A18; }
            
            /* The Login button with the vibrant orange gradient */
            QPushButton {
                background-color: qlineargradient(spread:pad, x1:0.5, y1:0, x2:0.5, y2:1, stop:0 #FF9133, stop:1 #FF6A00);
                color: white; border-radius: 10px;
                font-size: 16px; font-weight: bold; border: none;
            }
            QPushButton:hover {
                background-color: qlineargradient(spread:pad, x1:0.5, y1:0, x2:0.5, y2:1, stop:0 #FF9E4A, stop:1 #FF7A18);
            }
            QPushButton:pressed {
                background-color: qlineargradient(spread:pad, x1:0.5, y1:0, x2:0.5, y2:1, stop:0 #E07D2C, stop:1 #E05C00);
            }
            QPushButton:disabled { background-color: #555555; color: #808080; }
            
            QPushButton#forgotPasswordButton {
                background: transparent; border: none; color: rgba(255, 122, 24, 230);
                font-size: 14px; font-weight: normal; text-align: right;
            }
            QPushButton#forgotPasswordButton:hover {
                text-decoration: underline;
                color: rgba(255, 122, 24, 255);
            }
        """)

    def center_on_screen(self):
        screen_geometry = QApplication.primaryScreen().geometry()
        self.move((screen_geometry.width() - self.width()) // 2, (screen_geometry.height() - self.height()) // 2)

    def update_login_button_state(self):
        is_empty = not self.username_input.text().strip() or not self.password_input.text()
        self.login_button.setDisabled(is_empty)
        if is_empty:
            self.hide_error()

    def handle_login(self):
        username = self.username_input.text().strip()
        password = self.password_input.text()
        
        # Validation
        if not username and not password:
            self.show_error("⚠️ Please enter your username and password")
            return
        if username and not password:
            self.show_error("⚠️ Password cannot be empty.")
            return

        # Authenticate with secure database
        user = self.db.authenticate_user(username, password)

        if not user:
            self.show_error("❌ Invalid username or password. Please try again.")
            self.password_input.clear()
            return

        # Success - allow all users (admin and regular) to login
        self.show_success_message("✅ Login successful. Welcome to Fleet Manager.")
        # Log the successful login
        self.db.log_action("LOGIN_SUCCESS", username, "User logged in successfully")
        # Emit after short delay so user sees success message
        QTimer.singleShot(1200, lambda: (self.login_successful.emit(username), self.accept()))

    def handle_forgot_password(self):
        dialog = ForgotPasswordDialog(self)
        dialog.exec_()
        
    def show_error(self, message):
        self.error_label.setText(message)
        self.error_label.show()

    def hide_error(self):
        self.error_label.hide()
    
    def clear_inputs(self):
        self.username_input.clear()
        self.password_input.clear()
        self.hide_error()
        self.update_login_button_state()

    def show_success_message(self, message):
        self.error_label.setText(message)
        self.error_label.setStyleSheet("color: #4CAF50; font-size: 13px;") # Green
        self.error_label.show()

if __name__ == '__main__':
    app = QApplication(sys.argv)
    
    # This block is for testing purposes only.
    # Note: Database must be set up with create_admin.py first
    
    # Ensure resource dir exists and has dummy files if needed
    if not os.path.exists(RESOURCES_DIR):
        os.makedirs(RESOURCES_DIR)
    
    dummy_svg_path = os.path.join(RESOURCES_DIR, 'default_avatar.svg')
    if not os.path.exists(dummy_svg_path):
        with open(dummy_svg_path, 'w') as f:
            f.write('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#606060" stroke-width="1" stroke-linecap="round" stroke-linejoin="round"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"></path><circle cx="12" cy="7" r="4"></circle></svg>')

    # NOTE: You MUST save the provided logo.png image into your RESOURCES_DIR as 'logo.png' for this to work.
    logo_path = os.path.join(RESOURCES_DIR, 'logo.png')
    if not os.path.exists(logo_path):
        # A simple check to prevent crash; normally
        # the user handles the file placement.
        # For demonstration, you could print a warning.
        print(f"Warning: Logo file not found at {logo_path}. UI will be missing branding.")
    
    login_dialog = LoginScreen()
    
    @login_dialog.login_successful.connect
    def on_login_success(username):
        print(f"Login successful for {username}!")
        app.quit()

    if login_dialog.exec_() == QDialog.Accepted:
        print("Login accepted.")
    else:
        print("Login dialog closed.")
    
    sys.exit(app.exec_())
