import os
import csv
import json
import glob
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Optional, Tuple

from PyQt5.QtCore import QTimer

from data_manager.csv_handler import CSVHandler
from data_manager.device_data_handler import DeviceDataHandler
from ui.tasks.distance_calculator import DistanceCalculator
from path_utils import fm_data_dir
from services.path_planner_service import (
    plan_and_write_picking_path,
    plan_and_write_picking_path_4stops,
    plan_and_write_path,
    _get_device_current_direction,
    simulate_path_final_direction,
    update_device_direction_in_nav_json,
)
from utils.logger import setup_logger

# _resolve_service_data_dir is now replaced by fm_data_dir() in path_utils.py


# ─────────────────────────────────────────────────────────────────────────────
# Status-string normalisation
# ─────────────────────────────────────────────────────────────────────────────
# The device CSV uses:  pending_task | run_task | executing_task | task_completed
# tasks.csv uses:       pending      | running  | processing     | completed
#
# The original sync_task_statuses compared them directly → they NEVER matched.
# These helpers normalise both sides to a common vocabulary before comparing.
# ─────────────────────────────────────────────────────────────────────────────

# Device-CSV feedback → canonical status
_DEVICE_STATUS_MAP = {
    'pending_task':    'pending',
    'run_task':        'running',
    'executing_task':  'executing',
    'task_completed':  'completed',
}

# tasks.csv status → canonical status
_TASK_STATUS_MAP = {
    'pending':    'pending',
    'running':    'running',
    'processing': 'running',   # treat processing same as running
    'completed':  'completed',
    'cancelled':  'cancelled',
}


def _normalise_device_status(raw: str) -> str:
    """Map a device-CSV task_status value to a canonical word."""
    return _DEVICE_STATUS_MAP.get(str(raw).strip().lower(), str(raw).strip().lower())


def _normalise_task_status(raw: str) -> str:
    """Map a tasks.csv status value to a canonical word."""
    return _TASK_STATUS_MAP.get(str(raw).strip().lower(), str(raw).strip().lower())


