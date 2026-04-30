#!/usr/bin/env python3
"""
Path Planner Service

High-level API to generate path-planning commands (A* + stop handling)
for a device and write them to data/device_logs/path_{device_id}.csv

BUGS FIXED
══════════
BUG #1  — NameError on `stop_id` / `drop_zone` in automatic_task_service.
BUG #2  — current_zone never passed to path planner.
BUG #3  — Wrong zone_sequence routed back to drop_zone between stops.
BUG #4  — zone_navigation.json never generated.
BUG #5  — last_zone not updated when stop lookup fails.
BUG #6  — Missing ALIGN before stop's from_zone when last_zone == fz.
BUG #7  — Empty all_cmds not detected until after drop_zone leg.
BUG #8  — initial_direction always assumed 'north'.
BUG #9  — After task completion, direction was never updated in
           zone_navigation.json, causing the next task to use stale direction.
BUG #10 — _get_device_current_direction fallback was hardcoded 'north',
           ignoring the device's configured facing_direction in devices.csv.
           A brand-new device set to 'east' would generate wrong paths on
           its first task because zone_navigation.json has no entry yet.
           Fixed: devices.csv facing_direction is now Priority 3 before
           the 'north' last-resort fallback.

NEW FEATURES
════════════
CHARGING_OUT — When a device's start zone is a charging zone, the contents of
               {device_id}_CHARGING_OUT.csv are injected immediately after
               HOMING,ALL in the generated path CSV.

OCCUPANCY    — Charging zone occupancy is managed by automatic_task_service.py.
"""
from __future__ import annotations

import csv
import json
import os
from typing import List, Tuple, Dict, Any, Optional

from robot_navigation.astar_planner import (
    build_graph_from_zones,
    load_stops,
    generate_path_commands,
    serialize_commands_to_csv_rows,
    write_commands_csv,
)
from path_utils import fm_data_dir

DATA_DIR           = str(fm_data_dir())
ZONES_CSV          = os.path.join(DATA_DIR, "zones.csv")
STOPS_CSV          = os.path.join(DATA_DIR, "stops.csv")
DEVICE_LOGS_DIR    = os.path.join(DATA_DIR, "device_logs")
DEVICES_CSV        = os.path.join(DATA_DIR, "devices.csv")
ZONE_ALIGNMENT_CSV = os.path.join(DATA_DIR, "zone_alignment.csv")
MAPS_CSV           = os.path.join(DATA_DIR, "maps.csv")
RACKS_CSV          = os.path.join(DATA_DIR, "racks.csv")
ZONE_NAV_JSON      = os.path.join(DATA_DIR, "zone_navigation.json")
ZONE_NAV_MAPS_JSON = os.path.join(DATA_DIR, "zone_navigation_maps.json")
CHARGING_ZONES_CSV = os.path.join(DATA_DIR, "charging_zones.csv")

VALID_DIRECTIONS = ('north', 'south', 'east', 'west')

# ── Turn lookup tables ────────────────────────────────────────────────────────
_TURN_RIGHT: Dict[str, str] = {
    'north': 'east',
    'east':  'south',
    'south': 'west',
    'west':  'north',
}
_TURN_LEFT: Dict[str, str] = {
    'north': 'west',
    'west':  'south',
    'south': 'east',
    'east':  'north',
}
_TURN_180: Dict[str, str] = {
    'north': 'south',
    'south': 'north',
    'east':  'west',
    'west':  'east',
}


# ─────────────────────────────────────────────────────────────────────────────
# Internal CSV helpers
# ─────────────────────────────────────────────────────────────────────────────

