#!/usr/bin/env python3
"""
A* Path Planner and Command Generator for zone-based maps.

- Builds a directed graph from `zones.csv` for a given `map_id`.
- Optionally runs A* to compute a shortest path between zones.
- Generates motor commands for moving along each edge and handling stops.
- Serializes commands to a list of CSV rows [command, value, unit].

Assumptions and conventions:
- Distance/magnitude in `zones.csv` are in meters. We convert to millimeters for F,SR,SL commands.
- Turn commands: PVTR (right), PVTL (left), 90/180 DEG.
- Forward command: F,<mm>,MM
- Side commands: SR/SL,<mm>,MM then return SL/SR with same distance.
- Stops are described in `stops.csv` using `zone_connection_id` that maps to an edge (from_zone->to_zone).
- Side selection heuristic:
    1) If left_bins_count>0 and right_bins_count==0 => left
    2) If right_bins_count>0 and left_bins_count==0 => right
    3) Else parse stop_id/name for 'LEFT'/'RIGHT' tokens (case-insensitive)
    4) Else default to right

Orientation logic (critical and consistent with existing `ZoneNavigationManager`):
- north + right => east
- north + left  => west
- south + right => west
- south + left  => east
- east + right  => south
- east + left   => north
- west + right  => north
- west + left   => south

Author: Cascade A* module
"""
from __future__ import annotations

import csv
import heapq
import os
from dataclasses import dataclass
from typing import Dict, List, Tuple, Optional, Any

# Types
ZoneId = str
Direction = str  # 'north'|'south'|'east'|'west'


@dataclass
class Edge:
    from_zone: ZoneId
    to_zone: ZoneId
    distance_m: float
    direction: Direction
    connection_id: Optional[int] = None


class ZoneGraph:
    def __init__(self):
        self.adj: Dict[ZoneId, List[Edge]] = {}

    def add_edge(self, edge: Edge):
        self.adj.setdefault(edge.from_zone, []).append(edge)

    def neighbors(self, zone: ZoneId) -> List[Edge]:
        return self.adj.get(zone, [])


# Directions and turning logic
TURN_MAP = {
    'north': {'left': 'west', 'right': 'east'},
    'south': {'left': 'east', 'right': 'west'},
    'east':  {'left': 'north', 'right': 'south'},
    'west':  {'left': 'south', 'right': 'north'},
}

# Determine required turn from current_direction to target_direction
# Returns tuple (turn_cmd: Optional[str], degrees: Optional[int])
# turn_cmd in {'PVTR','PVTL'}; degrees in {90,180} or None when no turn

def compute_turn(current_direction: Direction, target_direction: Direction) -> Tuple[Optional[str], Optional[int]]:
    cur = current_direction.lower()
    tgt = target_direction.lower()
    if cur == tgt:
        return None, None
    # 180 U-turn if opposite
    opposite = {
        'north': 'south', 'south': 'north', 'east': 'west', 'west': 'east'
    }
    if opposite.get(cur) == tgt:
        # Use right 180 as in user examples
        return 'PVTR', 180
    # figure left/right 90
    for turn, ndir in TURN_MAP[cur].items():
        if ndir == tgt:
            return ('PVTL', 90) if turn == 'left' else ('PVTR', 90)
    # Fallback
    return 'PVTR', 90


# A* (zones weighted by distance)

def heuristic(a: ZoneId, b: ZoneId) -> float:
    # Simple admissible heuristic: 0 (Dijkstra). Extend later if we have coordinates.
    return 0.0


