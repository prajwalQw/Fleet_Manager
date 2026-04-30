import sys
import csv
import json
import queue
import threading
import time
import socket
import select
from datetime import datetime
from pathlib import Path

# Modbus for ADAM-6060
try:
    from pymodbus.client.sync import ModbusTcpClient
except ImportError:
    try:
        from pymodbus.client import ModbusTcpClient
    except ImportError:
        print("[CRITICAL] pymodbus not found. Please install it: pip install pymodbus")
        sys.exit(1)

# ==========================================================
# FLEET MANAGER COMMUNICATION MODULE (ADAM-6060 ONLY)
# ==========================================================
# COMMUNICATION METHOD: ADAM-6060 Modbus only (NO TCP fallback)
#
# HEARTBEAT MONITORING: DI4 signal on dispatcher units
#    - Monitored every 1 second via heartbeat_monitor()
#    - Tracks heartbeat count, missed count, and time since last heartbeat
#    - Detects if dispatcher has stalled (no heartbeat for >5 seconds)
#    - Auto-reconnects with exponential backoff (1s, 2s, 4s, ... max 30s)
#
# PAINTING COMMANDS:
#    - CHECK_PAINTING: Set DO0=1, wait for DI0=1 → auto-respond PAINTING_IDLE (no timeout, DO0 left high)
#    - AT_PAINTING: Set DO1=1, wait for DI1=1 → respond AT_PAINTING_OK, set DO2=1, clear DO0/DO1 (no timeout)
#    - TYRE_PICKEDUP: Set DO2=0 → respond TYRE_PICKEDUP_OK
#
# ==========================================================

# ==========================================================
# CONFIGURATION (Loaded from software_config.csv)
# ==========================================================
from path_utils import fm_data_dir

DATA_DIR = fm_data_dir()
ROBOT_LOG_DIR = DATA_DIR / "device_logs"
DISPATCHER_PRINTING_DIR = DATA_DIR / "dispatcher_printing_logs"

GLOBAL_MAP_ID = "27"

# ADAM-6060 Configuration
ADAM_UNITS = {}  # Loaded from config: unit_id -> {ip, port, unit_id, type}

IP_MAPPING = {}
DISPATCHER_TASK_CONFIG = {}
NODE_TO_UNIT = {}

# Socket Server Configuration
SERVER_PORT = 65430
socket_clients = {}  # IP -> socket
socket_lock = threading.Lock()

# Simulation Mode: if True, will bypass blocking hardware waits
SIMULATION_MODE = False 
SIMULATION_TIMEOUT = 5.0 # Seconds to wait before auto-advancing in simulation

# Message Constants (Defaults)
TYRE_READY_MSG = "TYRE_READY"
TYRE_READY_ALT = "TYRE READY"
TYRE_RELEASE_OK = "TYRE_RELEASE_OK"
RELEASE_TYRE_OK = "RELEASE_TYRE_OK"
PICK_TYRE_OK = "PICK_TYRE_OK"
TYRE_PICKUP_OK = "TYRE_PICKUP_OK"
PAINTING_IDLE = "PAINTING_IDLE"
PAINTING_BUSY = "PAINTING_BUSY"

TO_UNIT_TYRE_RELEASE = "TYRE_RELEASE"
TO_UNIT_LOCATION_STATUS = "LOCATION_STATUS"
TO_UNIT_PICK_TYRE = "PICK_TYRE"


