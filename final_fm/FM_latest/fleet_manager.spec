# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec file for Fleet Manager
========================================
Build with:
    cd "C:\\Users\\nagra\\Documents\\komal2 fm\\FM_latest"
    pyinstaller fleet_manager.spec

After building, copy these alongside the EXE (into dist/FleetManager/):
  - .env           (credentials)
  - data/           (CSV files + DB)  
  - resources/     (logos, icons, images)

The EXE looks for all of these in the same folder as the executable.
"""

import os

block_cipher = None

PROJECT_ROOT = os.path.dirname(os.path.abspath(SPEC))

a = Analysis(
    ['main.py'],
    pathex=[PROJECT_ROOT],
    binaries=[],
    datas=[],
    hiddenimports=[
        'bcrypt',
        'bcrypt._bcrypt',
        'cryptography',
        'cryptography.fernet',
        'dotenv',
        'sqlalchemy',
        'sqlalchemy.ext.declarative',
        'sqlalchemy.orm',
        'PyQt5',
        'PyQt5.QtSvg',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='FleetManager',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(PROJECT_ROOT, 'resources', 'ignoLogo.ico'),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='FleetManager',
)
