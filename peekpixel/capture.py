"""Cross-platform text capture (Windows UIA / macOS Accessibility, clipboard fallback) and local OCR.

Heavy libraries (PIL, numpy, pytesseract, comtypes, psutil) are imported lazily to keep idle RAM minimal.
"""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from peekpixel.config import CaptureSettings
from peekpixel.platform_utils import IS_MACOS, IS_WINDOWS
from peekpixel.privacy import PrivacyGuard, WindowContext

if TYPE_CHECKING:
    from PIL import Image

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
    method: str = ""  # uia | macos_ax | clipboard | ocr_tesseract | ocr_winrt | ocr_macos_vision | manual
    blocked: bool = False
    block_reason: str = ""
    error: str = ""


@dataclass
class WindowQuizContext:
    """Lightweight, privacy-checked context of the open window used during user pauses."""

    allowed: bool = False
    block_reason: str = ""
    process_name: str = ""
    window_title: str = ""
    context_snippet: str = ""


if IS_WINDOWS:
    from ctypes import wintypes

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


# --- Windows Window Inspection & UI Automation ---


def _win_get_window_title(hwnd: int) -> str:
    if not hwnd:
        return ""
    user32 = ctypes.windll.user32
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value.strip()


def _win_get_process_name_for_hwnd(hwnd: int) -> tuple[int, str]:
    if not hwnd:
        return 0, ""
    pid = wintypes.DWORD(0)
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    pid_val = int(pid.value)
    if pid_val <= 0:
        return 0, ""
    # Lightweight Win32 QueryFullProcessImageNameW avoids importing psutil on hot paths!
    try:
        kernel32 = ctypes.windll.kernel32
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid_val)
        if hproc:
            try:
                buf = ctypes.create_unicode_buffer(512)
                size = wintypes.DWORD(512)
                if kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
                    return pid_val, Path(buf.value).name
            finally:
                kernel32.CloseHandle(hproc)
    except Exception:
        pass
    try:
        import psutil

        return pid_val, psutil.Process(pid_val).name()
    except Exception:
        return pid_val, ""


def _win_check_password_focus(hwnd: int) -> bool:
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
        return bool(style & ES_PASSWORD)
    except Exception:
        return False


def _win_inspect_uia(include_doc_snippet: bool = False) -> tuple[bool, str, str, str, str]:
    """Use Windows UI Automation on demand.

    Returns (is_password, control_name, selected_text, context_text, doc_snippet).
    """
    is_password = False
    control_name = ""
    selected_text = ""
    context_text = ""
    doc_snippet = ""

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
                return False, "", "", "", ""

            try:
                is_password = bool(elem.CurrentIsPassword)
            except Exception:
                is_password = False

            try:
                control_name = str(elem.CurrentName or "")
            except Exception:
                control_name = ""

            if is_password:
                return True, control_name, "", "", ""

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
                                ctx_rng.ExpandToEnclosingUnit(4)
                                ctx = str(ctx_rng.GetText(900) or "").strip()
                                if ctx and len(ctx) >= len(sel):
                                    context_text = ctx
                            except Exception:
                                context_text = sel
                    if include_doc_snippet:
                        try:
                            doc_rng = text_pat.DocumentRange
                            if doc_rng:
                                doc_snippet = str(doc_rng.GetText(800) or "").strip()
                        except Exception:
                            pass
            except Exception:
                pass
        finally:
            try:
                comtypes.CoUninitialize()
            except Exception:
                pass
    except Exception:
        pass

    return is_password, control_name, selected_text, context_text, doc_snippet


def _win_get_clipboard_text() -> str | None:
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


def _win_set_clipboard_text(text: str) -> None:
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


def _win_send_ctrl_c() -> None:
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


def _win_capture_selection_via_clipboard() -> str:
    prev_text = _win_get_clipboard_text()
    sentinel = f"__PEEKPIXEL_SENTINEL_{time.time_ns()}__"
    _win_set_clipboard_text(sentinel)
    time.sleep(0.03)
    _win_send_ctrl_c()
    copied = ""
    for _ in range(8):
        time.sleep(0.035)
        current = _win_get_clipboard_text()
        if current and current != sentinel:
            copied = current.strip()
            break

    if prev_text is not None:
        _win_set_clipboard_text(prev_text)
    else:
        _win_set_clipboard_text("")
    return copied


