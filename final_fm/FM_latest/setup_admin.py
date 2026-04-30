#!/usr/bin/env python3
"""
setup_admin.py  –  First-run setup for Fleet Manager FM_latest
--------------------------------------------------------------
Run this ONCE before starting the app for the first time:

    cd "C:\\Users\\nagra\\Documents\\komal2 fm\\FM_latest"
    python setup_admin.py

What it does:
  1. Creates data/fleet_manager.db (if it doesn't exist).
  2. Creates default accounts from .env credentials.
  3. Prints a summary of users (passwords are NOT shown).

After running this script, start the app with:
    python main.py
"""

import sys
from pathlib import Path

# Make sure the project root is on sys.path
sys.path.insert(0, str(Path(__file__).parent))

from data_manager.database import get_database_manager


def main():
    print("=" * 55)
    print("  Fleet Manager – First-Run Database Setup")
    print("=" * 55)

    db = get_database_manager()

    # ── Summary ─────────────────────────────────────────────
    print()
    all_users = db.get_all_users()
    print(f"  Total users in database: {len(all_users)}")
    for u in all_users:
        role_badge = "🛡️ superadmin" if u["role"] == "superadmin" else ("🛡️ admin" if u["role"] == "admin" else "👤 user")
        print(f"    • {u['username']:20s}  {role_badge}")
    print("=" * 55)
    print("\n✅ Setup complete! Credentials are in the .env file.")
    print("   Run the app with:\n")
    print('    python main.py\n')


if __name__ == "__main__":
    main()