def astar_path(graph: ZoneGraph, start: ZoneId, goal: ZoneId) -> List[ZoneId]:
    frontier: List[Tuple[float, ZoneId]] = []
    heapq.heappush(frontier, (0.0, start))
    came_from: Dict[ZoneId, Optional[ZoneId]] = {start: None}
    cost_so_far: Dict[ZoneId, float] = {start: 0.0}

    while frontier:
        _, current = heapq.heappop(frontier)
        if current == goal:
            break
        for edge in graph.neighbors(current):
            new_cost = cost_so_far[current] + edge.distance_m
            if edge.to_zone not in cost_so_far or new_cost < cost_so_far[edge.to_zone]:
                cost_so_far[edge.to_zone] = new_cost
                priority = new_cost + heuristic(edge.to_zone, goal)
                heapq.heappush(frontier, (priority, edge.to_zone))
                came_from[edge.to_zone] = current

    # Reconstruct
    if goal not in came_from:
        return []
    path: List[ZoneId] = []
    cur: Optional[ZoneId] = goal
    while cur is not None:
        path.append(cur)
        cur = came_from[cur]
    path.reverse()
    return path


# Stops handling
@dataclass
class Stop:
    connection_id: int
    name: str
    stop_id: str
    distance_from_start_m: float
    side: str  # 'left'|'right'
    side_distance_m: float
    stop_type: str  # 'left'|'right'|'center'|''
    rack_id: str = ''
    rack_distance_mm: float = 0.0
    delay_seconds: float = 0.0


def infer_side(stop_row: Dict[str, Any]) -> str:
    left_count = int(float(stop_row.get('left_bins_count', 0) or 0))
    right_count = int(float(stop_row.get('right_bins_count', 0) or 0))
    stop_id = (stop_row.get('stop_id') or '').lower()
    name = (stop_row.get('name') or '').lower()
    if left_count > 0 and right_count == 0:
        return 'left'
    if right_count > 0 and left_count == 0:
        return 'right'
    if 'left' in stop_id or 'left' in name:
        return 'left'
    if 'right' in stop_id or 'right' in name:
        return 'right'
    # default
    return 'right'


def build_graph_from_zones(zones_rows: List[Dict[str, str]], map_id: str) -> ZoneGraph:
    g = ZoneGraph()
    for r in zones_rows:
        if str(r.get('map_id')) != str(map_id):
            continue
        try:
            edge = Edge(
                from_zone=str(r['from_zone']).strip(),
                to_zone=str(r['to_zone']).strip(),
                distance_m=float(r['magnitude']),
                direction=str(r['direction']).lower().strip(),
                connection_id=int(r['id']) if r.get('id') else None,
            )
            g.add_edge(edge)
        except Exception:
            continue
    return g


def load_stops(stops_rows: List[Dict[str, str]], map_id: str) -> Dict[int, List[Stop]]:
    by_conn: Dict[int, List[Stop]] = {}
    for r in stops_rows:
        if str(r.get('map_id')) != str(map_id):
            continue
        try:
            conn_id = int(r['zone_connection_id'])
            dist_m = float(r['distance_from_start'])
            # Stop type from CSV (may be missing in legacy rows)
            stype = str(r.get('stop_type', '') or '').strip().lower()
            # Prefer explicit stop_type for side; otherwise infer
            if stype in ('left', 'right'):
                side = stype
            else:
                side = infer_side(r)
            # Robust parse for distances; treat N/A or blanks as 0
            def _to_float(val: Any) -> float:
                try:
                    return float(val)
                except Exception:
                    return 0.0
            left_d = _to_float(r.get('left_bins_distance'))
            right_d = _to_float(r.get('right_bins_distance'))
            # For center, no lateral movement
            side_dist_m = 0.0 if stype == 'center' else (left_d if side == 'left' else right_d)
            rack_id = str(r.get('rack_id') or '').strip()
            rack_distance_mm = _to_float(r.get('rack_distance_mm'))
            stop_id = str(r.get('stop_id') or '').strip()
            delay_s = _to_float(r.get('delay_seconds', 0.0))
            by_conn.setdefault(conn_id, []).append(
                Stop(
                    connection_id=conn_id,
                    name=r.get('name') or '',
                    stop_id=stop_id,
                    distance_from_start_m=dist_m,
                    side=side,
                    side_distance_m=side_dist_m,
                    stop_type=stype,
                    rack_id=rack_id,
                    rack_distance_mm=rack_distance_mm,
                    delay_seconds=delay_s,
                )
            )
        except Exception:
            continue
    # sort by distance
    for k in by_conn:
        by_conn[k].sort(key=lambda s: s.distance_from_start_m)
    return by_conn