def _read_csv(path: str) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    if not os.path.exists(path):
        return rows
    with open(path, "r", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for r in reader:
            rows.append(r)
    return rows


def _read_latest_device_state(device_id: str) -> Dict[str, Any]:
    """Efficiently read the last row of data/device_logs/{device_id}.csv."""
    path = os.path.join(DEVICE_LOGS_DIR, f"{device_id}.csv")
    if not os.path.exists(path):
        return {}
    
    try:
        with open(path, "r", newline="", encoding="utf-8") as f:
            # For efficiency on large logs, use collections.deque to get the last row
            # without loading everything into memory as a list of dicts.
            from collections import deque
            reader = csv.DictReader(f)
            last_row_list = deque(reader, maxlen=1)
            return last_row_list[0] if last_row_list else {}
    except Exception:
        return {}


def _get_device_current_location(device_id: str) -> Optional[str]:
    """
    Resolve the device's current zone location.
    Priority:
    1. devices.csv 'current_location' (Authoritative)
    2. device log CSV last row -> 'current_location' column
    """
    device_id = str(device_id or '').strip()
    if not device_id:
        return None

    # 1. Authoritative: devices.csv
    if os.path.exists(DEVICES_CSV):
        try:
            with open(DEVICES_CSV, "r", newline="", encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    if str(r.get("device_id", "")).strip() == device_id:
                        loc = str(r.get("current_location", "") or "").strip()
                        if loc:
                            return loc
        except Exception:
            pass

    # 2. Fallback: Log CSV
    try:
        state = _read_latest_device_state(device_id)
        loc = str(state.get('current_location', '') or '').strip()
        if loc:
            return loc
    except Exception:
        pass

    return None


def _initial_offset_from_logs(device_id: str) -> float:
    return 0.0


def _read_device_speeds(device_id: str) -> Tuple[int, int]:
    fs = ts = 0
    if not os.path.exists(DEVICES_CSV):
        return fs, ts
    with open(DEVICES_CSV, "r", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if str(r.get("device_id", "")).strip() == str(device_id).strip():
                try:
                    fs = int(float(r.get("forward_speed", 0) or 0))
                except Exception:
                    fs = 0
                try:
                    ts = int(float(r.get("turning_speed", 0) or 0))
                except Exception:
                    ts = 0
                break
    return fs, ts


def _read_device_vertical_speed(device_id: str) -> int:
    if not os.path.exists(DEVICES_CSV):
        return 0
    with open(DEVICES_CSV, "r", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if str(r.get("device_id", "")).strip() == str(device_id).strip():
                try:
                    return int(float(r.get("vertical_speed", 0) or 0))
                except Exception:
                    return 0
    return 0


def _read_device_facing_direction_from_csv(device_id: str) -> Optional[str]:
    """
    Read facing_direction directly from devices.csv for this device.
    Returns a valid direction string or None if not found / not valid.
    This is the persistent source of truth for a device's configured direction.
    """
    if not os.path.exists(DEVICES_CSV):
        return None
    try:
        with open(DEVICES_CSV, "r", newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if str(r.get("device_id", "")).strip() == str(device_id).strip():
                    d = str(r.get("facing_direction", "") or "").strip().lower()
                    if d in VALID_DIRECTIONS:
                        return d
    except Exception:
        pass
    return None


def _load_zone_alignment(map_id: str) -> Dict[str, Dict[str, str]]:
    settings: Dict[str, Dict[str, str]] = {}
    for r in _read_csv(ZONE_ALIGNMENT_CSV):
        if str(r.get("map_id")) != str(map_id):
            continue
        zone = str(r.get("zone") or "").strip()
        if zone:
            settings[zone] = {
                "alignment": str(r.get("alignment") or "").strip(),
                "velmode": str(r.get("velmode") or "").strip()
            }
    return settings


def _smallest_zone_in_map(zones_rows: List[Dict], map_id: str) -> Optional[str]:
    ids: set = set()
    for z in zones_rows:
        if str(z.get('map_id')) == str(map_id):
            ids.add(str(z.get('from_zone')))
            ids.add(str(z.get('to_zone')))
    ids = {z for z in ids if z}
    if not ids:
        return None
    return sorted(ids, key=lambda z: (0, int(z)) if z.isdigit() else (1, z))[0]


def _last_cmd_is_align_for(cmds: List, zone: str) -> bool:
    if not cmds:
        return False
    last = cmds[-1]
    try:
        if (isinstance(last, (tuple, list)) and len(last) >= 2
                and str(last[0]).upper() == 'ALIGN'
                and str(last[1]) == str(zone)):
            return True
    except Exception:
        pass
    return False


# ─────────────────────────────────────────────────────────────────────────────
# Charging zone helpers
# ─────────────────────────────────────────────────────────────────────────────

def _is_charging_zone(map_id: str, zone: str) -> bool:
    if not zone or not map_id:
        return False
    for row in _read_csv(CHARGING_ZONES_CSV):
        if (str(row.get('map_id')) == str(map_id) and
                str(row.get('zone')) == str(zone)):
            return True
    return False


def _load_charging_out_rows(device_id: str) -> List[List[str]]:
    return _load_label_logic_rows(device_id, "CHARGING_OUT.csv")


def _build_charging_out_cmds(device_id: str) -> List[Tuple]:
    raw_rows = _load_charging_out_rows(device_id)
    cmds: List[Tuple] = []
    for row in raw_rows:
        if not row or not row[0] or row[0].strip().startswith('#'):
            continue
        cmds.append(tuple(cell.strip() for cell in row))
    return cmds


# ─────────────────────────────────────────────────────────────────────────────
# Device direction resolver  (BUG #8 + BUG #10 FIX)
# ─────────────────────────────────────────────────────────────────────────────

def _get_device_current_direction(device_id: str, fallback: str = 'north') -> str:
    """
    Resolve the device's actual facing direction before any path is planned.

    Priority
    ────────
    1.  devices.csv facing_direction  ← HIGHEST AUTHORITY
        This is set directly by the user via the Edit Device UI.
        Whenever the user changes the facing direction in the UI, this value
        updates immediately and must take precedence over any cached JSON so
        that "set to South → next task ends South" works with zero delay.

    2.  zone_navigation.json  — path_planner_service format
        { "<device_id>": { "facing_direction": "east" } }

    3.  zone_navigation.json  — ZoneNavigationManager format
        { "device_states": { "<device_id>": { "locked_direction": "east" } } }

    4.  zone_navigation.json  — legacy 'devices' sub-key format

    5.  device log CSV last row → 'facing_direction' column

    6.  fallback ('north') — absolute last resort
    """
    device_id = str(device_id or '').strip()
    if not device_id:
        return fallback

    # ── Priority 1 — devices.csv facing_direction (human-set via Edit Device UI)
    # This is always the authoritative value. If the user changes facing direction
    # in the UI, it takes effect on the very next task with no stale-cache issues.
    try:
        d = _read_device_facing_direction_from_csv(device_id)
        if d:
            return d
    except Exception:
        pass

    # ── Priority 2-4 — zone_navigation.json (various formats) ────────────────
    try:
        if os.path.exists(ZONE_NAV_JSON):
            with open(ZONE_NAV_JSON, 'r', encoding='utf-8') as f:
                nav_data = json.load(f)

            # 2: path_planner_service format
            device_nav = nav_data.get(device_id, {})
            if isinstance(device_nav, dict):
                d = str(device_nav.get('facing_direction', '') or '').strip().lower()
                if d in VALID_DIRECTIONS:
                    return d

            # 3: ZoneNavigationManager device_states format
            device_states = nav_data.get('device_states', {})
            if isinstance(device_states, dict):
                state = device_states.get(device_id, {})
                if isinstance(state, dict):
                    d = str(state.get('locked_direction', '') or '').strip().lower()
                    if d in VALID_DIRECTIONS:
                        return d

            # 4: legacy 'devices' sub-key
            devices_section = nav_data.get('devices', {})
            if isinstance(devices_section, dict):
                device_nav = devices_section.get(device_id, {})
                if isinstance(device_nav, dict):
                    d = str(device_nav.get('facing_direction', '') or '').strip().lower()
                    if d in VALID_DIRECTIONS:
                        return d
    except Exception:
        pass

    # ── Priority 5 — device log CSV ───────────────────────────────────────────
    try:
        log_path = os.path.join(DEVICE_LOGS_DIR, f"{device_id}.csv")
        if os.path.exists(log_path):
            with open(log_path, 'r', newline='', encoding='utf-8') as f:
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
                                d = str(r.get('facing_direction', '') or '').strip().lower()
                                if d in VALID_DIRECTIONS:
                                    return d
                except Exception:
                    # Fallback to full read
                    f.seek(0)
                    rows = list(csv.DictReader(f))
                    if rows:
                        for r in reversed(rows):
                            d = str(r.get('facing_direction', '') or '').strip().lower()
                            if d in VALID_DIRECTIONS:
                                return d
    except Exception:
        pass

    # ── Priority 6 — absolute last resort ────────────────────────────────────
    return fallback


def update_device_direction_in_nav_json(device_id: str, new_direction: str) -> bool:
    """
    Persist the robot's updated facing direction to zone_navigation.json in
    BOTH formats so both the path planner and the ZoneNavigationManager read
    the correct value on the next task.

    Format written
    ──────────────
    {
      "<device_id>": { "facing_direction": "east" },   ← path_planner format
      "device_states": {
        "<device_id>": { "locked_direction": "east" }  ← ZoneNavManager format
      }
    }
    """
    device_id     = str(device_id or '').strip()
    new_direction = str(new_direction or '').strip().lower()

    if not device_id or new_direction not in VALID_DIRECTIONS:
        return False

    try:
        existing: Dict[str, Any] = {}
        if os.path.exists(ZONE_NAV_JSON):
            try:
                with open(ZONE_NAV_JSON, 'r', encoding='utf-8') as f:
                    existing = json.load(f)
            except Exception:
                existing = {}

        # ── path_planner_service format ───────────────────────────────────────
        if device_id not in existing or not isinstance(existing[device_id], dict):
            existing[device_id] = {}
        existing[device_id]['facing_direction'] = new_direction

        # ── ZoneNavigationManager device_states format ────────────────────────
        if 'device_states' not in existing or not isinstance(existing['device_states'], dict):
            existing['device_states'] = {}
        if device_id not in existing['device_states'] or \
                not isinstance(existing['device_states'][device_id], dict):
            existing['device_states'][device_id] = {}
        existing['device_states'][device_id]['locked_direction'] = new_direction

        os.makedirs(os.path.dirname(ZONE_NAV_JSON) or ".", exist_ok=True)
        with open(ZONE_NAV_JSON, 'w', encoding='utf-8') as f:
            json.dump(existing, f, indent=2)

        return True
    except Exception:
        return False


# ─────────────────────────────────────────────────────────────────────────────
# Path direction simulator (BUG #9)
# ─────────────────────────────────────────────────────────────────────────────

def simulate_path_final_direction(
    device_id: str,
    initial_direction: Optional[str] = None
) -> str:
    """
    Replay every turn command in path_{device_id}.csv and return the direction
    the robot faces after the entire path has executed.
    """
    if not initial_direction or initial_direction.lower() not in VALID_DIRECTIONS:
        initial_direction = _get_device_current_direction(device_id, fallback='north')

    path_csv = os.path.join(DEVICE_LOGS_DIR, f"path_{device_id}.csv")
    if not os.path.exists(path_csv):
        return initial_direction

    try:
        main_rows:    List[List[str]] = []
        label_map:    Dict[str, List[List[str]]] = {}
        current_label: Optional[str] = None

        with open(path_csv, 'r', newline='', encoding='utf-8') as f:
            reader = csv.reader(f)
            try:
                next(reader)
            except StopIteration:
                return initial_direction

            for raw_row in reader:
                row = [c.strip() for c in raw_row]
                if not row or not row[0]:
                    continue

                cmd = row[0].upper()

                if cmd == 'LABEL':
                    label_name = row[1].upper() if len(row) > 1 and row[1] else ''
                    if label_name:
                        current_label = label_name
                        label_map.setdefault(current_label, [])
                elif cmd == 'RETURN':
                    current_label = None
                else:
                    if current_label is not None:
                        label_map[current_label].append(row)
                    else:
                        main_rows.append(row)

        _DIR_TO_HEADING = {'north': 0, 'east': 90, 'south': 180, 'west': 270}
        _HEADING_TO_DIR = {0: 'north', 90: 'east', 180: 'south', 270: 'west'}

        def _apply_turn(current_heading: float, cmd: str, degrees: float) -> float:
            cmd = cmd.upper()
            if cmd == 'PVTR':
                result = (current_heading + degrees) % 360
            elif cmd == 'PVTL':
                result = (current_heading - degrees) % 360
            else:
                result = current_heading
            return result

        def _walk(rows: List[List[str]], current_heading: float, depth: int = 0) -> float:
            if depth > 10:
                return current_heading
            for row in rows:
                if not row or not row[0]:
                    continue
                cmd = row[0].upper()
                if cmd in ('PVTR', 'PVTL'):
                    try:
                        # Handle PVTR,1,DEG or PVTR,90
                        degrees = float(row[1]) if len(row) > 1 else 90.0
                    except (ValueError, IndexError):
                        degrees = 90.0
                    current_heading = _apply_turn(current_heading, cmd, degrees)
                elif cmd == 'CALL':
                    label_name = row[1].upper() if len(row) > 1 and row[1] else ''
                    if label_name and label_name in label_map:
                        current_heading = _walk(label_map[label_name], current_heading, depth + 1)
            return current_heading

        initial_heading = _DIR_TO_HEADING.get(initial_direction.lower(), 0.0)
        final_heading = _walk(main_rows, initial_heading)
        
        # Map back to nearest cardinal direction
        normalized_heading = round(final_heading / 90.0) * 90 % 360
        return _HEADING_TO_DIR.get(normalized_heading, 'north')

    except Exception:
        return initial_direction


# ─────────────────────────────────────────────────────────────────────────────
# zone_navigation.json generator
# ─────────────────────────────────────────────────────────────────────────────

def generate_zone_navigation_json(
    map_id: Optional[str] = None,
    output_path: Optional[str] = None
) -> str:
    zones_rows = _read_csv(ZONES_CSV)
    stops_rows = _read_csv(STOPS_CSV)

    zone_by_id: Dict[str, Dict] = {
        str(z.get('id')): z for z in zones_rows if z.get('id')
    }

    all_map_ids: set = {str(z.get('map_id')) for z in zones_rows if z.get('map_id')}
    target_maps = {str(map_id)} if map_id else all_map_ids

    out_file = output_path or ZONE_NAV_MAPS_JSON
    existing: Dict[str, Any] = {}
    if os.path.exists(out_file):
        try:
            with open(out_file, 'r', encoding='utf-8') as f:
                existing = json.load(f)
        except Exception:
            existing = {}

    for mid in sorted(target_maps):
        zones_section: Dict[str, Any] = {}
        stops_section: Dict[str, Any] = {}

        for z in zones_rows:
            if str(z.get('map_id')) != mid:
                continue
            fz = str(z.get('from_zone') or '').strip()
            tz = str(z.get('to_zone') or '').strip()
            if not fz or not tz:
                continue
            conn = {
                "to":            tz,
                "direction":     str(z.get('direction') or '').lower().strip(),
                "distance_m":    float(z.get('magnitude') or 0),
                "connection_id": int(z['id']) if (z.get('id') or '').isdigit() else None,
            }
            zones_section.setdefault(fz, {"connections": []})["connections"].append(conn)

        for s in stops_rows:
            if str(s.get('map_id')) != mid:
                continue
            stop_id = str(s.get('stop_id') or '').strip()
            if not stop_id:
                continue
            conn_id = str(s.get('zone_connection_id') or '').strip()
            z_row   = zone_by_id.get(conn_id)
            stype   = str(s.get('stop_type') or '').strip().lower()
            if stype in ('left', 'right'):
                side = stype
            else:
                lc = int(float(s.get('left_bins_count', 0) or 0))
                rc = int(float(s.get('right_bins_count', 0) or 0))
                sid_lower  = stop_id.lower()
                name_lower = str(s.get('name') or '').lower()
                if lc > 0 and rc == 0:
                    side = 'left'
                elif rc > 0 and lc == 0:
                    side = 'right'
                elif 'left' in sid_lower or 'left' in name_lower:
                    side = 'left'
                else:
                    side = 'right'

            stops_section[stop_id] = {
                "name":                  str(s.get('name') or ''),
                "zone_connection_id":    int(conn_id) if conn_id.isdigit() else None,
                "from_zone":             str(z_row.get('from_zone') or '') if z_row else '',
                "to_zone":               str(z_row.get('to_zone') or '') if z_row else '',
                "distance_from_start_m": float(s.get('distance_from_start') or 0),
                "side":                  side,
            }

        existing[mid] = {"zones": zones_section, "stops": stops_section}

    os.makedirs(os.path.dirname(out_file) or ".", exist_ok=True)
    with open(out_file, 'w', encoding='utf-8') as f:
        json.dump(existing, f, indent=2)

    return out_file


# ─────────────────────────────────────────────────────────────────────────────
# generate_leg_commands
# ─────────────────────────────────────────────────────────────────────────────

def generate_leg_commands(
    device_id: str,
    map_id: str,
    zone_sequence: List[Tuple[str, str]],
    initial_direction: str,
    task_type: Optional[str] = None,
    selected_stop_ids: Optional[List[str]] = None,
    selected_rack_ids: Optional[List[str]] = None,
    drop_zone: Optional[str] = None,
    forward_speed: Optional[int] = None,
    turning_speed: Optional[int] = None,
    stop_call_map: Optional[Dict[str, str]] = None,
    suppress_default_calls: bool = False,
    transit_only_last_leg_to_zone: Optional[str] = None,
    final_orientation: Optional[str] = None,
    skip_final_alignment: bool = False,
) -> Tuple[List[Tuple], str]:
    zones_rows = _read_csv(ZONES_CSV)
    stops_rows = _read_csv(STOPS_CSV)

    if selected_stop_ids or selected_rack_ids:
        allowed: set = set()
        if selected_stop_ids:
            allowed.update(str(s) for s in selected_stop_ids)
        if selected_rack_ids:
            for r in _read_csv(RACKS_CSV):
                if str(r.get('rack_id') or '').strip() in (str(rid) for rid in selected_rack_ids):
                    sid = str(r.get('stop_id') or '').strip()
                    if sid:
                        allowed.add(sid)
        stops_rows = [r for r in stops_rows if str(r.get('stop_id') or '').strip() in allowed]

    graph          = build_graph_from_zones(zones_rows, map_id)
    stops_by_conn  = load_stops(stops_rows, map_id)
    zone_alignment = _load_zone_alignment(map_id)

    fs, ts = forward_speed, turning_speed
    if fs is None or ts is None:
        fs_csv, ts_csv = _read_device_speeds(device_id)
        fs = fs or fs_csv
        ts = ts or ts_csv

    cmds, actual_final_dir = generate_path_commands(
        graph=graph,
        zones_rows=zones_rows,
        stops_by_conn=stops_by_conn,
        zone_sequence=zone_sequence,
        initial_direction=initial_direction,
        initial_offset_m=0.0,
        forward_speed=fs,
        turning_speed=ts,
        vertical_speed=None,
        task_type=task_type,
        zone_alignment=zone_alignment,
        selected_racks_by_stop=None,
        drop_zone=drop_zone,
        stop_call_map=stop_call_map,
        suppress_default_calls=suppress_default_calls,
        map_id=str(map_id),
        transit_only_last_leg_to_zone=transit_only_last_leg_to_zone,
        final_orientation=final_orientation,
        skip_final_alignment=skip_final_alignment,
    )

    return cmds, actual_final_dir


# ─────────────────────────────────────────────────────────────────────────────
# plan_and_write_path
# ─────────────────────────────────────────────────────────────────────────────

def plan_and_write_path(
    device_id: str,
    map_id: str,
    zone_sequence: List[Tuple[str, str]],
    initial_direction: Optional[str] = None,
    task_type: Optional[str] = None,
    output_dir: Optional[str] = None,
    selected_stop_ids: Optional[List[str]] = None,
    selected_rack_ids: Optional[List[str]] = None,
    drop_zone: Optional[str] = None,
) -> str:
    if not initial_direction or str(initial_direction).strip().lower() not in VALID_DIRECTIONS:
        initial_direction = _get_device_current_direction(device_id, fallback='north')

    start_zone = str(zone_sequence[0][0]).strip() if zone_sequence else ''

    zones_rows = _read_csv(ZONES_CSV)
    stops_rows = _read_csv(STOPS_CSV)

    selected_racks_by_stop: Dict[str, List[Tuple[str, float]]] = {}
    rack_id_to_stop: Dict[str, str] = {}
    rack_by_stop: Dict[str, List[Dict[str, str]]] = {}

    try:
        map_name_lookup: Dict[str, str] = {}
        for m in _read_csv(MAPS_CSV):
            mid = str(m.get("id", "")).strip()
            if mid:
                map_name_lookup[mid] = (m.get("name") or "").strip()
        current_map_name = map_name_lookup.get(str(map_id), "")

        if current_map_name:
            for r in _read_csv(RACKS_CSV):
                if (r.get("map_name") or "").strip() != current_map_name:
                    continue
                sid = (r.get("stop_id") or "").strip()
                if not sid:
                    continue
                rid = (r.get("rack_id") or "").strip()
                rack_by_stop.setdefault(sid, []).append(r)
                if rid:
                    rack_id_to_stop[rid] = sid

            if rack_by_stop:
                for s in stops_rows:
                    if str(s.get("map_id")) != str(map_id):
                        continue
                    sid = str(s.get("stop_id") or "").strip()
                    if not sid:
                        continue
                    r_list = rack_by_stop.get(sid) or []
                    if r_list:
                        r0 = r_list[0]
                        s["rack_id"]          = (r0.get("rack_id") or "").strip()
                        s["rack_distance_mm"]  = (r0.get("rack_distance_mm") or "").strip()
    except Exception:
        pass

    allowed_stops: Dict[str, bool] = {}
    if selected_stop_ids:
        for s in selected_stop_ids:
            if str(s).strip():
                allowed_stops[str(s).strip()] = True
    if selected_rack_ids and rack_id_to_stop:
        for rid in selected_rack_ids:
            sid = rack_id_to_stop.get(str(rid).strip())
            if sid:
                allowed_stops[sid] = True
    if allowed_stops:
        stops_rows = [
            r for r in stops_rows if str(r.get("stop_id", "")).strip() in allowed_stops
        ]

    if selected_rack_ids and rack_id_to_stop:
        for rid in selected_rack_ids:
            rid_str = str(rid).strip()
            sid     = rack_id_to_stop.get(rid_str)
            if not sid:
                continue
            for r in (rack_by_stop.get(sid) or []):
                if (r.get("rack_id") or "").strip() == rid_str:
                    try:
                        dist = float(r.get("rack_distance_mm") or 0)
                    except Exception:
                        dist = 0.0
                    selected_racks_by_stop.setdefault(sid, []).append((rid_str, dist))
                    break

    if task_type and str(task_type).lower() == 'charging':
        stops_rows = []

    graph          = build_graph_from_zones(zones_rows, map_id)
    stops_by_conn  = load_stops(stops_rows, map_id)
    zone_alignment = _load_zone_alignment(map_id)
    initial_offset_m = _initial_offset_from_logs(device_id)
    fs, ts = _read_device_speeds(device_id)
    vs     = _read_device_vertical_speed(device_id)

    charging_out_cmds = _get_charging_out_prefix(device_id, map_id, start_zone)
    prefix_dist_m = 0.0
    for cmd_tuple in charging_out_cmds:
        if len(cmd_tuple) >= 2 and str(cmd_tuple[0]).upper() in ('F', 'FORWARD'):
            try:
                prefix_dist_m += float(cmd_tuple[1]) / 1000.0
            except: pass
    
    cumulative_remainder_m = prefix_dist_m % 5.0

    cmds, actual_final_dir = generate_path_commands(
        graph=graph,
        zones_rows=zones_rows,
        stops_by_conn=stops_by_conn,
        zone_sequence=zone_sequence,
        initial_direction=initial_direction,
        initial_offset_m=initial_offset_m,
        forward_speed=fs,
        turning_speed=ts,
        vertical_speed=vs,
        task_type=task_type,
        zone_alignment=zone_alignment,
        selected_racks_by_stop=selected_racks_by_stop,
        drop_zone=drop_zone,
        map_id=str(map_id),
        final_orientation=initial_direction,
    )

    if task_type and str(task_type).lower() == 'charging':
        cmds.append(('CALL', 'CHARGING'))
        if drop_zone:
            if zone_sequence and zone_sequence[-1][1] == drop_zone:
                cmds.append(('CALL', 'END'))
            elif zone_sequence:
                last_zone = zone_sequence[-1][1]
                if last_zone != drop_zone:
                    end_cmds, _ = generate_leg_commands(
                        device_id=device_id,
                        map_id=map_id,
                        zone_sequence=[(last_zone, drop_zone)],
                        initial_direction=initial_direction,
                        task_type='charging',
                    )
                    cmds.extend(end_cmds)
                cmds.append(('CALL', 'END'))

    if charging_out_cmds:
        cmds = list(charging_out_cmds) + list(cmds)

    rows    = serialize_commands_to_csv_rows(cmds, device_id, task_type=task_type)
    out_dir = output_dir or DEVICE_LOGS_DIR
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"path_{device_id}.csv")
    write_commands_csv(out_path, rows)
    return out_path


# ─────────────────────────────────────────────────────────────────────────────
# CHARGING_OUT prefix helper
# ─────────────────────────────────────────────────────────────────────────────

def _get_charging_out_prefix(
    device_id: str, map_id: str, start_zone: str
) -> List[Tuple]:
    if not start_zone or not _is_charging_zone(map_id, start_zone):
        return []
    out_cmds = _build_charging_out_cmds(device_id)
    if out_cmds:
        return out_cmds
    return []


# ─────────────────────────────────────────────────────────────────────────────
# plan_and_write_picking_path
# ─────────────────────────────────────────────────────────────────────────────

def plan_and_write_picking_path(
    device_id: str,
    map_id: str,
    pickup_stops: List[str] = None,
    pickup_racks: List[str] = None,
    drop_zone: str = None,
    initial_direction: Optional[str] = None,
    current_zone: Optional[str] = None,
) -> str:
    if not initial_direction or str(initial_direction).strip().lower() not in VALID_DIRECTIONS:
        initial_direction = _get_device_current_direction(device_id, fallback='north')

    if not pickup_stops:
        pickup_stops = []

    if pickup_racks:
        racks_rows = _read_csv(RACKS_CSV)
        id_to_stop: Dict[str, str] = {}
        for r in racks_rows:
            rid = str(r.get('rack_id') or '').strip()
            sid = str(r.get('stop_id') or '').strip()
            if rid and sid:
                id_to_stop[rid] = sid
        for rid in pickup_racks:
            sid = id_to_stop.get(str(rid))
            if sid and sid not in pickup_stops:
                pickup_stops.append(sid)

    if not pickup_stops:
        raise ValueError("No valid pickup stops or racks provided.")

    zones_rows = _read_csv(ZONES_CSV)
    stops_rows = _read_csv(STOPS_CSV)
    zone_by_id = {
        str(z.get('id')): z
        for z in zones_rows
        if str(z.get('map_id')) == str(map_id)
    }

    last_zone: Optional[str] = str(current_zone).strip() if current_zone else None
    if not last_zone:
        last_zone = _get_device_current_location(device_id)
    if not last_zone:
        last_zone = _smallest_zone_in_map(zones_rows, map_id)
    if not last_zone:
        raise ValueError(
            f"Cannot determine current zone for device {device_id} on map {map_id}."
        )

    start_zone = str(last_zone)

    all_cmds: List = []
    cur_direction      = str(initial_direction).lower()
    any_stop_processed = False

    charging_out_cmds = _get_charging_out_prefix(device_id, map_id, start_zone)

    for sid in pickup_stops:
        s_row = next(
            (r for r in stops_rows
             if str(r.get('stop_id')) == str(sid)
             and str(r.get('map_id')) == str(map_id)),
            None
        )
        if not s_row:
            continue

        conn_id = str(s_row.get('zone_connection_id') or '').strip()
        if not conn_id:
            continue

        z_row = zone_by_id.get(conn_id)
        if not z_row:
            continue

        fz = str(z_row.get('from_zone'))
        tz = str(z_row.get('to_zone'))

        leg_sequence: List[Tuple[str, str]] = []

        if str(last_zone) != fz:
            leg_sequence.append((str(last_zone), fz))
            leg_sequence.append((fz, tz))
        else:
            if not _last_cmd_is_align_for(all_cmds, fz):
                zone_alignment = _load_zone_alignment(map_id)
                align_val  = zone_alignment.get(str(fz), '')
                last_param = '1' if align_val and str(align_val).strip().lower().startswith('y') else '0'
                all_cmds.append(('ALIGN', str(fz), '0', last_param))
            leg_sequence.append((fz, tz))

        if not leg_sequence:
            continue

        # Only pass final_orientation on the last leg of the task (if no drop_zone expected)
        is_last_sid = (sid == pickup_stops[-1])
        f_orient = initial_direction if (is_last_sid and not drop_zone) else None

        leg_cmds, cur_direction = generate_leg_commands(
            device_id=device_id,
            map_id=str(map_id),
            zone_sequence=leg_sequence,
            initial_direction=cur_direction,
            task_type='picking',
            selected_stop_ids=[sid],
            drop_zone=None,
            final_orientation=f_orient,
        )

        if all_cmds and leg_cmds:
            lc = all_cmds[-1]
            fc = leg_cmds[0]
            if (len(lc) >= 2 and len(fc) >= 2 and
                    str(lc[0]).upper() == 'ALIGN' and
                    str(fc[0]).upper() == 'ALIGN' and
                    str(lc[1]) == str(fc[1])):
                leg_cmds = leg_cmds[1:]

        all_cmds.extend(leg_cmds)
        last_zone = tz
        any_stop_processed = True

    if not any_stop_processed or not all_cmds:
        raise ValueError(
            f"Could not generate any path commands for picking task on map {map_id}. "
            f"Stops: {pickup_stops}."
        )

    if drop_zone and str(last_zone) != str(drop_zone):
        return_cmds, cur_direction = generate_leg_commands(
            device_id=device_id,
            map_id=str(map_id),
            zone_sequence=[(str(last_zone), str(drop_zone))],
            initial_direction=cur_direction,
            task_type='picking',
            drop_zone=str(drop_zone),
            final_orientation=initial_direction,
        )
        if all_cmds and return_cmds:
            lc = all_cmds[-1]
            fc = return_cmds[0]
            if (len(lc) >= 2 and len(fc) >= 2 and
                    str(lc[0]).upper() == 'ALIGN' and
                    str(fc[0]).upper() == 'ALIGN' and
                    str(lc[1]) == str(fc[1])):
                return_cmds = return_cmds[1:]
        all_cmds.extend(return_cmds)
    elif drop_zone and str(last_zone) == str(drop_zone):
        all_cmds.append(('CALL', 'DROP'))

    if charging_out_cmds:
        all_cmds = list(charging_out_cmds) + all_cmds

    rows     = serialize_commands_to_csv_rows(all_cmds, device_id)
    out_path = os.path.join(DEVICE_LOGS_DIR, f"path_{device_id}.csv")
    write_commands_csv(out_path, rows)
    return out_path


# ─────────────────────────────────────────────────────────────────────────────
# plan_and_write_picking_path_4stops
# ─────────────────────────────────────────────────────────────────────────────

def _stop_to_zone_edge(
    stops_rows: List[Dict], zones_rows: List[Dict], map_id: str, stop_id: str
) -> Optional[Tuple[str, str]]:
    s_row = next(
        (r for r in stops_rows
         if str(r.get('stop_id')) == str(stop_id)
         and str(r.get('map_id')) == str(map_id)),
        None
    )
    if not s_row:
        return None
    conn_id = str(s_row.get('zone_connection_id') or '').strip()
    if not conn_id:
        return None
    z_row = next(
        (z for z in zones_rows
         if str(z.get('id')) == conn_id and str(z.get('map_id')) == str(map_id)),
        None
    )
    if not z_row:
        return None
    return (str(z_row.get('from_zone')), str(z_row.get('to_zone')))


def plan_and_write_picking_path_4stops(
    device_id: str,
    map_id: str,
    pickup_stop_id: str,
    check_stop_id: str,
    drop_stop_id: str,
    end_stop_id: str,
    end_zone: str,
    initial_direction: Optional[str] = None,
    current_zone: Optional[str] = None,
) -> str:
    if not initial_direction or str(initial_direction).strip().lower() not in VALID_DIRECTIONS:
        initial_direction = _get_device_current_direction(device_id, fallback='north')

    try:
        generate_zone_navigation_json(map_id=map_id)
    except Exception:
        pass

    zones_rows = _read_csv(ZONES_CSV)
    stops_rows = _read_csv(STOPS_CSV)

    start_zone: Optional[str] = str(current_zone).strip() if current_zone else None
    if not start_zone:
        start_zone = _get_device_current_location(device_id)
    if not start_zone:
        start_zone = _smallest_zone_in_map(zones_rows, map_id)
    if not start_zone:
        raise ValueError("Could not derive device start zone for 4-stop picking.")

    origin_zone = str(start_zone)

    # ── Resolve stops to zones ──────────────────────────────────────────────
    pickup_edge = _stop_to_zone_edge(stops_rows, zones_rows, map_id, pickup_stop_id)
    check_edge  = _stop_to_zone_edge(stops_rows, zones_rows, map_id, check_stop_id)
    drop_edge   = _stop_to_zone_edge(stops_rows, zones_rows, map_id, drop_stop_id)
    end_edge    = _stop_to_zone_edge(stops_rows, zones_rows, map_id, end_stop_id)

    if not (pickup_edge and check_edge and drop_edge and end_edge):
        # Fallback for end_edge/end_zone logic
        if not end_edge and end_zone:
            end_edge = (str(end_zone), str(end_zone))
            
    if not (pickup_edge and check_edge and drop_edge and end_edge):
        raise ValueError(
            f"Could not resolve stop edges for 4-stop picking. "
            f"pickup={pickup_edge}, check={check_edge}, "
            f"drop={drop_edge}, end={end_edge}"
        )

    # ── Build the Segment Sequence ──────────────────────────────────────────
    seq: List[Tuple[str, str]] = []

    def _add_segment(fz: str, tz: str):
        if fz and tz and str(fz) != str(tz):
            seq.append((str(fz), str(tz)))

    _add_segment(start_zone, pickup_edge[0])
    _add_segment(pickup_edge[0], pickup_edge[1])
    _add_segment(pickup_edge[1], check_edge[0])
    _add_segment(check_edge[0], check_edge[1])
    _add_segment(check_edge[1], drop_edge[0])
    _add_segment(drop_edge[0], drop_edge[1])
    _add_segment(drop_edge[1], end_edge[0])
    _add_segment(end_edge[0], end_edge[1])

    # ── Prefix Handling ──
    charging_out_cmds = _get_charging_out_prefix(device_id, map_id, origin_zone)
    prefix_dist_m = 0.0
    for cmd_tuple in charging_out_cmds:
        if len(cmd_tuple) >= 2 and str(cmd_tuple[0]).upper() in ('F', 'FORWARD'):
            try:
                prefix_dist_m += float(cmd_tuple[1]) / 1000.0
            except: pass
    
    cumulative_remainder_m = prefix_dist_m % 5.0

    # ── Command Generation ──────────────────────────────────────────────────
    stop_call_map = {
        str(pickup_stop_id): "PICKUP",
        str(check_stop_id):  "CHECK",
        str(drop_stop_id):   "DROP",
    }

    cmds, final_heading = generate_leg_commands(
        device_id=device_id,
        map_id=str(map_id),
        zone_sequence=seq,
        initial_direction=str(initial_direction).lower(),
        task_type="picking",
        selected_stop_ids=[pickup_stop_id, check_stop_id, drop_stop_id],
        drop_zone=None,
        stop_call_map=stop_call_map,
        suppress_default_calls=True,
        transit_only_last_leg_to_zone=None,
        final_orientation=initial_direction,
        skip_final_alignment=True,
    )

    # CALL,END must be the absolute last command
    cmds.append(('CALL', 'END'))

    if charging_out_cmds:
        cmds = list(charging_out_cmds) + list(cmds)

    rows = serialize_commands_to_csv_rows(
        cmds, device_id, task_type="picking", use_four_stops=True
    )
    
    out_path = os.path.join(DEVICE_LOGS_DIR, f"path_{device_id}.csv")
    write_commands_csv(out_path, rows)
    return out_path


def plan_and_write_charging_path(
    device_id: str,
    map_id: str,
    charging_zone: str,
    drop_zone: Optional[str] = None,
    initial_direction: Optional[str] = None,
    current_zone: Optional[str] = None,
) -> str:
    if not initial_direction or str(initial_direction).strip().lower() not in VALID_DIRECTIONS:
        initial_direction = _get_device_current_direction(device_id, fallback='north')

    zones_rows = _read_csv(ZONES_CSV)
    start_zone: Optional[str] = str(current_zone).strip() if current_zone else None
    if not start_zone:
        start_zone = _get_device_current_location(device_id)
    if not start_zone:
        start_zone = _smallest_zone_in_map(zones_rows, map_id)
    if not start_zone:
        raise ValueError("Could not derive device start zone for charging path.")

    origin_zone = str(start_zone)
    seq: List[Tuple[str, str]] = []
    if str(start_zone) != str(charging_zone):
        seq.append((str(start_zone), str(charging_zone)))

    # ── Prefix Handling ──
    charging_out_cmds = _get_charging_out_prefix(device_id, map_id, origin_zone)
    prefix_dist_m = 0.0
    for cmd_tuple in charging_out_cmds:
        if len(cmd_tuple) >= 2 and str(cmd_tuple[0]).upper() in ('F', 'FORWARD'):
            try:
                prefix_dist_m += float(cmd_tuple[1]) / 1000.0
            except: pass
    
    cumulative_remainder_m = prefix_dist_m % 5.0

    cmds, final_heading = generate_leg_commands(
        device_id=device_id,
        map_id=str(map_id),
        zone_sequence=seq,
        initial_direction=initial_direction,
        task_type='charging',
        transit_only_last_leg_to_zone=drop_zone,
        final_orientation=initial_direction,
    )

    if charging_out_cmds:
        cmds = list(charging_out_cmds) + list(cmds)

    rows = serialize_commands_to_csv_rows(cmds, device_id, task_type="charging")
    out_path = os.path.join(DEVICE_LOGS_DIR, f"path_{device_id}.csv")
    write_commands_csv(out_path, rows)
    return out_path


# ─────────────────────────────────────────────────────────────────────────────
# _load_label_logic_rows
# ─────────────────────────────────────────────────────────────────────────────

def _load_label_logic_rows(device_id: str, suffix: str) -> List[List[str]]:
    """Load label logic from data/device_logs/{device_id}_{suffix}. Returns list of row lists."""
    out: List[List[str]] = []
    if not device_id:
        return out
    base = os.path.dirname(os.path.dirname(__file__))
    path = os.path.join(base, "data", "device_logs", f"{device_id}_{suffix}")
    if not os.path.exists(path):
        return out
    try:
        with open(path, 'r', newline='', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if line:
                    out.append([x.strip() for x in line.split(',')])
    except Exception:
        pass
    return out


# ─────────────────────────────────────────────────────────────────────────────
# CLI entry-point
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    path = generate_zone_navigation_json()
    print(f"Written: {path}")