# --- macOS Window Inspection & Accessibility ---


def _macos_inspect_foreground() -> tuple[WindowContext, str, str]:
    """Inspect macOS active app, window title, password field, and AXSelectedText."""
    script = r'''
tell application "System Events"
    set frontApp to first application process whose frontmost is true
    set appName to name of frontApp
    set winTitle to ""
    try
        set winTitle to name of front window of frontApp
    end try
    set isPw to "false"
    set ctrlName to ""
    set selText to ""
    try
        set fe to value of attribute "AXFocusedUIElement" of frontApp
        try
            set sr to value of attribute "AXSubrole" of fe
            if sr is "AXSecureTextField" then set isPw to "true"
        end try
        try
            set ctrlName to (value of attribute "AXDescription" of fe) as text
        end try
        if isPw is "false" then
            try
                set selText to (value of attribute "AXSelectedText" of fe) as text
            end try
        end if
    end try
    return appName & "|||" & winTitle & "|||" & isPw & "|||" & ctrlName & "|||" & selText
end tell
'''
    try:
        proc = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=2.5,
        )
        parts = proc.stdout.strip().split("|||")
        if len(parts) >= 5:
            app_name, title, is_pw, ctrl_name, sel_text = parts[:5]
            ctx = WindowContext(
                hwnd=0,
                process_name=app_name.strip(),
                window_title=title.strip(),
                is_password_field=(is_pw.strip().lower() == "true"),
                focused_control_name=ctrl_name.strip(),
            )
            sel_clean = sel_text.strip()
            return ctx, sel_clean, sel_clean
    except Exception:
        pass
    return WindowContext(), "", ""


def _macos_capture_selection_via_clipboard() -> str:
    """Safely capture selection via Cmd+C on macOS while restoring prior clipboard."""
    try:
        prev = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=1.5).stdout
    except Exception:
        prev = ""

    sentinel = f"__PEEKPIXEL_SENTINEL_{time.time_ns()}__"
    try:
        subprocess.run(["pbcopy"], input=sentinel, text=True, timeout=1.5)
        subprocess.run(
            ["osascript", "-e", 'tell application "System Events" to keystroke "c" using command down'],
            capture_output=True,
            timeout=2.0,
        )
        copied = ""
        for _ in range(7):
            time.sleep(0.04)
            cur = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=1.5).stdout
            if cur and cur != sentinel:
                copied = cur.strip()
                break
        subprocess.run(["pbcopy"], input=prev, text=True, timeout=1.5)
        return copied
    except Exception:
        return ""


# --- Cross-Platform Public Capture API ---


def inspect_foreground_window(target_hwnd: int | None = None) -> tuple[WindowContext, str, str]:
    """Inspect active window context & Accessibility/UIA selection on demand."""
    if IS_WINDOWS:
        hwnd = target_hwnd or int(ctypes.windll.user32.GetForegroundWindow() or 0)
        title = _win_get_window_title(hwnd)
        _, proc_name = _win_get_process_name_for_hwnd(hwnd)

        win32_pw = _win_check_password_focus(hwnd)
        uia_pw, ctrl_name, uia_sel, uia_ctx, _ = _win_inspect_uia(include_doc_snippet=False)

        ctx = WindowContext(
            hwnd=hwnd,
            process_name=proc_name,
            window_title=title,
            is_password_field=win32_pw or uia_pw,
            focused_control_name=ctrl_name,
        )
        return ctx, uia_sel, uia_ctx

    if IS_MACOS:
        return _macos_inspect_foreground()

    return WindowContext(), "", ""