def load_software_config():
    global GLOBAL_MAP_ID, IP_MAPPING, DISPATCHER_TASK_CONFIG, NODE_TO_UNIT
    global TYRE_READY_MSG, TYRE_READY_ALT, TYRE_RELEASE_OK, RELEASE_TYRE_OK
    global PICK_TYRE_OK, TYRE_PICKUP_OK, PAINTING_IDLE, PAINTING_BUSY
    global TO_UNIT_TYRE_RELEASE, TO_UNIT_LOCATION_STATUS, TO_UNIT_PICK_TYRE
    global ADAM_UNITS

    # Fallback defaults if CSV missing
    IP_MAPPING.update({
        "192.168.1.23": "disp1", "192.168.1.20": "disp2", "192.168.1.19": "disp3", "192.168.1.11": "print1",
    })
    DISPATCHER_TASK_CONFIG.update({
        "disp1": {"pickup": "p1", "check": "c", "drop": "d", "end_stop": "e", "end_zone": "4"},
        "disp2": {"pickup": "p2", "check": "c", "drop": "d", "end_stop": "e", "end_zone": "4"},
        "disp3": {"pickup": "p3", "check": "c", "drop": "d", "end_stop": "e", "end_zone": "4"},
    })

    config_path = DATA_DIR.parent / "software_config.csv"
    if not config_path.exists():
        # Fallback 1: software_config.csv in FM_latest folder (dev)
        config_path = DATA_DIR.parent / "software_config.csv"

    if not config_path.exists():
        if getattr(sys, 'frozen', False):
            config_path = Path(sys.executable).parent / "software_config.csv"
        else:
            config_path = Path(__file__).resolve().parent / "software_config.csv"

    if not config_path.exists():
        config_path = Path(__file__).resolve().parent.parent / "software_config.csv"
            config_path = Path(__file__).resolve().parent.parent / "softwate_config.csv"

    if not config_path.exists():
        print(f"[CONFIG] software_config.csv / softwate_config.csv not found, using defaults.")
    else:
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                new_ips = {}
                new_dispatch = {}
                adam_config = {}
                for row in reader:
                    sec = row.get('section', '').strip().lower()
                    key = row.get('key', '').strip()
                    val = row.get('value', '').strip()
                    if not key: continue

                    if sec == 'server':
                        if key == 'map_id':
                            GLOBAL_MAP_ID = val
                        elif key == 'port':
                            try: SERVER_PORT = int(val)
                            except: pass
                    elif sec == 'ip_mapping':
                        new_ips[key] = val
                    elif sec == 'dispatcher_config':
                        parts = key.split('_', 1)
                        if len(parts) == 2:
                            uid, field = parts
                            if uid not in new_dispatch: new_dispatch[uid] = {}
                            new_dispatch[uid][field] = val
                    elif sec == 'external_messages':
                        if key == 'from_unit_tyre_ready':
                            TYRE_READY_MSG = val
                        elif key == 'from_unit_tyre_ready_alt':
                            TYRE_READY_ALT = val
                        elif key == 'from_unit_tyre_release_ok':
                            TYRE_RELEASE_OK = val
                        elif key == 'from_unit_tyre_release_ok_alt':
                            RELEASE_TYRE_OK = val
                        elif key == 'from_unit_pick_tyre_ok':
                            PICK_TYRE_OK = val
                        elif key == 'from_unit_pick_tyre_ok_alt':
                            TYRE_PICKUP_OK = val
                        elif key == 'from_unit_painting_idle':
                            PAINTING_IDLE = val
                        elif key == 'from_unit_painting_busy':
                            PAINTING_BUSY = val
                        elif key == 'to_unit_tyre_release':
                            TO_UNIT_TYRE_RELEASE = val
                        elif key == 'to_unit_location_status':
                            TO_UNIT_LOCATION_STATUS = val
                        elif key == 'to_unit_pick_tyre':
                            TO_UNIT_PICK_TYRE = val
                    elif sec == 'adam_units':
                        parts = val.split(':')
                        if len(parts) >= 4:
                            adam_config[key] = {
                                'ip': parts[0],
                                'port': int(parts[1]),
                                'unit_id': int(parts[2]),
                                'type': parts[3]
                            }

                if new_ips: IP_MAPPING = new_ips
                if new_dispatch: DISPATCHER_TASK_CONFIG = new_dispatch
                if adam_config: ADAM_UNITS = adam_config
            print(f"[CONFIG] Loaded configuration from {config_path}")
        except Exception as e:
            print(f"[CONFIG] Error: {e}")

    NODE_TO_UNIT.clear()
    # Resolve the painting unit directly from ADAM_UNITS (type='painting')
    # This works regardless of whether IP_MAPPING is populated
    painting_unit = next((uid for uid, cfg in ADAM_UNITS.items() if cfg['type'] == 'painting'), None)
    for uid, conf in DISPATCHER_TASK_CONFIG.items():
        for f in ["pickup", "check", "drop", "end_stop"]:
            sid = conf.get(f)
            if sid:
                is_print_node = f in ["check", "drop", "end_stop"]
                if is_print_node:
                    NODE_TO_UNIT[sid] = painting_unit or uid
                else:
                    NODE_TO_UNIT[sid] = uid
    print(f"[CONFIG] NODE_TO_UNIT resolved: {NODE_TO_UNIT}")


load_software_config()

running = True
last_status = {}
work_queue = queue.Queue()

# ADAM-6060 connections and states
adam_clients = {}
next_retry_times = {} # Track when it's safe to retry each unit
adam_states = {}
adam_lock = threading.Lock()

# Heartbeat and connection tracking
heartbeat_states = {}
connection_retry_counts = {}
connection_status = {}

# Dispatcher and Painting state tracking
dispatcher_states = {}
painting_states = {}  # Track painting handshake states


# ==========================================================
# TCP SOCKET SERVER (For software dispatchers)
# ==========================================================
def send_socket_command(unit_id, command):
    """Send a command to a unit via its connected socket"""
    target_ip = None
    # Find IP for unit_id
    for ip, uid in IP_MAPPING.items():
        if uid == unit_id:
            target_ip = ip
            break
    
    if not target_ip:
        # Check ADAM_UNITS for IP as well
        if unit_id in ADAM_UNITS:
            target_ip = ADAM_UNITS[unit_id]['ip']

    if target_ip:
        with socket_lock:
            client_sock = socket_clients.get(target_ip)
            if client_sock:
                try:
                    client_sock.sendall((command + "\n").encode())
                    print(f"[TCP SERVER] Sent {command} to {unit_id} ({target_ip})")
                    return True
                except Exception as e:
                    print(f"[TCP SERVER] Error sending to {target_ip}: {e}")
                    # Remove broken socket
                    try: client_sock.close()
                    except: pass
                    if target_ip in socket_clients:
                        del socket_clients[target_ip]
    return False

def start_tcp_server():
    """Run TCP server to listen for software dispatcher connections"""
    server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        server_sock.bind(('0.0.0.0', SERVER_PORT))
        server_sock.listen(5)
        server_sock.setblocking(False)
        print(f"[TCP SERVER] Listening on port {SERVER_PORT}...")
    except Exception as e:
        print(f"[TCP SERVER] Failed to start: {e}")
        return

    while running:
        try:
            readable, _, _ = select.select([server_sock] + list(socket_clients.values()), [], [], 0.5)
            for s in readable:
                if s is server_sock:
                    client_conn, client_addr = server_sock.accept()
                    client_ip = client_addr[0]
                    print(f"[TCP SERVER] New connection from {client_ip}")
                    client_conn.setblocking(False)
                    with socket_lock:
                        # Close old socket if exists
                        if client_ip in socket_clients:
                            try: socket_clients[client_ip].close()
                            except: pass
                        socket_clients[client_ip] = client_conn
                else:
                    # Message from a client
                    try:
                        data = s.recv(1024)
                        if data:
                            msg = data.decode().strip().upper()
                            # Find which unit this is
                            client_ip = s.getpeername()[0]
                            unit_id = IP_MAPPING.get(client_ip, client_ip)
                            print(f"[TCP SERVER] Received '{msg}' from {unit_id} ({client_ip})")
                            
                            # Process messages like TYRE_READY
                            if msg in [TYRE_READY_MSG, TYRE_READY_ALT]:
                                print(f"[TCP SERVER] Handled TYRE_READY from {unit_id}")
                                handle_tyre_ready(unit_id)
                            elif msg in [TYRE_RELEASE_OK_MSG, TYRE_RELEASE_OK_ALT]:
                                print(f"[TCP SERVER] Handled TYRE_RELEASE_OK from {unit_id}")
                                handle_tyre_release_ok(unit_id)
                            elif msg in [PICK_TYRE_OK_MSG, PICK_TYRE_OK_ALT]:
                                print(f"[TCP SERVER] Handled PICK_TYRE_OK from {unit_id}")
                                handle_pick_tyre_ok(unit_id)
                            elif msg in [PAINTING_IDLE_MSG]:
                                # Optional: update internal state for painting
                                pass
                        else:
                            # Connection closed
                            client_ip = s.getpeername()[0]
                            print(f"[TCP SERVER] Connection closed by {client_ip}")
                            with socket_lock:
                                if client_ip in socket_clients:
                                    del socket_clients[client_ip]
                            s.close()
                    except Exception as e:
                        print(f"[TCP SERVER] Socket receive error: {e}")
        except Exception:
            pass
    
    server_sock.close()

