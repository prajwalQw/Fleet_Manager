
import sys
import os

# Add the project directory to sys.path
sys.path.append(r'C:\Users\nagra\Desktop\Fleet\final_fm\FM_latest')

from robot_navigation.astar_planner import generate_path_commands, build_graph_from_zones
from services.path_planner_service import _read_csv, ZONES_CSV, STOPS_CSV

def test_path():
    map_id = '30'
    zones_rows = _read_csv(ZONES_CSV)
    graph = build_graph_from_zones(zones_rows, map_id)
    zone_sequence = [('14', '15'), ('15', '16')]
    initial_direction = 'east'
    
    zone_alignment = {
        '14': {'velmode': 'y', 'alignment': 'n'},
        '15': {'velmode': 'y', 'alignment': 'n'}
    }
    
    cmds, final_dir = generate_path_commands(
        graph=graph,
        zones_rows=zones_rows,
        stops_by_conn={},
        zone_sequence=zone_sequence,
        initial_direction=initial_direction,
        initial_offset_m=0.0,
        map_id=map_id,
        final_orientation='east',
        zone_alignment=zone_alignment
    )
    
    print("Generated Commands:")
    for c in cmds:
        print(c)
    print(f"Final Direction: {final_dir}")

if __name__ == "__main__":
    test_path()