def mm(meters: float) -> int:
    return int(round(meters * 1000))


def generate_edge_commands(
    edge: Edge,
    current_direction: Direction,
    current_offset_m: float,
    stops_on_edge: List[Stop],
    task_type: Optional[str] = None,
    vertical_speed: Optional[int] = None,
    selected_racks_by_stop: Optional[Dict[str, List[Tuple[str, float]]]] = None,
    stop_call_map: Optional[Dict[str, str]] = None,
    suppress_default_calls: bool = False,
    transit_only: bool = False,
) -> Tuple[List[Tuple[Any, ...]], Direction]:
    """
    Generate commands to traverse a single edge from current offset to end, visiting stops.
    When transit_only=True, traverse the edge without stopping at any stops (no CALLs).
    Returns (commands, new_direction)
    """
    commands: List[Tuple[Any, ...]] = []

    # Always align at the start zone of the edge for accuracy,
    # unless a turn handles it (turns always include an ALIGN).
    turn_cmd, deg = compute_turn(current_direction, edge.direction)
    if turn_cmd and deg:
        commands.append(('ALIGN', str(edge.from_zone), '0', '0'))
        commands.append((turn_cmd, deg, 'DEG'))
        current_direction = edge.direction  # orientation after the turn
    else:
        # No turn needed, but user wants ALIGN before driving
        commands.append(('ALIGN', str(edge.from_zone), '0', '0'))

    # Travel along the edge, accounting for current offset
    traveled_m = max(0.0, float(current_offset_m))
    total_m = float(edge.distance_m)

    def forward_to(target_m: float):
        nonlocal traveled_m
        delta = max(0.0, target_m - traveled_m)
        if delta > 0:
            commands.append(('F', mm(delta), 'MM'))
            traveled_m += delta

    if transit_only:
        # Final leg to end_zone: drive to end of edge only, no stop calls
        forward_to(total_m)
        return commands, current_direction

    # Visit each stop in order
    for stop in stops_on_edge:
        # Go forward to stop longitudinal position
        forward_to(stop.distance_from_start_m)
        # If center stop or side distance is 0/N/A, do nothing (no WAITIN)
        stype = (stop.stop_type or '').lower()
        if not (stype == 'center' or (stop.side_distance_m is None or stop.side_distance_m <= 0.0)):
            # Side approach and return
            if stop.side == 'left':
                commands.append(('SL', mm(stop.side_distance_m), 'MM'))
                commands.append(('SR', mm(stop.side_distance_m), 'MM'))
            else:
                commands.append(('SR', mm(stop.side_distance_m), 'MM'))
                commands.append(('SL', mm(stop.side_distance_m), 'MM'))

        # Emit delay if specified for this stop
        if stop.delay_seconds > 0:
            commands.append(('DELAY', int(stop.delay_seconds), 'SEC'))

        # Logical task callback at the stop (PICKUP/STORE/AUDIT)
        if task_type:
            tt = str(task_type).lower()
            if tt == 'picking':
                # 4-stop picking: if a stop_call_map is provided, call mapped label at that stop_id
                # and suppress any default PICKUP behavior.
                if stop_call_map is not None:
                    stop_id_val = str(getattr(stop, 'stop_id', '') or '').strip()
                    mapped = stop_call_map.get(stop_id_val) if stop_id_val else None
                    if mapped:
                        commands.append(('CALL', str(mapped).strip().upper()))
                    # When using stop_call_map we do not execute rack logic here.
                    continue
                if suppress_default_calls:
                    continue

                stop_key = getattr(stop, 'stop_id', '') or ''
                per_stop_racks: List[Tuple[str, float]] = []
                try:
                    if selected_racks_by_stop and stop_key:
                        per_stop_racks = selected_racks_by_stop.get(str(stop_key), []) or []
                except Exception:
                    per_stop_racks = []

                if per_stop_racks and vertical_speed:
                    try:
                        vs_val = int(vertical_speed)
                    except Exception:
                        vs_val = 0
                    if vs_val <= 0:
                        commands.append(('CALL', 'PICKUP'))
                    else:
                        for _, rack_mm in per_stop_racks:
                            try:
                                mm_val = int(round(float(rack_mm)))
                            except Exception:
                                try:
                                    mm_val = int(rack_mm)  # type: ignore[arg-type]
                                except Exception:
                                    mm_val = 0
                            if mm_val > 0:
                                commands.append(('VMOV', mm_val, vs_val))
                                commands.append(('CALL', 'PICKUP'))
                                commands.append(('VMOV', mm_val, vs_val))
                            else:
                                commands.append(('CALL', 'PICKUP'))
                else:
                    commands.append(('CALL', 'PICKUP'))
            elif tt in ('storing', 'store'):
                commands.append(('CALL', 'STORE'))
            elif tt in ('auditing', 'audit'):
                commands.append(('CALL', 'AUDIT'))

    # Finish remaining forward distance to end of edge
    forward_to(total_m)

    return commands, current_direction