# ==========================================================
# ADAM-6060 MODBUS INTERFACE
# ==========================================================
def connect_adam_units():
    """Establish connections to all configured ADAM-6060 units"""
    global adam_clients
    print(f"\n[ADAM INIT] Attempting to connect to {len(ADAM_UNITS)} units...")
    for unit_id, config in ADAM_UNITS.items():
        try:
            print(f"[ADAM INIT] Connecting {unit_id} ({config['type']}) at {config['ip']}:{config['port']}...")
            client = ModbusTcpClient(host=config['ip'], port=config['port'], timeout=2.0)
            if client.connect():
                adam_clients[unit_id] = client
                adam_states[unit_id] = {
                    'di': [False] * 6,
                    'do': [False] * 6,
                    'type': config['type'],
                    'last_update': None
                }
                connection_status[unit_id] = {
                    'connected': True,
                    'last_check': datetime.now().isoformat(),
                    'status': 'CONNECTED'
                }
                connection_retry_counts[unit_id] = 0
                print(f"[ADAM INIT] ✓ Connected to {unit_id}")
            else:
                connection_status[unit_id] = {
                    'connected': False,
                    'last_check': datetime.now().isoformat(),
                    'status': 'FAILED'
                }
                connection_retry_counts[unit_id] = 0
                print(f"[ADAM INIT] ✗ Failed to connect to {unit_id}")
        except Exception as e:
            connection_status[unit_id] = {
                'connected': False,
                'last_check': datetime.now().isoformat(),
                'status': f'ERROR: {str(e)}'
            }
            connection_retry_counts[unit_id] = 0
            print(f"[ADAM INIT] ✗ Error connecting to {unit_id}: {e}")


def disconnect_adam_units():
    """Close all ADAM-6060 connections"""
    global adam_clients
    for unit_id, client in adam_clients.items():
        try:
            client.close()
            print(f"[ADAM] Disconnected from {unit_id}")
        except:
            pass
    adam_clients.clear()


def read_adam_inputs(unit_id):
    """Read DI states from ADAM-6060"""
    if unit_id not in adam_clients:
        return None
    try:
        client = adam_clients[unit_id]
        config = ADAM_UNITS[unit_id]
        result = client.read_discrete_inputs(0, 6, unit=config['unit_id'])
        if not result.isError():
            return list(result.bits[:6])
    except Exception as e:
        print(f"[ADAM] Read error for {unit_id}: {e}")
    return None


def write_adam_output(unit_id, coil_addr, value):
    """Write DO to ADAM-6060 (coil_addr: 0-5 for DO0-DO5) AND send socket command"""
    success = False
    
    # 1. TCP Socket Fallback
    if value: # Only send socket command for "True" (actions)
        cmd = None
        u_type = None
        if unit_id in ADAM_UNITS: u_type = ADAM_UNITS[unit_id]['type']
        else: # Try to resolve type from NODE_TO_UNIT or DISPATCHER_TASK_CONFIG
            if unit_id in DISPATCHER_TASK_CONFIG: u_type = 'dispatcher'
            elif 'print' in unit_id.lower(): u_type = 'painting'

        if u_type == 'dispatcher':
            if coil_addr == 0: cmd = TO_UNIT_TYRE_RELEASE
        elif u_type == 'painting':
            if coil_addr == 0: cmd = TO_UNIT_LOCATION_STATUS
            elif coil_addr == 1: cmd = TO_UNIT_PICK_TYRE
        
        if cmd:
            send_socket_command(unit_id, cmd)

    # 2. Modbus (ADAM-6060)
    if unit_id in adam_clients:
        try:
            client = adam_clients[unit_id]
            config = ADAM_UNITS[unit_id]
            result = client.write_coil(16 + coil_addr, value, unit=config['unit_id'])
            if not result.isError():
                with adam_lock:
                    if unit_id in adam_states:
                        adam_states[unit_id]['do'][coil_addr] = value
                print(f"[ADAM] {unit_id} DO{coil_addr} = {value}")
                success = True
        except Exception as e:
            print(f"[ADAM] Write error for {unit_id} DO{coil_addr}: {e}")
    
    return success


def adam_monitor_loop():
    """Background thread to monitor all ADAM-6060 units"""
    while running:
        for unit_id in ADAM_UNITS.keys():
            if unit_id in adam_clients:
                di_states = read_adam_inputs(unit_id)
                if di_states:
                    with adam_lock:
                        old_di = adam_states[unit_id]['di'][:]
                        adam_states[unit_id]['di'] = di_states
                        adam_states[unit_id]['last_update'] = datetime.now().isoformat()

                    config = ADAM_UNITS[unit_id]
                    if config['type'] == 'dispatcher':
                        handle_dispatcher_di_change(unit_id, old_di, di_states)
                    elif config['type'] == 'painting':
                        handle_painting_di_change(unit_id, old_di, di_states)
        time.sleep(0.2)


