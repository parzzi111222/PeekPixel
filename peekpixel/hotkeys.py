"""Cross-platform global hotkeys: Windows RegisterHotKey + macOS Carbon RegisterEventHotKey."""

from __future__ import annotations

import ctypes
from typing import Callable

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal

from peekpixel.platform_utils import IS_MACOS, IS_WINDOWS

# --- Windows VK & modifier constants ---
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

# --- macOS Carbon virtual keycodes & modifiers ---
_MAC_CMD_KEY = 1 << 8
_MAC_SHIFT_KEY = 1 << 9
_MAC_OPTION_KEY = 1 << 11
_MAC_CTRL_KEY = 1 << 12

_MAC_KEYCODES: dict[str, int] = {
    "A": 0x00, "S": 0x01, "D": 0x02, "F": 0x03, "H": 0x04, "G": 0x05, "Z": 0x06,
    "X": 0x07, "C": 0x08, "V": 0x09, "B": 0x0B, "Q": 0x0C, "W": 0x0D, "E": 0x0E,
    "R": 0x0F, "Y": 0x10, "T": 0x11, "1": 0x12, "2": 0x13, "3": 0x14, "4": 0x15,
    "6": 0x16, "5": 0x17, "9": 0x19, "7": 0x1A, "8": 0x1C, "0": 0x1D, "O": 0x1F,
    "U": 0x20, "I": 0x22, "P": 0x23, "L": 0x25, "J": 0x26, "K": 0x28, "N": 0x2D,
    "M": 0x2E, "SPACE": 0x31, "F1": 0x7A, "F2": 0x78, "F3": 0x63, "F4": 0x76,
    "F5": 0x60, "F6": 0x61, "F7": 0x62, "F8": 0x64, "F9": 0x65, "F10": 0x6D,
    "F11": 0x67, "F12": 0x6F,
}


def parse_hotkey(combo: str) -> tuple[int, int] | None:
    """Parse hotkey string like 'Ctrl+Shift+E' into Windows (modifiers, vk_code)."""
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
        elif token in ("ALT", "OPTION", "OPT"):
            mods |= MOD_ALT
        elif token in ("WIN", "META", "SUPER", "CMD", "COMMAND"):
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


def parse_macos_hotkey(combo: str) -> tuple[int, int] | None:
    """Parse hotkey string like 'Cmd+Shift+E' into macOS Carbon (modifiers, keycode)."""
    if not combo or not combo.strip():
        return None
    parts = [p.strip().upper() for p in combo.split("+") if p.strip()]
    if not parts:
        return None

    mods = 0
    kc = -1
    for token in parts:
        if token in ("CMD", "COMMAND", "META", "SUPER", "WIN"):
            mods |= _MAC_CMD_KEY
        elif token in ("CTRL", "CONTROL"):
            mods |= _MAC_CTRL_KEY
        elif token == "SHIFT":
            mods |= _MAC_SHIFT_KEY
        elif token in ("ALT", "OPTION", "OPT"):
            mods |= _MAC_OPTION_KEY
        elif token in _MAC_KEYCODES:
            kc = _MAC_KEYCODES[token]
        else:
            return None

    if kc < 0:
        return None
    return mods, kc


if IS_WINDOWS:
    from ctypes import wintypes

    class _MSG(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("message", wintypes.UINT),
            ("wParam", wintypes.WPARAM),
            ("lParam", wintypes.LPARAM),
            ("time", wintypes.DWORD),
            ("pt", wintypes.POINT),
        ]

    class _WindowsHotkeyFilter(QAbstractNativeEventFilter):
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


if IS_MACOS:
    class _EventTypeSpec(ctypes.Structure):
        _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]

    class _EventHotKeyID(ctypes.Structure):
        _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]

    _EVENT_HANDLER_PROC = ctypes.CFUNCTYPE(
        ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
    )


