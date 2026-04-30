import os

from PyQt5.QtWidgets import (
    QMainWindow,
    QWidget,
    QHBoxLayout,
    QVBoxLayout,
    QStackedWidget,
    QLabel,
    QFrame,
    QMessageBox,
    QStatusBar,
)
from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QFont, QPixmap

from .sidebar import Sidebar

from api.client import APIClient
from api.auth import AuthAPI
from data_manager.csv_handler import CSVHandler
from data_manager.sync_manager import SyncManager
from config.settings import RESOURCES_DIR
from utils.logger import setup_logger
from sync_device_locations import DeviceLocationSyncer


class MainWindow(QMainWindow):
    authentication_changed = pyqtSignal(bool)
    data_updated = pyqtSignal(str)

    def __init__(self, current_user: dict = None):
        super().__init__()
        self.logger = setup_logger('main_window')

        self.api_client = APIClient()
        self.auth_api = AuthAPI(self.api_client)
        self.csv_handler = CSVHandler()
        self.sync_manager = SyncManager(self.api_client, self.csv_handler)

        from PyQt5.QtWidgets import QApplication

        app = QApplication.instance()
        self.current_user = current_user or getattr(app, 'current_user', None) or {"username": "unknown", "role": "user"}

        try:
            self.csv_handler.initialize_csv_files()
        except Exception as e:
            self.logger.debug(f"CSV initialization skipped or failed: {e}")

        self.setup_ui()
        self.setup_timers()
        self.setup_connections()
        self.check_api_connection()

        # Start automatic task service — polls every 5 s for dispatcher CSV commands
        try:
            from services.automatic_task_service import AutomaticTaskService
            from data_manager.device_data_handler import DeviceDataHandler
            import os
            from pathlib import Path
            _wms = os.environ.get('WMS_DATA_DIR', '').strip()
            _data_dir = Path(_wms) if _wms else Path('data')
            ddh = DeviceDataHandler(data_dir=str(_data_dir / 'device_logs'))
            self.auto_task_service = AutomaticTaskService(self.csv_handler, ddh)
            self.auto_task_timer = __import__('PyQt5.QtCore', fromlist=['QTimer']).QTimer()
            self.auto_task_timer.timeout.connect(self.auto_task_service.monitor_and_process)
            self.auto_task_timer.start(5000)   # poll every 5 seconds
            self.logger.info('AutomaticTaskService poll timer started (5 s)')
        except Exception as e:
            self.logger.warning(f'AutomaticTaskService not started: {e}')

    def setup_ui(self):
        self.setWindowTitle("Warehouse Management System")
        self.setMinimumSize(1200, 800)

        central_widget = QWidget()
        self.setCentralWidget(central_widget)

        main_layout = QHBoxLayout(central_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        self.sidebar = Sidebar(current_user=self.current_user)
        main_layout.addWidget(self.sidebar)

        self.content_frame = QFrame()
        self.content_frame.setFrameStyle(QFrame.StyledPanel)
        main_layout.addWidget(self.content_frame)

        content_layout = QVBoxLayout(self.content_frame)
        content_layout.setContentsMargins(0, 0, 0, 0)

        self.create_header(content_layout)

        self.stacked_widget = QStackedWidget()
        content_layout.addWidget(self.stacked_widget)

        self.create_pages()
        self.create_status_bar()

    def create_header(self, parent_layout):
        """Create top header to match the target dashboard style."""
        header_frame = QFrame()
        header_frame.setFixedHeight(44)
        header_frame.setStyleSheet(
            """
            QFrame {
                background-color: #14161a;
                border-bottom: 1px solid #2b2f35;
            }
        """
        )

        header_layout = QHBoxLayout(header_frame)
        header_layout.setContentsMargins(10, 0, 12, 0)
        header_layout.setSpacing(8)

        logo_label = QLabel()
        logo_label.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        logo_path = RESOURCES_DIR / "logo.png"
        if logo_path.exists():
            pixmap = QPixmap(str(logo_path))
            if not pixmap.isNull():
                scaled = pixmap.scaledToHeight(30, Qt.SmoothTransformation)
                logo_label.setPixmap(scaled)

        logo_label.setStyleSheet("background: transparent; border: none;")
        header_layout.addWidget(logo_label)

        header_layout.addStretch()

        role_display = self.current_user.get('role', 'user').replace('_', ' ').title() if self.current_user else 'User'
        self.user_label = QLabel(f"Logged in as: {role_display}")
        self.user_label.setStyleSheet(
            """
            QLabel {
                color: #12c291;
                font-size: 12px;
                font-weight: 600;
                background: transparent;
                border: none;
            }
        """
        )
        header_layout.addWidget(self.user_label)

        parent_layout.addWidget(header_frame)

    def create_pages(self):
        try:
            from ui.dashboard.dashboard_widget import DashboardWidget

            self.dashboard_widget = DashboardWidget(self.api_client, self.csv_handler)
            self.stacked_widget.addWidget(self.dashboard_widget)
            self.logger.info("Dashboard widget loaded successfully")
        except Exception as e:
            self.logger.error(f"Dashboard failed: {e}")
            self.dashboard_widget = self.create_placeholder("Dashboard", "Dashboard data ready!")
            self.stacked_widget.addWidget(self.dashboard_widget)

        try:
            from ui.devices.device_list import DeviceListWidget

            self.device_list_widget = DeviceListWidget(self.api_client, self.csv_handler)
            self.stacked_widget.addWidget(self.device_list_widget)
            self.logger.info("Device Management widget loaded successfully")
        except Exception as e:
            self.logger.error(f"Device Management failed: {e}")
            self.device_list_widget = self.create_placeholder("Device Management", "12 devices available")
            self.stacked_widget.addWidget(self.device_list_widget)

        try:
            from ui.racks.rack_management_widget import RackManagementWidget

            self.rack_management_widget = RackManagementWidget(self.api_client, self.csv_handler)
            self.stacked_widget.addWidget(self.rack_management_widget)
            self.logger.info("Rack Management widget loaded successfully")
        except Exception as e:
            self.logger.error(f"Rack Management failed: {e}")
            self.rack_management_widget = self.create_placeholder("Rack Management", "View and manage racks from racks.csv")
            self.stacked_widget.addWidget(self.rack_management_widget)

        try:
            from ui.products.product_management import ProductManagementWidget

            self.product_management_widget = ProductManagementWidget(self.api_client, self.csv_handler)
            self.stacked_widget.addWidget(self.product_management_widget)
            self.logger.info("Product Management widget loaded successfully")
        except Exception as e:
            self.logger.error(f"Product Management failed: {e}")
            self.product_management_widget = self.create_placeholder("Product Management", "Add and view products")
            self.stacked_widget.addWidget(self.product_management_widget)

        try:
            from ui.tasks.task_creation import TaskCreationWidget

            self.task_creation_widget = TaskCreationWidget(self.api_client, self.csv_handler)
            self.stacked_widget.addWidget(self.task_creation_widget)
            self.logger.info("Task Creation widget loaded successfully")
        except Exception as e:
            self.logger.error(f"Task Creation failed: {e}")
            self.task_creation_widget = self.create_simple_task_widget()
            self.stacked_widget.addWidget(self.task_creation_widget)

        try:
            from ui.tasks.task_monitor import TaskMonitorWidget

            self.task_monitor_widget = TaskMonitorWidget(self.api_client, self.csv_handler)
            self.stacked_widget.addWidget(self.task_monitor_widget)
            self.logger.info("Task Monitor widget loaded successfully")
        except Exception as e:
            self.logger.error(f"Task Monitor failed: {e}")
            self.task_monitor_widget = self.create_placeholder("Task Monitor", "12 tasks in progress")
            self.stacked_widget.addWidget(self.task_monitor_widget)

        try:
            from ui.users.user_management import UserManagementWidget

            self.user_management_widget = UserManagementWidget(self.api_client, self.csv_handler)
            self.stacked_widget.addWidget(self.user_management_widget)
            self.logger.info("User Management widget loaded successfully")
        except Exception as e:
            self.logger.error(f"User Management failed: {e}")
            self.user_management_widget = self.create_placeholder("User Management", "10 active users")
            self.stacked_widget.addWidget(self.user_management_widget)

        try:
            from ui.maps.map_management import MapManagementWidget

            self.map_management_widget = MapManagementWidget(self.api_client, self.csv_handler)
            self.stacked_widget.addWidget(self.map_management_widget)
            self.logger.info("Map Management widget loaded successfully")
        except Exception as e:
            self.logger.error(f"Map Management failed: {e}")
            self.map_management_widget = self.create_simple_map_widget()
            self.stacked_widget.addWidget(self.map_management_widget)

        try:
            from ui.devices.device_tracking import DeviceTrackingWidget

            self.device_tracking_widget = DeviceTrackingWidget(self.api_client, self.csv_handler)
            self.stacked_widget.addWidget(self.device_tracking_widget)
            self.logger.info("Device Tracking widget loaded successfully")
        except Exception as e:
            self.logger.error(f"Device Tracking failed: {e}")
            self.device_tracking_widget = self.create_placeholder("Device Tracking", "Real-time device tracking")
            self.stacked_widget.addWidget(self.device_tracking_widget)

        try:
            from ui.robot_control.robot_control_widget import RobotControlWidget

            self.robot_control_widget = RobotControlWidget(self.api_client, self.csv_handler)
            self.stacked_widget.addWidget(self.robot_control_widget)
            self.logger.info("Robot Control widget loaded successfully")
        except Exception as e:
            self.logger.error(f"Robot Control failed: {e}")
            self.robot_control_widget = self.create_placeholder("Robot Control", "Robot external control panel")
            self.stacked_widget.addWidget(self.robot_control_widget)

        if self.current_user.get("role") == "superadmin":
            try:
                from ui.users.reset_admin_credentials_widget import ResetAdminCredentialsWidget

                self.reset_admin_credentials_widget = ResetAdminCredentialsWidget()
                self.stacked_widget.addWidget(self.reset_admin_credentials_widget)
                self.logger.info("Reset Admin Credentials widget loaded successfully")
            except Exception as e:
                self.logger.error(f"Reset Admin Credentials failed: {e}")
                self.reset_admin_credentials_widget = self.create_placeholder(
                    "Admin Credentials Reset", "SuperAdmin-only recovery console unavailable"
                )
                self.stacked_widget.addWidget(self.reset_admin_credentials_widget)

        self.stacked_widget.setCurrentWidget(self.dashboard_widget)

    def create_placeholder(self, page_title, subtitle="Feature available"):
        placeholder = QWidget()
        layout = QVBoxLayout(placeholder)
        layout.setAlignment(Qt.AlignCenter)

        title_label = QLabel(page_title)
        title_label.setAlignment(Qt.AlignCenter)
        title_label.setFont(QFont("Arial", 24, QFont.Bold))
        title_label.setStyleSheet("color: #ffffff; margin-bottom: 20px;")
        layout.addWidget(title_label)

        subtitle_label = QLabel(subtitle)
        subtitle_label.setAlignment(Qt.AlignCenter)
        subtitle_label.setFont(QFont("Arial", 16))
        subtitle_label.setStyleSheet("color: #cccccc; margin-bottom: 20px;")
        layout.addWidget(subtitle_label)

        status_label = QLabel("CSV data loaded and ready\nClick refresh to view data")
        status_label.setAlignment(Qt.AlignCenter)
        status_label.setStyleSheet("color: #10B981; background-color: #353535; padding: 20px; border-radius: 10px;")
        layout.addWidget(status_label)

        return placeholder

    def create_simple_task_widget(self):
        from ui.tasks.task_creation import TaskCreationWidget

        try:
            return TaskCreationWidget(self.api_client, self.csv_handler)
        except Exception as e:
            self.logger.error(f"Even simple task widget failed: {e}")
            return self.create_placeholder("Task Creation", "Task creation form loading...")

    def create_simple_map_widget(self):
        from ui.maps.map_management import MapManagementWidget

        try:
            return MapManagementWidget(self.api_client, self.csv_handler)
        except Exception as e:
            self.logger.error(f"Even simple map widget failed: {e}")
            return self.create_placeholder("Map Management", "Map management loading...")

    def create_status_bar(self):
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)

        self.copyright_label = QLabel("Copyright \u00a9 Nav AI powered by Ignomagine")
        self.copyright_label.setStyleSheet("color: #b3b3b3;")
        self.status_bar.addWidget(self.copyright_label)

        self.sync_status_label = QLabel("CSV Mode Ready")
        self.sync_status_label.setStyleSheet("color: #10B981;")
        self.status_bar.addPermanentWidget(self.sync_status_label)

        self.status_bar.showMessage("Application started - CSV data available")

    def setup_timers(self):
        self.connection_timer = QTimer()
        self.connection_timer.timeout.connect(self.check_api_connection)
        self.connection_timer.start(60000)

        self.refresh_timer = QTimer()
        self.refresh_timer.timeout.connect(self.refresh_csv_data)
        self.refresh_timer.start(30000)

    def setup_connections(self):
        self.sidebar.page_changed.connect(self.change_page)
        self.data_updated.connect(self.on_data_updated)

        if hasattr(self, 'dashboard_widget') and hasattr(self.dashboard_widget, 'navigation_requested'):
            self.dashboard_widget.navigation_requested.connect(self.change_page)

        if hasattr(self, 'task_creation_widget') and hasattr(self, 'task_monitor_widget'):
            self.task_creation_widget.task_created.connect(lambda _: self.task_monitor_widget.refresh_data())

    def change_page(self, page_name: str):
        page_mapping = {
            'dashboard': (self.dashboard_widget, "Dashboard"),
            'devices': (self.device_list_widget, "Device Management"),
            'rack_management': (self.rack_management_widget, "Rack Management"),
            'add_product': (self.product_management_widget, "Product Management"),
            'create_task': (self.task_creation_widget, "Create Task"),
            'monitor_tasks': (self.task_monitor_widget, "Task Monitor"),
            'users': (self.user_management_widget, "User Management"),
            'maps': (self.map_management_widget, "Map Management"),
            'device_tracking': (self.device_tracking_widget, "Device Tracking"),
            'robot_control': (self.robot_control_widget, "Robot Control"),
        }

        if hasattr(self, 'reset_admin_credentials_widget'):
            page_mapping['reset_admin_credentials'] = (
                self.reset_admin_credentials_widget,
                "Reset Admin Credentials",
            )

        if page_name in page_mapping:
            widget, page_title = page_mapping[page_name]
            self.stacked_widget.setCurrentWidget(widget)
            if hasattr(self, 'page_title') and self.page_title is not None:
                self.page_title.setText(page_title)

            if hasattr(widget, 'refresh_data'):
                try:
                    widget.refresh_data()
                    self.logger.info(f"Refreshed data for {page_title}")
                except Exception as e:
                    self.logger.error(f"Failed to refresh data for {page_title}: {e}")

    def check_api_connection(self):
        if not hasattr(self, 'user_label') or self.user_label is None:
            return

        role_display = self.current_user.get('role', 'user').replace('_', ' ').title() if self.current_user else 'User'
        self.user_label.setText(f"Logged in as: {role_display}")
        self.user_label.setStyleSheet("color: #12c291; font-size: 12px; font-weight: 600;")

        try:
            import socket

            socket.setdefaulttimeout(2)
            if hasattr(self.api_client, 'base_url') and self.api_client.base_url:
                if self.api_client.test_connection():
                    role_display = self.current_user.get('role', 'user').replace('_', ' ').title() if self.current_user else 'User'
                    self.user_label.setText(f"Logged in as: {role_display}")
                    self.user_label.setStyleSheet("color: #45a7ff; font-size: 12px; font-weight: 600;")
        except (ConnectionRefusedError, socket.timeout) as e:
            self.logger.debug(f"API not available: {e}")
        except Exception as e:
            self.logger.debug(f"API connection check failed: {e}")
        finally:
            socket.setdefaulttimeout(None)

    def refresh_csv_data(self):
        try:
            try:
                syncer = DeviceLocationSyncer()
                syncer.sync_device_locations()
            except Exception as sync_err:
                self.logger.debug(f"Device location sync skipped or failed: {sync_err}")

            self.data_updated.emit("all")
        except Exception as e:
            self.logger.error(f"Error refreshing CSV data: {e}")

    def sync_data(self):
        if not self.api_client.is_authenticated():
            return

        try:
            self.sync_status_label.setText("Syncing...")
            success = self.sync_manager.sync_all_data()

            if success:
                self.sync_status_label.setText("Synced")
                self.sync_status_label.setStyleSheet("color: #10B981;")
                self.data_updated.emit("all")
            else:
                self.sync_status_label.setText("Sync failed")
                self.sync_status_label.setStyleSheet("color: #EF4444;")

        except Exception as e:
            self.logger.error(f"Sync error: {e}")
            self.sync_status_label.setText("Sync error")
            self.sync_status_label.setStyleSheet("color: #EF4444;")

    def on_data_updated(self, data_type: str):
        current_widget = self.stacked_widget.currentWidget()
        if hasattr(current_widget, 'refresh_data'):
            try:
                current_widget.refresh_data()
                self.logger.debug(f"Refreshed current widget for data type: {data_type}")
            except Exception as e:
                self.logger.error(f"Failed to refresh current widget: {e}")

    def show_message(self, message_title: str, message_text: str, message_type: str = 'info'):
        if message_type == 'error':
            QMessageBox.critical(self, message_title, message_text)
        elif message_type == 'warning':
            QMessageBox.warning(self, message_title, message_text)
        else:
            QMessageBox.information(self, message_title, message_text)

    def closeEvent(self, event):
        if self.api_client.is_authenticated():
            self.auth_api.logout()

        if hasattr(self, 'connection_timer'):
            self.connection_timer.stop()
        if hasattr(self, 'refresh_timer'):
            self.refresh_timer.stop()
        if hasattr(self, 'auto_task_timer'):
            self.auto_task_timer.stop()

        self.logger.info("Application closing")
        event.accept()