def heartbeat_monitor():
    """Monitor heartbeat signals (DI4) from dispatcher units"""
    print("[HEARTBEAT] Heartbeat monitor started")
    while running:
        for unit_id, config in ADAM_UNITS.items():
            if config['type'] != 'dispatcher':
                continue
            
            if unit_id not in connection_status:
                connection_status[unit_id] = {
                    'connected': False,
                    'last_check': None,
                    'status': 'INITIALIZING'
                }
            if unit_id not in heartbeat_states:
                heartbeat_states[unit_id] = {
                    'last_heartbeat': None,
                    'count': 0,
                    'missed_count': 0
                }
            
            # Check if connected via Socket
            is_socket_connected = False
            with socket_lock:
                for ip in socket_clients.keys():
                    if IP_MAPPING.get(ip) == unit_id:
                        is_socket_connected = True
                        break
            
            if unit_id not in adam_clients and not is_socket_connected:
                connection_status[unit_id]['connected'] = False
                connection_status[unit_id]['status'] = 'DISCONNECTED'
                connection_status[unit_id]['last_check'] = datetime.now().isoformat()
                print(f"[HEARTBEAT] {unit_id}: DISCONNECTED (Not in Modbus or Socket) - Will retry")
            elif is_socket_connected and unit_id not in adam_clients:
                # Connected via socket only
                connection_status[unit_id]['connected'] = True
                connection_status[unit_id]['status'] = 'CONNECTED (SOCKET)'
                connection_status[unit_id]['last_check'] = datetime.now().isoformat()
                # We skip the rest of the loop which is Modbus-specific
                continue
            
            if unit_id not in adam_clients:
                
                if unit_id not in connection_retry_counts:
                    connection_retry_counts[unit_id] = 0
                
                # Check if it's time to retry
                current_time = time.time()
                next_retry = next_retry_times.get(unit_id, 0)
                
                if current_time < next_retry:
                    # Not time yet, skip this unit for now
                    continue
                
                retry_count = connection_retry_counts[unit_id]
                backoff = min(2 ** retry_count, 30)
                
                print(f"[HEARTBEAT] {unit_id}: Retrying connection (attempt {retry_count + 1})")
                
                try:
                    client = ModbusTcpClient(host=config['ip'], port=config['port'], timeout=2.0)
                    if client.connect():
                        adam_clients[unit_id] = client
                        adam_states[unit_id] = {
                            'di': [False] * 6,
                            'do': [False] * 6,
                            'type': config['type'],
                            'last_update': None
                        }
                        connection_status[unit_id]['connected'] = True
                        connection_status[unit_id]['status'] = 'RECONNECTED'
                        connection_retry_counts[unit_id] = 0
                        next_retry_times[unit_id] = 0
                        print(f"[HEARTBEAT] {unit_id}: RECONNECTED at {config['ip']}:{config['port']}")
                    else:
                        connection_retry_counts[unit_id] += 1
                        next_retry_times[unit_id] = current_time + backoff
                        print(f"[HEARTBEAT] {unit_id}: Reconnection failed - next retry in {backoff}s")
                except Exception as e:
                    connection_retry_counts[unit_id] += 1
                    next_retry_times[unit_id] = current_time + backoff
                    print(f"[HEARTBEAT] {unit_id}: Reconnection error: {e} - next retry in {backoff}s")
                continue
            
            with adam_lock:
                di_states = adam_states.get(unit_id, {}).get('di', [False] * 6)
            
            heartbeat_signal = di_states[4] if len(di_states) > 4 else False
            
            if heartbeat_signal:
                heartbeat_states[unit_id]['count'] += 1
                heartbeat_states[unit_id]['last_heartbeat'] = datetime.now()
                connection_status[unit_id]['connected'] = True
                connection_status[unit_id]['status'] = 'CONNECTED'
                connection_status[unit_id]['last_check'] = datetime.now().isoformat()
                print(f"[HEARTBEAT] {unit_id}: ✓ ACTIVE (DI4=1, Heartbeat#{heartbeat_states[unit_id]['count']})")
            else:
                heartbeat_states[unit_id]['missed_count'] += 1
                
                if heartbeat_states[unit_id]['last_heartbeat']:
                    time_since_hb = (datetime.now() - heartbeat_states[unit_id]['last_heartbeat']).total_seconds()
                    if time_since_hb > 5:
                        print(f"[HEARTBEAT] {unit_id}: ⚠ NO HEARTBEAT for {time_since_hb:.1f}s (missed_count: {heartbeat_states[unit_id]['missed_count']})")
                        connection_status[unit_id]['connected'] = False
                        connection_status[unit_id]['status'] = 'STALLED'
                else:
                    print(f"[HEARTBEAT] {unit_id}: Waiting for first heartbeat (DI4=0)")
        
        time.sleep(1)


