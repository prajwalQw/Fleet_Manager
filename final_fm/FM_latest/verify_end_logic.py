import os
import sys
import csv
from pathlib import Path

# Add project root to sys.path
sys.path.append(os.getcwd())

from robot_navigation.astar_planner import load_stops, generate_path_commands, build_graph_from_zones

def verify_end_logic():
    data_dir = Path("data")
    zones_file = data_dir / "zones.csv"
    stops_file = data_dir / "stops.csv"
    
    map_id = "30"
    
    # Load data
    with open(zones_file, "r", encoding="utf-8") as f:
        zones_rows = list(csv.DictReader(f))
    with open(stops_file, "r", encoding="utf-8") as f:
        stops_rows = list(csv.DictReader(f))
        
    graph = build_graph_from_zones(zones_rows, map_id)
    # Filter stops rows first to simulate generate_leg_commands behavior
    stops_rows_filtered = [r for r in stops_rows if str(r.get('stop_id')) == 'e' and str(r.get('map_id')) == map_id]
    stops_by_conn = load_stops(stops_rows_filtered, map_id)
    
    # Sequence ending at zone 12
    zone_sequence = [("13", "14"), ("14", "15"), ("15", "16"), ("16", "1"), ("1", "12")]
    
    zone_alignment = {
        "12": {"alignment": "No", "velmode": "Yes"}
    }
    
    print("\n[VERIFICATION] Verifying end-of-path logic (no turn/align)...")
    
    cmds, final_heading = generate_path_commands(
        graph=graph,
        zones_rows=zones_rows,
        stops_by_conn=stops_by_conn,
        zone_sequence=zone_sequence,
        initial_direction="south", 
        initial_offset_m=0.0,
        task_type="picking",
        zone_alignment=zone_alignment,
        skip_final_alignment=True,
        final_orientation=None
    )
    
    last_cmds = cmds[-3:]
    print("\nLast 3 commands:")
    for c in last_cmds:
        print(c)
        
    has_final_turn_or_align = False
    if cmds[-1][0] in ('ALIGN', 'PVTR', 'PVTL'):
        print(">>> FAILURE: Found ALIGN or TURN at the end of command list.")
        has_final_turn_or_align = True
    else:
        print(">>> SUCCESS: No ALIGN or TURN at the end.")

    if not has_final_turn_or_align:
         print("\n[VERIFICATION RESULT] End-of-path logic verified! PASSED!")
    else:
         print("\n[VERIFICATION RESULT] FAILED!")

if __name__ == "__main__":
    verify_end_logic()
