"""Cross-platform OS helpers for Windows 10/11 and macOS (idle detection, fullscreen, memory trim)."""

from __future__ import annotations

import ctypes
import gc
import os
import subprocess
import sys
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"
IS_LINUX = not IS_WINDOWS and not IS_MACOS


def get_platform_data_dir() -> Path:
    """Return OS-appropriate local user data directory."""
    override = os.environ.get("PEEKPIXEL_DATA_DIR")
    if override:
        base = Path(override)
    elif IS_WINDOWS:
        local_app_data = os.environ.get("LOCALAPPDATA")
        base = (Path(local_app_data) / "PeekPixel") if local_app_data else (Path.home() / ".peekpixel")
    elif IS_MACOS:
        base = Path.home() / "Library" / "Application Support" / "PeekPixel"
    else:
        xdg = os.environ.get("XDG_DATA_HOME")
        base = (Path(xdg) / "peekpixel") if xdg else (Path.home() / ".local" / "share" / "peekpixel")
    base.mkdir(parents=True, exist_ok=True)
    (base / "sprites").mkdir(parents=True, exist_ok=True)
    (base / "cache").mkdir(parents=True, exist_ok=True)
    return base


def default_hotkeys() -> tuple[str, str, str]:
    """Return platform-idiomatic default (explain, ocr, toggle_hide) hotkeys."""
    if IS_MACOS:
        return ("Cmd+Shift+E", "Cmd+Shift+S", "Cmd+Shift+H")
    return ("Ctrl+Shift+E", "Ctrl+Shift+S", "Ctrl+Shift+H")


# --- Privacy-safe OS Idle / Typing Pause Detector (never logs keystrokes!) ---

if IS_WINDOWS:
    from ctypes import wintypes

    class _LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def get_user_idle_seconds() -> float:
    """Return seconds elapsed since the user's last keyboard or mouse input.

    Uses only OS idle counters (GetLastInputInfo / CoreGraphics), never captures keystrokes.
    """
    if IS_WINDOWS:
        try:
            lii = _LASTINPUTINFO()
            lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
            if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
                tick = ctypes.windll.kernel32.GetTickCount()
                elapsed_ms = (int(tick) - int(lii.dwTime)) & 0xFFFFFFFF
                return max(0.0, elapsed_ms / 1000.0)
        except Exception:
            return 0.0
        return 0.0

    if IS_MACOS:
        try:
            cg = ctypes.cdll.LoadLibrary(
                "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
            )
            cg.CGEventSourceSecondsSinceLastEventType.argtypes = [
                ctypes.c_int32,
                ctypes.c_uint32,
            ]
            cg.CGEventSourceSecondsSinceLastEventType.restype = ctypes.c_double
            # kCGEventSourceStateCombinedSessionState = 0, kCGAnyInputEventType = ~0 (0xFFFFFFFF)
            secs = float(cg.CGEventSourceSecondsSinceLastEventType(0, 0xFFFFFFFF))
            return max(0.0, secs)
        except Exception:
            return 0.0

    return 0.0


def trim_process_memory() -> None:
    """Run garbage collection and hint OS allocator to release unused physical RAM pages."""
    gc.collect()
    if IS_WINDOWS:
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            handle = kernel32.GetCurrentProcess()
            psapi = ctypes.windll.psapi
            psapi.EmptyWorkingSet.argtypes = [wintypes.HANDLE]
            psapi.EmptyWorkingSet.restype = wintypes.BOOL
            psapi.EmptyWorkingSet(handle)
        except Exception:
            pass
    elif IS_MACOS:
        try:
            libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
            if hasattr(libc, "malloc_zone_pressure_relief"):
                libc.malloc_zone_pressure_relief.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
                libc.malloc_zone_pressure_relief(None, 0)
        except Exception:
            pass


def configure_macos_overlay_window(widget) -> None:
    """Allow overlay & speech bubble to float across macOS Spaces cleanly (Cocoa only)."""
    if not IS_MACOS:
        return
    try:
        from PySide6.QtGui import QGuiApplication

        # Guard against offscreen/headless Qt platforms where winId() is NOT an NSView* pointer
        if QGuiApplication.platformName().lower() != "cocoa":
            return
        win_id = int(widget.winId())
        if win_id < 0x10000:
            return

        import objc  # type: ignore[import-not-found]
        from AppKit import (  # type: ignore[import-not-found]
            NSFloatingWindowLevel,
            NSWindowCollectionBehaviorCanJoinAllSpaces,
            NSWindowCollectionBehaviorFullScreenAuxiliary,
        )

        ns_view = objc.objc_object(c_void_p=win_id)
        ns_win = ns_view.window() if hasattr(ns_view, "window") else None
        if ns_win is not None:
            ns_win.setLevel_(NSFloatingWindowLevel)
            ns_win.setCollectionBehavior_(
                NSWindowCollectionBehaviorCanJoinAllSpaces
                | NSWindowCollectionBehaviorFullScreenAuxiliary
            )
            ns_win.setHasShadow_(False)
    except Exception:
        pass


def open_directory(path: Path) -> None:
    """Open a local folder in Windows Explorer / macOS Finder / Linux file manager."""
    try:
        if IS_WINDOWS:
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif IS_MACOS:
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except Exception:
        pass