def generate_path_commands(
    graph: ZoneGraph,
    zones_rows: List[Dict[str, str]],
    stops_by_conn: Dict[int, List[Stop]],
    zone_sequence: List[Tuple[ZoneId, ZoneId]],
    initial_direction: Direction,
    initial_offset_m: float,
    forward_speed: Optional[int] = None,
    turning_speed: Optional[int] = None,
    vertical_speed: Optional[int] = None,
    task_type: Optional[str] = None,
    zone_alignment: Optional[Dict[str, Dict[str, str]]] = None,
    selected_racks_by_stop: Optional[Dict[str, List[Tuple[str, float]]]] = None,
    drop_zone: Optional[str] = None,
    stop_call_map: Optional[Dict[str, str]] = None,
    suppress_default_calls: bool = False,
    map_id: Optional[str] = None,
    transit_only_last_leg_to_zone: Optional[str] = None,
    final_orientation: Optional[str] = None,
    skip_final_alignment: bool = False,
) -> Tuple[List[Tuple[Any, ...]], Direction]:
    # Use only zones for this map so conn_lookup is correct when multiple maps exist
    if map_id is not None:
        zones_rows = [r for r in zones_rows if str(r.get('map_id')) == str(map_id)]
    # Helper to choose ALIGN variant based on per-zone alignment settings.
    def _align_cmd(zone: ZoneId) -> Tuple[str, ...]:
        align_val = None
        try:
            if zone_alignment:
                settings = zone_alignment.get(str(zone))
                if isinstance(settings, dict):
                    align_val = settings.get("alignment")
                else:
                    align_val = settings # Fallback for old callers
        except Exception:
            align_val = None
        
        # Treat anything starting with 'y'/'Y' as Yes => last arg '1', else '0'
        last_param = '1' if align_val and str(align_val).strip().lower().startswith('y') else '0'
        return ('ALIGN', str(zone), '0', last_param)
    # map connection by (from,to) to edge
    conn_lookup: Dict[Tuple[str, str], Edge] = {}
    for r in zones_rows:
        try:
            edge = Edge(
                from_zone=str(r['from_zone']).strip(),
                to_zone=str(r['to_zone']).strip(),
                distance_m=float(r['magnitude']),
                direction=str(r['direction']).lower().strip(),
                connection_id=int(r['id']) if r.get('id') else None,
            )
            conn_lookup[(edge.from_zone, edge.to_zone)] = edge
        except Exception:
            continue

    cmds: List[Tuple[Any, ...]] = []
    cur_dir = initial_direction
    offset_m_for_first_edge = initial_offset_m

    last_arrival_zone: Optional[str] = None
    for i, (fz, tz) in enumerate(zone_sequence):
        is_last_leg = i == len(zone_sequence) - 1
        # Final leg to end_zone is transit-only: no stop calls (avoids re-emitting PICKUP/CHECK/DROP)
        transit_only = bool(
            is_last_leg
            and transit_only_last_leg_to_zone is not None
            and str(tz) == str(transit_only_last_leg_to_zone)
        )

        edge = conn_lookup.get((str(fz), str(tz)))
        
        # ── VELMODE CHECK ──────────────────────────────────────────────────
        vel_enabled = False
        try:
            if zone_alignment:
                settings = zone_alignment.get(str(fz))
                if isinstance(settings, dict):
                    vel_val = settings.get("velmode", "")
                    if str(vel_val).strip().lower().startswith('y'):
                        vel_enabled = True
        except Exception:
            pass

        if i == 0 and initial_offset_m <= 0.0 and not vel_enabled:
            try:
                cmds.append(_align_cmd(fz))
            except Exception:
                pass

        if vel_enabled:
            # ── Helper: process a SINGLE edge hop in velmode ──────────────
            def _vel_hop(hop_edge, hop_fz, hop_tz, cur_direction):
                """Emit turn (no ALIGN) + VELMODE + stop commands for one edge hop."""
                hop_cmds = []
                # Turn before entering this edge direction — bare turn, NO ALIGN
                turn_cmd, deg = compute_turn(cur_direction, hop_edge.direction)
                if turn_cmd and deg:
                    hop_cmds.append((turn_cmd, deg, 'DEG'))
                cur_direction = hop_edge.direction

                # Emit VELMODE for the target zone of this hop
                hop_cmds.append(('VELMODE', str(hop_tz)))

                # Process any stops on this edge
                stops = stops_by_conn.get(hop_edge.connection_id or -1, [])
                for stop in stops:
                    stype = (stop.stop_type or '').lower()
                    if not (stype == 'center' or (stop.side_distance_m is None or stop.side_distance_m <= 0.0)):
                        if stop.side == 'left':
                            hop_cmds.append(('SL', mm(stop.side_distance_m), 'MM'))
                            hop_cmds.append(('SR', mm(stop.side_distance_m), 'MM'))
                        else:
                            hop_cmds.append(('SR', mm(stop.side_distance_m), 'MM'))
                            hop_cmds.append(('SL', mm(stop.side_distance_m), 'MM'))

                    if task_type and not transit_only:
                        tt = str(task_type).lower()
                        if tt == 'picking':
                            if stop_call_map is not None:
                                s_id = str(getattr(stop, 'stop_id', '') or '').strip()
                                m_label = stop_call_map.get(s_id) if s_id else None
                                if m_label:
                                    hop_cmds.append(('CALL', str(m_label).strip().upper()))
                            elif not suppress_default_calls:
                                hop_cmds.append(('CALL', 'PICKUP'))
                        elif tt in ('storing', 'store') and not suppress_default_calls:
                            hop_cmds.append(('CALL', 'STORE'))
                        elif tt in ('auditing', 'audit') and not suppress_default_calls:
                            hop_cmds.append(('CALL', 'AUDIT'))

                return hop_cmds, cur_direction
            # ── End helper ────────────────────────────────────────────────

            # Determine if we should skip the very first turn of the entire path
            is_first_ever_hop = (i == 0)

            if edge:
                # Direct edge exists — single hop
                hop_cmds, cur_dir = _vel_hop(edge, fz, tz, cur_dir)
                cmds.extend(hop_cmds)
            else:
                # No direct edge — use A* to find intermediate path
                path = astar_path(graph, str(fz), str(tz))
                if path and len(path) >= 2:
                    sub_pairs = list(zip(path[:-1], path[1:]))
                    for j, (sf, st) in enumerate(sub_pairs):
                        sub_edge = conn_lookup.get((sf, st))
                        if not sub_edge:
                            continue
                        # Check velmode for this intermediate zone
                        sub_vel = False
                        try:
                            if zone_alignment:
                                sub_settings = zone_alignment.get(str(sf))
                                if isinstance(sub_settings, dict):
                                    sub_vel_val = sub_settings.get("velmode", "")
                                    if str(sub_vel_val).strip().lower().startswith('y'):
                                        sub_vel = True
                        except Exception:
                            pass

                        if sub_vel:
                            hop_cmds, cur_dir = _vel_hop(sub_edge, sf, st, cur_dir)
                            cmds.extend(hop_cmds)
                        else:
                            # Non-velmode zone — use standard ALIGN + F
                            stops = stops_by_conn.get(sub_edge.connection_id or -1, [])
                            seg_cmds, cur_dir = generate_edge_commands(
                                sub_edge, cur_dir,
                                offset_m_for_first_edge if (i == 0 and j == 0) else 0.0,
                                stops,
                                task_type=task_type,
                                vertical_speed=vertical_speed,
                                selected_racks_by_stop=selected_racks_by_stop,
                                stop_call_map=stop_call_map,
                                suppress_default_calls=suppress_default_calls,
                                transit_only=transit_only,
                            )
                            cmds.extend(seg_cmds)
                        last_arrival_zone = st
                else:
                    # A* failed, skip
                    offset_m_for_first_edge = 0.0
                    continue

            # Check if NEXT leg is also velmode. If not, ALIGN at tz.
            next_is_vel = False
            if i < len(zone_sequence) - 1:
                nfz, ntz = zone_sequence[i+1]
                try:
                    if zone_alignment:
                        n_settings = zone_alignment.get(str(nfz))
                        if isinstance(n_settings, dict):
                            n_vel_val = n_settings.get("velmode", "")
                            if str(n_vel_val).strip().lower().startswith('y'):
                                next_is_vel = True
                except Exception:
                    pass
            
            if not next_is_vel and i < len(zone_sequence) - 1:
                cmds.append(_align_cmd(tz))

            offset_m_for_first_edge = 0.0
            last_arrival_zone = str(tz)
            continue
        # ───────────────────────────────────────────────────────────────────

        if not edge:
            # try to compute A* between zones and expand
            path = astar_path(graph, str(fz), str(tz))
            if not path or len(path) < 2:
                # cannot move, skip
                continue
            # turn path into pair edges
            sub_pairs = list(zip(path[:-1], path[1:]))
            for j, (sf, st) in enumerate(sub_pairs):
                sub_edge = conn_lookup.get((sf, st))
                if not sub_edge:
                    continue
                stops = stops_by_conn.get(sub_edge.connection_id or -1, [])
                seg_cmds, cur_dir = generate_edge_commands(
                    sub_edge,
                    cur_dir,
                    offset_m_for_first_edge if (i == 0 and j == 0) else 0.0,
                    stops,
                    task_type=task_type,
                    vertical_speed=vertical_speed,
                    selected_racks_by_stop=selected_racks_by_stop,
                    stop_call_map=stop_call_map,
                    suppress_default_calls=suppress_default_calls,
                    transit_only=transit_only,
                )
                cmds.extend(seg_cmds)
                last_arrival_zone = sub_edge.to_zone
                try:
                    is_last_overall_leg = is_last_leg and (j == len(sub_pairs) - 1)
                    if not is_last_overall_leg:
                        cmds.append(_align_cmd(sub_edge.to_zone))
                except Exception:
                    pass
            offset_m_for_first_edge = 0.0
        else:
            stops = stops_by_conn.get(edge.connection_id or -1, [])
            seg_cmds, cur_dir = generate_edge_commands(
                edge,
                cur_dir,
                offset_m_for_first_edge if i == 0 else 0.0,
                stops,
                task_type=task_type,
                vertical_speed=vertical_speed,
                selected_racks_by_stop=selected_racks_by_stop,
                stop_call_map=stop_call_map,
                suppress_default_calls=suppress_default_calls,
                transit_only=transit_only,
            )
            cmds.extend(seg_cmds)
            offset_m_for_first_edge = 0.0
            last_arrival_zone = edge.to_zone
            try:
                if i < len(zone_sequence) - 1:
                    cmds.append(_align_cmd(edge.to_zone))
                # For picking tasks with drop_zone, add ALIGN then CALL,DROP when arriving at drop zone
                # (skip when using custom stop_call_map / suppress_default_calls)
                if (
                    task_type and str(task_type).lower() == 'picking' and drop_zone
                    and not suppress_default_calls
                    and stop_call_map is None
                ):
                    if str(edge.to_zone) == str(drop_zone):
                        # Ensure ALIGN is added before DROP if not already
                        if i >= len(zone_sequence) - 1:  # Last edge - need to add ALIGN first
                            cmds.append(_align_cmd(edge.to_zone))
                        cmds.append(('CALL', 'DROP'))
            except Exception:
                pass

    # Append final ALIGN at the last arrival zone, if available
    # Skip for picking tasks with drop_zone - ALIGN was already added before DROP
    # Skip when the last zone has velmode enabled
    if last_arrival_zone is not None and not skip_final_alignment:
        try:
            # Check if last zone has velmode enabled — if so, skip ALIGN
            last_zone_vel = False
            try:
                if zone_alignment:
                    lza_settings = zone_alignment.get(str(last_arrival_zone))
                    if isinstance(lza_settings, dict):
                        lza_vel_val = lza_settings.get("velmode", "")
                        if str(lza_vel_val).strip().lower().startswith('y'):
                            last_zone_vel = True
            except Exception:
                pass

            if last_zone_vel:
                pass  # No ALIGN for velmode zones
            elif (
                task_type and str(task_type).lower() == 'picking'
                and drop_zone
                and not suppress_default_calls
                and stop_call_map is None
            ):
                pass
            else:
                cmds.append(_align_cmd(last_arrival_zone))
            
            # For picking tasks without drop_zone, add legacy DROP at end
            # (skip when using custom stop_call_map / suppress_default_calls)
            if (
                task_type and str(task_type).lower() == 'picking'
                and not drop_zone
                and not suppress_default_calls
                and stop_call_map is None
            ):
                cmds.append(('CALL', 'DROP'))
        except Exception:
            pass

    # Return to final_orientation if requested (usually initial_direction at the very end of a task)
    if final_orientation and final_orientation.lower() in ('north', 'south', 'east', 'west'):
        try:
            turn_cmd, deg = compute_turn(cur_dir, final_orientation)
            if turn_cmd and deg:
                cmds.append((turn_cmd, deg, 'DEG'))
                cur_dir = final_orientation
        except Exception:
            pass

    # Canonicalize and de-duplicate ALIGN/VELMODE commands.
    # For any consecutive ALIGNs or VELMODEs targeting the same zone, keep only one.
    cleaned_cmds: List[Tuple[Any, ...]] = []
    for c in cmds:
        try:
            if not isinstance(c, (tuple, list)) or len(c) == 0:
                cleaned_cmds.append(c)
                continue

            op = str(c[0]).upper()
            if op not in ('ALIGN', 'VELMODE'):
                cleaned_cmds.append(c)
                continue

            # Determine zone id from the command (second field if present)
            zone_val = c[1] if len(c) > 1 else ''
            
            if op == 'ALIGN':
                canonical = _align_cmd(zone_val)
                # If _align_cmd returned VELMODE, swap the op
                if str(canonical[0]).upper() == 'VELMODE':
                    op = 'VELMODE'
            else:
                 canonical = ('VELMODE', str(zone_val))

            # If the previous cleaned command is also ALIGN or VELMODE for the same zone,
            # replace it with the new one instead of appending a second.
            if cleaned_cmds:
                last = cleaned_cmds[-1]
                try:
                    last_op = str(last[0]).upper()
                    if (
                        isinstance(last, (tuple, list)) and len(last) > 1
                        and last_op in ('ALIGN', 'VELMODE')
                        and str(last[1]) == str(zone_val)
                    ):
                        cleaned_cmds[-1] = canonical
                        continue
                except Exception:
                    # If anything goes wrong, just fall back to appending.
                    pass

            cleaned_cmds.append(canonical)
        except Exception:
            # On any unexpected issue, keep the original command.
            cleaned_cmds.append(c)
    cmds = cleaned_cmds
    # Augment commands with speeds where requested
    aug_cmds: List[Tuple[Any, ...]] = []
    for c in cmds:
        try:
            if not isinstance(c, (tuple, list)) or len(c) < 3:
                aug_cmds.append(c)
                continue
            op = str(c[0]).upper()
            if op == 'F' and forward_speed is not None:
                aug_cmds.append((c[0], c[1], c[2], int(forward_speed)))
            elif op in ('PVTR', 'PVTL') and turning_speed is not None:
                aug_cmds.append((c[0], c[1], c[2], int(turning_speed)))
            elif op in ('SR', 'SL') and turning_speed is not None:
                aug_cmds.append((c[0], c[1], c[2], int(turning_speed)))
            else:
                aug_cmds.append(c)
        except Exception:
            aug_cmds.append(c)
    return aug_cmds, cur_dir


