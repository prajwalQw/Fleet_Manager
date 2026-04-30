import sys
import os

# Add relevant directories to path
sys.path.append(r'c:\Users\nagra\Desktop\Fleet\final_fm\FM_latest')
sys.path.append(r'c:\Users\nagra\Desktop\Fleet\final_fm\FM_latest\robot_navigation')

from robot_navigation.astar_planner import generate_path_commands, ZoneGraph, Edge

def test_velmode_with_turn():
    # Setup mock data
    zones_rows = [
        {'id': '1', 'from_zone': '1', 'to_zone': '2', 'magnitude': '5.0', 'direction': 'north', 'map_id': 'map1'},
        {'id': '2', 'from_zone': '2', 'to_zone': '3', 'magnitude': '5.0', 'direction': 'east', 'map_id': 'map1'}, # Turn at zone 2
    ]
    
    zone_alignment = {
        '1': {'alignment': 'yes', 'velmode': 'yes'},
        '2': {'alignment': 'yes', 'velmode': 'yes'},
        '3': {'alignment': 'yes', 'velmode': 'no'},
    }
    
    # Zone sequence: 1 -> 2 -> 3
    zone_sequence = [('1', '2'), ('2', '3')]
    
    # Graph doesn't strictly matter if edge lookup works, but let's provide something basic
    graph = ZoneGraph()
    graph.add_edge(Edge('1', '2', 5.0, 'north', 1))
    graph.add_edge(Edge('2', '3', 5.0, 'east', 2))
    
    stops_by_conn = {}
    
    cmds, final_dir = generate_path_commands(
        graph=graph,
        zones_rows=zones_rows,
        stops_by_conn=stops_by_conn,
        zone_sequence=zone_sequence,
        initial_direction='north',
        initial_offset_m=0.0,
        map_id='map1',
        zone_alignment=zone_alignment,
        forward_speed=1000,
        turning_speed=1000
    )
    
    print("Generated Commands (Final):")
    for c in cmds:
        print(c)
    
    return cmds, final_dir

if __name__ == "__main__":
    try:
        cmds, final_dir = test_velmode_with_turn()
        
        # Expectations:
        # 1. VELMODE, 1 or VELMODE, 2
        # 2. PVTR, 90
        # 3. VELMODE, 3 or ALIGN, 3
        # 4. PVTL, 90 (to return to north)
        
        op_list = [str(c[0]).upper() for c in cmds]
        print(f"\nOperation list: {op_list}")
        
        assert 'PVTR' in op_list or 'PVTL' in op_list, "Turn command missing!"
        
        velmode_targets = [str(c[1]) for c in cmds if str(c[0]).upper() == 'VELMODE']
        print(f"Velmode targets: {velmode_targets}")
        
        # Check if ALIGN for zone 3 is present
        align_3 = any(str(c[0]).upper() == 'ALIGN' and str(c[1]) == '3' for c in cmds)
        assert align_3, "ALIGN for zone 3 is missing!"
        
        # Final direction should be 'north'
        assert final_dir == 'north', f"Final direction should be north, got {final_dir}"
        
        # Last command should be the turn back to north
        last_op = str(cmds[-1][0]).upper()
        assert last_op in ('PVTR', 'PVTL'), f"Last command should be a turn, got {last_op}"
        
        print("\nTest passed!")
    except Exception as e:
        print(f"\nTest failed: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    try:
        test_velmode_with_turn()
    except Exception as e:
        pass