class AutomaticTaskService:
    def __init__(self, csv_handler: CSVHandler, device_data_handler: DeviceDataHandler):
        self.csv_handler = csv_handler
        self.device_data_handler = device_data_handler
        self.distance_calculator = DistanceCalculator(csv_handler)
        self.logger = setup_logger('automatic_task_service')

        # ── FIX: resolve data_dir from env-var so it works when launched
        #         via launcher.py (cwd = FM_latest) AND when run directly
        #         (cwd = FM_latest).  The old `Path('data')` was correct only
        #         when cwd == FM_latest; fm_data_dir() is robust
        #         to both launch modes. ──────────────────────────────────────
        self.data_dir = fm_data_dir()
        self.logger.info(f"AutomaticTaskService data_dir resolved to: {self.data_dir}")
        self.sync_counter = 0

    # ─────────────────────────────────────────────────────────────────────────
    # monitor_and_process — main polling entry point
    # ─────────────────────────────────────────────────────────────────────────

    def monitor_and_process(self):
        self.sync_counter += 1
        # Support both patterns: *_create_pickup_task.csv AND *_task.csv
        for pattern_str in ["*_create_pickup_task.csv", "*_task.csv"]:
            pattern = str(self.data_dir / pattern_str)
            files = glob.glob(pattern)
            for file_path in files:
                try:
                    self._process_csv(file_path)
                except Exception as e:
                    self.logger.error(f"Error processing {file_path}: {e}")

        charging_pattern = str(self.data_dir / "*_create_charging_task.csv")
        charging_files = glob.glob(charging_pattern)
        for file_path in charging_files:
            try:
                self._process_charging_csv(file_path)
            except Exception as e:
                self.logger.error(f"Error processing charging CSV {file_path}: {e}")

        self.sync_task_statuses()
        if self.sync_counter % 10 == 0:
            self._check_idle_devices_and_charge()
        self.sync_charging_zone_occupancy()

    # ─────────────────────────────────────────────────────────────────────────
    # sync_charging_zone_occupancy
    # ─────────────────────────────────────────────────────────────────────────

    def sync_charging_zone_occupancy(self):
        try:
            charging_zones_path = self.data_dir / 'charging_zones.csv'
            if not charging_zones_path.exists():
                return

            all_devices = self.csv_handler.read_csv('devices')

            zone_to_device: Dict[str, str] = {}

            for device in all_devices:
                device_id = str(device.get('device_id', '') or '').strip()
                if not device_id:
                    continue

                current_zone: Optional[str] = None

                log_path = self.data_dir / 'device_logs' / f"{device_id}.csv"
                if log_path.exists():
                    try:
                        with open(log_path, 'r', encoding='utf-8') as f:
                            last = None
                            for r in csv.DictReader(f):
                                last = r
                            if last:
                                current_zone = str(last.get('current_location') or '').strip() or None
                    except Exception as e:
                        self.logger.warning(f"Could not read device log for {device_id}: {e}")

                if not current_zone:
                    current_zone = str(device.get('current_location') or '').strip() or None

                if current_zone:
                    zone_to_device[current_zone] = device_id

            rows = []
            updated = False
            fieldnames = None

            with open(charging_zones_path, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                fieldnames = list(reader.fieldnames or ['id', 'map_id', 'zone', 'occupied', 'device_id'])
                if 'device_id' not in fieldnames:
                    fieldnames.append('device_id')

                for row in reader:
                    zone = str(row.get('zone', '') or '').strip()
                    occupying_device = zone_to_device.get(zone)

                    new_occupied  = 'Yes' if occupying_device else 'No'
                    new_device_id = occupying_device if occupying_device else ''

                    if (row.get('occupied') != new_occupied or
                            str(row.get('device_id', '') or '') != new_device_id):
                        row['occupied']  = new_occupied
                        row['device_id'] = new_device_id
                        updated = True
                        self.logger.info(
                            f"Charging zone {zone} (map {row.get('map_id')}) → "
                            f"{'occupied by ' + occupying_device if occupying_device else 'now free'}"
                        )

                    rows.append(row)

            if updated:
                with open(charging_zones_path, 'w', newline='', encoding='utf-8') as f:
                    writer = csv.DictWriter(f, fieldnames=fieldnames)
                    writer.writeheader()
                    writer.writerows(rows)

        except Exception as e:
            self.logger.error(f"Error in sync_charging_zone_occupancy: {e}")

    # ─────────────────────────────────────────────────────────────────────────
    # sync_task_statuses — FIX: normalise status strings before comparing
    # ─────────────────────────────────────────────────────────────────────────

    def sync_task_statuses(self):
        """
        Synchronise tasks.csv status from the device's <device_id>_task.csv feedback.

        BUG FIX: The device CSV uses snake_case values (pending_task, run_task,
        executing_task, task_completed) while tasks.csv uses plain words (pending,
        running, completed).  The original code compared them directly so the
        conditions NEVER matched.  We now normalise both sides to a common
        vocabulary before comparing.

        Transition table (canonical):
          device feedback   tasks.csv curr   → tasks.csv new
          ─────────────────────────────────────────────────
          executing         pending          → running
          executing         running          → (already running, skip)
          completed         pending          → completed   (fast task)
          completed         running          → completed
          completed         processing       → completed
        """
        try:
            tasks = self.csv_handler.read_csv('tasks')
            active_tasks = [
                t for t in tasks
                if _normalise_task_status(t.get('status', '')) in ('pending', 'running')
            ]
            if not active_tasks:
                return

            for task in active_tasks:
                task_id    = task.get('task_id')
                device_ref = task.get('assigned_device_id')
                if not device_ref or not task_id:
                    continue

                # Normalise the current tasks.csv status
                curr_canonical = _normalise_task_status(task.get('status', ''))

                # Read latest feedback from device CSV and normalise it
                raw_feedback = self.device_data_handler.get_latest_task_status_for_task(
                    device_ref, task_id
                )
                if not raw_feedback:
                    continue
                feedback_canonical = _normalise_device_status(raw_feedback)

                self.logger.debug(
                    f"Task {task_id} | tasks.csv='{task.get('status')}' "
                    f"(canonical={curr_canonical}) | device='{raw_feedback}' "
                    f"(canonical={feedback_canonical})"
                )

                # ── pending → running (device started executing) ──────────────
                if curr_canonical == 'pending' and feedback_canonical == 'executing':
                    self.logger.info(
                        f"Sync: Task {task_id} on {device_ref} → RUNNING "
                        f"(device reported '{raw_feedback}')"
                    )
                    task['status']     = 'running'
                    task['started_at'] = datetime.now().isoformat()
                    self.csv_handler.update_csv_row('tasks', task.get('id'), task)

                # ── pending/running → completed ───────────────────────────────
                elif curr_canonical in ('pending', 'running') and feedback_canonical == 'completed':
                    self.logger.info(
                        f"Sync: Task {task_id} on {device_ref} → COMPLETED "
                        f"(device reported '{raw_feedback}')"
                    )
                    task['status']       = 'completed'
                    task['completed_at'] = datetime.now().isoformat()

                    # Compute actual duration if possible
                    try:
                        started = datetime.fromisoformat(
                            task.get('started_at', '').replace('Z', '')
                        )
                        task['actual_duration'] = int(
                            (datetime.now() - started).total_seconds()
                        )
                    except Exception:
                        task['actual_duration'] = 0

                    self.csv_handler.update_csv_row('tasks', task.get('id'), task)

                    # Reset device direction + location after task
                    device_id_str = self.device_data_handler._resolve_device_id_str(device_ref)
                    if device_id_str:
                        self._reset_direction_to_initial(device_id_str, task)
                        self._update_location_after_task(device_id_str, task)

                    # Battery check only for non-charging tasks
                    if str(task.get('task_type', '')).lower() != 'charging':
                        self._check_battery_and_create_charging_task(
                            device_ref, task.get('map_id')
                        )

        except Exception as e:
            self.logger.error(f"Error in sync_task_statuses: {e}")

    # ─────────────────────────────────────────────────────────────────────────
    # _reset_direction_to_initial
    # ─────────────────────────────────────────────────────────────────────────

    def _reset_direction_to_initial(self, device_id: str, task: Dict) -> None:
        try:
            initial_direction = None

            task_details_raw = task.get('task_details', '')
            if task_details_raw:
                try:
                    details = json.loads(task_details_raw)
                    initial_direction = str(
                        details.get('initial_direction', '') or ''
                    ).strip().lower() or None
                except (json.JSONDecodeError, TypeError):
                    pass

            if not initial_direction or initial_direction not in ('north', 'south', 'east', 'west'):
                self.logger.warning(
                    f"No valid initial_direction in task_details for {device_id}; "
                    "skipping direction reset."
                )
                return

            # 1. Write to devices.csv
            try:
                devices = self.csv_handler.read_csv('devices')
                for dev in devices:
                    if str(dev.get('device_id', '')).strip() == device_id:
                        dev['facing_direction'] = initial_direction.title()
                        dev['updated_at'] = datetime.now().isoformat()
                        self.csv_handler.update_csv_row('devices', dev.get('id'), dev)
                        self.logger.info(
                            f"facing_direction reset in devices.csv: "
                            f"'{initial_direction.title()}' for {device_id}"
                        )
                        break
            except Exception as csv_e:
                self.logger.warning(
                    f"Could not write facing_direction to devices.csv for {device_id}: {csv_e}"
                )

            # 2. Write to zone_navigation.json
            success = update_device_direction_in_nav_json(device_id, initial_direction)
            if success:
                self.logger.info(
                    f"Direction reset for {device_id}: '{initial_direction}' written to "
                    f"zone_navigation.json"
                )
            else:
                self.logger.warning(
                    f"Failed to write direction to zone_navigation.json for {device_id} "
                    f"(target: {initial_direction})"
                )

        except Exception as e:
            self.logger.error(f"Error resetting direction for device {device_id}: {e}")

    def _update_location_after_task(self, device_id: str, task: Dict) -> None:
        try:
            end_zone = None
            task_details_raw = task.get('task_details', '')
            if task_details_raw:
                try:
                    details = json.loads(task_details_raw)
                    end_zone = details.get('end_zone') or details.get('drop_zone')
                except (json.JSONDecodeError, TypeError):
                    pass

            if not end_zone:
                self.logger.debug(
                    f"No end_zone found in task_details for device {device_id}; "
                    "skipping location update."
                )
                return

            end_zone = str(end_zone).strip()

            # 1. Update devices.csv
            devices = self.csv_handler.read_csv('devices')
            for dev in devices:
                if str(dev.get('device_id', '')).strip() == device_id:
                    old_loc = dev.get('current_location', '')
                    dev['current_location'] = end_zone
                    dev['updated_at'] = datetime.now().isoformat()
                    self.csv_handler.update_csv_row('devices', dev.get('id'), dev)
                    self.logger.info(
                        f"Location updated for {device_id} in devices.csv: "
                        f"{old_loc} → {end_zone} (after task completion)"
                    )
                    break

            # 2. Append a row to device_logs/{device_id}.csv
            log_path = self.data_dir / 'device_logs' / f"{device_id}.csv"
            if log_path.exists():
                try:
                    new_row = {
                        'timestamp': datetime.now().isoformat(),
                        'right_drive': '0',
                        'left_drive': '0',
                        'right_motor': '0.0',
                        'left_motor': '0.0',
                        'current_location': end_zone,
                    }
                    with open(log_path, 'a', newline='', encoding='utf-8') as f:
                        writer = csv.DictWriter(
                            f,
                            fieldnames=['timestamp', 'right_drive', 'left_drive',
                                        'right_motor', 'left_motor', 'current_location'],
                        )
                        writer.writerow(new_row)
                    self.logger.info(
                        f"Appended location={end_zone} to {log_path.name} "
                        f"for device {device_id}"
                    )
                except Exception as e:
                    self.logger.warning(
                        f"Could not append location to device log for {device_id}: {e}"
                    )

        except Exception as e:
            self.logger.error(f"Error updating location after task for device {device_id}: {e}")

    # ─────────────────────────────────────────────────────────────────────────
    # Direction resolver helper
    # ─────────────────────────────────────────────────────────────────────────

    def _get_device_current_direction(self, device: Dict) -> str:
        device_id = str(device.get('device_id', '') or '').strip()
        if not device_id:
            return 'north'
        direction = _get_device_current_direction(device_id, fallback='north')
        self.logger.debug(f"Resolved direction for {device_id}: {direction}")
        return direction

    # ─────────────────────────────────────────────────────────────────────────
    # Charging zone occupancy manager (low-level CSV writer)
    # ─────────────────────────────────────────────────────────────────────────

    def _update_charging_zone_occupancy(
        self, device_id: str, map_id: str, zone: str, occupied: bool
    ) -> None:
        try:
            charging_zones_path = self.data_dir / 'charging_zones.csv'
            if not charging_zones_path.exists():
                self.logger.warning(
                    "charging_zones.csv not found — cannot update occupancy."
                )
                return

            rows       = []
            updated    = False
            fieldnames = None

            with open(charging_zones_path, 'r', encoding='utf-8') as f:
                reader     = csv.DictReader(f)
                fieldnames = list(reader.fieldnames or ['id', 'map_id', 'zone', 'occupied', 'device_id'])
                if 'device_id' not in fieldnames:
                    fieldnames.append('device_id')
                for row in reader:
                    if (str(row.get('map_id')) == str(map_id) and
                            str(row.get('zone')) == str(zone)):
                        row['occupied']  = 'Yes' if occupied else 'No'
                        row['device_id'] = str(device_id) if occupied else ''
                        updated = True
                    rows.append(row)

            if updated:
                with open(charging_zones_path, 'w', newline='', encoding='utf-8') as f:
                    writer = csv.DictWriter(f, fieldnames=fieldnames)
                    writer.writeheader()
                    writer.writerows(rows)
                status_str = f"occupied by {device_id}" if occupied else "free"
                self.logger.info(
                    f"Charging zone {zone} on map {map_id} marked as {status_str}"
                )
            else:
                self.logger.warning(
                    f"No charging zone row found for map={map_id}, zone={zone}"
                )
        except Exception as e:
            self.logger.error(f"Error updating charging zone occupancy: {e}")

    def _get_charging_zones_for_map(self, map_id: str) -> List[Dict]:
        try:
            all_czs = self.csv_handler.read_csv('charging_zones')
            return [cz for cz in all_czs if str(cz.get('map_id')) == str(map_id)]
        except Exception as e:
            self.logger.error(f"Error reading charging zones: {e}")
            return []

    def _zone_is_charging_zone(self, map_id: str, zone: str) -> bool:
        for cz in self._get_charging_zones_for_map(map_id):
            if str(cz.get('zone')) == str(zone):
                return True
        return False

    # ─────────────────────────────────────────────────────────────────────────
    # CSV processors
    # ─────────────────────────────────────────────────────────────────────────

    def _process_csv(self, file_path: str):
        file_path_obj = Path(file_path)
        filename = file_path_obj.name
        try:
            map_id = filename.split('_')[0]
            self.logger.info(f"[AUTO-TASK] Polling {filename} (Map ID: {map_id})")
        except Exception:
            self.logger.warning(f"Could not extract map_id from filename: {filename}")
            return

        rows = []
        reserved_this_cycle = set()
        updated = False

        with open(file_path, 'r', encoding='utf-8') as f:
            reader     = csv.DictReader(f)
            fieldnames = reader.fieldnames
            for row in reader:
                if row.get('action') == 'create_task':
                    self.logger.info(f"[AUTO-TASK] Found trigger in {filename}: pickup={row.get('Pickup_stopid') or row.get('stop_id')} -> {row.get('end_zone') or row.get('drop_zone')}")
                    success = self._handle_create_task(map_id, row, reserved_this_cycle)
                    if success:
                        self.logger.info(f"[AUTO-TASK] SUCCESS: Task created for map {map_id}")
                        row['action'] = 'task_created'
                        updated = True
                    else:
                        self.logger.info(f"[AUTO-TASK] FAILURE: Could not create task for map {map_id} (Reason: check logs above)")
                rows.append(row)

        if updated:
            with open(file_path, 'w', newline='', encoding='utf-8') as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(rows)
            self.logger.info(f"Updated {filename} with task_created status.")

    def _handle_create_task(self, map_id: str, row: Dict, reserved_this_cycle: set) -> bool:
        pickup_stop_id = row.get('Pickup_stopid') or row.get('stop_id')
        check_stop_id  = row.get('check_stop_id')
        drop_stop_id   = row.get('drop_stop_id')
        end_stop_id    = row.get('end_stop_id')
        end_zone       = row.get('end_zone') or row.get('drop_zone')

        if not pickup_stop_id or not end_zone:
            self.logger.warning(
                f"Incomplete data in CSV: pickup_stop_id={pickup_stop_id}, end_zone={end_zone}"
            )
            return False

        use_4stop_format = bool(check_stop_id and drop_stop_id and end_stop_id)

        eligible_devices = self._get_eligible_devices(map_id, excluded_device_ids=reserved_this_cycle)
        if not eligible_devices:
            self.logger.info(f"[AUTO-TASK] No eligible devices on map {map_id}. Check devices.csv and tasks.csv status.")
            self.logger.debug(
                f"No eligible devices found for move {pickup_stop_id} -> {end_zone} on map {map_id}"
            )
            return False

        selected_device = self._select_nearest_device(map_id, eligible_devices, pickup_stop_id)
        if not selected_device:
            self.logger.info(f"[AUTO-TASK] Stop '{pickup_stop_id}' NOT FOUND on map {map_id} or no device near.")
            self.logger.warning("Could not calculate proximity or select device.")
            return False

        current_zone      = self._get_device_current_zone(selected_device)
        current_direction = self._get_device_current_direction(selected_device)

        if use_4stop_format:
            task_data = self._build_task_data_4stops(
                map_id, selected_device,
                pickup_stop_id, check_stop_id, drop_stop_id, end_stop_id, end_zone,
                initial_direction=current_direction,
            )
        else:
            task_data = self._build_task_data(
                map_id, selected_device, pickup_stop_id, end_zone,
                initial_direction=current_direction,
            )

        if self.csv_handler.append_to_csv('tasks', task_data):
            self.logger.info(
                f"Automatically created task {task_data['task_id']} "
                f"for device {selected_device['device_id']}"
            )
            reserved_this_cycle.add(str(selected_device['id']))

            try:
                self.logger.info(
                    f"Planning path for {selected_device['device_id']}: "
                    f"zone={current_zone}, direction={current_direction}"
                )

                if current_zone and self._zone_is_charging_zone(map_id, str(current_zone)):
                    self.logger.info(
                        f"Device {selected_device['device_id']} is starting from charging "
                        f"zone {current_zone} — CHARGING_OUT will be injected by path planner"
                    )

                if use_4stop_format:
                    plan_and_write_picking_path_4stops(
                        device_id=selected_device['device_id'],
                        map_id=map_id,
                        pickup_stop_id=pickup_stop_id,
                        check_stop_id=check_stop_id,
                        drop_stop_id=drop_stop_id,
                        end_stop_id=end_stop_id,
                        end_zone=end_zone,
                        current_zone=current_zone,
                        initial_direction=current_direction,
                    )
                else:
                    plan_and_write_picking_path(
                        device_id=selected_device['device_id'],
                        map_id=map_id,
                        pickup_stops=[pickup_stop_id],
                        drop_zone=end_zone,
                        current_zone=current_zone,
                        initial_direction=current_direction,
                    )
                self.logger.info(
                    f"Generated path planning for device {selected_device['device_id']}"
                )

                device_id_str = self.device_data_handler._resolve_device_id_str(
                    selected_device['id']
                )
                if device_id_str:
                    self.device_data_handler.append_task_to_device(
                        device_id_str, task_data['task_id'], 'pending_task'
                    )

                if task_data.get('task_type') == 'picking':
                    self.logger.info(
                        f"Scheduling auto-run for task {task_data['task_id']} in 7 seconds"
                    )
                    device_ref = selected_device['id']
                    tid = task_data['task_id']
                    QTimer.singleShot(
                        7000, lambda: self._trigger_automatic_execution(device_ref, tid)
                    )

                return True
            except Exception as e:
                self.logger.error(f"Failed to generate path planning: {e}")
                return True

        return False

    # ─────────────────────────────────────────────────────────────────────────
    # Zone / device helpers
    # ─────────────────────────────────────────────────────────────────────────

    def _get_device_current_zone(self, device: Dict) -> Optional[str]:
        zone_devices = str(device.get('current_location') or '').strip() or None

        device_id = str(device.get('device_id', ''))
        if device_id:
            log_path = self.data_dir / 'device_logs' / f"{device_id}.csv"
            if log_path.exists():
                try:
                    with open(log_path, 'r', encoding='utf-8') as f:
                        # Optimized: Read only the end of the file for large logs
                        try:
                            f.seek(0, 2)
                            filesize = f.tell()
                            seek_pos = max(0, filesize - 8192)
                            f.seek(seek_pos)
                            chunk = f.read()
                            
                            f.seek(0)
                            header = f.readline().strip()
                            
                            if chunk:
                                import io
                                if seek_pos > 0:
                                    first_newline = chunk.find('\n')
                                    if first_newline != -1:
                                        chunk = chunk[first_newline+1:]
                                
                                full_content = header + '\n' + chunk
                                reader = csv.DictReader(io.StringIO(full_content))
                                rows = list(reader)
                                if rows:
                                    for r in reversed(rows):
                                        loc = str(r.get('current_location') or '').strip()
                                        if loc:
                                            return loc
                        except Exception:
                            # Fallback to full read
                            f.seek(0)
                            rows = list(csv.DictReader(f))
                            if rows:
                                for r in reversed(rows):
                                    loc = str(r.get('current_location') or '').strip()
                                    if loc:
                                        return loc
                except Exception as e:
                    self.logger.warning(f"Could not read device log for zone: {e}")

        if zone_devices:
            return zone_devices

        self.logger.warning(
            f"Could not resolve current_location for device {device.get('device_id')}; "
            "path planner will use smallest-zone fallback"
        )
        return None

    def _get_eligible_devices(self, map_id: str, excluded_device_ids: set = None) -> List[Dict]:
        all_devices = self.csv_handler.read_csv('devices')
        tasks       = self.csv_handler.read_csv('tasks')

        if excluded_device_ids is None:
            excluded_device_ids = set()

        unavailable_device_ids = set(excluded_device_ids)
        for t in tasks:
            status = t.get('status', '').lower()
            if status in ['running', 'pending']:
                did = t.get('assigned_device_id')
                if did:
                    unavailable_device_ids.add(str(did))
                dids = t.get('assigned_device_ids', '')
                if dids:
                    for d in str(dids).split(','):
                        if d.strip():
                            unavailable_device_ids.add(d.strip())

        eligible = []
        for d in all_devices:
            try:
                battery = float(d.get('battery_level', 0))
            except ValueError:
                battery = 0
            
            did = str(d.get('device_id', ''))
            db_id = str(d.get('id'))
            
            if str(d.get('current_map')) != str(map_id):
                self.logger.debug(f"[AUTO-TASK] Device {did} excluded: on map {d.get('current_map')}, not {map_id}")
                continue
            
            if db_id in unavailable_device_ids:
                self.logger.info(f"[AUTO-TASK] Device {did} excluded: BUSY (has pending/running task)")
                continue

            # Allow working down to 5% battery to prevent task starvation on new maps
            if battery <= 5:
                self.logger.info(f"[AUTO-TASK] Device {did} excluded: battery too low ({battery}%)")
                continue
                
            eligible.append(d)

        return eligible

    def _select_nearest_device(
        self, map_id: str, devices: List[Dict], target_stop_id: str
    ) -> Optional[Dict]:
        if not devices:
            return None

        stops       = self.csv_handler.read_csv('stops')
        target_stop = next(
            (s for s in stops
             if str(s.get('stop_id')) == str(target_stop_id)
             and str(s.get('map_id')) == str(map_id)),
            None
        )
        if not target_stop:
            self.logger.warning(f"Stop {target_stop_id} not found in map {map_id}")
            return None

        zones   = self.csv_handler.read_csv('zones')
        conn_id = target_stop.get('zone_connection_id')
        target_zone_row = next(
            (z for z in zones if str(z.get('id')) == str(conn_id)), None
        )
        if not target_zone_row:
            self.logger.warning(
                f"Zone connection {conn_id} not found for stop {target_stop_id}; "
                "selecting first eligible device"
            )
            return devices[0]

        target_zone = target_zone_row.get('from_zone')
        best_device = None
        min_dist    = float('inf')

        for d in devices:
            curr_loc = d.get('current_location')
            if not curr_loc:
                dist = 999999.0
            else:
                dist = self.distance_calculator.calculate_path_distance(
                    map_id, str(curr_loc), str(target_zone), include_all_stops=False
                )
                if dist == 0 and str(curr_loc) != str(target_zone):
                    dist = 999999.0
            if dist < min_dist:
                min_dist    = dist
                best_device = d

        return best_device

    # ─────────────────────────────────────────────────────────────────────────
    # Task data builders
    # ─────────────────────────────────────────────────────────────────────────

    def _build_task_data(
        self, map_id: str, device: Dict, stop_id: str, drop_zone: str,
        initial_direction: str = 'north',
    ) -> Dict:
        task_id      = f"TASK{self.csv_handler.get_next_id('tasks'):04d}"
        current_time = datetime.now().isoformat()
        details = {
            'pickup_map_id':     str(map_id),
            'pickup_stops':      [stop_id],
            'drop_zone':         str(drop_zone),
            'initial_direction': str(initial_direction).lower(),
            'automatic':         True
        }
        return {
            'id':                  '',
            'task_id':             task_id,
            'task_name':           f"Auto Pickup - {stop_id}",
            'task_type':           'picking',
            'status':              'pending',
            'assigned_device_id':  str(device['id']),
            'assigned_device_ids': str(device['id']),
            'assigned_user_id':    '',
            'description':         f"Automatically created from CSV for stop {stop_id}",
            'estimated_duration':  '',
            'actual_duration':     '',
            'created_at':          current_time,
            'started_at':          '',
            'completed_at':        '',
            'map_id':              str(map_id),
            'zone_ids':            '',
            'stop_ids':            str(stop_id),
            'task_details':        json.dumps(details)
        }

    def _build_task_data_4stops(
        self, map_id: str, device: Dict,
        pickup_stop_id: str, check_stop_id: str,
        drop_stop_id: str, end_stop_id: str, end_zone: str,
        initial_direction: str = 'north',
    ) -> Dict:
        task_id      = f"TASK{self.csv_handler.get_next_id('tasks'):04d}"
        current_time = datetime.now().isoformat()
        details = {
            'pickup_map_id':     str(map_id),
            'pickup_stops':      [pickup_stop_id],
            'pickup_stop_id':    pickup_stop_id,
            'check_stop_id':     check_stop_id,
            'drop_stop_id':      drop_stop_id,
            'end_stop_id':       end_stop_id,
            'end_zone':          str(end_zone),
            'drop_zone':         str(end_zone),
            'initial_direction': str(initial_direction).lower(),
            'automatic':         True
        }
        return {
            'id':                  '',
            'task_id':             task_id,
            'task_name':           f"Auto Pickup 4-Stop - {pickup_stop_id}",
            'task_type':           'picking',
            'status':              'pending',
            'assigned_device_id':  str(device['id']),
            'assigned_device_ids': str(device['id']),
            'assigned_user_id':    '',
            'description':         (
                f"Automatically created from CSV: pickup={pickup_stop_id}, "
                f"check={check_stop_id}, drop={drop_stop_id}, end={end_stop_id}"
            ),
            'estimated_duration':  '',
            'actual_duration':     '',
            'created_at':          current_time,
            'started_at':          '',
            'completed_at':        '',
            'map_id':              str(map_id),
            'zone_ids':            '',
            'stop_ids':            f"{pickup_stop_id},{check_stop_id},{drop_stop_id},{end_stop_id}",
            'task_details':        json.dumps(details)
        }

    # ─────────────────────────────────────────────────────────────────────────
    # Automatic task execution trigger
    # ─────────────────────────────────────────────────────────────────────────

    def _trigger_automatic_execution(self, device_ref: str, task_id: str):
        try:
            device_id_str = self.device_data_handler._resolve_device_id_str(device_ref)
            if device_id_str:
                success = self.device_data_handler.append_task_to_device(
                    device_id_str, task_id, 'run_task'
                )
                if success:
                    self.logger.info(
                        f"Automatically triggered execution (run_task) "
                        f"for task {task_id} on device {device_id_str}"
                    )
                else:
                    self.logger.warning(
                        f"Failed to automatically trigger execution for task {task_id}"
                    )
        except Exception as e:
            self.logger.error(f"Error in automatic task trigger: {e}")

    # ─────────────────────────────────────────────────────────────────────────
    # Battery check → auto charging task
    # ─────────────────────────────────────────────────────────────────────────

    def _check_battery_and_create_charging_task(
        self, device_ref: str, map_id: Optional[str]
    ):
        try:
            device_id_str = self.device_data_handler._resolve_device_id_str(device_ref)
            if not device_id_str or not map_id:
                return

            try:
                devices    = self.csv_handler.read_csv('devices')
                device_row = next(
                    (d for d in devices if str(d.get('id')) == str(device_ref)), None
                )
                if device_row:
                    # 1. Skip if already charging (standard status)
                    if str(device_row.get('status', '')).strip().lower() == 'charging':
                        self.logger.info(f"Device {device_id_str} is already in 'charging' status; skipping.")
                        return

                    # 2. Skip if already at ANY charging zone for this map
                    current_location = str(device_row.get('current_location', '')).strip()
                    charging_zones = self.csv_handler.read_csv('charging_zones')
                    map_charging_zones = [
                        str(cz.get('zone', '')).strip() 
                        for cz in charging_zones 
                        if str(cz.get('map_id', '')).strip() == str(map_id)
                    ]
                    
                    if current_location in map_charging_zones:
                        self.logger.info(
                            f"Device {device_id_str} is already at charging zone {current_location} for map {map_id}; "
                            "skipping redundant charging task."
                        )
                        return

                    # 2b. Skip if the device is already marked as occupying a charging zone for this map
                    device_occupancy = [
                        cz for cz in charging_zones
                        if str(cz.get('device_id', '')).strip() == device_id_str
                        and str(cz.get('map_id', '')).strip() == str(map_id)
                        and str(cz.get('occupied', '')).strip().lower() == 'yes'
                    ]
                    if device_occupancy:
                        self.logger.info(
                            f"Device {device_id_str} is already marked as occupying a charging zone "
                            f"({device_occupancy[0].get('zone')}) on map {map_id}; skipping."
                        )
                        return

                    # 3. Skip if already HAS an active task (charging or picking)
                    tasks = self.csv_handler.read_csv('tasks')
                    active_statuses = ('pending', 'executing', 'in_progress', 'started', 'run_task', 'running', 'processing')
                    has_active_task = any(
                        str(t.get('assigned_device_id')) == str(device_ref) and
                        str(t.get('status')).strip().lower() in active_statuses
                        for t in tasks
                    )
                    if has_active_task:
                        self.logger.info(f"Device {device_id_str} already has an active task; skipping.")
                        return
            except Exception as e:
                self.logger.warning(f"Error checking charging zones for {device_id_str}: {e}")

            battery_file = (
                self.data_dir / 'device_logs' / f"{device_id_str}_Battery_status.csv"
            )
            if not battery_file.exists():
                self.logger.warning(f"Battery file not found for {device_id_str}")
                return

            battery_percentage = None
            with open(battery_file, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                rows   = list(reader)
                if rows:
                    try:
                        battery_percentage = float(rows[-1].get('battery_percentage', 0))
                    except (ValueError, IndexError):
                        pass

            if battery_percentage is not None:
                if battery_percentage < 20:
                    self.logger.info(
                        f"Device {device_id_str} battery is {battery_percentage}% "
                        "— creating charging task"
                    )
                    self._create_charging_task_automation(device_id_str, map_id)
                    return  # Created via battery low, skip queue check

            has_pickup_queue = False
            pickup_file = self.data_dir / f"{map_id}_create_pickup_task.csv"
            if pickup_file.exists():
                try:
                    with open(pickup_file, 'r', encoding='utf-8') as f:
                        reader = csv.DictReader(f)
                        for row in reader:
                            if row.get('action') == 'create_task':
                                has_pickup_queue = True
                                break
                except Exception as e:
                    self.logger.error(f"Error reading pickup queue CSV {pickup_file}: {e}")

            if not has_pickup_queue:
                self.logger.info(
                    f"Device {device_id_str} has no queued pickup tasks on map {map_id} "
                    "— creating charging task"
                )
                self._create_charging_task_automation(device_id_str, map_id)
        except Exception as e:
            self.logger.error(f"Error checking battery for device {device_ref}: {e}")

    def _check_idle_devices_and_charge(self):
        """Check for all devices if they are idle and create charging task if queue is empty."""
        try:
            all_devices = self.csv_handler.read_csv('devices')
            tasks = self.csv_handler.read_csv('tasks')
            
            # Map of device_id -> active tasks
            active_device_ids = set()
            for t in tasks:
                if _normalise_task_status(t.get('status', '')) in ('pending', 'running'):
                    did = t.get('assigned_device_id')
                    if did:
                        active_device_ids.add(str(did))
            
            for device in all_devices:
                device_id_str = device.get('device_id')
                device_db_id = str(device.get('id'))
                map_id = device.get('current_map')
                
                if device_db_id not in active_device_ids:
                    # Device is idle
                    self._check_battery_and_create_charging_task(device_db_id, map_id)
        except Exception as e:
            self.logger.error(f"Error in _check_idle_devices_and_charge: {e}")

    def _create_charging_task_automation(self, device_id: str, map_id: str):
        try:
            devices = self.csv_handler.read_csv('devices')
            device  = next(
                (d for d in devices if str(d.get('device_id')) == str(device_id)), None
            )
            if not device:
                self.logger.warning(f"Device {device_id} not found")
                return

            map_charging_zones = self._get_charging_zones_for_map(map_id)
            if not map_charging_zones:
                self.logger.warning(f"No charging zones found for map {map_id}")
                return

            charging_zone = None
            for cz in map_charging_zones:
                occupied_flag   = str(cz.get('occupied', 'No')).strip().lower()
                assigned_device = str(cz.get('device_id', '') or '').strip()
                if occupied_flag != 'yes' or assigned_device == device_id:
                    charging_zone = str(cz.get('zone'))
                    break

            if not charging_zone:
                self.logger.warning(
                    f"All charging zones on map {map_id} are occupied. "
                    f"Cannot create charging task for {device_id}."
                )
                return

            charging_file = self.data_dir / f"{map_id}_create_charging_task.csv"
            file_exists   = charging_file.exists()

            if file_exists:
                try:
                    with open(charging_file, 'r', encoding='utf-8') as f:
                        reader = csv.reader(f)
                        rows   = list(reader)
                    if rows:
                        header = [h.strip() for h in rows[0]]
                        if 'device_id' not in header:
                            data_rows = rows[1:]
                            with open(charging_file, 'w', newline='', encoding='utf-8') as f:
                                writer = csv.writer(f)
                                writer.writerow(['device_id', 'charging_zone', 'action'])
                                for r in data_rows:
                                    cz  = r[0] if len(r) > 0 else ''
                                    act = r[1] if len(r) > 1 else ''
                                    writer.writerow(['', cz, act])
                            file_exists = True
                except Exception as e:
                    self.logger.error(f"Error migrating charging CSV {charging_file}: {e}")

            with open(charging_file, 'a', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                if not file_exists or charging_file.stat().st_size == 0:
                    writer.writerow(['device_id', 'charging_zone', 'action'])
                writer.writerow([device_id, charging_zone, 'create_task'])

            self.logger.info(
                f"Created charging task automation entry: "
                f"zone={charging_zone} for device={device_id} on map={map_id}"
            )
        except Exception as e:
            self.logger.error(f"Error creating charging task automation: {e}")

    # ─────────────────────────────────────────────────────────────────────────
    # Charging CSV processor
    # ─────────────────────────────────────────────────────────────────────────

    def _process_charging_csv(self, file_path: str):
        file_path_obj = Path(file_path)
        filename = file_path_obj.name
        try:
            map_id = filename.split('_')[0]
            self.logger.info(f"[AUTO-TASK] Polling charging CSV {filename} (Map ID: {map_id})")
        except Exception:
            self.logger.warning(f"Could not extract map_id from filename: {filename}")
            return

        rows = []
        reserved_this_cycle = set()
        updated = False

        with open(file_path, 'r', encoding='utf-8') as f:
            reader     = csv.DictReader(f)
            fieldnames = reader.fieldnames
            for row in reader:
                if row.get('action') == 'create_task':
                    success = self._handle_create_charging_task(map_id, row, reserved_this_cycle)
                    if success:
                        row['action'] = 'task_created'
                        updated = True
                rows.append(row)

        if updated:
            with open(file_path, 'w', newline='', encoding='utf-8') as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(rows)
            self.logger.info(f"Updated {filename} with task_created status.")

    def _handle_create_charging_task(
        self, map_id: str, row: Dict, reserved_this_cycle: set
    ) -> bool:
        charging_zone = row.get('charging_zone')
        if not charging_zone:
            self.logger.warning(f"Incomplete charging data: charging_zone={charging_zone}")
            return False

        device_identifier = (row.get('device_id') or '').strip()
        selected_device: Optional[Dict] = None

        if device_identifier:
            all_devices     = self.csv_handler.read_csv('devices')
            selected_device = next(
                (d for d in all_devices
                 if str(d.get('device_id')) == device_identifier),
                None
            )
            if not selected_device:
                self.logger.warning(
                    f"Device with device_id={device_identifier} not found for charging"
                )
                return False
        else:
            eligible_devices = self._get_eligible_devices_for_charging(
                map_id, excluded_device_ids=reserved_this_cycle
            )
            if not eligible_devices:
                self.logger.info(f"No eligible devices found for charging on map {map_id}")
                return False
            selected_device = min(
                eligible_devices, key=lambda d: float(d.get('battery_level', 100))
            )

        map_czs = self._get_charging_zones_for_map(map_id)
        for cz in map_czs:
            if str(cz.get('zone')) == str(charging_zone):
                occupied_flag   = str(cz.get('occupied', 'No')).strip().lower()
                assigned_device = str(cz.get('device_id', '') or '').strip()
                if occupied_flag == 'yes' and assigned_device != str(selected_device.get('device_id', '')):
                    self.logger.warning(
                        f"Charging zone {charging_zone} is already occupied by "
                        f"{assigned_device}. Skipping task for {selected_device.get('device_id')}."
                    )
                    return False
                break

        tasks        = self.csv_handler.read_csv('tasks')
        device_tasks = [
            t for t in tasks
            if str(t.get('assigned_device_id')) == str(selected_device['id'])
            and str(t.get('status')).lower() in ['pending', 'running']
        ]
        if device_tasks:
            self.logger.info(
                f"Device {selected_device['device_id']} already has active task"
            )
            return False

        device_id = str(selected_device['device_id'])
        current_direction = self._get_device_current_direction(selected_device)
        task_data = self._build_charging_task_data(
            map_id, selected_device, charging_zone,
            initial_direction=current_direction,
        )

        if self.csv_handler.append_to_csv('tasks', task_data):
            self.logger.info(
                f"Automatically created charging task {task_data['task_id']} "
                f"for device {device_id}"
            )
            reserved_this_cycle.add(str(selected_device['id']))

            self._update_charging_zone_occupancy(
                device_id, map_id, charging_zone, occupied=True
            )

            def _push_task_to_device_and_schedule_run():
                device_id_str = self.device_data_handler._resolve_device_id_str(
                    selected_device['id']
                )
                if device_id_str:
                    self.device_data_handler.append_task_to_device(
                        device_id_str, task_data['task_id'], 'pending_task'
                    )
                QTimer.singleShot(
                    7000,
                    lambda: self._trigger_automatic_execution(
                        selected_device['id'], task_data['task_id']
                    )
                )

            try:
                all_devices_fresh = self.csv_handler.read_csv('devices')
                device_fresh = next(
                    (d for d in all_devices_fresh
                     if str(d.get('id')) == str(selected_device['id'])
                     or str(d.get('device_id')) == str(selected_device.get('device_id', ''))),
                    selected_device,
                )

                current_zone      = self._get_device_current_zone(device_fresh)
                current_zone_str  = str(current_zone) if current_zone else '1'
                current_direction = self._get_device_current_direction(device_fresh)

                self.logger.info(
                    f"Planning charging path for {device_id}: "
                    f"zone={current_zone_str}, direction={current_direction}"
                )

                if self._zone_is_charging_zone(map_id, current_zone_str):
                    self.logger.info(
                        f"Device {device_id} starts from charging zone {current_zone_str} "
                        "— CHARGING_OUT will be injected by path planner"
                    )

                zone_sequence = []
                if current_zone_str != str(charging_zone):
                    zone_sequence.append((current_zone_str, str(charging_zone)))

                plan_and_write_path(
                    device_id=device_id,
                    map_id=map_id,
                    zone_sequence=zone_sequence,
                    initial_direction=current_direction,
                    task_type='charging',
                    drop_zone=charging_zone,
                )
                _push_task_to_device_and_schedule_run()
                return True
            except Exception as e:
                self.logger.error(f"Failed to generate charging path: {e}")
                _push_task_to_device_and_schedule_run()
                return True

        return False

    def _get_eligible_devices_for_charging(
        self, map_id: str, excluded_device_ids: set = None
    ) -> List[Dict]:
        all_devices = self.csv_handler.read_csv('devices')
        tasks       = self.csv_handler.read_csv('tasks')

        if excluded_device_ids is None:
            excluded_device_ids = set()

        unavailable_device_ids = set(excluded_device_ids)
        for t in tasks:
            status = t.get('status', '').lower()
            if status in ['running', 'pending']:
                did = t.get('assigned_device_id')
                if did:
                    unavailable_device_ids.add(str(did))

        eligible = []
        for d in all_devices:
            if str(d.get('current_map')) != str(map_id):
                continue
            if str(d.get('id')) in unavailable_device_ids:
                continue
            device_id    = str(d.get('device_id', ''))
            battery_file = (
                self.data_dir / 'device_logs' / f"{device_id}_Battery_status.csv"
            )
            battery_percentage = 100
            if battery_file.exists():
                try:
                    with open(battery_file, 'r', encoding='utf-8') as f:
                        reader = csv.DictReader(f)
                        rows   = list(reader)
                        if rows:
                            battery_percentage = float(
                                rows[-1].get('battery_percentage', 100)
                            )
                except Exception:
                    pass
            if battery_percentage < 20:
                eligible.append(d)

        return eligible

    def _build_charging_task_data(
        self, map_id: str, device: Dict, charging_zone: str,
        initial_direction: str = 'north',
    ) -> Dict:
        task_id      = f"TASK{self.csv_handler.get_next_id('tasks'):04d}"
        current_time = datetime.now().isoformat()
        details = {
            'charging_map_id':   str(map_id),
            'charging_station':  str(charging_zone),
            'initial_direction': str(initial_direction).lower(),
            'automatic':         True
        }
        return {
            'id':                  '',
            'task_id':             task_id,
            'task_name':           f"Auto Charging - {device['device_id']}",
            'task_type':           'charging',
            'status':              'pending',
            'assigned_device_id':  str(device['id']),
            'assigned_device_ids': str(device['id']),
            'assigned_user_id':    '',
            'description':         f"Automatically created charging task to {charging_zone}",
            'estimated_duration':  '',
            'actual_duration':     '',
            'created_at':          current_time,
            'started_at':          '',
            'completed_at':        '',
            'map_id':              str(map_id),
            'zone_ids':            str(charging_zone),
            'stop_ids':            '',
            'task_details':        json.dumps(details)
        }