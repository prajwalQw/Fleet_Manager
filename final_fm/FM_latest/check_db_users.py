#!/usr/bin/env python3
"""Check current DB users and sync from CSV."""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))

from data_manager.database import get_database_manager

db = get_database_manager()
users = db.get_all_users()
print(f"Users in fleet_manager.db: {len(users)}")
for u in users:
    print(f"  username={u['username']:<20s}  role={u['role']:<10s}  active={u['is_active']}")
