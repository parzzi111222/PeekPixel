"""Main PeekPixel application coordinator — low-RAM lazy UI + Smart Pause Assistant (Windows & macOS)."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QThread, QTimer, Signal
from PySide6.QtWidgets import QApplication

from peekpixel import APP_NAME, APP_VERSION
from peekpixel.capture import (
    CaptureResult,
    capture_active_text,
    capture_window_context_for_quiz,
    run_ocr_on_image,
)
from peekpixel.config import AISettings, AppConfig, CaptureSettings, ConfigManager
from peekpixel.database import VocabularyDB
from peekpixel.hotkeys import GlobalHotkeyManager
from peekpixel.llm import ExplanationResult, GeminiClient, GeminiError, ScreenQuiz
from peekpixel.platform_utils import (
    IS_WINDOWS,
    get_user_idle_seconds,
    trim_process_memory,
)
from peekpixel.privacy import PrivacyGuard, is_fullscreen_or_game_active
from peekpixel.sprite_cache import (
    CachedSprite,
    load_or_build_sprite_cache,
    save_animation_to_cache,
)
from peekpixel.ui.overlay import CharacterOverlay
from peekpixel.ui.theme import build_app_icon, build_stylesheet
from peekpixel.ui.tray import TrayController

if TYPE_CHECKING:
    from peekpixel.ui.bubble import SpeechBubble
    from peekpixel.ui.settings_window import SettingsWindow
    from peekpixel.ui.snipper import RegionSnipper
    from peekpixel.ui.vocabulary_window import VocabularyWindow


class _ExplainWorker(QThread):
    succeeded = Signal(object)  # ExplanationResult
    failed = Signal(str)

    def __init__(
        self,
        ai_settings: AISettings,
        *,
        phrase: str,
        context_sentence: str = "",
        window_title: str = "",
        source_app: str = "",
        follow_up: str = "",
    ) -> None:
        super().__init__()
        self._ai_settings = ai_settings
        self._phrase = phrase
        self._context_sentence = context_sentence
        self._window_title = window_title
        self._source_app = source_app
        self._follow_up = follow_up

    def run(self) -> None:
        client = GeminiClient(self._ai_settings)
        try:
            res = client.explain(
                self._phrase,
                context_sentence=self._context_sentence,
                window_title=self._window_title,
                source_app=self._source_app,
                follow_up=self._follow_up,
            )
            self.succeeded.emit(res)
        except GeminiError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:
            self.failed.emit(f"Непредвиденная ошибка ИИ: {exc}")


class _ScreenQuizWorker(QThread):
    succeeded = Signal(object, bool)  # ScreenQuiz | None, is_proactive
    failed = Signal(str, bool)

    def __init__(
        self,
        ai_settings: AISettings,
        *,
        window_title: str,
        process_name: str,
        context_snippet: str,
        avoid_phrases: list[str],
        proactive: bool,
    ) -> None:
        super().__init__()
        self._ai_settings = ai_settings
        self._window_title = window_title
        self._process_name = process_name
        self._context_snippet = context_snippet
        self._avoid_phrases = avoid_phrases
        self._proactive = proactive

    def run(self) -> None:
        client = GeminiClient(self._ai_settings)
        try:
            quiz = client.generate_screen_quiz(
                window_title=self._window_title,
                process_name=self._process_name,
                context_snippet=self._context_snippet,
                avoid_phrases=self._avoid_phrases,
            )
            self.succeeded.emit(quiz, self._proactive)
        except GeminiError as exc:
            self.failed.emit(str(exc), self._proactive)
        except Exception as exc:
            self.failed.emit(f"Ошибка генерации вопроса: {exc}", self._proactive)


class _OcrWorker(QThread):
    finished_ocr = Signal(str, str, str)  # text, engine, error

    def __init__(self, image, settings: CaptureSettings) -> None:
        super().__init__()
        self._image = image
        self._settings = settings

    def run(self) -> None:
        text, engine, err = run_ocr_on_image(self._image, self._settings)
        self._image = None
        self.finished_ocr.emit(text, engine, err)


class PeekPixelApp(QObject):
    """Top-level desktop companion controller optimized for minimal idle RAM & non-intrusive pauses."""

    def __init__(
        self,
        qt_app: QApplication,
        *,
        data_dir: Path | None = None,
        enable_hotkeys: bool = True,
        enable_tray: bool = True,
    ) -> None:
        super().__init__()
        self.qt_app = qt_app
        self.qt_app.setApplicationName(APP_NAME)
        self.qt_app.setApplicationVersion(APP_VERSION)
        self.qt_app.setQuitOnLastWindowClosed(False)

        self.config_mgr = ConfigManager(data_dir=data_dir)
        self.config: AppConfig = self.config_mgr.config
        self.db = VocabularyDB(self.config_mgr.db_path)
        self.privacy_guard = PrivacyGuard(self.config.privacy)
        self._own_pid = os.getpid()

        self._manually_hidden = False
        self._auto_hidden_fullscreen = False
        self._auto_hidden_working = False
        self._fullscreen_active = False
        self._last_external_hwnd: int = 0
        self._last_result: ExplanationResult | None = None

        self._explain_worker: _ExplainWorker | None = None
        self._quiz_worker: _ScreenQuizWorker | None = None
        self._ocr_worker: _OcrWorker | None = None

        # Smart Pause Assistant state
        self._last_proactive_at: float = time.monotonic() - 600.0
        self._proactive_popup_opened_at: float = 0.0
        self._daily_reminders_shown = 0
        self._session_asked_phrases: list[str] = []

        # Lazy UI windows (created only when actually opened, freed on close!)
        self._bubble: SpeechBubble | None = None
        self._snipper: RegionSnipper | None = None
        self._settings_win: SettingsWindow | None = None
        self._vocab_win: VocabularyWindow | None = None

        # Apply lightweight global theme & bundled icon (zero PIL/numpy imported!)
        self.icon = build_app_icon(self.config.character.preset_id)
        self.qt_app.setWindowIcon(self.icon)
        self.qt_app.setStyleSheet(build_stylesheet(self.config.overlay.theme))

        # Load cached sprite PNG frames directly without loading numpy/PIL on subsequent runs
        self.cached_sprite: CachedSprite = load_or_build_sprite_cache(
            self.config.character, self.config_mgr.cache_dir
        )

        # Only the tiny overlay + tray live permanently in RAM
        self.overlay = CharacterOverlay(self.config.overlay, self.cached_sprite)

        self.tray: TrayController | None = None
        if enable_tray:
            self.tray = TrayController(self.icon)

        self.hotkeys: GlobalHotkeyManager | None = None
        if enable_hotkeys:
            self.hotkeys = GlobalHotkeyManager(self.qt_app)

        self._wire_core_signals()
        self._register_hotkeys()

        # Combined lightweight 2s watchdog: fullscreen detection + Smart Pause Assistant
        self._watchdog_timer = QTimer(self)
        self._watchdog_timer.setInterval(2000)
        self._watchdog_timer.timeout.connect(self._on_watchdog_tick)
        self._watchdog_timer.start()

    # --- Lazy UI window accessors (keep idle RAM ultra-low) ---

    @property
    def bubble(self) -> SpeechBubble:
        if self._bubble is None:
            from peekpixel.ui.bubble import SpeechBubble

            b = SpeechBubble(theme=self.config.overlay.theme)
            b.manual_query_submitted.connect(self._on_manual_query)
            b.follow_up_requested.connect(self._on_follow_up)
            b.ocr_requested.connect(self.trigger_ocr_snip)
            b.save_toggled.connect(self._on_toggle_save_word)
            b.review_rated.connect(self._on_review_rated)
            b.screen_quiz_answered.connect(self._on_screen_quiz_answered)
            b.screen_quiz_save_clicked.connect(self._on_screen_quiz_save_clicked)
            b.open_settings_requested.connect(self.open_settings)
            b.closed.connect(self._on_bubble_closed)
            self._bubble = b
        return self._bubble

    @property
    def settings_win(self) -> SettingsWindow:
        if self._settings_win is None:
            from peekpixel.ui.settings_window import SettingsWindow

            win = SettingsWindow(
                self.config,
                data_dir=self.config_mgr.data_dir,
                sprites_dir=self.config_mgr.sprites_dir,
                privacy_guard=self.privacy_guard,
            )
            win.config_saved.connect(self._on_config_saved)
            win.character_applied.connect(self._on_character_applied)
            win.window_closed.connect(self._release_settings_window)
            self._settings_win = win
        return self._settings_win

    @property
    def vocab_win(self) -> VocabularyWindow:
        if self._vocab_win is None:
            from peekpixel.ui.vocabulary_window import VocabularyWindow

            win = VocabularyWindow(self.db)
            win.start_review_requested.connect(lambda: self.trigger_review(manual=True))
            win.finished.connect(self._release_vocab_window)
            self._vocab_win = win
        return self._vocab_win

    def _release_settings_window(self) -> None:
        if self._settings_win is not None:
            w = self._settings_win
            self._settings_win = None
            w.deleteLater()
            QTimer.singleShot(250, trim_process_memory)

    def _release_vocab_window(self) -> None:
        if self._vocab_win is not None:
            w = self._vocab_win
            self._vocab_win = None
            w.deleteLater()
            QTimer.singleShot(250, trim_process_memory)

    def _release_snipper(self) -> None:
        if self._snipper is not None:
            s = self._snipper
            self._snipper = None
            s.deleteLater()
            QTimer.singleShot(250, trim_process_memory)

    def _wire_core_signals(self) -> None:
        self.overlay.clicked.connect(self._on_character_clicked)
        self.overlay.explain_requested.connect(lambda: self.trigger_explain(via_hotkey=False))
        self.overlay.ocr_requested.connect(self.trigger_ocr_snip)
        self.overlay.screen_quiz_requested.connect(lambda: self.trigger_screen_quiz(manual=True))
        self.overlay.input_requested.connect(self.show_manual_input)
        self.overlay.review_requested.connect(lambda: self.trigger_review(manual=True))
        self.overlay.vocabulary_requested.connect(self.open_vocabulary)
        self.overlay.settings_requested.connect(self.open_settings)
        self.overlay.dnd_toggled.connect(self.set_manual_dnd)
        self.overlay.hide_requested.connect(self.toggle_hide_character)
        self.overlay.quit_requested.connect(self.quit_app)
        self.overlay.position_changed.connect(self._on_overlay_moved)
        self.overlay.scale_changed.connect(self._on_overlay_scaled)

        if self.tray is not None:
            self.tray.explain_requested.connect(lambda: self.trigger_explain(via_hotkey=False))
            self.tray.ocr_requested.connect(self.trigger_ocr_snip)
            self.tray.screen_quiz_requested.connect(lambda: self.trigger_screen_quiz(manual=True))
            self.tray.review_requested.connect(lambda: self.trigger_review(manual=True))
            self.tray.vocabulary_requested.connect(self.open_vocabulary)
            self.tray.settings_requested.connect(self.open_settings)
            self.tray.toggle_visibility_requested.connect(self.toggle_hide_character)
            self.tray.auto_hide_toggled.connect(self.set_auto_hide_working)
            self.tray.dnd_toggled.connect(self.set_manual_dnd)
            self.tray.quit_requested.connect(self.quit_app)

        if self.hotkeys is not None:
            self.hotkeys.triggered.connect(self._on_hotkey_triggered)

    def start(self, *, show_welcome: bool = True) -> None:
        self.overlay.set_dnd(self.config.privacy.dnd_manual)
        if self.config.proactive.auto_hide_while_working and self.config.ai.api_key:
            self._auto_hidden_working = True
            self.overlay.hide()
        else:
            self.overlay.show()

        if self.tray is not None:
            self.tray.show()
            self._sync_tray_state()

        if show_welcome and not self.config.ai.api_key:
            QTimer.singleShot(
                700,
                lambda: self.bubble.show_notice(
                    "Добро пожаловать в PeekPixel!",
                    f"Выделите текст и нажмите {self.config.capture.hotkey_explain} или используйте OCR ({self.config.capture.hotkey_ocr}).\n\n"
                    "Чтобы включить умный разбор и вопросы по экрану в паузах, укажите Gemini API-ключ в Настройках.",
                    self.overlay.character_anchor_rect(),
                    badge="PEEKPIXEL • СТАРТ",
                    show_settings_btn=True,
                    settings_tab=1,
                ),
            )

        # Trim startup working set once Qt finishes initial paint
        QTimer.singleShot(1500, trim_process_memory)

    def _sync_tray_state(self) -> None:
        if self.tray is not None:
            self.tray.update_state(
                hidden=self._manually_hidden or not self.overlay.isVisible(),
                dnd=self.config.privacy.dnd_manual,
                auto_hide_working=self.config.proactive.auto_hide_while_working,
            )

    def _register_hotkeys(self) -> None:
        if self.hotkeys is None:
            return
        self.hotkeys.unregister_all()
        self.hotkeys.register("explain", self.config.capture.hotkey_explain)
        self.hotkeys.register("ocr", self.config.capture.hotkey_ocr)
        self.hotkeys.register("toggle_hide", self.config.capture.hotkey_toggle_hide)

    def _on_hotkey_triggered(self, name: str) -> None:
        if name == "explain":
            self.trigger_explain(via_hotkey=True)
        elif name == "ocr":
            self.trigger_ocr_snip()
        elif name == "toggle_hide":
            self.toggle_hide_character()

    # --- Core On-Demand Actions ---

    def _on_character_clicked(self) -> None:
        action = self.config.overlay.click_action
        if action == "explain":
            self.trigger_explain(via_hotkey=False)
        elif action == "input":
            self.show_manual_input()
        else:
            if self._bubble is not None and self._bubble.isVisible():
                self._bubble.dismiss()
            else:
                self.show_manual_input()

    def show_manual_input(self, prefill_phrase: str = "", prefill_context: str = "") -> None:
        self._ensure_overlay_visible()
        self.overlay.set_state("talking")
        self.bubble.show_manual_input(
            self.overlay.character_anchor_rect(),
            prefill_phrase=prefill_phrase,
            prefill_context=prefill_context,
        )

    def trigger_explain(self, *, via_hotkey: bool = True) -> None:
        target_hwnd: int | None = None
        if IS_WINDOWS and not via_hotkey:
            import ctypes
            from ctypes import wintypes

            cur_hwnd = int(ctypes.windll.user32.GetForegroundWindow() or 0)
            pid = wintypes.DWORD(0)
            if cur_hwnd:
                ctypes.windll.user32.GetWindowThreadProcessId(cur_hwnd, ctypes.byref(pid))
            if (not cur_hwnd or int(pid.value) == self._own_pid) and self._last_external_hwnd:
                target_hwnd = self._last_external_hwnd

        capture: CaptureResult = capture_active_text(
            self.privacy_guard,
            self.config.capture,
            allow_ctrl_c=via_hotkey,
            target_hwnd=target_hwnd,
        )
        self._ensure_overlay_visible()

        if capture.blocked:
            self.overlay.set_state("idle")
            self.bubble.show_notice(
                "Захват заблокирован для защиты приватности",
                f"{capture.block_reason}.\n\nВы можете изменить список исключений в Настройках → Приватность.",
                self.overlay.character_anchor_rect(),
                badge="🛡 ЗАЩИТА ПРИВАТНОСТИ",
                show_settings_btn=True,
                settings_tab=3,
            )
            return

        if not capture.text.strip():
            self.show_manual_input()
            return

        self._run_explanation(
            phrase=capture.text,
            context_sentence=capture.context_sentence,
            window_title=capture.window_title,
            source_app=capture.process_name,
        )

    def trigger_ocr_snip(self) -> None:
        from peekpixel.capture import inspect_foreground_window
        from peekpixel.ui.snipper import RegionSnipper

        ctx, _, _ = inspect_foreground_window()
        decision = self.privacy_guard.check(ctx)
        if not decision.allowed:
            self._ensure_overlay_visible()
            self.bubble.show_notice(
                "OCR заблокирован политикой приватности",
                f"{decision.reason}.",
                self.overlay.character_anchor_rect(),
                badge="🛡 ЗАЩИТА ПРИВАТНОСТИ",
                show_settings_btn=True,
                settings_tab=3,
            )
            return

        if self._bubble is not None:
            self._bubble.hide()
        self.overlay.hide()

        self._snipper = RegionSnipper()
        self._snipper.region_captured.connect(self._on_snip_captured)
        self._snipper.cancelled.connect(self._on_snip_cancelled)
        QTimer.singleShot(110, self._snipper.start_capture)

    def _on_snip_cancelled(self) -> None:
        self._release_snipper()
        if not self._manually_hidden and not self._auto_hidden_fullscreen and not self._auto_hidden_working:
            self.overlay.show()

    def _on_snip_captured(self, pil_image) -> None:
        self._release_snipper()
        self._ensure_overlay_visible()
        self.overlay.set_state("thinking")
        self.bubble.show_loading(
            "Распознаю текст с экрана (OCR)…", self.overlay.character_anchor_rect()
        )

        self._ocr_worker = _OcrWorker(pil_image, self.config.capture)
        self._ocr_worker.finished_ocr.connect(self._on_ocr_done)
        self._ocr_worker.finished.connect(self._cleanup_ocr_worker)
        self._ocr_worker.start()

    def _cleanup_ocr_worker(self) -> None:
        if self._ocr_worker is not None:
            self._ocr_worker.deleteLater()
            self._ocr_worker = None
        QTimer.singleShot(300, trim_process_memory)

    def _on_ocr_done(self, text: str, engine: str, error: str) -> None:
        if error:
            self.overlay.set_state("idle")
            self.bubble.show_notice(
                "Не удалось распознать текст (OCR)",
                error,
                self.overlay.character_anchor_rect(),
                badge="📷 OCR",
                show_settings_btn=True,
                settings_tab=2,
            )
            return

        if not text.strip():
            self.overlay.set_state("idle")
            self.bubble.show_notice(
                "Текст не найден",
                "В выделенной области не удалось найти читаемый текст. Попробуйте выделить чуть крупнее.",
                self.overlay.character_anchor_rect(),
                badge="📷 OCR",
            )
            return

        if not self.config.ai.api_key.strip():
            self.show_manual_input(prefill_phrase=text)
            return

        self._run_explanation(
            phrase=text,
            context_sentence=text,
            window_title=f"OCR ({engine})",
            source_app="Screen OCR",
        )

    def _on_manual_query(self, phrase: str, context: str) -> None:
        self._run_explanation(
            phrase=phrase,
            context_sentence=context or phrase,
            window_title="Manual input",
            source_app="PeekPixel",
        )

    def _on_follow_up(self, question: str) -> None:
        if not self._last_result:
            return
        self._run_explanation(
            phrase=self._last_result.phrase,
            context_sentence=self._last_result.context_sentence,
            source_app=self._last_result.source_app,
            follow_up=question,
        )

    def _run_explanation(
        self,
        *,
        phrase: str,
        context_sentence: str = "",
        window_title: str = "",
        source_app: str = "",
        follow_up: str = "",
    ) -> None:
        if not self.config.ai.api_key.strip():
            self.overlay.set_state("idle")
            self.bubble.show_notice(
                "Нужен Gemini API ключ",
                f"Выбранный текст: «{phrase[:100]}»\n\n"
                "Укажите API-ключ в Настройках → ИИ и обучение, чтобы получать контекстный разбор.",
                self.overlay.character_anchor_rect(),
                badge="⚙ НАСТРОЙКА ИИ",
                show_settings_btn=True,
                settings_tab=1,
            )
            return

        self.overlay.set_state("thinking")
        self.bubble.show_loading(phrase, self.overlay.character_anchor_rect())

        self._explain_worker = _ExplainWorker(
            self.config.ai.model_copy(deep=True),
            phrase=phrase,
            context_sentence=context_sentence,
            window_title=window_title,
            source_app=source_app,
            follow_up=follow_up,
        )
        self._explain_worker.succeeded.connect(self._on_explain_succeeded)
        self._explain_worker.failed.connect(self._on_explain_failed)
        self._explain_worker.finished.connect(self._cleanup_explain_worker)
        self._explain_worker.start()

    def _cleanup_explain_worker(self) -> None:
        if self._explain_worker is not None:
            self._explain_worker.deleteLater()
            self._explain_worker = None

    def _on_explain_succeeded(self, result: ExplanationResult) -> None:
        self._last_result = result
        saved = False
        if self.config.ai.auto_save_words:
            try:
                self.db.upsert_entry(result.to_vocab_entry())
                saved = True
                if self._vocab_win is not None and self._vocab_win.isVisible():
                    self._vocab_win.refresh()
            except Exception:
                saved = False
        else:
            saved = self.db.get_by_phrase(result.phrase) is not None

        self.overlay.set_state("talking")
        self.bubble.show_explanation(
            result, saved=saved, anchor_rect=self.overlay.character_anchor_rect()
        )

    def _on_explain_failed(self, error_msg: str) -> None:
        self.overlay.set_state("idle")
        self.bubble.show_notice(
            "Ошибка запроса к Gemini",
            error_msg,
            self.overlay.character_anchor_rect(),
            badge="⚠ ОШИБКА ИИ",
            show_settings_btn=True,
            settings_tab=1,
        )

    def _on_toggle_save_word(self, result: ExplanationResult) -> None:
        existing = self.db.get_by_phrase(result.phrase)
        if existing and existing.id is not None:
            self.db.delete_entry(existing.id)
            self.bubble.set_saved_state(False)
        else:
            self.db.upsert_entry(result.to_vocab_entry())
            self.bubble.set_saved_state(True)
            self.overlay.trigger_happy_bounce()
        if self._vocab_win is not None and self._vocab_win.isVisible():
            self._vocab_win.refresh()

    # --- Smart Pause Assistant ("Пока печатаешь — молчит; в паузе спрашивает по экрану / повторяет") ---

    def trigger_screen_quiz(self, *, manual: bool = True) -> None:
        """Ask a concise quiz question based on the user's currently open window."""
        if not self.config.ai.api_key.strip():
            if manual:
                self._ensure_overlay_visible()
                self.bubble.show_notice(
                    "Нужен Gemini API ключ",
                    "Чтобы кот задавал вопросы по открытому окну, укажите Gemini API-ключ в Настройках.",
                    self.overlay.character_anchor_rect(),
                    badge="🎯 ВОПРОС ПО ЭКРАНУ",
                    show_settings_btn=True,
                    settings_tab=1,
                )
            return

        if self._quiz_worker is not None:
            return

        wctx = capture_window_context_for_quiz(self.privacy_guard, own_pid=self._own_pid)
        if not wctx.allowed:
            if manual:
                self._ensure_overlay_visible()
                self.bubble.show_notice(
                    "Не удалось задать вопрос по окну",
                    wctx.block_reason or "Откройте статью, таблицу, редактор или браузер (не из списка исключений).",
                    self.overlay.character_anchor_rect(),
                    badge="🎯 ВОПРОС ПО ЭКРАНУ",
                )
            return

        if manual:
            self._ensure_overlay_visible()
            self.overlay.set_state("thinking")
            self.bubble.show_loading(
                f"Подбираю вопрос по теме: {wctx.window_title[:70]}",
                self.overlay.character_anchor_rect(),
            )

        avoid = list(set(self.db.get_recent_phrases(20) + self._session_asked_phrases[-15:]))
        self._quiz_worker = _ScreenQuizWorker(
            self.config.ai.model_copy(deep=True),
            window_title=wctx.window_title,
            process_name=wctx.process_name,
            context_snippet=wctx.context_snippet,
            avoid_phrases=avoid,
            proactive=not manual,
        )
        self._quiz_worker.succeeded.connect(self._on_screen_quiz_ready)
        self._quiz_worker.failed.connect(self._on_screen_quiz_failed)
        self._quiz_worker.finished.connect(self._cleanup_quiz_worker)
        self._quiz_worker.start()

    def _cleanup_quiz_worker(self) -> None:
        if self._quiz_worker is not None:
            self._quiz_worker.deleteLater()
            self._quiz_worker = None

    def _on_screen_quiz_ready(self, quiz: ScreenQuiz | None, proactive: bool) -> None:
        if quiz is None:
            if not proactive:
                self.overlay.set_state("idle")
                self.bubble.show_notice(
                    "Не удалось составить вопрос",
                    "Попробуйте снова на странице с текстовым заголовком или статьёй.",
                    self.overlay.character_anchor_rect(),
                    badge="🎯 ВОПРОС ПО ЭКРАНУ",
                )
            return

        # If proactive, double-check user hasn't resumed typing or entered a fullscreen game while Gemini replied!
        if proactive:
            idle_now = get_user_idle_seconds()
            if (
                idle_now < max(2.0, self.config.proactive.min_idle_seconds * 0.5)
                or self._fullscreen_active
                or self.config.privacy.dnd_manual
                or self._manually_hidden
                or (self._bubble is not None and self._bubble.isVisible())
            ):
                return

        self._last_proactive_at = time.monotonic()
        self._proactive_popup_opened_at = time.monotonic()
        self._session_asked_phrases.append(quiz.phrase)
        if len(self._session_asked_phrases) > 30:
            self._session_asked_phrases = self._session_asked_phrases[-30:]

        self._auto_hidden_working = False
        if not self.overlay.isVisible():
            self.overlay.show()
        self.overlay.raise_()
        self.overlay.set_state("talking")
        self.bubble.show_screen_quiz(
            quiz, self.overlay.character_anchor_rect(), proactive=proactive
        )
        self._sync_tray_state()

    def _on_screen_quiz_failed(self, err: str, proactive: bool) -> None:
        if not proactive:
            self.overlay.set_state("idle")
            self.bubble.show_notice(
                "Ошибка вопроса по экрану",
                err,
                self.overlay.character_anchor_rect(),
                badge="⚠ ОШИБКА ИИ",
                show_settings_btn=True,
                settings_tab=1,
            )

    def _on_screen_quiz_answered(self, quiz: ScreenQuiz, correct: bool) -> None:
        if correct:
            self.overlay.trigger_happy_bounce()
        if self.config.proactive.auto_save_quiz_words:
            try:
                entry = self.db.upsert_entry(quiz.to_vocab_entry())
                if entry.id is not None:
                    # Schedule next review: 2 days if correct, 10m/soon if wrong
                    self.db.record_review(entry.id, quality=4 if correct else 1)
                self.bubble.set_screen_quiz_saved(True)
                if self._vocab_win is not None and self._vocab_win.isVisible():
                    self._vocab_win.refresh()
            except Exception:
                pass

    def _on_screen_quiz_save_clicked(self, quiz: ScreenQuiz) -> None:
        existing = self.db.get_by_phrase(quiz.phrase)
        if existing and existing.id is not None:
            self.db.delete_entry(existing.id)
            self.bubble.set_screen_quiz_saved(False)
        else:
            entry = self.db.upsert_entry(quiz.to_vocab_entry())
            if entry.id is not None:
                self.db.record_review(entry.id, quality=4)
            self.bubble.set_screen_quiz_saved(True)
            self.overlay.trigger_happy_bounce()
        if self._vocab_win is not None and self._vocab_win.isVisible():
            self._vocab_win.refresh()

    # --- Spaced Repetition ("Повторение без уроков") ---

    def trigger_review(self, *, manual: bool = True) -> None:
        entry = self.db.get_next_review_candidate(include_upcoming=manual)
        if entry is None:
            if manual:
                self._ensure_overlay_visible()
                self.bubble.show_notice(
                    "Словарь пока пуст",
                    "Разберите любую фразу или ответьте на вопрос по экрану — слово сохранится и вернётся на повторение через пару дней!",
                    self.overlay.character_anchor_rect(),
                    badge="🧠 ПОВТОРЕНИЕ",
                )
            return

        if not manual:
            self._daily_reminders_shown += 1
            self._last_proactive_at = time.monotonic()
            self._proactive_popup_opened_at = time.monotonic()

        self._auto_hidden_working = False
        self._ensure_overlay_visible()
        self.overlay.set_state("talking")
        distractors = (
            self.db.get_distractors(entry.id, count=3) if entry.id is not None else []
        )
        self.bubble.show_review(
            entry,
            distractors=distractors,
            prefer_quiz=self.config.srs.prefer_quiz,
            anchor_rect=self.overlay.character_anchor_rect(),
            proactive=not manual,
        )

    def _on_review_rated(self, entry_id: int, quality: int) -> None:
        self.db.record_review(entry_id, quality)
        if self._vocab_win is not None and self._vocab_win.isVisible():
            self._vocab_win.refresh()
        if quality >= 4:
            self.overlay.trigger_happy_bounce()

        next_due = self.db.get_next_review_candidate(include_upcoming=False)
        if next_due is not None:
            distractors = (
                self.db.get_distractors(next_due.id, count=3)
                if next_due.id is not None
                else []
            )
            self.bubble.show_review(
                next_due,
                distractors=distractors,
                prefer_quiz=self.config.srs.prefer_quiz,
                anchor_rect=self.overlay.character_anchor_rect(),
                proactive=False,
            )
        else:
            self.bubble.show_notice(
                "Отличная работа!",
                "Все запланированные слова повторены. Напомню через пару дней и через неделю!",
                self.overlay.character_anchor_rect(),
                badge="✓ ПОВТОРЕНИЕ ЗАВЕРШЕНО",
            )

    # --- Combined Watchdog: Fullscreen Gaming Mode + Smart Pause Assistant ---

    def _on_watchdog_tick(self) -> None:
        # 1. Remember last external foreground window on Windows (metadata handle only)
        if IS_WINDOWS:
            try:
                import ctypes
                from ctypes import wintypes

                cur_hwnd = int(ctypes.windll.user32.GetForegroundWindow() or 0)
                if cur_hwnd:
                    pid = wintypes.DWORD(0)
                    ctypes.windll.user32.GetWindowThreadProcessId(cur_hwnd, ctypes.byref(pid))
                    if int(pid.value) != self._own_pid:
                        self._last_external_hwnd = cur_hwnd
            except Exception:
                pass

        # 2. Fullscreen / Gaming auto-hide
        if self.config.privacy.auto_hide_fullscreen:
            fs_now = is_fullscreen_or_game_active(own_pid=self._own_pid)
            self._fullscreen_active = fs_now
            if fs_now and self.config.privacy.fullscreen_behavior == "hide":
                if not self._auto_hidden_fullscreen and not self._manually_hidden:
                    self._auto_hidden_fullscreen = True
                    if self._bubble is not None:
                        self._bubble.hide()
                    self.overlay.hide()
                return
            elif not fs_now and self._auto_hidden_fullscreen:
                self._auto_hidden_fullscreen = False
                if not self._manually_hidden and not self._auto_hidden_working:
                    self.overlay.show()
        else:
            self._fullscreen_active = False

        # 3. Smart Pause Assistant ("Пока печатаешь, кот молчит")
        pro = self.config.proactive
        idle_sec = get_user_idle_seconds()
        bubble_visible = self._bubble is not None and self._bubble.isVisible()

        # Softly step aside if user resumes typing/working during a proactive popup
        if (
            bubble_visible
            and self._bubble is not None
            and self._bubble.is_proactive_popup
            and pro.dismiss_on_typing
            and idle_sec < 1.2
            and (time.monotonic() - self._proactive_popup_opened_at) >= 5.0
            and not self._bubble.underMouse()
            and not self.overlay.underMouse()
        ):
            self._bubble.dismiss()
            if pro.auto_hide_while_working:
                self._auto_hidden_working = True
                self.overlay.hide()
                self._sync_tray_state()
            return

        # Keep character politely tucked away while actively working if auto_hide_while_working is ON
        if (
            pro.auto_hide_while_working
            and not bubble_visible
            and not self.overlay.underMouse()
            and self.overlay.isVisible()
            and idle_sec < pro.min_idle_seconds
            and (time.monotonic() - self._proactive_popup_opened_at) >= 12.0
        ):
            self._auto_hidden_working = True
            self.overlay.hide()
            self._sync_tray_state()
            return

        # Decide whether to gently appear with a due SRS review or Screen Context Quiz
        if (
            not pro.enabled
            or self.config.privacy.dnd_manual
            or self._manually_hidden
            or self._fullscreen_active
            or bubble_visible
            or self._settings_win is not None
            or self._vocab_win is not None
        ):
            return

        # Trigger strictly during a natural user pause (not while typing, and not on an unattended PC)
        if not (pro.min_idle_seconds <= idle_sec <= pro.max_idle_seconds):
            return

        min_gap_sec = max(120.0, float(pro.question_interval_minutes) * 60.0)
        if (time.monotonic() - self._last_proactive_at) < min_gap_sec:
            return

        # Priority 1: Due Spaced Repetition word ("Повторение без уроков")
        if (
            self.config.srs.enabled
            and self._daily_reminders_shown < self.config.srs.max_daily_reminders
        ):
            due_entry = self.db.get_next_review_candidate(include_upcoming=False)
            if due_entry is not None:
                self.trigger_review(manual=False)
                return

        # Priority 2: Screen Context Quiz ("Вопросы по экрану")
        if pro.screen_quiz_enabled and self.config.ai.api_key.strip():
            self._last_proactive_at = time.monotonic()  # prevent rapid retries on excluded windows
            self.trigger_screen_quiz(manual=False)

    # --- Overlay / Window / Settings Management ---

    def _on_bubble_closed(self) -> None:
        self.overlay.set_state("dnd" if self.config.privacy.dnd_manual else "idle")
        if self.config.proactive.auto_hide_while_working and not self.overlay.underMouse():
            self._auto_hidden_working = True
            self.overlay.hide()
            self._sync_tray_state()

    def _on_overlay_moved(self, x: int, y: int) -> None:
        self.config.overlay.pos_x = x
        self.config.overlay.pos_y = y
        self.config_mgr.save(self.config)
        if self._bubble is not None and self._bubble.isVisible():
            self._bubble.show_near(self.overlay.character_anchor_rect())

    def _on_overlay_scaled(self, scale: float) -> None:
        self.config.overlay.scale = scale
        self.config_mgr.save(self.config)

    def _ensure_overlay_visible(self) -> None:
        self._manually_hidden = False
        self._auto_hidden_working = False
        if not self.overlay.isVisible():
            self.overlay.show()
        self.overlay.raise_()
        self._sync_tray_state()

    def toggle_hide_character(self) -> None:
        if self.overlay.isVisible():
            self._manually_hidden = True
            if self._bubble is not None:
                self._bubble.hide()
            self.overlay.hide()
        else:
            self._manually_hidden = False
            self._auto_hidden_working = False
            self.overlay.show()
            self.overlay.raise_()
        self._sync_tray_state()

    def set_auto_hide_working(self, enabled: bool) -> None:
        self.config.proactive.auto_hide_while_working = bool(enabled)
        self.config_mgr.save(self.config)
        if not enabled and not self._manually_hidden and not self._auto_hidden_fullscreen:
            self._auto_hidden_working = False
            self.overlay.show()
        self._sync_tray_state()

    def set_manual_dnd(self, enabled: bool) -> None:
        self.config.privacy.dnd_manual = bool(enabled)
        self.config_mgr.save(self.config)
        self.overlay.set_dnd(self.config.privacy.dnd_manual)
        self._sync_tray_state()

    def open_settings(self, tab_index: int = 0) -> None:
        win = self.settings_win
        win.reload_config(self.config)
        win.open_tab(tab_index)

    def open_vocabulary(self) -> None:
        win = self.vocab_win
        win.refresh()
        win.show()
        win.raise_()
        win.activateWindow()

    def _on_character_applied(self, char_settings, anim) -> None:
        self.config.character = char_settings
        self.cached_sprite = save_animation_to_cache(
            char_settings, anim, self.config_mgr.cache_dir
        )
        self.overlay.set_sprite(self.cached_sprite)
        self.overlay.trigger_happy_bounce()
        self.config_mgr.save(self.config)

    def _on_config_saved(self, new_config: AppConfig) -> None:
        self.config = new_config
        self.config_mgr.save(self.config)
        self.privacy_guard.update_settings(self.config.privacy)
        self.qt_app.setStyleSheet(build_stylesheet(self.config.overlay.theme))
        if self._bubble is not None:
            self._bubble.apply_theme(self.config.overlay.theme)

        self.cached_sprite = load_or_build_sprite_cache(
            self.config.character, self.config_mgr.cache_dir
        )
        self.overlay.set_sprite(self.cached_sprite)
        self.overlay.apply_settings(self.config.overlay)
        self.overlay.set_dnd(self.config.privacy.dnd_manual)

        self._register_hotkeys()
        if not self.config.proactive.auto_hide_while_working and not self._manually_hidden:
            self._auto_hidden_working = False
            self.overlay.show()
        self._sync_tray_state()

    def quit_app(self) -> None:
        self._watchdog_timer.stop()
        if self.hotkeys is not None:
            self.hotkeys.cleanup()
        if self.tray is not None:
            self.tray.hide()
        if self._bubble is not None:
            self._bubble.close()
        if self._snipper is not None:
            self._snipper.close()
        self.overlay.close()
        if self._settings_win is not None:
            self._settings_win.close()
        if self._vocab_win is not None:
            self._vocab_win.close()
        self.qt_app.quit()


def run_application() -> int:
    """Create Qt application and start PeekPixel event loop."""
    if IS_WINDOWS:
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "PeekPixel.DesktopCompanion.1"
            )
        except Exception:
            pass
    qt_app = QApplication(sys.argv)
    controller = PeekPixelApp(qt_app)
    controller.start(show_welcome=True)
    return qt_app.exec()
