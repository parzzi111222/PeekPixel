"""Privacy exclusion engine, password-field checks, and fullscreen/gaming detection."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
from datetime import datetime, timezone

from peekpixel.config import PrivacySettings


@dataclass
class WindowContext:
    hwnd: int = 0
    process_name: str = ""
    window_title: str = ""
    is_password_field: bool = False
    focused_control_name: str = ""


@dataclass
class PrivacyDecision:
    allowed: bool
    reason: str = ""
    matched_rule: str = ""


@dataclass
class BlockedEvent:
    timestamp: str
    reason: str
    matched_rule: str


class PrivacyGuard:
    """Enforces on-demand exclusion rules before any text/screen capture occurs."""

    def __init__(self, settings: PrivacySettings) -> None:
        self.settings = settings
        self.audit_log: list[BlockedEvent] = []

    def update_settings(self, settings: PrivacySettings) -> None:
        self.settings = settings

    def check(self, ctx: WindowContext) -> PrivacyDecision:
        if self.settings.block_password_fields and ctx.is_password_field:
            return self._record_block(
                "Обнаружено поле ввода пароля", "password_field"
            )

        proc_lower = (ctx.process_name or "").strip().lower()
        if proc_lower:
            for raw_rule in self.settings.excluded_processes:
                rule = raw_rule.strip().lower()
                if not rule:
                    continue
                if proc_lower == rule or proc_lower == f"{rule}.exe" or f"{proc_lower}.exe" == rule:
                    return self._record_block(
                        f"Приложение «{ctx.process_name}» находится в списке исключений",
                        f"process:{rule}",
                    )

        title_lower = (ctx.window_title or "").strip().lower()
        if title_lower:
            for raw_kw in self.settings.excluded_title_keywords:
                kw = raw_kw.strip().lower()
                if kw and kw in title_lower:
                    return self._record_block(
                        f"Окно скрыто правилом заголовка «{kw}»",
                        f"title:{kw}",
                    )

        ctrl_lower = (ctx.focused_control_name or "").strip().lower()
        if self.settings.block_password_fields and ctrl_lower:
            for pw_hint in ("password", "пароль", "passcode", "cvv", "pin code"):
                if pw_hint in ctrl_lower:
                    return self._record_block(
                        "Обнаружено защищённое поле ввода",
                        f"control:{pw_hint}",
                    )

        return PrivacyDecision(allowed=True)

    def _record_block(self, reason: str, rule: str) -> PrivacyDecision:
        # Never store sensitive text or window content — only timestamp and rule name.
        self.audit_log.append(
            BlockedEvent(
                timestamp=datetime.now(timezone.utc).strftime("%H:%M:%S"),
                reason=reason,
                matched_rule=rule,
            )
        )
        if len(self.audit_log) > 50:
            self.audit_log = self.audit_log[-50:]
        return PrivacyDecision(allowed=False, reason=reason, matched_rule=rule)


# --- Lightweight Windows Fullscreen / Gaming Detector (no screen content reading) ---

QUNS_BUSY = 2
QUNS_RUNNING_D3D_FULL_SCREEN = 3
QUNS_PRESENTATION_MODE = 4

_DESKTOP_CLASSES = frozenset(
    {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "DV2ControlHost"}
)


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def is_fullscreen_or_game_active(own_pid: int | None = None) -> bool:
    """Detect whether a fullscreen app/game is currently focused on Windows.

    Inspects ONLY window geometry and shell notification state (never pixels or text).
    """
    try:
        shell32 = ctypes.windll.shell32
        state = ctypes.c_int(0)
        if shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0:
            if state.value in (
                QUNS_RUNNING_D3D_FULL_SCREEN,
                QUNS_PRESENTATION_MODE,
                QUNS_BUSY,
            ):
                return True
    except Exception:
        pass

    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False

        if own_pid is not None:
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == own_pid:
                return False

        cls_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls_buf, 256)
        if cls_buf.value in _DESKTOP_CLASSES:
            return False

        rect = _RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False

        MONITOR_DEFAULTTONEAREST = 2
        hmon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
        if not hmon:
            return False

        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return False

        mon = mi.rcMonitor
        mon_w = mon.right - mon.left
        mon_h = mon.bottom - mon.top
        win_w = rect.right - rect.left
        win_h = rect.bottom - rect.top
        if mon_w <= 0 or mon_h <= 0:
            return False

        covers_monitor = (
            rect.left <= mon.left + 2
            and rect.top <= mon.top + 2
            and rect.right >= mon.right - 2
            and rect.bottom >= mon.bottom - 2
            and win_w >= mon_w - 4
            and win_h >= mon_h - 4
        )
        return bool(covers_monitor)
    except Exception:
        return False