def capture_window_context_for_quiz(
    privacy_guard: PrivacyGuard, *, own_pid: int | None = None
) -> WindowQuizContext:
    """Privacy-checked lightweight context read of the currently open window during user pauses.

    NEVER touches the clipboard and NEVER captures pixels/screenshots.
    """
    if IS_WINDOWS:
        hwnd = int(ctypes.windll.user32.GetForegroundWindow() or 0)
        if not hwnd:
            return WindowQuizContext(allowed=False, block_reason="Нет активного окна")
        pid, proc_name = _win_get_process_name_for_hwnd(hwnd)
        if own_pid is not None and pid == own_pid:
            return WindowQuizContext(allowed=False, block_reason="Активно окно PeekPixel")
        title = _win_get_window_title(hwnd)
        win32_pw = _win_check_password_focus(hwnd)
        uia_pw, ctrl_name, _, uia_ctx, doc_snippet = _win_inspect_uia(include_doc_snippet=True)
        ctx = WindowContext(
            hwnd=hwnd,
            process_name=proc_name,
            window_title=title,
            is_password_field=win32_pw or uia_pw,
            focused_control_name=ctrl_name,
        )
        decision = privacy_guard.check(ctx)
        if not decision.allowed:
            return WindowQuizContext(
                allowed=False,
                block_reason=decision.reason,
                process_name=proc_name,
                window_title=title,
            )
        snippet = (uia_ctx or doc_snippet or "").strip()[:700]
        if not title and not snippet:
            return WindowQuizContext(allowed=False, block_reason="Пустой контекст окна")
        return WindowQuizContext(
            allowed=True,
            process_name=proc_name,
            window_title=title,
            context_snippet=snippet,
        )

    if IS_MACOS:
        ctx, sel, _ = _macos_inspect_foreground()
        if not ctx.process_name or ctx.process_name.lower() in ("peekpixel", "python", "python3"):
            return WindowQuizContext(allowed=False, block_reason="Активно окно PeekPixel")
        decision = privacy_guard.check(ctx)
        if not decision.allowed:
            return WindowQuizContext(
                allowed=False,
                block_reason=decision.reason,
                process_name=ctx.process_name,
                window_title=ctx.window_title,
            )
        if not ctx.window_title and not sel:
            return WindowQuizContext(allowed=False, block_reason="Пустой контекст окна")
        return WindowQuizContext(
            allowed=True,
            process_name=ctx.process_name,
            window_title=ctx.window_title,
            context_snippet=sel[:700],
        )

    return WindowQuizContext(allowed=False, block_reason="Unsupported OS")


def capture_active_text(
    privacy_guard: PrivacyGuard,
    settings: CaptureSettings,
    *,
    allow_ctrl_c: bool = True,
    target_hwnd: int | None = None,
) -> CaptureResult:
    """Perform privacy-checked on-demand capture from the active application."""
    ctx, ax_sel, ax_ctx = inspect_foreground_window(target_hwnd=target_hwnd)
    decision = privacy_guard.check(ctx)
    if not decision.allowed:
        return CaptureResult(
            window_title=ctx.window_title,
            process_name=ctx.process_name,
            blocked=True,
            block_reason=decision.reason,
        )

    if ax_sel:
        return CaptureResult(
            text=ax_sel[:500],
            context_sentence=(ax_ctx or ax_sel)[:900],
            window_title=ctx.window_title,
            process_name=ctx.process_name,
            method="uia" if IS_WINDOWS else "macos_ax",
        )

    if allow_ctrl_c and settings.allow_clipboard_fallback:
        copied = (
            _win_capture_selection_via_clipboard()
            if IS_WINDOWS
            else (_macos_capture_selection_via_clipboard() if IS_MACOS else "")
        )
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


# --- Local Multi-Engine OCR (Tesseract + Windows WinRT OCR + macOS Apple Vision OCR) ---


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
        "/opt/homebrew/bin/tesseract",
        "/usr/local/bin/tesseract",
    ]
    for candidate in common_paths:
        if Path(candidate).is_file():
            return candidate
    return None


def preprocess_for_ocr(image: "Image.Image") -> "Image.Image":
    """Enhance screen snippet for crisp OCR (handles dark mode & YouTube subtitles)."""
    import numpy as np
    from PIL import Image, ImageEnhance, ImageOps

    rgb = image.convert("RGB")
    w, h = rgb.size
    scale = 1
    if max(w, h) < 700:
        scale = 3 if min(w, h) < 120 else 2
    if scale > 1:
        rgb = rgb.resize((w * scale, h * scale), Image.Resampling.LANCZOS)

    gray = ImageOps.grayscale(rgb)
    arr = np.array(gray, dtype=np.uint8)
    if float(np.mean(arr)) < 120.0:
        gray = ImageOps.invert(gray)

    gray = ImageOps.autocontrast(gray, cutoff=1)
    gray = ImageEnhance.Sharpness(gray).enhance(1.6)
    return gray


