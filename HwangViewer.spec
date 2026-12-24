# -*- mode: python ; coding: utf-8 -*-
#
# Hwang Viewer for Radiologic Presentation
#
# Build (or just run build.bat / build.bat onedir):
#   one file : .venv\Scripts\python.exe -m PyInstaller HwangViewer.spec
#              -> dist\HwangViewer.exe            (~60-80 MB, Python not required)
#   folder   : set HWANG_BUILD_MODE=onedir, then the same command
#              -> dist\HwangViewer\HwangViewer.exe (starts faster: nothing is
#                 unpacked to %TEMP% on each launch; ship the whole folder)
#
import os
import re
import sys

ONEDIR = os.environ.get('HWANG_BUILD_MODE', '').strip().lower() == 'onedir'

# Single source of truth for the version: APP_VERSION in dicom_viewer.py
_src = open(os.path.join(SPECPATH, 'dicom_viewer.py'), encoding='utf-8').read()
VERSION = re.search(r'^APP_VERSION\s*=\s*["\']([0-9.]+)["\']', _src, re.M).group(1)

block_cipher = None

a = Analysis(
    ['dicom_viewer.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=[
        'pydicom',
        'pydicom.pixels.decoders.gdcm',
        'pydicom.pixels.decoders.pylibjpeg',
        'pylibjpeg',
        # pylibjpeg loads its codecs through entry points, which static import
        # analysis cannot follow; name them so they are always bundled.
        'libjpeg',
        'openjpeg',
        'numpy',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'tkinter',
        'matplotlib',
        'scipy',
        'pandas',
        'PIL',
        'PySide6',
        'PyQt5',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

# Windows file properties (Explorer > Properties > Details).  An EXE with no
# version resource also looks more suspicious to antivirus heuristics.
version_info = None
if sys.platform == 'win32':
    from PyInstaller.utils.win32.versioninfo import (
        VSVersionInfo, FixedFileInfo, StringFileInfo, StringTable,
        StringStruct, VarFileInfo, VarStruct,
    )
    _nums = tuple(int(x) for x in VERSION.split('.'))[:4]
    _nums = _nums + (0,) * (4 - len(_nums))
    version_info = VSVersionInfo(
        ffi=FixedFileInfo(filevers=_nums, prodvers=_nums, mask=0x3F, flags=0x0,
                          OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
        kids=[
            StringFileInfo([StringTable('040904B0', [
                StringStruct('CompanyName', 'Sungil Hwang'),
                StringStruct('FileDescription', 'Hwang Viewer for Radiologic Presentation'),
                StringStruct('FileVersion', VERSION),
                StringStruct('InternalName', 'HwangViewer'),
                StringStruct('LegalCopyright', '(c) 2026 Sungil Hwang. Apache License 2.0'),
                StringStruct('OriginalFilename', 'HwangViewer.exe'),
                StringStruct('ProductName', 'Hwang Viewer'),
                StringStruct('ProductVersion', VERSION),
            ])]),
            VarFileInfo([VarStruct('Translation', [0x0409, 1200])]),
        ],
    )

# UPX stays off: UPX-packed Qt DLLs are a common antivirus false positive and
# have to be unpacked again on every launch.
_exe_common = dict(
    name='HwangViewer',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,
    version=version_info,
)

if ONEDIR:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        **_exe_common,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        upx_exclude=[],
        name='HwangViewer',
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.zipfiles,
        a.datas,
        [],
        upx_exclude=[],
        runtime_tmpdir=None,
        **_exe_common,
    )
