"""Verify DB user list (no passwords shown)."""
import sqlite3, sys, os
sys.path.insert(0, os.path.dirname(__file__))
conn = sqlite3.connect('data/fleet_manager.db')
c = conn.cursor()
c.execute('SELECT username, role, is_active FROM users ORDER BY id')
rows = c.fetchall()
conn.close()
print(f'DB has {len(rows)} users:\n')
print(f'{"USERNAME":<26} {"ROLE":<12} {"ACTIVE"}')
print('-'*50)
for r in rows:
    print(f'{r[0]:<26} {r[1]:<12} {str(bool(r[2]))}')
