import os
import sys
from pathlib import Path

# Application settings
APP_NAME = "Warehouse Management System"
APP_VERSION = "1.0.0"

# API Configuration
API_BASE_URL = "http://127.0.0.1:8000/api"
API_TIMEOUT = 30
RETRY_ATTEMPTS = 3

from path_utils import fm_data_dir

# Data paths — resolve correctly inside a PyInstaller EXE
if getattr(sys, 'frozen', False):
    # Writable user data lives next to the EXE (dist/ folder)
    BASE_DIR = Path(sys.executable).parent
    # Read-only bundled assets live in the _MEIPASS temp folder
    _BUNDLE_DIR = Path(sys._MEIPASS)
else:
    BASE_DIR = Path(__file__).parent.parent
    _BUNDLE_DIR = BASE_DIR

DATA_DIR = fm_data_dir()
BACKUP_DIR = DATA_DIR / "backup"
# Resources (icons, images, QSS) are READ-ONLY — they come from the bundle
RESOURCES_DIR = _BUNDLE_DIR / "resources"

# CSV file paths
CSV_FILES = {
    'devices': DATA_DIR / "devices.csv",
    'tasks': DATA_DIR / "tasks.csv",
    'users': DATA_DIR / "users.csv",
    'maps': DATA_DIR / "maps.csv",
    'zones': DATA_DIR / "zones.csv",
    'stops': DATA_DIR / "stops.csv",
    'stop_groups': DATA_DIR / "stop_groups.csv",
    'racks': DATA_DIR / "racks.csv",
    'zone_alignment': DATA_DIR / "zone_alignment.csv",
    'products': DATA_DIR / "products.csv",
    'charging_zones': DATA_DIR / "charging_zones.csv",
}

# Ensure directories exist
DATA_DIR.mkdir(exist_ok=True)
BACKUP_DIR.mkdir(exist_ok=True)

WINDOW_SIZE = (1400, 900)
SIDEBAR_WIDTH = 60
EXPANDED_SIDEBAR_WIDTH = 200

# Refresh intervals (seconds)
DEVICE_STATUS_REFRESH = 5
TASK_STATUS_REFRESH = 3
AUTO_SYNC_INTERVAL = 30

# Theme settings
DEFAULT_THEME = "dark"
THEMES_DIR = RESOURCES_DIR / "styles"