def _clean_ocr_text(raw: str) -> str:
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in raw.splitlines()]
    lines = [ln for ln in lines if ln]
    return " ".join(lines).strip()


def _ocr_with_tesseract(image: "Image.Image", settings: CaptureSettings) -> str:
    import pytesseract

    exe = find_tesseract_executable(settings.tesseract_path)
    if not exe:
        raise FileNotFoundError("Tesseract OCR executable not found")
    pytesseract.pytesseract.tesseract_cmd = exe

    prepared = preprocess_for_ocr(image)
    langs = settings.ocr_languages.strip() or "eng"
    try:
        text = pytesseract.image_to_string(
            prepared, lang=langs, config="--oem 3 --psm 6"
        )
    except pytesseract.TesseractError:
        text = pytesseract.image_to_string(
            prepared, lang="eng", config="--oem 3 --psm 6"
        )
    return _clean_ocr_text(text)


def _ocr_with_winrt(image: "Image.Image") -> str:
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


def _ocr_with_macos_vision(image: "Image.Image") -> str:
    """Use built-in macOS Apple Vision Framework (VNRecognizeTextRequest) with zero extra installs."""
    prepared = preprocess_for_ocr(image)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            tmp_path = tmp.name
        prepared.save(tmp_path, format="PNG")

        # Fast path: PyObjC Vision if available, else built-in /usr/bin/swift one-liner
        try:
            import Vision  # type: ignore[import-not-found]
            from Foundation import NSURL  # type: ignore[import-not-found]

            url = NSURL.fileURLWithPath_(tmp_path)
            handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(url, None)
            lines: list[str] = []

            def _cb(req, err):
                if err is None and req.results():
                    for obs in req.results():
                        top = obs.topCandidates_(1)
                        if top:
                            lines.append(str(top[0].string()))

            req = Vision.VNRecognizeTextRequest.alloc().initWithCompletionHandler_(_cb)
            req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
            req.setRecognitionLanguages_(["en-US", "ru-RU"])
            handler.performRequests_error_([req], None)
            return _clean_ocr_text("\n".join(lines))
        except ImportError:
            pass

        swift_code = (
            "import Foundation; import Vision; import AppKit\n"
            "let url = URL(fileURLWithPath: CommandLine.arguments[1])\n"
            "let handler = VNImageRequestHandler(url: url, options: [:])\n"
            "let req = VNRecognizeTextRequest { r, _ in\n"
            "  guard let res = r.results as? [VNRecognizedTextObservation] else { return }\n"
            "  for o in res { if let t = o.topCandidates(1).first?.string { print(t) } }\n"
            "}\n"
            "req.recognitionLevel = .accurate\n"
            "req.recognitionLanguages = [\"en-US\", \"ru-RU\"]\n"
            "try handler.perform([req])\n"
        )
        proc = subprocess.run(
            ["swift", "-e", swift_code, tmp_path],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip() or "Apple Vision OCR failed")
        return _clean_ocr_text(proc.stdout)
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def run_ocr_on_image(
    image: "Image.Image", settings: CaptureSettings
) -> tuple[str, str, str]:
    """Recognize text from a screen region image (Windows & macOS)."""
    engine = settings.ocr_engine

    # On macOS, native Apple Vision OCR is fastest & requires zero external binaries
    if IS_MACOS and engine in ("auto", "macos_vision"):
        try:
            txt = _ocr_with_macos_vision(image)
            return txt, "ocr_macos_vision", ""
        except Exception as exc:
            if engine == "macos_vision":
                return "", "ocr_macos_vision", f"Ошибка Apple Vision OCR: {exc}"

    if engine in ("auto", "tesseract"):
        if find_tesseract_executable(settings.tesseract_path):
            try:
                txt = _ocr_with_tesseract(image, settings)
                return txt, "ocr_tesseract", ""
            except Exception as exc:
                if engine == "tesseract":
                    return "", "ocr_tesseract", f"Ошибка Tesseract OCR: {exc}"

    if IS_WINDOWS and engine in ("auto", "winrt"):
        try:
            txt = _ocr_with_winrt(image)
            return txt, "ocr_winrt", ""
        except Exception as exc:
            return "", "ocr_winrt", f"Ошибка Windows OCR: {exc}"

    return (
        "",
        "none",
        "OCR движок не найден. Выберите системный OCR или установите Tesseract OCR.",
    )
