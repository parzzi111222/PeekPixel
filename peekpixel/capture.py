"""On-demand text capture (Windows UI Automation, safe clipboard fallback, and local OCR)."""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import tempfile
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import psutil
from PIL import Image, ImageEnhance, ImageOps

from peekpixel.config import CaptureSettings
from peekpixel.privacy import PrivacyGuard, WindowContext

# Win32 constants
GWL_STYLE = -16
ES_PASSWORD = 0x0020
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
VK_CONTROL = 0x11
VK_SHIFT = 0x10
VK_MENU = 0x12
VK_LWIN = 0x5B
VK_C = 0x43


@dataclass
class CaptureResult:
    text: str = ""
    context_sentence: str = ""
    window_title: str = ""
    process_name: str = ""
    method: str = ""  # uia | clipboard | ocr_tesseract | ocr_winrt | manual
    blocked: bool = False
    block_reason: str = ""
    error: str = ""


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("ki", _KEYBDINPUT),
        ("mi", _MOUSEINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUT_UNION)]


def _get_window_title(hwnd: int) -> str:
    if not hwnd:
        return ""
    user32 = ctypes.windll.user32
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value.strip()


def _get_process_name_for_hwnd(hwnd: int) -> tuple[int, str]:
    if not hwnd:
        return 0, ""
    pid = wintypes.DWORD(0)
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    pid_val = int(pid.value)
    if pid_val <= 0:
        return 0, ""
    try:
        return pid_val, psutil.Process(pid_val).name()
    except Exception:
        return pid_val, ""


def _check_win32_password_focus(hwnd: int) -> bool:
    """Fast Win32 check for ES_PASSWORD on focused child edit control."""
    try:
        user32 = ctypes.windll.user32
        tid = user32.GetWindowThreadProcessId(hwnd, None)
        if not tid:
            return False
        gti = _GUITHREADINFO()
        gti.cbSize = ctypes.sizeof(_GUITHREADINFO)
        if not user32.GetGUIThreadInfo(tid, ctypes.byref(gti)):
            return False
        focus_hwnd = gti.hwndFocus or hwnd
        if not focus_hwnd:
            return False
        style = user32.GetWindowLongW(focus_hwnd, GWL_STYLE)
        if style & ES_PASSWORD:
            return True
    except Exception:
        pass
    return False


def _inspect_uia_focused_element() -> tuple[bool, str, str, str]:
    """Use Windows UI Automation (on demand) to inspect password flag + selection + context.

    Returns (is_password, control_name, selected_text, context_text).
    """
    is_password = False
    control_name = ""
    selected_text = ""
    context_text = ""

    try:
        import comtypes
        import comtypes.client

        comtypes.CoInitialize()
        try:
            uia_mod = comtypes.client.GetModule("UIAutomationCore.dll")
            uia = comtypes.client.CreateObject(
                "{ff48dba4-60ef-4201-aa87-54103eef594e}",
                interface=uia_mod.IUIAutomation,
            )
            elem = uia.GetFocusedElement()
            if not elem:
                return False, "", "", ""

            try:
                is_password = bool(elem.CurrentIsPassword)
            except Exception:
                is_password = False

            try:
                control_name = str(elem.CurrentName or "")
            except Exception:
                control_name = ""

            if is_password:
                return True, control_name, "", ""

            # Try TextPattern (10014) for clean non-destructive selection + surrounding paragraph
            try:
                pat_unk = elem.GetCurrentPattern(10014)  # UIA_TextPatternId
                if pat_unk:
                    text_pat = pat_unk.QueryInterface(uia_mod.IUIAutomationTextPattern)
                    sel_arr = text_pat.GetSelection()
                    if sel_arr and sel_arr.Length > 0:
                        rng = sel_arr.GetElement(0)
                        sel = str(rng.GetText(500) or "").strip()
                        if sel:
                            selected_text = sel
                            try:
                                ctx_rng = rng.Clone()
                                # Expand to enclosing paragraph (unit 4) or line (unit 3)
                                ctx_rng.ExpandToEnclosingUnit(4)
                                ctx = str(ctx_rng.GetText(900) or "").strip()
                                if ctx and len(ctx) >= len(sel):
                                    context_text = ctx
                            except Exception:
                                context_text = sel
            except Exception:
                pass
        finally:
            try:
                comtypes.CoUninitialize()
            except Exception:
                pass
    except Exception:
        pass

    return is_password, control_name, selected_text, context_text


