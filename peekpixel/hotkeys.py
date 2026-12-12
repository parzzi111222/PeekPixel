"""Native Windows global hotkeys via RegisterHotKey + Qt native event filter."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Callable

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

_SPECIAL_VK: dict[str, int] = {
    "SPACE": 0x20,
    "TAB": 0x09,
    "ENTER": 0x0D,
    "RETURN": 0x0D,
    "ESC": 0x1B,
    "ESCAPE": 0x1B,
    "BACKSPACE": 0x08,
    "DELETE": 0x2E,
    "DEL": 0x2E,
    "INSERT": 0x2D,
    "INS": 0x2D,
    "HOME": 0x24,
    "END": 0x23,
    "PAGEUP": 0x21,
    "PGUP": 0x21,
    "PAGEDOWN": 0x22,
    "PGDN": 0x22,
    "UP": 0x26,
    "DOWN": 0x28,
    "LEFT": 0x25,
    "RIGHT": 0x27,
    "OEM_3": 0xC0,
    "`": 0xC0,
    "~": 0xC0,
}
for _i in range(1, 13):
    _SPECIAL_VK[f"F{_i}"] = 0x6F + _i


def parse_hotkey(combo: str) -> tuple[int, int] | None:
    """Parse hotkey string like 'Ctrl+Shift+E' into (modifiers, vk_code)."""
    if not combo or not combo.strip():
        return None
    parts = [p.strip().upper() for p in combo.split("+") if p.strip()]
    if not parts:
        return None

    mods = 0
    vk = 0
    for token in parts:
        if token in ("CTRL", "CONTROL"):
            mods |= MOD_CONTROL
        elif token == "SHIFT":
            mods |= MOD_SHIFT
        elif token == "ALT":
            mods |= MOD_ALT
        elif token in ("WIN", "META", "SUPER"):
            mods |= MOD_WIN
        elif len(token) == 1 and ("A" <= token <= "Z" or "0" <= token <= "9"):
            vk = ord(token)
        elif token in _SPECIAL_VK:
            vk = _SPECIAL_VK[token]
        else:
            return None

    if vk == 0:
        return None
    return mods, vk


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
    ]


class _HotkeyNativeFilter(QAbstractNativeEventFilter):
    def __init__(self, on_hotkey_id: Callable[[int], None]) -> None:
        super().__init__()
        self._on_hotkey_id = on_hotkey_id

    def nativeEventFilter(self, event_type, message):  # type: ignore[override]
        try:
            if bytes(event_type) in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                msg_ptr = int(message)
                msg = ctypes.cast(msg_ptr, ctypes.POINTER(_MSG)).contents
                if msg.message == WM_HOTKEY:
                    self._on_hotkey_id(int(msg.wParam))
                    return True, 0
        except Exception:
            pass
        return False, 0


class GlobalHotkeyManager(QObject):
    """Registers and dispatches Windows global hotkeys cleanly inside Qt."""

    triggered = Signal(str)

    def __init__(self, app_instance) -> None:
        super().__init__()
        self._app = app_instance
        self._next_id = 1001
        self._id_to_name: dict[int, str] = {}
        self._name_to_id: dict[str, int] = {}
        self._filter = _HotkeyNativeFilter(self._dispatch)
        if self._app is not None:
            self._app.installNativeEventFilter(self._filter)

    def _dispatch(self, hotkey_id: int) -> None:
        name = self._id_to_name.get(hotkey_id)
        if name:
            self.triggered.emit(name)

    def register(self, name: str, combo: str) -> tuple[bool, str]:
        self.unregister(name)
        parsed = parse_hotkey(combo)
        if parsed is None:
            return False, f"Некорректная комбинация клавиш: {combo}"
        mods, vk = parsed
        hk_id = self._next_id
        self._next_id += 1
        try:
            ok = bool(
                ctypes.windll.user32.RegisterHotKey(None, hk_id, mods | MOD_NOREPEAT, vk)
            )
        except Exception as exc:
            return False, f"Ошибка RegisterHotKey: {exc}"
        if not ok:
            return False, f"Комбинация {combo} уже занята другим приложением"
        self._id_to_name[hk_id] = name
        self._name_to_id[name] = hk_id
        return True, f"Зарегистрировано: {combo}"

    def unregister(self, name: str) -> None:
        hk_id = self._name_to_id.pop(name, None)
        if hk_id is not None:
            self._id_to_name.pop(hk_id, None)
            try:
                ctypes.windll.user32.UnregisterHotKey(None, hk_id)
            except Exception:
                pass

    def unregister_all(self) -> None:
        for name in list(self._name_to_id.keys()):
            self.unregister(name)

    def cleanup(self) -> None:
        self.unregister_all()
        if self._app is not None:
            try:
                self._app.removeNativeEventFilter(self._filter)
            except Exception:
                pass