class GlobalHotkeyManager(QObject):
    """Registers and dispatches OS-native global hotkeys cleanly inside Qt."""

    triggered = Signal(str)

    def __init__(self, app_instance) -> None:
        super().__init__()
        self._app = app_instance
        self._next_id = 1001
        self._id_to_name: dict[int, str] = {}
        self._name_to_id: dict[str, int] = {}
        self._filter = None
        self._mac_carbon = None
        self._mac_refs: dict[int, ctypes.c_void_p] = {}
        self._mac_handler_ref = None
        self._mac_handler_cb = None

        if IS_WINDOWS and self._app is not None:
            self._filter = _WindowsHotkeyFilter(self._dispatch)
            self._app.installNativeEventFilter(self._filter)
        elif IS_MACOS:
            self._init_macos_carbon()

    def _init_macos_carbon(self) -> None:
        try:
            carbon = ctypes.cdll.LoadLibrary(
                "/System/Library/Frameworks/Carbon.framework/Carbon"
            )
            carbon.GetApplicationEventTarget.restype = ctypes.c_void_p
            carbon.InstallEventHandler.argtypes = [
                ctypes.c_void_p,
                _EVENT_HANDLER_PROC,
                ctypes.c_uint32,
                ctypes.POINTER(_EventTypeSpec),
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
            ]
            carbon.InstallEventHandler.restype = ctypes.c_int32
            carbon.GetEventParameter.argtypes = [
                ctypes.c_void_p,
                ctypes.c_uint32,
                ctypes.c_uint32,
                ctypes.c_void_p,
                ctypes.c_uint32,
                ctypes.c_void_p,
                ctypes.c_void_p,
            ]
            carbon.RegisterEventHotKey.argtypes = [
                ctypes.c_uint32,
                ctypes.c_uint32,
                _EventHotKeyID,
                ctypes.c_void_p,
                ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_void_p),
            ]
            carbon.RegisterEventHotKey.restype = ctypes.c_int32
            carbon.UnregisterEventHotKey.argtypes = [ctypes.c_void_p]

            def _handler(_next_handler, event_ref, _user_data):
                hk_id = _EventHotKeyID()
                # kEventParamDirectObject = '----' (0x2D2D2D2D), typeEventHotKeyID = 'hkid' (0x686B6964)
                status = carbon.GetEventParameter(
                    event_ref,
                    0x2D2D2D2D,
                    0x686B6964,
                    None,
                    ctypes.sizeof(_EventHotKeyID),
                    None,
                    ctypes.byref(hk_id),
                )
                if status == 0:
                    self._dispatch(int(hk_id.id))
                return 0

            self._mac_handler_cb = _EVENT_HANDLER_PROC(_handler)
            # kEventClassKeyboard = 'keyb' (0x6B657962), kEventHotKeyPressed = 5
            spec = _EventTypeSpec(0x6B657962, 5)
            href = ctypes.c_void_p()
            res = carbon.InstallEventHandler(
                carbon.GetApplicationEventTarget(),
                self._mac_handler_cb,
                1,
                ctypes.byref(spec),
                None,
                ctypes.byref(href),
            )
            if res == 0:
                self._mac_carbon = carbon
                self._mac_handler_ref = href
        except Exception:
            self._mac_carbon = None

    def _dispatch(self, hotkey_id: int) -> None:
        name = self._id_to_name.get(hotkey_id)
        if name:
            self.triggered.emit(name)

    def register(self, name: str, combo: str) -> tuple[bool, str]:
        self.unregister(name)

        if IS_WINDOWS:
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

        if IS_MACOS and self._mac_carbon is not None:
            parsed = parse_macos_hotkey(combo)
            if parsed is None:
                return False, f"Некорректная комбинация клавиш: {combo}"
            mods, kc = parsed
            hk_id = self._next_id
            self._next_id += 1
            hk_struct = _EventHotKeyID(0x504B5058, hk_id)  # 'PKPX'
            ref = ctypes.c_void_p()
            status = self._mac_carbon.RegisterEventHotKey(
                kc,
                mods,
                hk_struct,
                self._mac_carbon.GetApplicationEventTarget(),
                0,
                ctypes.byref(ref),
            )
            if status != 0:
                return False, f"Комбинация {combo} не зарегистрирована (код {status})"
            self._id_to_name[hk_id] = name
            self._name_to_id[name] = hk_id
            self._mac_refs[hk_id] = ref
            return True, f"Зарегистрировано: {combo}"

        return False, "Глобальные хоткеи недоступны на этой платформе"

    def unregister(self, name: str) -> None:
        hk_id = self._name_to_id.pop(name, None)
        if hk_id is None:
            return
        self._id_to_name.pop(hk_id, None)
        if IS_WINDOWS:
            try:
                ctypes.windll.user32.UnregisterHotKey(None, hk_id)
            except Exception:
                pass
        elif IS_MACOS and self._mac_carbon is not None:
            ref = self._mac_refs.pop(hk_id, None)
            if ref is not None:
                try:
                    self._mac_carbon.UnregisterEventHotKey(ref)
                except Exception:
                    pass

    def unregister_all(self) -> None:
        for name in list(self._name_to_id.keys()):
            self.unregister(name)

    def cleanup(self) -> None:
        self.unregister_all()
        if IS_WINDOWS and self._app is not None and self._filter is not None:
            try:
                self._app.removeNativeEventFilter(self._filter)
            except Exception:
                pass