def inspect_foreground_window(target_hwnd: int | None = None) -> tuple[WindowContext, str, str]:
    """Inspect active window context & UIA selection on demand."""
    hwnd = target_hwnd or int(ctypes.windll.user32.GetForegroundWindow() or 0)
    title = _get_window_title(hwnd)
    _, proc_name = _get_process_name_for_hwnd(hwnd)

    win32_pw = _check_win32_password_focus(hwnd)
    uia_pw, ctrl_name, uia_sel, uia_ctx = _inspect_uia_focused_element()

    ctx = WindowContext(
        hwnd=hwnd,
        process_name=proc_name,
        window_title=title,
        is_password_field=win32_pw or uia_pw,
        focused_control_name=ctrl_name,
    )
    return ctx, uia_sel, uia_ctx


def _get_clipboard_text() -> str | None:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    user32.GetClipboardData.restype = wintypes.HGLOBAL

    if not user32.OpenClipboard(None):
        return None
    try:
        if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return None
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def _set_clipboard_text(text: str) -> None:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HGLOBAL]

    if not user32.OpenClipboard(None):
        return
    try:
        user32.EmptyClipboard()
        encoded = (text + "\0").encode("utf-16-le")
        hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
        if not hmem:
            return
        ptr = kernel32.GlobalLock(hmem)
        if ptr:
            ctypes.memmove(ptr, encoded, len(encoded))
            kernel32.GlobalUnlock(hmem)
            user32.SetClipboardData(CF_UNICODETEXT, hmem)
    finally:
        user32.CloseClipboard()


def _send_ctrl_c() -> None:
    """Release held modifiers briefly and synthesize Ctrl+C to copy active selection."""
    user32 = ctypes.windll.user32

    def make_key(vk: int, key_up: bool = False) -> _INPUT:
        inp = _INPUT()
        inp.type = INPUT_KEYBOARD
        inp.union.ki = _KEYBDINPUT(
            wVk=vk,
            wScan=0,
            dwFlags=KEYEVENTF_KEYUP if key_up else 0,
            time=0,
            dwExtraInfo=0,
        )
        return inp

    # Ensure Shift/Alt/Win from the global hotkey don't turn Ctrl+C into Ctrl+Shift+C
    seq = [
        make_key(VK_SHIFT, True),
        make_key(VK_MENU, True),
        make_key(VK_LWIN, True),
        make_key(VK_CONTROL, False),
        make_key(VK_C, False),
        make_key(VK_C, True),
        make_key(VK_CONTROL, True),
    ]
    arr = (_INPUT * len(seq))(*seq)
    user32.SendInput(len(seq), ctypes.byref(arr), ctypes.sizeof(_INPUT))


def _capture_selection_via_clipboard() -> str:
    """Safely copy active selection while preserving and restoring the user's clipboard."""
    prev_text = _get_clipboard_text()
    sentinel = f"__PEEKPIXEL_SENTINEL_{time.time_ns()}__"
    _set_clipboard_text(sentinel)
    time.sleep(0.03)
    _send_ctrl_c()
    copied = ""
    for _ in range(8):
        time.sleep(0.035)
        current = _get_clipboard_text()
        if current and current != sentinel:
            copied = current.strip()
            break

    # Restore previous clipboard contents cleanly
    if prev_text is not None:
        _set_clipboard_text(prev_text)
    else:
        _set_clipboard_text("")
    return copied


def capture_active_text(
    privacy_guard: PrivacyGuard,
    settings: CaptureSettings,
    *,
    allow_ctrl_c: bool = True,
    target_hwnd: int | None = None,
) -> CaptureResult:
    """Perform privacy-checked on-demand capture from the active Windows application."""
    ctx, uia_sel, uia_ctx = inspect_foreground_window(target_hwnd=target_hwnd)
    decision = privacy_guard.check(ctx)
    if not decision.allowed:
        return CaptureResult(
            window_title=ctx.window_title,
            process_name=ctx.process_name,
            blocked=True,
            block_reason=decision.reason,
        )

    if uia_sel:
        return CaptureResult(
            text=uia_sel[:500],
            context_sentence=(uia_ctx or uia_sel)[:900],
            window_title=ctx.window_title,
            process_name=ctx.process_name,
            method="uia",
        )

    if allow_ctrl_c and settings.allow_clipboard_fallback:
        copied = _capture_selection_via_clipboard()
        if copied:
            return CaptureResult(
                text=copied[:500],
                context_sentence=copied[:900],
                window_title=ctx.window_title,
                process_name=ctx.process_name,
                method="clipboard",
            )

    return CaptureResult(
        text="",
        context_sentence="",
        window_title=ctx.window_title,
        process_name=ctx.process_name,
        method="none",
    )


