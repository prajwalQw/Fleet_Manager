from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
                             QLabel, QComboBox, QMessageBox, QFrame, QSplitter,
                             QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QDialog, QProgressBar)
from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QFont, QColor
from datetime import datetime, timedelta
from ui.common.table_widget import DataTableWidget
from ui.tasks.task_details_dialog import TaskDetailsDialog
from ui.common.base_dialog import BaseDialog
from api.client import APIClient
from api.tasks import TasksAPI
from api.devices import DevicesAPI
from data_manager.csv_handler import CSVHandler
from data_manager.device_data_handler import DeviceDataHandler
from config.settings import CSV_FILES
from config.constants import TASK_STATUS, TASK_TYPES, PRIORITY_LEVELS
from utils.logger import setup_logger
from services.path_planner_service import plan_and_write_path, _get_device_current_direction
from utils.zone_navigation_manager import get_zone_navigation_manager
from utils.admin_guard import require_admin


class TaskMonitorWidget(QWidget):
    task_updated = pyqtSignal(dict)
    
    def __init__(self, api_client: APIClient, csv_handler: CSVHandler):
        super().__init__()
        self.api_client = api_client
        self.csv_handler = csv_handler
        self.tasks_api = TasksAPI(api_client)
        self.devices_api = DevicesAPI(api_client)
        self.logger = setup_logger('task_monitor')
        self.device_data_handler = DeviceDataHandler()
        self._status_dialog = None
        self._status_dialog_label = None
        self._handshake_timer = None
        self._handshake_deadline = None
        self._handshake_context = None
        self._completion_watchers = {}

        self.current_tasks = []
        self.selected_task = None
        self.selected_task_index = None
        self._suspend_checked_row_sync = False

        self.setup_ui()
        self.setup_timer()
        self.refresh_data()
        
    def setup_ui(self):
        """Setup task monitor UI"""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(20)

        # Header with filters removed; filters will be in the tasks table layout

        # Main content area
        splitter = QSplitter(Qt.Horizontal)

        # Tasks table
        self.create_tasks_table(splitter)

        # Task details panel removed

        # Set splitter proportions
        splitter.setSizes([800, 400])
        layout.addWidget(splitter)

        # Action buttons
        self.create_action_buttons(layout)

    # create_header removed; filters will be in the tasks table layout
    def create_tasks_table(self, parent):
        """Create tasks table"""
        table_widget = QWidget()
        table_layout = QVBoxLayout(table_widget)
        table_layout.setContentsMargins(0, 0, 0, 0)

        # Filters and Table title in the same row
        title_filter_layout = QHBoxLayout()
        # Table title
        table_title = QLabel("Tasks List")
        table_title.setFont(QFont("Arial", 14, QFont.Bold))
        table_title.setStyleSheet("color: #ffffff; margin-bottom: 10px;")
        title_filter_layout.addWidget(table_title)
        title_filter_layout.addStretch()
        # Filters
        filter_layout = QHBoxLayout()
        filter_layout.setSpacing(15)
        # Status filter
        status_label = QLabel("Status:")
        status_label.setStyleSheet("color: #cccccc;")
        filter_layout.addWidget(status_label)
        self.status_filter = QComboBox()
        self.status_filter.addItem("All Statuses", "")
        for key, value in TASK_STATUS.items():
            self.status_filter.addItem(value, key)
        self.status_filter.currentTextChanged.connect(self.filter_tasks)
        self.apply_combo_style(self.status_filter)
        filter_layout.addWidget(self.status_filter)
        # Type filter
        type_label = QLabel("Type:")
        type_label.setStyleSheet("color: #cccccc;")
        filter_layout.addWidget(type_label)
        self.type_filter = QComboBox()
        self.type_filter.addItem("All Types", "")
        for key, value in TASK_TYPES.items():
            self.type_filter.addItem(value, key)
        self.type_filter.currentTextChanged.connect(self.filter_tasks)
        self.apply_combo_style(self.type_filter)
        filter_layout.addWidget(self.type_filter)

        title_filter_layout.addLayout(filter_layout)
        table_layout.addLayout(title_filter_layout)

        # Tasks table
        self.tasks_table = DataTableWidget([
            "Task ID", "Task Name", "Type", "Status", "Assigned Device(s)",
            "Assigned User", "Progress", "Created At", "Completed At", "Duration"
        ], searchable=True, selectable=True, checkable_rows=True)

        self.tasks_table.row_selected.connect(self.on_task_selected)
        self.tasks_table.row_double_clicked.connect(self.on_task_double_clicked)
        self.tasks_table.checked_rows_changed.connect(self.on_checked_rows_changed)
        table_layout.addWidget(self.tasks_table)

        parent.addWidget(table_widget)

    # create_details_panel removed
    def create_action_buttons(self, parent_layout):
        """Create action buttons"""
        action_layout = QHBoxLayout()

        # Refresh button
        refresh_btn = QPushButton("🔄 Refresh")
        refresh_btn.clicked.connect(self.refresh_data)
        self.apply_button_style(refresh_btn)
        action_layout.addWidget(refresh_btn)

        # Auto refresh toggle
        self.auto_refresh_btn = QPushButton("⏸️ Pause Auto-Refresh")
        self.auto_refresh_btn.clicked.connect(self.toggle_auto_refresh)
        self.apply_button_style(self.auto_refresh_btn)
        action_layout.addWidget(self.auto_refresh_btn)

        action_layout.addStretch()
        # Generate Path Planning button (before Start Task)
        self.generate_path_btn = QPushButton("🧭 Generate Path Planning")
        self.generate_path_btn.clicked.connect(self.generate_path_planning_for_selected_task)
        self.generate_path_btn.setEnabled(False)
        self.apply_button_style(self.generate_path_btn)
        action_layout.addWidget(self.generate_path_btn)

        # Task action buttons (moved from details panel)
        self.start_task_btn = QPushButton("▶️ Start Task")
        self.start_task_btn.clicked.connect(self.start_selected_task)
        self.start_task_btn.setEnabled(False)
        self.start_task_btn.setStyleSheet("""
            QPushButton {
                background-color: #10B981;
                color: white;
                border: none;
                padding: 8px 16px;
                border-radius: 4px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #059669;
            }
            QPushButton:disabled {
                background-color: #555555;
                color: #888888;
            }
        """)
        action_layout.addWidget(self.start_task_btn)

        self.complete_task_btn = QPushButton("✅ Complete Task")
        self.complete_task_btn.clicked.connect(self.complete_selected_task)
        self.complete_task_btn.setEnabled(False)
        self.complete_task_btn.setStyleSheet("""
            QPushButton {
                background-color: #8B5CF6;
                color: white;
                border: none;
                padding: 8px 16px;
                border-radius: 4px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #7C3AED;
            }
            QPushButton:disabled {
                background-color: #555555;
                color: #888888;
            }
        """)
        action_layout.addWidget(self.complete_task_btn)

        self.cancel_task_btn = QPushButton("❌ Cancel Task")
        self.cancel_task_btn.clicked.connect(self.cancel_selected_task)
        self.cancel_task_btn.setEnabled(False)
        self.cancel_task_btn.setStyleSheet("""
            QPushButton {
                background-color: #EF4444;
                color: white;
                border: none;
                padding: 8px 16px;
                border-radius: 4px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #DC2626;
            }
            QPushButton:disabled {
                background-color: #555555;
                color: #888888;
            }
        """)
        action_layout.addWidget(self.cancel_task_btn)
        self.view_details_btn = QPushButton("View Full Details")
        self.view_details_btn.clicked.connect(self.view_task_details)
        self.view_details_btn.setEnabled(False)
        self.apply_button_style(self.view_details_btn)
        action_layout.addWidget(self.view_details_btn)

        self.delete_task_btn = QPushButton("Delete Task")
        self.delete_task_btn.clicked.connect(self.delete_selected_task)
        self.delete_task_btn.setEnabled(False)
        self.delete_task_btn.setStyleSheet("""
            QPushButton {
                background-color: #B91C1C;
                color: white;
                border: none;
                padding: 8px 16px;
                border-radius: 4px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #991B1B;
            }
            QPushButton:disabled {
                background-color: #555555;
                color: #888888;
            }
        """)
        action_layout.addWidget(self.delete_task_btn)

        # Export button
        export_btn = QPushButton("📤 Export Tasks")
        export_btn.clicked.connect(self.export_tasks)
        self.apply_button_style(export_btn)
        action_layout.addWidget(export_btn)

        parent_layout.addLayout(action_layout)
        
    def apply_combo_style(self, combo):
        """Apply combobox styling"""
        combo.setStyleSheet("""
            QComboBox {
                background-color: #404040;
                border: 1px solid #555555;
                padding: 6px;
                border-radius: 4px;
                color: #ffffff;
                min-width: 120px;
            }
            QComboBox::drop-down {
                border: none;
            }
            QComboBox QAbstractItemView {
                background-color: #404040;
                color: #ffffff;
                selection-background-color: #ff6b35;
            }
        """)
        
    def apply_button_style(self, button):
        """Apply button styling"""
        button.setStyleSheet("""
            QPushButton {
                background-color: #555555;
                color: white;
                border: none;
                padding: 8px 16px;
                border-radius: 4px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #666666;
            }
        """)
        
    def setup_timer(self):
        """Setup refresh timer"""
        self.refresh_timer = QTimer()
        self.refresh_timer.timeout.connect(self.refresh_data)
        self.refresh_timer.start(15000)  # Refresh every 15 seconds
        self.auto_refresh_enabled = True
        
    def refresh_data(self):
        """Refresh task data"""
        self.load_tasks()
        
    def load_tasks(self):
        """Load tasks from API or CSV"""
        try:
            # Try API first
            if self.api_client.is_authenticated():
                response = self.tasks_api.list_tasks()
                if 'error' not in response:
                    tasks_data = response.get('results', response) if isinstance(response, dict) else response
                    self.current_tasks = tasks_data
                    self.apply_filters()
                    return

            # Fallback to CSV
            tasks = self.csv_handler.read_csv('tasks')
            self.current_tasks = tasks
            self.apply_filters()

        except Exception as e:
            self.logger.error(f"Error loading tasks: {e}")
            QMessageBox.critical(self, "Error", f"Failed to load tasks: {e}")
            
    def apply_filters(self):
        """Apply current filters and populate table"""
        filtered_tasks = self.current_tasks.copy()

        # Apply status filter
        status_filter = self.status_filter.currentData()
        if status_filter:
            filtered_tasks = [t for t in filtered_tasks if t.get('status', '').lower() == status_filter]

        # Apply type filter
        type_filter = self.type_filter.currentData()
        if type_filter:
            filtered_tasks = [t for t in filtered_tasks if t.get('task_type', '').lower() == type_filter]

        self.populate_tasks_table(filtered_tasks)
        
    def filter_tasks(self):
        """Handle filter changes"""
        self.apply_filters()
        
    def populate_tasks_table(self, tasks):
        """Populate tasks table"""
        # Preserve checkbox selection by Task ID across refreshes.
        prev_checked_task_ids = set()
        try:
            table = self.tasks_table.table
            for row in range(table.rowCount()):
                check_item = table.item(row, 0)
                task_id_item = table.item(row, 1)  # col 0 is checkbox
                if check_item and task_id_item and check_item.checkState() == Qt.Checked:
                    prev_checked_task_ids.add(str(task_id_item.text()))
        except Exception:
            prev_checked_task_ids = set()

        active_task_id = None
        if self.selected_task:
            active_task_id = str(self.selected_task.get('task_id', '') or '')

        self._suspend_checked_row_sync = True
        self.tasks_table.clear_data()

        for task in tasks:
            # Get assigned device info (supports multiple)
            device_text = "Unassigned"
            devices = self.csv_handler.read_csv('devices')
            multi_ids = [s.strip() for s in str(task.get('assigned_device_ids') or '').split(',') if s.strip()]
            if multi_ids:
                names = []
                for did in multi_ids:
                    dev = next((d for d in devices if str(d.get('id')) == str(did) or str(d.get('device_id')) == str(did)), None)
                    if dev:
                        names.append(f"{dev.get('device_name', '')} ({dev.get('device_id', '')})")
                    else:
                        names.append(str(did))
                device_text = ", ".join(names)
            elif task.get('assigned_device_id'):
                dev = next((d for d in devices if str(d.get('id')) == str(task.get('assigned_device_id')) or str(d.get('device_id')) == str(task.get('assigned_device_id'))), None)
                if dev:
                    device_text = f"{dev.get('device_name', '')} ({dev.get('device_id', '')})"
                else:
                    device_text = f"Device ID: {task.get('assigned_device_id')}"

            # Get assigned user info
            user_text = "Unassigned"
            if task.get('assigned_user_id'):
                # Look up user name from CSV
                users = self.csv_handler.read_csv('users')
                user = next((u for u in users if str(u.get('id')) == str(task.get('assigned_user_id'))), None)
                if user:
                    user_text = user.get('username', f"User ID: {task.get('assigned_user_id')}")
                else:
                    user_text = f"User ID: {task.get('assigned_user_id')}"

            # Calculate progress
            progress = self.calculate_task_progress(task)

            # Format duration
            duration_text = "-"
            computed_duration = self._calculate_duration_from_created_to_completed(task)
            if computed_duration is not None:
                duration_text = f"{computed_duration} min"
            elif task.get('actual_duration'):
                duration_text = f"{task.get('actual_duration')} min"
            elif task.get('estimated_duration'):
                duration_text = f"~{task.get('estimated_duration')} min"

            row_data = [
                task.get('task_id', ''),
                task.get('task_name', ''),
                task.get('task_type', '').title(),
                task.get('status', '').title(),
                device_text,
                user_text,
                progress,
                task.get('created_at', '')[:16] if task.get('created_at') else '',  # Date and time
                task.get('completed_at', '')[:16] if task.get('completed_at') else '',  # Date and time
                duration_text
            ]
            self.tasks_table.add_row(row_data)

        # Restore checkbox + row selection after reload.
        try:
            table = self.tasks_table.table
            restore_row = None
            checked_rows = []
            table.blockSignals(True)
            for row in range(table.rowCount()):
                task_id_item = table.item(row, 1)
                check_item = table.item(row, 0)
                if not task_id_item or not check_item:
                    continue
                task_id_text = str(task_id_item.text())
                if task_id_text in prev_checked_task_ids:
                    check_item.setCheckState(Qt.Checked)
                    checked_rows.append(row)
                if active_task_id and task_id_text == active_task_id:
                    restore_row = row
            table.blockSignals(False)
            for row in checked_rows:
                self.tasks_table._apply_row_highlight(row, True)
            self.tasks_table._refresh_header_check_state()

            if checked_rows:
                self.on_checked_rows_changed(checked_rows)
            elif restore_row is not None:
                self.tasks_table.table.selectRow(restore_row)
                self.on_task_selected(restore_row)
            else:
                self.update_action_buttons()
        except Exception:
            self.update_action_buttons()
        finally:
            self._suspend_checked_row_sync = False

    def _calculate_duration_from_created_to_completed(self, task):
        """Return duration in minutes using completed_at - created_at, or None."""
        try:
            created_at = task.get('created_at')
            completed_at = task.get('completed_at')
            if not created_at or not completed_at:
                return None

            created_time = datetime.fromisoformat(str(created_at).replace('Z', ''))
            completed_time = datetime.fromisoformat(str(completed_at).replace('Z', ''))
            return max(0, int((completed_time - created_time).total_seconds() / 60))
        except Exception:
            return None
            
    def calculate_task_progress(self, task):
        """Calculate task progress percentage"""
        status = task.get('status', '').lower()

        if status == 'completed':
            return "100%"
        elif status == 'failed' or status == 'cancelled':
            return "Failed"
        elif status == 'running':
            return "In Progress"
        elif status == 'pending':
            return "0%"
        else:
            return "Unknown"
            
    def on_task_selected(self, row):
        """Handle task selection"""
        # Get the filtered tasks to match the row index
        filtered_tasks = self.get_filtered_tasks()
        if row < len(filtered_tasks):
            self.selected_task = filtered_tasks[row]
            # Find the index in the original tasks list
            self.selected_task_index = self.current_tasks.index(self.selected_task)
            #self.show_task_details(self.selected_task)
            self.update_action_buttons()

    def on_checked_rows_changed(self, checked_rows):
        """Drive action context from checkbox selection."""
        if getattr(self, '_suspend_checked_row_sync', False):
            return
        if not checked_rows:
            self.selected_task = None
            self.selected_task_index = None
            self.update_action_buttons()
            return
        active_row = checked_rows[-1]
        self.tasks_table.table.selectRow(active_row)
        self.on_task_selected(active_row)
            
    def get_filtered_tasks(self):
        """Get currently filtered tasks"""
        filtered_tasks = self.current_tasks.copy()

        status_filter = self.status_filter.currentData()
        if status_filter:
            filtered_tasks = [t for t in filtered_tasks if t.get('status', '').lower() == status_filter]

        type_filter = self.type_filter.currentData()
        if type_filter:
            filtered_tasks = [t for t in filtered_tasks if t.get('task_type', '').lower() == type_filter]

        return filtered_tasks
        
    def on_task_double_clicked(self, row):
        """Handle task double click"""
        self.view_task_details()
        
    def show_task_details(self, task):
        """Show task details in table row"""
        # This method is now handled by the tasks table and TaskDetailsDialog
        # No need to update UI elements as they have been removed
        pass
        
    def update_action_buttons(self):
        """Update action button states"""
        if not self.selected_task:
            self.start_task_btn.setEnabled(False)
            self.complete_task_btn.setEnabled(False)
            self.cancel_task_btn.setEnabled(False)
            self.view_details_btn.setEnabled(False)
            if hasattr(self, 'delete_task_btn'):
                self.delete_task_btn.setEnabled(False)
            if hasattr(self, 'generate_path_btn'):
                self.generate_path_btn.setEnabled(False)
            return

        status = self.selected_task.get('status', '').lower()

        self.start_task_btn.setEnabled(status in ['pending', 'completed'])
        self.complete_task_btn.setEnabled(status == 'running')
        self.cancel_task_btn.setEnabled(status in ['pending', 'running'])
        self.view_details_btn.setEnabled(True)
        if hasattr(self, 'delete_task_btn'):
            self.delete_task_btn.setEnabled(True)
        if hasattr(self, 'generate_path_btn'):
            self.generate_path_btn.setEnabled(status in ['pending', 'running'])

    def delete_selected_task(self):
        """Delete selected task(s) from API/CSV."""
        checked_rows_data = self.tasks_table.get_checked_rows_data()
        
        if not checked_rows_data:
            # Fallback to current row
            if self.selected_task:
                checked_rows_data = [[self.selected_task.get('task_id')]] # Only need task_id for matching
            else:
                return

        count = len(checked_rows_data)
        if count == 1:
            task_id_to_find = checked_rows_data[0][0]
            task_name = "Unknown"
            for t in self.current_tasks:
                if str(t.get('task_id')) == str(task_id_to_find):
                    task_name = t.get('task_name', 'Unknown')
                    break
            
            reply = QMessageBox.question(
                self,
                "Delete Task",
                f"Delete task '{task_name}' permanently?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No
            )
        else:
            reply = QMessageBox.question(
                self,
                "Delete Tasks",
                f"Delete {count} selected tasks permanently?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No
            )

        if reply != QMessageBox.Yes:
            return

        try:
            # Map checked task IDs back to their internal IDs for deletion
            to_delete_tasks = []
            for row_data in checked_rows_data:
                task_id_val = row_data[0]
                for t in self.current_tasks:
                    if str(t.get('task_id')) == str(task_id_val):
                        to_delete_tasks.append(t)
                        break
            
            success_count = 0
            for task in to_delete_tasks:
                task_row_id = task.get('id')
                if self.api_client.is_authenticated() and task_row_id:
                    self.tasks_api.delete_task(task_row_id)

                deleted = False
                if task_row_id:
                    deleted = self.csv_handler.delete_csv_row('tasks', task_row_id)

                if not deleted:
                    task_key = task.get('task_id')
                    if task_key:
                        tasks = self.csv_handler.read_csv('tasks')
                        remaining = [t for t in tasks if str(t.get('task_id')) != str(task_key)]
                        if len(remaining) < len(tasks):
                            deleted = self.csv_handler.write_csv('tasks', remaining)
                
                if deleted:
                    success_count += 1

            if success_count > 0:
                QMessageBox.information(self, "Deleted", f"Successfully deleted {success_count} task(s).")
            else:
                QMessageBox.warning(self, "Delete Failed", "Unable to delete selected task(s).")

            self.selected_task = None
            self.selected_task_index = None
            self.refresh_data()
            self.update_action_buttons()
        except Exception as e:
            self.logger.error(f"Error deleting tasks: {e}")
            QMessageBox.critical(self, "Error", f"Failed to delete task(s): {e}")
             
    def check_device_availability(self, device_id):
        """Check if a device is available (not running another task)."""
        if not device_id:
            return True
        tasks = self.csv_handler.read_csv('tasks')
        for t in tasks:
            if str(t.get('status', '')).lower() != 'running':
                continue
            if str(t.get('assigned_device_id') or '') == str(device_id):
                return False
            mids = [s.strip() for s in str(t.get('assigned_device_ids') or '').split(',') if s.strip()]
            if str(device_id) in mids:
                return False
        return True

    def start_selected_task(self):
        """Start selected task with device handshake and popup flow."""
        if not self.selected_task:
            return
        device_ref = self.selected_task.get('assigned_device_id') or (
            [s for s in str(self.selected_task.get('assigned_device_ids') or '').split(',') if s.strip()][0]
            if str(self.selected_task.get('assigned_device_ids') or '').strip() else None
        )
        if not device_ref:
            QMessageBox.warning(self, "No Device", "Assign a device to this task before starting.")
            return
        if not self.check_device_availability(device_ref):
            QMessageBox.warning(
                self,
                "Device Busy",
                "The device assigned to this task is currently running another task. "
                "Please wait for the device to complete its current task or assign a different device."
            )
            return
        # Show popup while we request execution
        self._show_status_popup("Please wait, we are checking robot's current status...")
        # Write the 'run_task' command to <device_id>_task.csv for this task
        task_id_str = self.selected_task.get('task_id')
        try:
            self.device_data_handler.set_task_status_for_task(device_ref, task_id_str, 'run_task')
        except Exception as e:
            self.logger.error(f"Failed to write run_task command: {e}")
        # Start polling for 'executing_task'
        self._handshake_context = {
            'task_pk': self.selected_task.get('id'),
            'task_id': task_id_str,
            'device_ref': device_ref,
        }
        from datetime import datetime, timedelta
        self._handshake_deadline = datetime.now() + timedelta(seconds=30)
        if self._handshake_timer:
            try:
                self._handshake_timer.stop()
            except Exception:
                pass
        from PyQt5.QtCore import QTimer
        self._handshake_timer = QTimer(self)
        self._handshake_timer.setInterval(1000)
        self._handshake_timer.timeout.connect(self._poll_handshake_status)
        self._handshake_timer.start()

    def complete_selected_task(self):
        """Complete selected task"""
        if not require_admin(self):
            QMessageBox.warning(self, "Access Denied", "Admin authentication required to complete tasks.")
            return
        if not self.selected_task:
            return
        task_name = self.selected_task.get('task_name', 'Unknown')
        reply = QMessageBox.question(
            self, "Complete Task",
            f"Mark task '{task_name}' as completed?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes
        )
        if reply == QMessageBox.Yes:
            self.change_task_status('completed', 'completed_at')

    def cancel_selected_task(self):
        """Cancel selected task"""
        if not self.selected_task:
            return
        task_name = self.selected_task.get('task_name', 'Unknown')
        reply = QMessageBox.question(
            self, "Cancel Task",
            f"Cancel task '{task_name}'?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if reply == QMessageBox.Yes:
            # Write 'task_cancelled' to the device's _task.csv so the robot
            # client picks it up and stops execution, allowing new tasks.
            device_ref = self.selected_task.get('assigned_device_id') or (
                [s for s in str(self.selected_task.get('assigned_device_ids') or '').split(',') if s.strip()][0]
                if str(self.selected_task.get('assigned_device_ids') or '').strip() else None
            )
            task_id_str = self.selected_task.get('task_id')
            if device_ref and task_id_str:
                try:
                    self.device_data_handler.set_task_status_for_task(
                        device_ref, task_id_str, 'task_cancelled'
                    )
                    self.logger.info(f"Wrote task_cancelled to device {device_ref} for task {task_id_str}")
                except Exception as e:
                    self.logger.warning(f"Could not write task_cancelled to device CSV: {e}")
            self.change_task_status('cancelled')

    def change_task_status(self, new_status, timestamp_field=None):
        """Change task status in CSV"""
        try:
            task_id = self.selected_task.get('id')
            api_success = False
            # First try API if available
            if self.api_client.is_authenticated():
                if new_status == 'running':
                    response = self.tasks_api.start_task(task_id)
                elif new_status == 'completed':
                    response = self.tasks_api.complete_task(task_id)
                else:
                    # For cancel or other status changes, update directly
                    response = self.tasks_api.update_task(task_id, {'status': new_status})
                if 'error' not in response:
                    api_success = True
                else:
                    self.logger.warning(f"API call failed: {response['error']}, falling back to CSV")
            # Fallback to CSV update
            update_data = {'status': new_status}
            # Add timestamp if specified
            if timestamp_field:
                from datetime import datetime
                update_data[timestamp_field] = datetime.now().isoformat()
            # If completing a task, calculate actual duration as completed_at - created_at
            if new_status == 'completed' and self.selected_task.get('created_at'):
                try:
                    from datetime import datetime
                    created_time = datetime.fromisoformat(self.selected_task['created_at'].replace('Z', ''))
                    completed_time = datetime.now()
                    duration_minutes = max(0, int((completed_time - created_time).total_seconds() / 60))
                    update_data['actual_duration'] = duration_minutes
                except Exception as e:
                    self.logger.warning(f"Could not calculate duration: {e}")
            if self.csv_handler.update_csv_row('tasks', task_id, update_data):
                QMessageBox.information(self, "Success", f"Task {new_status} successfully!")
                # Update the current task data
                self.selected_task.update(update_data)
                self.current_tasks[self.selected_task_index].update(update_data)
                # Refresh the display
                self.apply_filters()
                self.show_task_details(self.selected_task)
                self.update_action_buttons()
            else:
                if api_success:
                    # API succeeded but local CSV failed; keep user informed.
                    QMessageBox.warning(
                        self,
                        "Partial Success",
                        f"Task {new_status} updated on API, but failed to update local CSV."
                    )
                    self.refresh_data()
                else:
                    raise Exception("Failed to update CSV")
        except Exception as e:
            self.logger.error(f"Error changing task status: {e}")
            QMessageBox.critical(self, "Error", f"Failed to change task status: {e}")

    def _poll_handshake_status(self):
        try:
            ctx = self._handshake_context or {}
            if not ctx:
                return
            latest = self.device_data_handler.get_latest_task_status_for_task(ctx['device_ref'], ctx['task_id'])
            if str(latest).lower() == 'executing_task':
                self._update_status_popup("Executing the task...")
                self._close_status_popup()
                self._silent_update_task_status_by_row_id(ctx['task_pk'], 'running', 'started_at')
                if self._handshake_timer:
                    self._handshake_timer.stop()
                    self._handshake_timer = None
                self._start_completion_watcher(ctx['task_id'], ctx['device_ref'], ctx['task_pk'])
                return
            if str(latest).lower() == 'task_completed':
                self._close_status_popup()
                if self._handshake_timer:
                    self._handshake_timer.stop()
                    self._handshake_timer = None
                self._silent_update_task_status_by_row_id(ctx['task_pk'], 'completed', 'completed_at')
                return
            from datetime import datetime
            if datetime.now() > (self._handshake_deadline or datetime.now()):
                self._update_status_popup("Device did not acknowledge execution in time.")
                from PyQt5.QtCore import QTimer
                QTimer.singleShot(1500, self._close_status_popup)
                if self._handshake_timer:
                    self._handshake_timer.stop()
                    self._handshake_timer = None
        except Exception as e:
            self.logger.error(f"Handshake polling failed: {e}")
            try:
                self._close_status_popup()
            except Exception:
                pass
            if self._handshake_timer:
                self._handshake_timer.stop()
                self._handshake_timer = None

    def _start_completion_watcher(self, task_id: str, device_ref, task_pk):
        try:
            if task_id in self._completion_watchers:
                try:
                    self._completion_watchers[task_id].stop()
                except Exception:
                    pass
            from PyQt5.QtCore import QTimer
            timer = QTimer(self)
            timer.setInterval(1000)
            timer.timeout.connect(lambda tid=task_id, dev=device_ref, pk=task_pk: self._poll_completion_status(tid, dev, pk))
            self._completion_watchers[task_id] = timer
            timer.start()
        except Exception as e:
            self.logger.error(f"Failed to start completion watcher for {task_id}: {e}")

    def _poll_completion_status(self, task_id: str, device_ref, task_pk):
        try:
            latest = self.device_data_handler.get_latest_task_status_for_task(device_ref, task_id)
            if str(latest).lower() == 'task_completed':
                try:
                    t = self._completion_watchers.get(task_id)
                    if t:
                        t.stop()
                        del self._completion_watchers[task_id]
                except Exception:
                    pass
                self._silent_update_task_status_by_row_id(task_pk, 'completed', 'completed_at')
        except Exception as e:
            self.logger.error(f"Completion polling failed for {task_id}: {e}")

    def _show_status_popup(self, message: str):
        try:
            dlg = BaseDialog(self)
            dlg.setWindowTitle("Task Status")
            dlg.setModal(False)
            from PyQt5.QtWidgets import QVBoxLayout
            layout = QVBoxLayout(dlg)
            lbl = QLabel(message)
            lbl.setStyleSheet("color: #ffffff;")
            prg = QProgressBar()
            prg.setRange(0, 0)
            layout.addWidget(lbl)
            layout.addWidget(prg)
            dlg.setStyleSheet("QDialog { background-color: #2b2b2b; }")
            dlg.setFixedSize(360, 120)
            self._status_dialog = dlg
            self._status_dialog_label = lbl
            dlg.show()
        except Exception as e:
            self.logger.error(f"Failed to show status popup: {e}")

    def _update_status_popup(self, message: str):
        try:
            if self._status_dialog_label:
                self._status_dialog_label.setText(message)
        except Exception:
            pass

    def _close_status_popup(self):
        try:
            if self._status_dialog:
                self._status_dialog.close()
        finally:
            self._status_dialog = None
            self._status_dialog_label = None

    def _silent_update_task_status_by_row_id(self, row_pk: str, new_status: str, timestamp_field: str = None):
        try:
            update_data = {'status': new_status}
            if timestamp_field:
                from datetime import datetime
                update_data[timestamp_field] = datetime.now().isoformat()
            if new_status == 'completed':
                try:
                    from datetime import datetime
                    task = next((t for t in self.current_tasks if str(t.get('id')) == str(row_pk)), None)
                    if task and task.get('created_at'):
                        created_time = datetime.fromisoformat(task['created_at'].replace('Z', ''))
                        completed_time = datetime.now()
                        duration_minutes = max(0, int((completed_time - created_time).total_seconds() / 60))
                        update_data['actual_duration'] = duration_minutes
                except Exception as e:
                    self.logger.warning(f"Could not calculate duration silently: {e}")
            try:
                if self.api_client.is_authenticated():
                    if new_status == 'running':
                        self.tasks_api.start_task(row_pk)
                    elif new_status == 'completed':
                        self.tasks_api.complete_task(row_pk)
                    else:
                        self.tasks_api.update_task(row_pk, {'status': new_status})
            except Exception:
                pass
            if self.csv_handler.update_csv_row('tasks', row_pk, update_data):
                for i, t in enumerate(self.current_tasks):
                    if str(t.get('id')) == str(row_pk):
                        self.current_tasks[i].update(update_data)
                        break
                if self.selected_task and str(self.selected_task.get('id')) == str(row_pk):
                    self.selected_task.update(update_data)
                self.apply_filters()
                self.update_action_buttons()
        except Exception as e:
            self.logger.error(f"Silent status update failed for row {row_pk}: {e}")
            
    def view_task_details(self):
        """View full task details in dialog"""
        if self.selected_task:
            dialog = TaskDetailsDialog(self, self.selected_task)
            dialog.exec_()
            
    def toggle_auto_refresh(self):
        """Toggle auto refresh"""
        if self.auto_refresh_enabled:
            self.refresh_timer.stop()
            self.auto_refresh_btn.setText("▶️ Resume Auto-Refresh")
            self.auto_refresh_enabled = False
        else:
            self.refresh_timer.start()
            self.auto_refresh_btn.setText("⏸️ Pause Auto-Refresh")
            self.auto_refresh_enabled = True
            
    def export_tasks(self):
        """Export tasks to CSV"""
        from PyQt5.QtWidgets import QFileDialog
        import shutil

        file_path, _ = QFileDialog.getSaveFileName(
            self, "Export Tasks", "tasks_export.csv", "CSV Files (*.csv)"
        )

        if file_path:
            try:
                tasks_csv_path = CSV_FILES['tasks']
                shutil.copy2(tasks_csv_path, file_path)
                QMessageBox.information(self, "Success", f"Tasks exported to {file_path}")
            except Exception as e:
                QMessageBox.critical(self, "Error", f"Export failed: {e}")

    def _parse_task_map_and_path(self, task: dict):
        """Extract routing-relevant fields from task_details JSON.

        For Picking tasks this returns:
        - map_id: pickup_map_id
        - from_zone/to_zone: legacy values (may be None for new design)
        - zone_path: legacy zone path list
        - pickup_stops: ordered list of pickup stop_ids (user selection order preserved)
        - pickup_racks: ordered list of pickup rack_ids (user selection order preserved)
        - drop_zone: single zone id representing the final drop zone

        For other task types the additional fields are returned as empty.
        """
        import json

        map_id = str(task.get('map_id') or '').strip() or None
        from_zone = None
        to_zone = None
        zone_path: list[str] = []
        pickup_stops: list[str] = []
        pickup_racks: list[str] = []
        drop_zone: str | None = None
        check_stop_id: str | None = None
        drop_stop_id: str | None = None
        end_stop_id: str | None = None
        end_zone: str | None = None

        raw = task.get('task_details') or ''
        try:
            details = json.loads(raw) if isinstance(raw, str) and raw.strip() else {}
        except Exception:
            details = {}

        # Prefer map_id from task_details for Picking/Auditing
        map_id = str(
            details.get('pickup_map_id')
            or details.get('auditing_map_id')
            or details.get('charging_map_id')
            or map_id
            or ''
        ).strip() or None

        # Legacy zone path support
        zp = details.get('zone_path') or []
        if isinstance(zp, list) and len(zp) >= 2:
            zone_path = [str(z) for z in zp]
            from_zone, to_zone = zone_path[0], zone_path[1]
        else:
            from_zone = str(details.get('from_zone') or '').strip() or None
            to_zone = str(details.get('to_zone') or '').strip() or None
            
            # Handle charging station as to_zone
            if not to_zone:
                to_zone = str(details.get('charging_station') or '').strip() or None

            if from_zone and to_zone:
                zone_path = [from_zone, to_zone]

        # New picking semantics: pickup_stops + pickup_racks + drop_zone
        try:
            raw_pickup = details.get('pickup_stops') or []
            if isinstance(raw_pickup, list):
                pickup_stops = [
                    str(s) for s in raw_pickup
                ]
        except Exception:
            pickup_stops = []

        try:
            raw_racks = details.get('pickup_racks') or []
            if isinstance(raw_racks, list):
                pickup_racks = [str(r) for r in raw_racks]
        except Exception:
            pickup_racks = []

        dz = details.get('drop_zone') or details.get('drop_zone_id')
        if dz is not None and str(dz).strip():
            drop_zone = str(dz).strip()
        
        # Extract 4-stop format fields
        check_stop_id = str(details.get('check_stop_id') or '').strip() or None
        drop_stop_id = str(details.get('drop_stop_id') or '').strip() or None
        end_stop_id = str(details.get('end_stop_id') or '').strip() or None
        end_zone = str(details.get('end_zone') or '').strip() or drop_zone

        return map_id, from_zone, to_zone, zone_path, pickup_stops, pickup_racks, drop_zone, check_stop_id, drop_stop_id, end_stop_id, end_zone

    def generate_path_planning_for_selected_task(self):
        """Generate and write path commands for the selected task/device."""
        try:
            if not self.selected_task:
                return

            # Resolve device IDs to use for path generation (supports multi-device assignment)
            ids_str = str(self.selected_task.get('assigned_device_ids') or '').strip()
            if ids_str:
                pk_list = [s.strip() for s in ids_str.split(',') if s.strip()]
            else:
                single = self.selected_task.get('assigned_device_id')
                pk_list = [str(single)] if single else []
            if not pk_list:
                QMessageBox.warning(self, "No Device", "Assign a device to this task before generating the path.")
                return

            devices = self.csv_handler.read_csv('devices')
            # Parse task_details once for any task-type-specific fields (e.g., charging_station)
            details = {}
            try:
                import json
                raw_details = self.selected_task.get('task_details') or ''
                if isinstance(raw_details, dict):
                    details = raw_details
                elif isinstance(raw_details, str) and raw_details.strip():
                    details = json.loads(raw_details)
                else:
                    details = {}
            except Exception:
                details = {}
            (
                map_id,
                from_zone,
                to_zone,
                zone_path,
                pickup_stops,
                pickup_racks,
                drop_zone,
                check_stop_id,
                drop_stop_id,
                end_stop_id,
                end_zone,
            ) = self._parse_task_map_and_path(self.selected_task)

            if not map_id:
                QMessageBox.critical(self, "Missing Map", "Task is missing map_id in details.")
                return

            task_type = str(self.selected_task.get('task_type') or '').lower()

            results = []
            for pk in pk_list:
                dev_row = next(
                    (d for d in devices if str(d.get('id')) == str(pk) or str(d.get('device_id')) == str(pk)),
                    None,
                )
                device_id = (dev_row.get('device_id') if dev_row else None) or str(pk)

                def _resolve_current_zone() -> str:
                    """Resolve device current zone with strong preference for devices.csv."""
                    z = None
                    if dev_row:
                        z = str(dev_row.get('current_location') or '').strip() or None
                    if not z and device_id:
                        try:
                            z = self._resolve_current_zone_from_devices_csv(devices, device_id)
                        except Exception:
                            z = None
                    if not z and device_id:
                        try:
                            handler = DeviceDataHandler()
                            zinfo = handler.get_zone_transition_info(device_id) if hasattr(handler, 'get_zone_transition_info') else {}
                            z = (zinfo or {}).get('current_zone')
                        except Exception:
                            z = None
                    if not z and device_id:
                        try:
                            nav = get_zone_navigation_manager()
                            nav_info2 = nav.get_navigation_info(device_id)
                            z = nav_info2.get('current_zone')
                        except Exception:
                            z = None
                    if not z:
                        z = self._derive_start_zone_for_audit(device_id, map_id)
                    return str(z).strip() if z is not None else ''

                # Build zone_sequence based on task type
                if task_type in ('auditing', 'audit', 'auduting'):
                    start_zone = self._derive_start_zone_for_audit(device_id, map_id)
                    zone_sequence = self._build_full_map_sequence(map_id, start_zone)
                else:
                    if task_type == 'picking' and (pickup_stops or pickup_racks) and drop_zone:
                        # Check if this is a 4-stop format task
                        if check_stop_id and drop_stop_id and end_stop_id and end_zone and pickup_stops:
                            # Use 4-stop path planner (from_zone = robot current zone; path ends at end stop)
                            from services.path_planner_service import plan_and_write_picking_path_4stops
                            try:
                                pickup_stop_id = pickup_stops[0] if pickup_stops else None
                                if not pickup_stop_id:
                                    QMessageBox.critical(self, "Error", "Pickup stop is required for 4-stop path")
                                    return
                                current_zone = _resolve_current_zone() or None
                                # Use the same direction-resolution as automatic_task_service.py
                                _4stop_direction = _get_device_current_direction(device_id, fallback='north')
                                self.logger.info(f"[4-stop] device={device_id} direction={_4stop_direction} zone={current_zone}")
                                out_path = plan_and_write_picking_path_4stops(
                                    device_id=device_id,
                                    map_id=str(map_id),
                                    pickup_stop_id=pickup_stop_id,
                                    check_stop_id=check_stop_id,
                                    drop_stop_id=drop_stop_id,
                                    end_stop_id=end_stop_id,
                                    end_zone=str(end_zone),
                                    current_zone=current_zone,
                                    initial_direction=_4stop_direction,
                                )
                                results.append(f"{device_id}: {out_path}")
                            except Exception as e:
                                self.logger.error(f"Failed to generate 4-stop picking path: {e}")
                                QMessageBox.critical(self, "Error", f"Failed to generate 4-stop picking path: {e}")
                                return
                            continue
                        else:
                            # Round-trip picking: for each stop, generate path:
                            # current position -> stop edge (PICKUP only for that stop) -> drop zone (DROP)
                            # Then repeat for next stop starting from drop zone.
                            
                            # Import needed function
                            from services.path_planner_service import plan_and_write_picking_path

                            try:
                                _pick_zone = _resolve_current_zone() or None
                                _pick_direction = _get_device_current_direction(device_id, fallback='north')
                                self.logger.info(f"[picking] device={device_id} direction={_pick_direction} zone={_pick_zone}")
                                out_path = plan_and_write_picking_path(
                                    device_id=device_id,
                                    map_id=str(map_id),
                                    pickup_stops=pickup_stops,
                                    pickup_racks=pickup_racks,
                                    drop_zone=str(drop_zone),
                                    current_zone=_pick_zone,
                                    initial_direction=_pick_direction,
                                )
                                results.append(f"{device_id}: {out_path}")
                            except Exception as e:
                                self.logger.error(f"Failed to generate picking path: {e}")
                                QMessageBox.critical(self, "Error", f"Failed to generate picking path: {e}")
                                return
                            continue  # Skip the standard plan_and_write_path call below

                    else:
                        # Legacy/other task types: storing, old picking without drop_zone, charging
                        hub = to_zone or (zone_path[1] if len(zone_path) > 1 else None)
                        if task_type == 'charging':
                            # NOTE: `details` is parsed above; avoid NameError and prefer explicit charging_station.
                            hub = str((details or {}).get('charging_station') or hub or '').strip() or hub
                        base_from = from_zone or (zone_path[0] if zone_path else None)
                        current_zone = _resolve_current_zone() or None

                        # Charging: path from robot current_zone directly to charging station (hub)
                        if task_type == 'charging':
                            if not hub:
                                QMessageBox.critical(self, "Missing Zones", "Charging task is missing charging station (zone).")
                                return
                            current_zone_str = str(current_zone) if current_zone else '1'
                            zone_sequence = [(current_zone_str, str(hub))] if str(current_zone_str) != str(hub) else []
                        else:
                            # Storing / legacy: use base_from and hub
                            if not base_from or not hub:
                                QMessageBox.critical(self, "Missing Zones", "Task is missing from/to zones.")
                                return
                            zone_sequence = []
                            if current_zone and str(current_zone) != str(base_from):
                                zone_sequence.append((str(current_zone), str(base_from)))
                            zone_sequence.append((str(base_from), str(hub)))

                # Determine initial direction — same priority as automatic_task_service.py:
                # devices.csv facing_direction → zone_navigation.json → device log → 'north'
                initial_direction = _get_device_current_direction(device_id, fallback='north')
                self.logger.info(f"[path] device={device_id} direction={initial_direction}")

                out_path = plan_and_write_path(
                    device_id=device_id,
                    map_id=str(map_id),
                    zone_sequence=zone_sequence,
                    initial_direction=str(initial_direction).lower(),
                    task_type=task_type,
                    selected_stop_ids=pickup_stops if task_type == 'picking' else None,
                    selected_rack_ids=pickup_racks if task_type == 'picking' else None,
                    drop_zone=drop_zone if task_type == 'picking' else (str(hub) if task_type == 'charging' and hub else None),
                )

                results.append(f"{device_id}: {out_path}")

            QMessageBox.information(
                self,
                "Path Generated",
                "Path commands written for devices:\n" + "\n".join(results),
            )
        except Exception as e:
            self.logger.error(f"Path planning failed: {e}")
            QMessageBox.critical(self, "Error", f"Failed to generate path: {e}")

    def _derive_start_zone_for_audit(self, device_id: str, map_id: str) -> str:
        """Try to derive a reasonable start zone for auditing runs.
        Preference order: devices.csv current_location -> device_logs current_location -> smallest zone id in map.
        """
        import os, csv
        # Primary: devices.csv current_location (most up-to-date in UI)
        try:
            devices = self.csv_handler.read_csv('devices')
            drow = next((d for d in devices if str(d.get('device_id')) == str(device_id)), None)
            if drow and str(drow.get('current_map')) == str(map_id):
                z = str(drow.get('current_location') or '').strip()
                if z:
                    return z
        except Exception:
            pass

        _wms = os.environ.get('WMS_DATA_DIR', '').strip()
        _ddir = _wms if _wms else os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'data'))
        log_path = os.path.join(_ddir, 'device_logs', f"{device_id}.csv")
        current_zone = None
        try:
            if os.path.exists(log_path):
                with open(log_path, 'r', newline='') as f:
                    reader = csv.DictReader(f)
                    for r in reader:
                        current_zone = r.get('current_location') or current_zone
        except Exception:
            current_zone = None

        zones = self.csv_handler.read_csv('zones')
        zone_ids = set()
        for z in zones:
            if str(z.get('map_id')) == str(map_id):
                zone_ids.add(str(z.get('from_zone')))
                zone_ids.add(str(z.get('to_zone')))
        zone_ids = {z for z in zone_ids if z}
        if current_zone and str(current_zone) in zone_ids:
            return str(current_zone)

        def zone_key(z: str):
            s = str(z)
            return (0, int(s)) if s.isdigit() else (1, s)

        return sorted(zone_ids, key=zone_key)[0] if zone_ids else None

    def _resolve_current_zone_from_devices_csv(self, devices: list, device_id: str) -> str:
        """Lookup device current_location in devices.csv rows by device_id."""
        for d in devices or []:
            try:
                if str(d.get('device_id')) != str(device_id):
                    continue
                z = str(d.get('current_location') or '').strip()
                if z:
                    return z
            except Exception:
                continue
        return None

    def _build_full_map_sequence(self, map_id: str, start_zone: str = None, only_edges_with_stops: bool = False) -> list:
        """Build a chained (from_zone,to_zone) sequence that traverses the whole map.
        - If only_edges_with_stops=True, include only edges having stops.
        - Otherwise include all edges for the map.
        The sequence ensures continuity by inserting transitions (cur -> next_from) when needed.
        """
        zones = self.csv_handler.read_csv('zones')
        zones = [z for z in zones if str(z.get('map_id')) == str(map_id)]
        if not zones:
            return []
        stop_ids = set()
        if only_edges_with_stops:
            stops = self.csv_handler.read_csv('stops')
            stop_ids = {str(s.get('zone_connection_id')) for s in stops if str(s.get('map_id')) == str(map_id)}

        edges = []  # (id_int, from, to)
        for z in zones:
            cid = str(z.get('id'))
            if only_edges_with_stops and cid not in stop_ids:
                continue
            try:
                id_int = int(z.get('id')) if z.get('id') is not None else 0
            except Exception:
                id_int = 0
            edges.append((id_int, str(z.get('from_zone')), str(z.get('to_zone'))))
        edges.sort(key=lambda e: e[0])

        if not start_zone:
            zone_ids = set()
            for z in zones:
                zone_ids.add(str(z.get('from_zone')))
                zone_ids.add(str(z.get('to_zone')))
            zone_ids = {z for z in zone_ids if z}

            def zone_key(z):
                s = str(z)
                return (0, int(s)) if s.isdigit() else (1, s)

            start_zone = sorted(zone_ids, key=zone_key)[0] if zone_ids else None

        current = start_zone or (edges[0][1] if edges else None)
        if not current:
            return []

        seq = []
        visited = set()
        for _ in range(len(edges)):
            # Try to find next edge starting from current
            pick = -1
            for i in range(len(edges)):
                if i in visited:
                    continue
                if edges[i][1] == current:
                    pick = i
                    break
            if pick < 0:
                # take the next unvisited
                for i in range(len(edges)):
                    if i not in visited:
                        pick = i
                        break
            if pick < 0:
                break
            fz, tz = edges[pick][1], edges[pick][2]
            if current != fz:
                seq.append((str(current), str(fz)))
            seq.append((str(fz), str(tz)))
            visited.add(pick)
            current = tz

        return seq

