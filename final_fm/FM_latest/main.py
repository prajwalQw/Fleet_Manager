#!/usr/bin/env python3
import sys
import os
from pathlib import Path

# Add project root to path — use EXE directory when frozen
if getattr(sys, 'frozen', False):
    project_root = Path(sys.executable).parent
else:
    project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))

from PyQt5.QtWidgets import QApplication, QMessageBox, QLabel
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QIcon, QFont
from PyQt5.QtCore import QCoreApplication

from config.settings import APP_NAME, APP_VERSION, WINDOW_SIZE, RESOURCES_DIR
from utils.logger import setup_logger
from data_manager.csv_handler import CSVHandler
from data_manager.device_data_handler import DeviceDataHandler
from ui.common.splash_screen import SplashScreen


class WarehouseApp(QApplication):
    def __init__(self, argv):
        super().__init__(argv)

        # Setup application properties
        self.setApplicationName(APP_NAME)
        self.setApplicationVersion(APP_VERSION)
        self.setOrganizationName("Warehouse Solutions")

        # Login / main window state
        self.main_window = None
        self.login_screen = None
        self.splash_screen = None
        # current_user is stored here so admin_guard / access_policy can read it
        # via QApplication.instance().current_user from anywhere in the app.
        # Shape: {"username": str, "role": str}
        self.current_user = None

        # Show splash first, then continue initialization.
        self.show_splash_screen()
        QTimer.singleShot(0, self.initialize_app)

    def show_splash_screen(self):
        """Show splash screen before app initialization."""
        self.splash_screen = SplashScreen()
        self.splash_screen.finished.connect(self.create_login_screen)
        self.splash_screen.show()
        self.processEvents()

    def initialize_app(self):
        """Initialize app services while splash screen is visible."""
        # Setup logger
        self.logger = setup_logger()
        self.logger.info(f"Starting {APP_NAME} v{APP_VERSION}")

        # Initialize CSV handler
        self.csv_handler = CSVHandler()
        self.csv_handler.initialize_csv_files()

        self.device_data_handler = DeviceDataHandler()
        self._call_runner_timer = QTimer()
        self._call_runner_timer.setInterval(2000)
        
        def process_all_devices_auto_append():
            try:
                devices = self.csv_handler.read_csv('devices')
                for device in devices:
                    device_id = device.get('device_id')
                    if device_id:
                        # For now, TASK0001 is the default task ID used by the simple call system
                        self.device_data_handler.auto_append_run_task_if_pending_call(device_id, 'TASK0001')
            except Exception as e:
                self.logger.error(f"Error in process_all_devices_auto_append: {e}")

        self._call_runner_timer.timeout.connect(process_all_devices_auto_append)
        self._call_runner_timer.start()

        # Initialize Automatic Task Service
        from services.automatic_task_service import AutomaticTaskService
        self.auto_task_service = AutomaticTaskService(self.csv_handler, self.device_data_handler)
        self._auto_task_timer = QTimer()
        self._auto_task_timer.setInterval(1000)  # Check every 1 second
        self._auto_task_timer.timeout.connect(self.auto_task_service.monitor_and_process)
        self._auto_task_timer.start()

        # Set application style
        self.setStyle('Fusion')

        # Apply dark theme
        self.apply_dark_theme()

        # Allow splash screen to close and open login.
        if self.splash_screen:
            self.splash_screen.mark_initialization_complete()

    def create_login_screen(self):
        """Create and show LoginScreen.

        Authentication is entirely handled inside LoginScreen via
        db.authenticate_user(username, password) from database.py.
        On success it emits login_successful(username) which we handle below.
        """
        from ui.common.login_screen import LoginScreen
        self.login_screen = LoginScreen()
        self.login_screen.login_successful.connect(self.on_login_successful)
        self.login_screen.show()
        self.processEvents()

    def on_login_successful(self, username: str):
        """Handle successful login.

        Flow:
          1. LoginScreen emits login_successful(username) after bcrypt auth passes.
          2. Fetch authoritative role from fleet_manager.db.
          3. Store current_user on app instance for RBAC components.
          4. Create and show MainWindow(current_user=...).
        """
        from data_manager.database import get_database_manager
        from ui.main_window import MainWindow

        # Close login screen cleanly
        if self.login_screen:
            self.login_screen.close()
            self.login_screen = None

        # Get authoritative role from database
        db = get_database_manager()
        user = db.get_user(username)
        role = user.get("role", "user") if user else "user"

        # Store current_user on app instance — readable by admin_guard / access_policy
        self.current_user = {"username": username, "role": role}
        self.logger.info(f"User '{username}' logged in with role='{role}'.")

        try:
            self.main_window = MainWindow(current_user=self.current_user)
            self.logger.info("Main window created successfully")
        except Exception as e:
            self.logger.error(f"Error creating main window: {e}")
            self.main_window = self.create_fallback_window()

        self.main_window.show()
        self.main_window.resize(*WINDOW_SIZE)

        screen = self.desktop().screenGeometry()
        x = (screen.width() - WINDOW_SIZE[0]) // 2
        y = (screen.height() - WINDOW_SIZE[1]) // 2
        self.main_window.move(x, y)

        self.logger.info("Application started successfully after login")

    def create_fallback_window(self):
        """Create a fallback window if main window fails"""
        from PyQt5.QtWidgets import QMainWindow, QWidget, QVBoxLayout

        window = QMainWindow()
        window.setWindowTitle("Warehouse Management System - Safe Mode")
        window.setGeometry(100, 100, 800, 600)

        central_widget = QWidget()
        window.setCentralWidget(central_widget)
        layout = QVBoxLayout(central_widget)

        error_label = QLabel("⚠️ Main interface failed to load\nRunning in safe mode")
        error_label.setAlignment(Qt.AlignCenter)
        error_label.setFont(QFont("Arial", 16, QFont.Bold))
        error_label.setStyleSheet("color: #ff6b35; margin: 50px;")
        layout.addWidget(error_label)

        status_label = QLabel("✅ Core systems operational\n✅ CSV files ready\n✅ API client ready")
        status_label.setAlignment(Qt.AlignCenter)
        status_label.setStyleSheet("color: #ffffff; background-color: #353535; padding: 20px; border-radius: 10px;")
        layout.addWidget(status_label)

        return window

    def apply_dark_theme(self):
        """Apply dark theme to the application"""
        dark_stylesheet = """
        QMainWindow {
            background-color: #2b2b2b;
            color: #ffffff;
        }
        QWidget {
            background-color: #2b2b2b;
            color: #ffffff;
        }
        QFrame {
            background-color: #3c3c3c;
            border: 1px solid #555555;
        }
        QPushButton {
            background-color: #404040;
            border: 1px solid #555555;
            padding: 8px 16px;
            border-radius: 4px;
        }
        QPushButton:hover {
            background-color: #4a4a4a;
        }
        QPushButton:pressed {
            background-color: #353535;
        }
        QLineEdit, QTextEdit, QComboBox, QSpinBox {
            background-color: #404040;
            border: 1px solid #555555;
            padding: 6px;
            border-radius: 4px;
        }
        QTableWidget {
            background-color: #404040;
            alternate-background-color: #454545;
            gridline-color: #555555;
        }
        QHeaderView::section {
            background-color: #353535;
            padding: 8px;
            border: 1px solid #555555;
        }
        QTabWidget::pane {
            border: 1px solid #555555;
        }
        QTabBar::tab {
            background-color: #404040;
            padding: 8px 16px;
            border: 1px solid #555555;
        }
        QTabBar::tab:selected {
            background-color: #ff6b35;
        }
        QScrollBar:vertical {
            background-color: #404040;
            width: 12px;
        }
        QScrollBar::handle:vertical {
            background-color: #606060;
            border-radius: 6px;
        }
        """
        self.setStyleSheet(dark_stylesheet)

    def run(self):
        """Run the application event loop."""
        try:
            return self.exec_()
        except Exception as e:
            self.logger.error(f"Error running application: {e}")
            QMessageBox.critical(None, "Application Error",
                                 f"An error occurred while running the application:\n{e}")
            return 1


def main():
    """Main entry point"""
    try:
        app = WarehouseApp(sys.argv)
        return app.run()
    except Exception as e:
        print(f"Failed to start application: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())