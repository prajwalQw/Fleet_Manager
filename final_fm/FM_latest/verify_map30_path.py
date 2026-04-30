import os
import sys
import csv
from pathlib import Path

# Add the project root to sys.path
sys.path.append(os.getcwd())

from robot_navigation.astar_planner import load_zones, load_stops, generate_path_commands

def verify_path():
    data_dir = Path("data")
    zones_file = data_dir / "zones.csv"
    stops_file = data_dir / "stops.csv"
    
    map_id = "30"
    
    # Load data
    with open(zones_file, "r", encoding="utf-8") as f:
        zones_rows = list(csv.DictReader(f))
    with open(stops_file, "r", encoding="utf-8") as f:
        stops_rows = list(csv.DictReader(f))
        
    zones = load_zones(zones_rows, map_id)
    stops_by_conn = load_stops(stops_rows, map_id)
    
    # Define the sequence of stops (TASK0013)
    # p2 (8->9, conn 144), c (11->12, conn 148), d (14->15, conn 151), e (16->1, conn 153)
    selected_stops = ["p2", "c", "d", "e"]
    
    # zone_alignment map
    zone_alignment = {
        "1": {"alignment": "No", "velmode": "Yes"},
        "12": {"alignment": "No", "velmode": "Yes"},
        "14": {"alignment": "No", "velmode": "Yes"},
        "15": {"alignment": "Yes", "velmode": "No"},
        "16": {"alignment": "No", "velmode": "No"},
        # ... add others if needed
    }
    
    # stop_call_map
    stop_call_map = {
        "p2": "PICKUP",
        "c": "CHECK",
        "d": "DROP",
        "e": "END"
    }
    
    zone_sequence = ["1", "2", "3", "4", "5", "6", "8", "9", "8", "10", "11", "12", "13", "14", "15", "16", "1"]
    
    print("\n[VERIFICATION] Generating path commands for Map 30 zone sequence...")
    print(f"Sequence: {zone_sequence}")
    
    cmds, heading = generate_path_commands(
        zones=zones,
        zone_sequence=zone_sequence,
        stops_by_connection=stops_by_conn,
        zone_alignment_settings=zone_alignment,
        initial_heading=0.0,
        selected_stop_ids=selected_stops,
        stop_call_map=stop_call_map
    )
    
    found_delay = False
    found_shortcut = False
    
    print("\n--- Generated Commands ---")
    for i, cmd in enumerate(cmds):
        print(f"{i+1}: {cmd}")
        if cmd[0] == "DELAY" and cmd[1] == 5:
            found_delay = True
            # Check if it happened before CALL, DROP
            if i + 1 < len(cmds) and cmds[i+1] == ("CALL", "DROP"):
                print(">>> SUCCESS: Found 5s delay just before CALL, DROP!")
        
        if cmd == ("VELMODE", "15"):
             # After 14, it should go to 15
             print(">>> INFO: Robot is moving to Zone 15 after Zone 14.")
             found_shortcut = True

    if not found_delay:
        print(">>> FAILURE: Could not find 5-second delay.")
    if not found_shortcut:
        print(">>> FAILURE: Shortcut via Zone 15 was not detected in commands.")
    
    if found_delay and found_shortcut:
        print("\n[VERIFICATION RESULT] ALL PASSED!")
    else:
        print("\n[VERIFICATION RESULT] FAILED!")

if __name__ == "__main__":
    verify_path()