# --- Local Dual-Engine OCR (Tesseract + Windows 10/11 built-in WinRT OCR) ---


def find_tesseract_executable(custom_path: str = "") -> str | None:
    if custom_path and Path(custom_path).is_file():
        return custom_path
    found = shutil.which("tesseract")
    if found:
        return found
    common_paths = [
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        str(Path.home() / "AppData" / "Local" / "Programs" / "Tesseract-OCR" / "tesseract.exe"),
    ]
    for candidate in common_paths:
        if Path(candidate).is_file():
            return candidate
    return None


def preprocess_for_ocr(image: Image.Image) -> Image.Image:
    """Enhance screen snippet for crisp OCR (handles dark mode & YouTube subtitles)."""
    rgb = image.convert("RGB")
    w, h = rgb.size
    # Upscale small text snippets for dramatically better OCR accuracy
    scale = 1
    if max(w, h) < 700:
        scale = 3 if min(w, h) < 120 else 2
    if scale > 1:
        rgb = rgb.resize((w * scale, h * scale), Image.Resampling.LANCZOS)

    gray = ImageOps.grayscale(rgb)
    arr = np.array(gray, dtype=np.uint8)
    # If mostly dark background with light text (dark mode / subtitles), invert to dark-on-light
    if float(np.mean(arr)) < 120.0:
        gray = ImageOps.invert(gray)

    gray = ImageOps.autocontrast(gray, cutoff=1)
    gray = ImageEnhance.Sharpness(gray).enhance(1.6)
    return gray


def _clean_ocr_text(raw: str) -> str:
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in raw.splitlines()]
    lines = [ln for ln in lines if ln]
    return " ".join(lines).strip()


def _ocr_with_tesseract(image: Image.Image, settings: CaptureSettings) -> str:
    import pytesseract

    exe = find_tesseract_executable(settings.tesseract_path)
    if not exe:
        raise FileNotFoundError("Tesseract OCR executable not found")
    pytesseract.pytesseract.tesseract_cmd = exe

    prepared = preprocess_for_ocr(image)
    langs = settings.ocr_languages.strip() or "eng"
    # Verify requested langs or fall back to eng
    try:
        text = pytesseract.image_to_string(
            prepared, lang=langs, config="--oem 3 --psm 6"
        )
    except pytesseract.TesseractError:
        text = pytesseract.image_to_string(
            prepared, lang="eng", config="--oem 3 --psm 6"
        )
    return _clean_ocr_text(text)


def _ocr_with_winrt(image: Image.Image) -> str:
    """Use Windows 10/11 built-in Windows.Media.Ocr (zero external installs required)."""
    prepared = preprocess_for_ocr(image)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            tmp_path = tmp.name
        prepared.save(tmp_path, format="PNG")

        ps_script = r"""
param([string]$ImgPath)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]

function Await($WinRtTask, $ResultType) {
    $asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    })[0]
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ImgPath)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('en-US'))
if (-not $engine) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
}
$result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Write-Output $result.Text
"""
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                f"& {{ {ps_script} }} -ImgPath '{tmp_path}'",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip() or "Windows OCR failed")
        return _clean_ocr_text(proc.stdout)
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def run_ocr_on_image(
    image: Image.Image, settings: CaptureSettings
) -> tuple[str, str, str]:
    """Recognize text from a screen region image.

    Returns (text, engine_used, error_message).
    """
    engine = settings.ocr_engine

    if engine in ("auto", "tesseract"):
        if find_tesseract_executable(settings.tesseract_path):
            try:
                txt = _ocr_with_tesseract(image, settings)
                return txt, "ocr_tesseract", ""
            except Exception as exc:
                if engine == "tesseract":
                    return "", "ocr_tesseract", f"Ошибка Tesseract OCR: {exc}"

    if engine in ("auto", "winrt"):
        try:
            txt = _ocr_with_winrt(image)
            return txt, "ocr_winrt", ""
        except Exception as exc:
            return "", "ocr_winrt", f"Ошибка Windows OCR: {exc}"

    return (
        "",
        "none",
        "OCR движок не найден. Установите Tesseract OCR или выберите Windows OCR в настройках.",
    )