def print_system_status():
    """Print comprehensive system status for debugging"""
    print("\n" + "="*70)
    print(f"[SYSTEM STATUS] {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("="*70)
    
    print("\n[ADAM-6060 UNITS (Modbus Only)]")
    for unit_id, config in ADAM_UNITS.items():
        status = connection_status.get(unit_id, {})
        conn_status = "✓ CONNECTED" if status.get('connected') else "✗ DISCONNECTED"
        print(f"  {unit_id} ({config['type']}, {config['ip']}:{config['port']})")
        print(f"    - Status: {conn_status}")
        print(f"    - Last Check: {status.get('last_check', 'N/A')}")
        print(f"    - Detailed Status: {status.get('status', 'UNKNOWN')}")
        
        if config['type'] == 'dispatcher' and unit_id in heartbeat_states:
            hb = heartbeat_states[unit_id]
            print(f"    - Heartbeat Count: {hb['count']}")
            print(f"    - Missed Count: {hb['missed_count']}")
            print(f"    - Last Heartbeat: {hb['last_heartbeat']}")
        
        if unit_id in adam_states:
            states = adam_states[unit_id]
            print(f"    - DI States: {states['di']}")
            print(f"    - DO States: {states['do']}")
            print(f"    - Last Update: {states['last_update']}")

    print("\n[TCP SOCKET CLIENTS]")
    with socket_lock:
        if socket_clients:
            for ip, sock in socket_clients.items():
                unit_id = IP_MAPPING.get(ip, "Unknown")
                print(f"  {ip} ({unit_id}) - CONNECTED")
        else:
            print("  (No socket clients connected)")
    
    print("\n[ROBOT CONNECTIONS]")
    robot_logs = list(ROBOT_LOG_DIR.glob("*_communication.csv"))
    if robot_logs:
        for log in robot_logs:
            robot_id = log.stem.replace("_communication", "")
            status = last_status.get(robot_id, "UNKNOWN")
            print(f"  {robot_id}: {status}")
    else:
        print("  (No robot logs)")
    
    print(f"\n[WORK QUEUE]")
    print(f"  Queue size: {work_queue.qsize()}")
    
    print("="*70 + "\n")


# ==========================================================
# DISPATCHER UNIT HANDLER (ADAM-6060)
# ==========================================================
def handle_dispatcher_di_change(unit_id, old_di, new_di):
    """Handle DI changes for dispatcher unit"""
    for i in range(6):
        if old_di[i] != new_di[i]:
            print(f"[DISPATCHER {unit_id}] DI{i}: {old_di[i]} -> {new_di[i]}")
    
    if not old_di[0] and new_di[0]:
        print(f"[DISPATCHER {unit_id}] ✓ DI0 rising - Tyre Ready")
        handle_tyre_ready(unit_id)

    if not old_di[1] and new_di[1]:
        print(f"[DISPATCHER {unit_id}] ✓ DI1 rising - Entry Granted")
        handle_entry_granted(unit_id)

    if old_di[0] and not new_di[0] and old_di[1] and not new_di[1]:
        print(f"[DISPATCHER {unit_id}] DI0 & DI1 falling - Tyre dropped, waiting for mechanism return")
        if unit_id in dispatcher_states and dispatcher_states[unit_id].get('robot_id'):
            dispatcher_states[unit_id]['awaiting_di2'] = True
            dispatcher_states[unit_id]['state'] = 'awaiting_mechanism_return'

    if not old_di[2] and new_di[2]:
        print(f"[DISPATCHER {unit_id}] DI2 rising - Mechanism returned up")
        if unit_id in dispatcher_states and dispatcher_states[unit_id].get('awaiting_di2'):
            handle_tyre_drop_complete(unit_id)


def handle_tyre_ready(unit_id):
    """Called when DI0 goes high - create new task"""
    log_unit(unit_id, ack=TYRE_READY_MSG)
    conf = DISPATCHER_TASK_CONFIG.get(unit_id)
    if conf:
        work_queue.put({
            "type": "create_task", "map_id": GLOBAL_MAP_ID,
            "p": conf.get("pickup"), "c": conf.get("check"), "d": conf.get("drop"),
            "e": conf.get("end_stop"), "ez": conf.get("end_zone")
        })
        print(f"[TASK QUEUED] for {unit_id} on map {GLOBAL_MAP_ID}")
    else:
        print(f"[WARN] Unit {unit_id} has no entry in dispatcher_config")


def handle_entry_granted(unit_id):
    """Called when DI1 goes high - entry granted"""
    if unit_id in dispatcher_states and dispatcher_states[unit_id].get('robot_id'):
        robot_id = dispatcher_states[unit_id]['robot_id']
        log_robot(robot_id, resp="AT_DISPATCHER_OK")
        print(f"[HANDSHAKE] Robot {robot_id} AT_DISPATCHER_OK from {unit_id}")
        dispatcher_states[unit_id]['state'] = 'docked'


def handle_tyre_drop_complete(unit_id):
    """Called when DI2 goes high after DI0/DI1 fell"""
    if unit_id not in dispatcher_states:
        return

    state = dispatcher_states[unit_id]
    robot_id = state.get('robot_id')

    if not robot_id:
        return

    log_robot(robot_id, resp="TYRE_DROPPED_OK")
    print(f"[HANDSHAKE] Robot {robot_id} TYRE_DROPPED_OK from {unit_id}")

    write_adam_output(unit_id, 0, False)
    write_adam_output(unit_id, 1, False)

    write_adam_output(unit_id, 2, True)
    print(f"[HANDSHAKE] DO2 high - Robot {robot_id} leaving")

    def clear_do2():
        time.sleep(5)
        write_adam_output(unit_id, 2, False)
        print(f"[HANDSHAKE] DO2 low - Robot {robot_id} left complete")
        dispatcher_states[unit_id] = {'robot_id': None, 'state': 'idle', 'awaiting_di2': False}

    threading.Thread(target=clear_do2, daemon=True).start()


def init_dispatcher_handshake(unit_id, robot_id):
    """Initialize dispatcher handshake when robot arrives"""
    dispatcher_states[unit_id] = {
        'robot_id': robot_id,
        'state': 'awaiting_entry',
        'awaiting_di2': False
    }
    write_adam_output(unit_id, 0, True)
    log_robot(robot_id, ack="AT_DISPATCHER", resp="WAITING_FOR_ENTRY")
    print(f"[HANDSHAKE] Started for robot {robot_id} at {unit_id} - Entry Requested (DO0=1)")


def request_tyre_drop(unit_id, robot_id):
    """Called when robot reports TYRE_DROP"""
    if unit_id in dispatcher_states:
        write_adam_output(unit_id, 1, True)
        dispatcher_states[unit_id]['state'] = 'tyre_dropping'
        log_robot(robot_id, resp="TYRE_DROP_COMMANDED")
        print(f"[HANDSHAKE] Tyre drop started for robot {robot_id} at {unit_id} - Robot Placed (DO1=1)")


# ==========================================================
# PAINTING STATION HANDLER (ADAM-6060)
# ==========================================================
def handle_painting_di_change(unit_id, old_di, new_di):
    """Handle DI changes for painting station"""
    for i in range(6):
        if old_di[i] != new_di[i]:
            print(f"[PAINTING {unit_id}] DI{i}: {old_di[i]} -> {new_di[i]}")
    
    if old_di[0] != new_di[0]:
        status = "IDLE" if new_di[0] else "BUSY"
        print(f"[PAINTING {unit_id}] DI0 changed - {status}")
    
    if not old_di[1] and new_di[1]:
        print(f"[PAINTING {unit_id}] DI1 rising - Tyre Picked Up")


def init_painting_check_command(unit_id, robot_id):
    """
    Handle CHECK_PAINTING command:
    Set DO0=1, wait indefinitely for DI0=1 (idle status), respond PAINTING_IDLE.
    DO0 is left high after response — not cleared.
    """
    print(f"[PAINTING CHECK] Robot {robot_id} checking painting status at {unit_id}")

    painting_states[unit_id] = {
        'robot_id': robot_id,
        'state': 'checking_idle',
        'waiting_for': 'DI0',
        'timeout': None
    }

    write_adam_output(unit_id, 0, True)
    print(f"[PAINTING CHECK] {unit_id} DO0=1 - Waiting indefinitely for DI0=1...")

    def wait_for_di0_high():
        while running:
            with adam_lock:
                di_states = adam_states.get(unit_id, {}).get('di', [False] * 6)
                di0_state = di_states[0] if len(di_states) > 0 else False
            
            # Simulation fallback: auto-advance if SIMULATION_MODE is True or unit not connected
            if SIMULATION_MODE or unit_id not in adam_clients:
                print(f"[PAINTING CHECK] {unit_id} (SIMULATION) - Auto-advancing to IDLE")
                di0_state = True

            if di0_state:
                print(f"[PAINTING CHECK] {unit_id} DI0 HIGH - Painting station is IDLE")
                log_robot(robot_id, resp="PAINTING_IDLE")
                print(f"[PAINTING CHECK] ✓ Responded {robot_id}: PAINTING_IDLE (DO0 left HIGH)")
                painting_states[unit_id] = {
                    'robot_id': None,
                    'state': 'idle',
                    'waiting_for': None,
                    'timeout': None
                }
                return

            time.sleep(0.1)

    threading.Thread(target=wait_for_di0_high, daemon=True).start()


def init_painting_pickup_command(unit_id, robot_id):
    """
    Handle AT_PAINTING command:
    Set DO1=1, wait indefinitely for DI1=1 (tyre picked up),
    then respond AT_PAINTING_OK, set DO2=1, clear DO0 and DO1.
    """
    print(f"[PAINTING PICKUP] Robot {robot_id} arriving at painting station {unit_id}")

    painting_states[unit_id] = {
        'robot_id': robot_id,
        'state': 'awaiting_pickup',
        'waiting_for': 'DI1',
        'timeout': None
    }

    write_adam_output(unit_id, 1, True)
    print(f"[PAINTING PICKUP] {unit_id} DO1=1 - Waiting indefinitely for DI1=1...")

    def wait_for_di1_high():
        while running:
            with adam_lock:
                di_states = adam_states.get(unit_id, {}).get('di', [False] * 6)
                di1_state = di_states[1] if len(di_states) > 1 else False

            # Simulation fallback
            if SIMULATION_MODE or unit_id not in adam_clients:
                print(f"[PAINTING PICKUP] {unit_id} (SIMULATION) - Auto-confirming tyre pickup")
                di1_state = True

            if di1_state:
                print(f"[PAINTING PICKUP] {unit_id} DI1 HIGH - Tyre pickup confirmed")

                # 1. Respond AT_PAINTING_OK
                log_robot(robot_id, resp="AT_PAINTING_OK")
                print(f"[PAINTING PICKUP] ✓ {robot_id}: AT_PAINTING_OK")

                # 2. Set DO2 high (robot leaving indicator)
                write_adam_output(unit_id, 2, True)
                print(f"[PAINTING PICKUP] DO2=1 - Robot leaving signal")

                # 3. Clear DO0 and DO1
                write_adam_output(unit_id, 0, False)
                write_adam_output(unit_id, 1, False)
                print(f"[PAINTING PICKUP] DO0=0, DO1=0 - Pickup mechanism reset")

                painting_states[unit_id] = {
                    'robot_id': robot_id,
                    'state': 'tyre_picked_up',
                    'waiting_for': None,
                    'timeout': None
                }
                return

            time.sleep(0.1)

    threading.Thread(target=wait_for_di1_high, daemon=True).start()


def handle_tyre_pickedup_complete(unit_id, robot_id):
    """
    Handle TYRE_PICKEDUP command:
    Set DO2=0, respond with TYRE_PICKEDUP_OK.
    """
    print(f"[PAINTING CLEANUP] Robot {robot_id} tyre pickup complete at {unit_id}")

    write_adam_output(unit_id, 2, False)
    print(f"[PAINTING CLEANUP] DO2=0 - Robot left indicator cleared")

    log_robot(robot_id, resp="TYRE_PICKEDUP_OK")
    print(f"[PAINTING CLEANUP] ✓ {robot_id}: TYRE_PICKEDUP_OK")

    painting_states[unit_id] = {
        'robot_id': None,
        'state': 'idle',
        'waiting_for': None,
        'timeout': None
    }


# ==========================================================
# TASK RESOLUTION
# ==========================================================
def get_active_task_for_robot(robot_id):
    """Scans tasks.csv for the LATEST task assigned to this robot"""
    clean_id = robot_id.replace("rob", "").strip()
    tasks_master = DATA_DIR / "tasks.csv"

    if not tasks_master.exists():
        return None

    active_task = None
    try:
        with open(tasks_master, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                assigned_id = row.get("assigned_device_id", "").strip()
                status = row.get("status", "").lower().strip()

                if assigned_id == clean_id or assigned_id == robot_id:
                    if status not in ["completed", "cancelled", "completed_task"]:
                        active_task = row

        if active_task:
            details_str = active_task.get("task_details", "{}")
            try:
                details = json.loads(details_str)
            except (json.JSONDecodeError, TypeError):
                details = {}

            if not isinstance(details, dict):
                details = {}

            p = details.get("pickup_stop_id")
            if not p and details.get("pickup_stops"):
                p = details.get("pickup_stops")[0]

            d = details.get("drop_stop_id") or details.get("drop_zone")

            return {
                "task_id": active_task.get("task_id"),
                "pickup": p,
                "drop": d
            }
    except Exception as e:
        print(f"[DEBUG] Task Resolution Error: {e}")

    return None


# ==========================================================
# ASYNC WORKER
# ==========================================================
def async_worker():
    while running:
        try:
            task = work_queue.get(timeout=1)
            t = task["type"]

            if t == "robot_comm":
                path = ROBOT_LOG_DIR / f"{task['robot_id']}_communication.csv"
                _write_comm_row(path, task.get("ack"), task.get("resp"))
                print(f"[ASYNC] Robot log updated: {task['robot_id']} (ack={task.get('ack')}, resp={task.get('resp')})")

            elif t == "unit_log":
                path = DISPATCHER_PRINTING_DIR / f"{task['unit_id']}.csv"
                _write_comm_row(path, task.get("ack"), task.get("resp"))
                print(f"[ASYNC] Unit log updated: {task['unit_id']} (ack={task.get('ack')}, resp={task.get('resp')})")

            elif t == "create_task":
                path = DATA_DIR / f"{task['map_id']}_create_pickup_task.csv"
                header = ["Pickup_stopid", "check_stop_id", "drop_stop_id", "end_stop_id", "end_zone", "action"]
                row = [task['p'], task['c'], task['d'], task['e'], task['ez'], "create_task"]
                file_exists = path.exists()
                with open(path, 'a', newline='', encoding='utf-8') as f:
                    writer = csv.writer(f)
                    if not file_exists: writer.writerow(header)
                    writer.writerow(row)
                print(f"[ASYNC] Task created: pickup={task['p']} in {path.name}")

            work_queue.task_done()
        except queue.Empty:
            continue


def _write_comm_row(path, ack=None, resp=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now().isoformat()
    
    rows = []
    if path.exists():
        try:
            with open(path, 'r', newline='', encoding='utf-8') as f:
                reader = csv.reader(f)
                rows = list(reader)
        except:
            rows = []
    
    if not rows or rows[0] != ['timestamp', 'acknowledgement', 'fleet_response']:
        rows = [['timestamp', 'acknowledgement', 'fleet_response']]
    
    if len(rows) > 1:
        last_row = rows[-1]
        if len(last_row) >= 2 and last_row[1] and (len(last_row) < 3 or not last_row[2]):
            while len(last_row) < 3:
                last_row.append("")
            if not last_row[0]:
                last_row[0] = now
            last_row[2] = resp or ""
        else:
            rows.append([now, ack or "", resp or ""])
    else:
        rows.append([now, ack or "", resp or ""])
    
    with open(path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerows(rows)


def log_robot(robot_id, ack=None, resp=None):
    work_queue.put({"type": "robot_comm", "robot_id": robot_id, "ack": ack, "resp": resp})


def log_unit(unit_id, ack=None, resp=None):
    work_queue.put({"type": "unit_log", "unit_id": unit_id, "ack": ack, "resp": resp})


# ==========================================================
# ROBOT LOGIC HANDLER
# ==========================================================
def handle_robot_logic(robot_id, status):
    status = status.strip().upper()
    print(status)
    if last_status.get(robot_id) == status:
        return
    last_status[robot_id] = status

    print(f"[ROBOT LOGIC] {robot_id}: {status}")
    task = get_active_task_for_robot(robot_id)

    if not task:
        if status != "TASK_COMPLETED":
            print(f"[WARN] {robot_id} has no active task in tasks.csv (Current Status: {status})")
        return

    print(f"[ROBOT LOGIC] {robot_id} Task: pickup={task.get('pickup')}, drop={task.get('drop')}")

    # ===== DISPATCHER LOGIC =====
    if status == "AT_DISPATCHER":
        unit = NODE_TO_UNIT.get(task["pickup"])
        print(f"[ROBOT LOGIC] AT_DISPATCHER: unit={unit}, is_adam={unit in ADAM_UNITS if unit else False}")
        if unit and unit in ADAM_UNITS:
            if ADAM_UNITS[unit]['type'] == 'dispatcher':
                init_dispatcher_handshake(unit, robot_id)
            else:
                print(f"[ROBOT LOGIC] ERROR: {unit} is ADAM unit but type is {ADAM_UNITS[unit]['type']}, expected dispatcher")
        else:
            print(f"[ROBOT LOGIC] ERROR: No ADAM unit found for pickup {task['pickup']}")

    elif status == "TYRE_DROPPED":
        unit = NODE_TO_UNIT.get(task["pickup"])
        print(f"[ROBOT LOGIC] TYRE_DROPPED: unit={unit}")
        if unit and unit in ADAM_UNITS:
            if ADAM_UNITS[unit]['type'] == 'dispatcher':
                request_tyre_drop(unit, robot_id)
            else:
                print(f"[ROBOT LOGIC] ERROR: {unit} is ADAM unit but type is {ADAM_UNITS[unit]['type']}, expected dispatcher")
        else:
            print(f"[ROBOT LOGIC] ERROR: No ADAM unit found for pickup {task.get('pickup')} - cannot process TYRE_DROPPED")

    # ===== PAINTING STATION LOGIC =====
    elif status == "CHECK_PAINTING":
        """Robot checking if painting station is idle"""
        unit = NODE_TO_UNIT.get(task["drop"])
        print(f"[ROBOT LOGIC] CHECK_PAINTING: unit={unit}")
        if unit and unit in ADAM_UNITS:
            if ADAM_UNITS[unit]['type'] == 'painting':
                init_painting_check_command(unit, robot_id)
            else:
                print(f"[ROBOT LOGIC] ERROR: {unit} is ADAM unit but type is {ADAM_UNITS[unit]['type']}, expected painting")
        else:
            log_robot(robot_id, resp="PAINTING_STATUS_UNKNOWN")

    elif status == "AT_PAINTING":
        """Robot arriving at painting station for tyre pickup"""
        unit = NODE_TO_UNIT.get(task["drop"])
        print(f"[ROBOT LOGIC] AT_PAINTING: unit={unit}")
        if unit and unit in ADAM_UNITS:
            if ADAM_UNITS[unit]['type'] == 'painting':
                init_painting_pickup_command(unit, robot_id)
            else:
                print(f"[ROBOT LOGIC] ERROR: {unit} is ADAM unit but type is {ADAM_UNITS[unit]['type']}, expected painting")
        else:
            print(f"[ROBOT LOGIC] ERROR: No ADAM unit found for drop {task['drop']}")

    elif status == "TYRE_PICKEDUP":
        """Robot has picked up tyre and is leaving"""
        unit = NODE_TO_UNIT.get(task["drop"])
        print(f"[ROBOT LOGIC] TYRE_PICKEDUP: unit={unit}")
        if unit and unit in ADAM_UNITS:
            if ADAM_UNITS[unit]['type'] == 'painting':
                handle_tyre_pickedup_complete(unit, robot_id)
            else:
                print(f"[ROBOT LOGIC] ERROR: {unit} is ADAM unit but type is {ADAM_UNITS[unit]['type']}, expected painting")
        else:
            print(f"[ROBOT LOGIC] ERROR: No ADAM unit found for drop {task['drop']}")


def monitor_robot_logs():
    """Monitor robot communication CSV files for new acknowledgements"""
    while running:
        for csv_file in ROBOT_LOG_DIR.glob("*_communication.csv"):
            robot_id = csv_file.stem.replace("_communication", "")
            try:
                with open(csv_file, 'r', encoding='utf-8') as f:
                    reader = csv.DictReader(f)
                    rows = list(reader)
                    if rows:
                        ack = rows[-1].get("acknowledgement", "").strip().upper()
                        if ack and last_status.get(robot_id) != ack:
                            handle_robot_logic(robot_id, ack)
            except Exception as e:
                print(f"[ROBOT MONITOR] Error reading {csv_file}: {e}")
        time.sleep(0.2)


# ==========================================================
# MAIN SERVER
# ==========================================================
def start_fleet_manager():
    threading.Thread(target=async_worker, daemon=True).start()
    threading.Thread(target=monitor_robot_logs, daemon=True).start()
    connect_adam_units()
    threading.Thread(target=start_tcp_server, daemon=True).start()
    threading.Thread(target=adam_monitor_loop, daemon=True).start()
    threading.Thread(target=heartbeat_monitor, daemon=True).start()
    
    def status_printer():
        while running:
            time.sleep(10)
            print_system_status()
    
    threading.Thread(target=status_printer, daemon=True).start()
    
    print(f"\n[FLEET MANAGER] Starting Fleet Manager (Hybrid ADAM + Socket)...")
    print(f"[FLEET MANAGER] Configuration:")
    print(f"  - Global Map ID: {GLOBAL_MAP_ID}")
    print(f"  - ADAM Units configured: {list(ADAM_UNITS.keys())}")
    print(f"  - Dispatcher Config: {list(DISPATCHER_TASK_CONFIG.keys())}")
    print(f"\n[FLEET MANAGER] Threads started:")
    print(f"  ✓ Async Worker")
    print(f"  ✓ Robot Log Monitor")
    print(f"  ✓ ADAM Monitor (200ms DI/DO polling)")
    print(f"  ✓ Heartbeat Monitor (1s DI4 heartbeat check)")
    print(f"  ✓ Status Printer (10s status report)")
    print(f"\n[FLEET MANAGER] Painting Commands Supported:")
    print(f"  ✓ CHECK_PAINTING - Set DO0=1, wait indefinitely for DI0=1, respond PAINTING_IDLE (DO0 left HIGH)")
    print(f"  ✓ AT_PAINTING    - Set DO1=1, wait indefinitely for DI1=1, respond AT_PAINTING_OK, set DO2=1, clear DO0/DO1")
    print(f"  ✓ TYRE_PICKEDUP  - Set DO2=0, respond TYRE_PICKEDUP_OK")
    print(f"\n[FLEET MANAGER] Ready - All communication via Modbus/ADAM-6060")

    try:
        while running:
            time.sleep(1)
    except KeyboardInterrupt:
        print(f"\n[FLEET MANAGER] Shutdown signal received")
    finally:
        print(f"[FLEET MANAGER] Disconnecting ADAM units...")
        disconnect_adam_units()
        print(f"[FLEET MANAGER] All ADAM units disconnected")


if __name__ == "__main__":
    start_fleet_manager()