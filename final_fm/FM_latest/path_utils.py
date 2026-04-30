import os
import sys
from pathlib import Path

def fm_data_dir() -> Path:
    """
    Resolve the data directory regardless of how the app was launched.
    Priority:
      1. WMS_DATA_DIR environment variable (set by launcher.py)
      2. Relative 'data' folder from the current executable/script location
      3. Fallback to 'data' in the current working directory
    """
    # 1. Check environment variable first (highest priority, set by launcher.py)
    env_data = os.environ.get("WMS_DATA_DIR", "").strip()
    if env_data:
        p = Path(env_data)
        if p.exists() and p.is_dir():
            return p

    # 2. EXE / Bundle resolution (PyInstaller)
    if getattr(sys, 'frozen', False):
        # In a PyInstaller bundle, sys._MEIPASS is the temp folder
        # But we want the external 'data' folder next to the EXE
        exe_dir = Path(sys.executable).parent
        data_dir = exe_dir / "data"
        if data_dir.exists() and data_dir.is_dir():
            return data_dir

    # 3. Development resolution (walk up from this file's folder)
    # This file is in FM_latest/path_utils.py or similar
    current_file = Path(os.path.abspath(__file__))
    
    # Try parent/data (if in FM_latest/) or parent/parent/data (if in FM_latest/services/)
    for parent in current_file.parents:
        data_dir = parent / "data"
        if data_dir.exists() and data_dir.is_dir():
            return data_dir
            
    # 4. Final fallback to CWD/data
    return Path(os.getcwd()) / "data"