def _load_label_logic_rows(device_id: str, suffix: str) -> List[List[str]]:
    """Load label logic from data/device_logs/{device_id}_{suffix}.csv. Returns list of row lists."""
    out: List[List[str]] = []
    if not device_id:
        return out
    _wms = os.environ.get("WMS_DATA_DIR", "").strip()
    _base = _wms if _wms else os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
    path = os.path.join(_base, "device_logs", f"{device_id}_{suffix}")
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


def serialize_commands_to_csv_rows(
    cmds: List[Tuple[Any, ...]],
    device_id: Optional[str] = None,
    task_type: Optional[str] = None,
    use_four_stops: bool = False,
) -> List[List[str]]:
    rows: List[List[str]] = [["command", "value", "unit"]]
    # Ensure first command row is HOMING,ALL as requested
    rows.append(["HOMING", "ALL"])
    for item in cmds:
        try:
            if isinstance(item, (list, tuple)):
                rows.append([str(x) for x in item])
            else:
                rows.append([str(item)])
        except Exception:
            rows.append([str(item)])
    
    # Add blank line and LABEL sections at the end
    rows.append([])  # Blank line

    tt = str(task_type).lower() if task_type else ""

    if tt == 'charging':
        rows.append(["LABEL", "CHARGING"])
        if device_id:
            for r in _load_label_logic_rows(device_id, "CHARGING_logic.csv"):
                rows.append(r)
        rows.append(["RETURN"])
        rows.append([])
        rows.append(["LABEL", "END"])
        if device_id:
            for r in _load_label_logic_rows(device_id, "END_Logic.csv"):
                rows.append(r)
        rows.append(["RETURN"])
        return rows

    if use_four_stops:
        # Picking with 4 stops: PICKUP -> CHECK -> DROP -> END (each with device logic CSV)
        for label_name, csv_suffix in [
            ("PICKUP", "PICKUP_logic.csv"),
            ("CHECK", "CHECK_logic.csv"),
            ("DROP", "DROP_logic.csv"),
            ("END", "END_logic.csv"),
        ]:
            rows.append(["LABEL", label_name])
            if device_id:
                for r in _load_label_logic_rows(device_id, csv_suffix):
                    rows.append(r)
            rows.append(["RETURN"])
            rows.append([])
        return rows

    rows.append(["LABEL", "PICKUP"])
    if device_id:
        for r in _load_label_logic_rows(device_id, "PICKUP_logic.csv"):
            rows.append(r)
    rows.append(["RETURN"])
    rows.append([])  # Blank line
    rows.append(["LABEL", "DROP"])
    if device_id:
        for r in _load_label_logic_rows(device_id, "DROP_logic.csv"):
            rows.append(r)
    rows.append(["RETURN"])
    return rows


def write_commands_csv(path: str, rows: List[List[str]]):
    with open(path, 'w', newline='') as f:
        writer = csv.writer(f)
        writer.writerows(rows)