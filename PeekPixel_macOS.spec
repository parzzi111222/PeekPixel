# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for building a lean native macOS PeekPixel.app bundle."""

from pathlib import Path

block_cipher = None
icns_path = Path("assets/peekpixel.icns")

a = Analysis(
    ["main.py"],
    pathex=["."],
    binaries=[],
    datas=[("assets", "assets")] if Path("assets").exists() else [],
    hiddenimports=[
        "pydantic",
        "pydantic.deprecated.decorator",
        "socksio",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Strip heavy unused Qt & scientific modules so .app is lean and low-RAM
        "PySide6.QtWebEngine",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineQuick",
        "PySide6.QtPdf",
        "PySide6.QtPdfWidgets",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "PySide6.Qt3DInput",
        "PySide6.Qt3DLogic",
        "PySide6.Qt3DAnimation",
        "PySide6.Qt3DExtras",
        "PySide6.QtQuick",
        "PySide6.QtQuickWidgets",
        "PySide6.QtQml",
        "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets",
        "PySide6.QtCharts",
        "PySide6.QtDataVisualization",
        "PySide6.QtBluetooth",
        "PySide6.QtPositioning",
        "PySide6.QtLocation",
        "PySide6.QtSensors",
        "PySide6.QtNfc",
        "PySide6.QtSql",
        "PySide6.QtTest",
        "tkinter",
        "matplotlib",
        "scipy",
        "pytest",
    ],
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PeekPixel",
    debug=False,
    bootloader_ignore_signals=False,
    strip=True,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(icns_path) if icns_path.exists() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=True,
    upx=False,
    name="PeekPixel",
)

app = BUNDLE(
    coll,
    name="PeekPixel.app",
    icon=str(icns_path) if icns_path.exists() else None,
    bundle_identifier="com.peekpixel.companion",
    info_plist={
        "CFBundleName": "PeekPixel",
        "CFBundleDisplayName": "PeekPixel",
        "CFBundleShortVersionString": "1.1.0",
        "CFBundleVersion": "1.1.0",
        "LSUIElement": True,  # Lives cleanly in Menu Bar + floating overlay without cluttering Dock
        "NSHighResolutionCapable": True,
        "LSMinimumSystemVersion": "12.0",
        "NSAppleEventsUsageDescription": (
            "PeekPixel uses Accessibility/Apple Events on demand to read the selected English phrase "
            "or active window title during pauses (never in excluded apps or password fields)."
        ),
        "NSScreenCaptureUsageDescription": (
            "PeekPixel uses Screen Recording only when you explicitly trigger region OCR snipping."
        ),
    },
)
