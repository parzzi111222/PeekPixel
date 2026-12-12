"""Main PeekPixel application coordinator wiring overlay, capture, LLM, SRS, tray, and DND."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QObject, QThread, QTimer, Signal
from PySide6.QtWidgets import QApplication

from peekpixel import APP_NAME, APP_VERSION
from peekpixel.capture import CaptureResult, capture_active_text, run_ocr_on_image
from peekpixel.config import AISettings, AppConfig, CaptureSettings, ConfigManager
from peekpixel.database import VocabularyDB
from peekpixel.hotkeys import GlobalHotkeyManager
from peekpixel.llm import ExplanationResult, GeminiClient, GeminiError
from peekpixel.pixelizer import SpriteAnimation, process_character_sprite
from peekpixel.privacy import PrivacyGuard, is_fullscreen_or_game_active
from peekpixel.ui.bubble import SpeechBubble
from peekpixel.ui.overlay import CharacterOverlay
from peekpixel.ui.settings_window import SettingsWindow
from peekpixel.ui.snipper import RegionSnipper
from peekpixel.ui.theme import build_app_icon, build_stylesheet
from peekpixel.ui.tray import TrayController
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


class _OcrWorker(QThread):
    finished_ocr = Signal(str, str, str)  # text, engine, error

    def __init__(self, image: Image.Image, settings: CaptureSettings) -> None:
        super().__init__()
        self._image = image
        self._settings = settings

    def run(self) -> None:
        text, engine, err = run_ocr_on_image(self._image, self._settings)
        self.finished_ocr.emit(text, engine, err)


class PeekPixelApp(QObject):
    """Top-level desktop companion controller."""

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
        self._fullscreen_active = False
        self._last_external_hwnd: int = 0
        self._last_result: ExplanationResult | None = None
        self._explain_worker: _ExplainWorker | None = None
        self._ocr_worker: _OcrWorker | None = None
        self._daily_reminders_shown = 0

        # Apply global theme & icon
        self.icon = build_app_icon(self.config.character.preset_id)
        self.qt_app.setWindowIcon(self.icon)
        self.qt_app.setStyleSheet(build_stylesheet(self.config.overlay.theme))

        # Build initial sprite animation
        self.animation: SpriteAnimation = process_character_sprite(self.config.character)

        # Core UI components
        self.overlay = CharacterOverlay(self.config.overlay, self.animation)
        self.bubble = SpeechBubble(theme=self.config.overlay.theme)
        self.snipper = RegionSnipper()
        self.settings_win = SettingsWindow(
            self.config,
            data_dir=self.config_mgr.data_dir,
            sprites_dir=self.config_mgr.sprites_dir,
            privacy_guard=self.privacy_guard,
        )
        self.vocab_win = VocabularyWindow(self.db)

        self.tray: TrayController | None = None
        if enable_tray:
            self.tray = TrayController(self.icon)

        self.hotkeys: GlobalHotkeyManager | None = None
        if enable_hotkeys:
            self.hotkeys = GlobalHotkeyManager(self.qt_app)

        self._wire_signals()
        self._register_hotkeys()

        # SRS periodic reminder timer
        self._srs_timer = QTimer(self)
        self._srs_timer.timeout.connect(self._on_srs_reminder_tick)
        self._configure_srs_timer()

        # Lightweight fullscreen/gaming watchdog (inspects only window geometry, never content)
        self._fs_timer = QTimer(self)
        self._fs_timer.setInterval(2000)
        self._fs_timer.timeout.connect(self._check_fullscreen_state)
        self._fs_timer.start()

    def _wire_signals(self) -> None:
        # Overlay signals
        self.overlay.clicked.connect(self._on_character_clicked)
        self.overlay.explain_requested.connect(lambda: self.trigger_explain(via_hotkey=False))
        self.overlay.ocr_requested.connect(self.trigger_ocr_snip)
        self.overlay.input_requested.connect(self.show_manual_input)
        self.overlay.review_requested.connect(lambda: self.trigger_review(manual=True))
        self.overlay.vocabulary_requested.connect(self.open_vocabulary)
        self.overlay.settings_requested.connect(self.open_settings)
        self.overlay.dnd_toggled.connect(self.set_manual_dnd)
        self.overlay.hide_requested.connect(self.toggle_hide_character)
        self.overlay.quit_requested.connect(self.quit_app)
        self.overlay.position_changed.connect(self._on_overlay_moved)
        self.overlay.scale_changed.connect(self._on_overlay_scaled)

        # Bubble signals
        self.bubble.manual_query_submitted.connect(self._on_manual_query)
        self.bubble.follow_up_requested.connect(self._on_follow_up)
        self.bubble.ocr_requested.connect(self.trigger_ocr_snip)
        self.bubble.save_toggled.connect(self._on_toggle_save_word)
        self.bubble.review_rated.connect(self._on_review_rated)
        self.bubble.open_settings_requested.connect(self.open_settings)
        self.bubble.closed.connect(self._on_bubble_closed)

        # Snipper signals
        self.snipper.region_captured.connect(self._on_snip_captured)
        self.snipper.cancelled.connect(self._on_snip_cancelled)

        # Settings & Vocabulary signals
        self.settings_win.config_saved.connect(self._on_config_saved)
        self.settings_win.character_applied.connect(self._on_character_applied)
        self.vocab_win.start_review_requested.connect(lambda: self.trigger_review(manual=True))

        # Tray signals
        if self.tray is not None:
            self.tray.explain_requested.connect(lambda: self.trigger_explain(via_hotkey=False))
            self.tray.ocr_requested.connect(self.trigger_ocr_snip)
            self.tray.review_requested.connect(lambda: self.trigger_review(manual=True))
            self.tray.vocabulary_requested.connect(self.open_vocabulary)
            self.tray.settings_requested.connect(self.open_settings)
            self.tray.toggle_visibility_requested.connect(self.toggle_hide_character)
            self.tray.dnd_toggled.connect(self.set_manual_dnd)
            self.tray.quit_requested.connect(self.quit_app)

        # Global hotkeys
        if self.hotkeys is not None:
            self.hotkeys.triggered.connect(self._on_hotkey_triggered)

    def start(self, *, show_welcome: bool = True) -> None:
        self.overlay.set_dnd(self.config.privacy.dnd_manual)
        self.overlay.show()
        if self.tray is not None:
            self.tray.show()
            self.tray.update_state(
                hidden=self._manually_hidden, dnd=self.config.privacy.dnd_manual
            )
        if show_welcome and not self.config.ai.api_key:
            QTimer.singleShot(
                700,
                lambda: self.bubble.show_notice(
                    "Добро пожаловать в PeekPixel!",
                    f"Выделите текст и нажмите {self.config.capture.hotkey_explain} или используйте OCR ({self.config.capture.hotkey_ocr}).\n\n"
                    "Чтобы включить умный контекстный разбор через Gemini, укажите ваш API-ключ в Настройках.",
                    self.overlay.character_anchor_rect(),
                    badge="PEEKPIXEL • СТАРТ",
                    show_settings_btn=True,
                    settings_tab=1,
                ),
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

    # --- Core Actions ---

    def _on_character_clicked(self) -> None:
        action = self.config.overlay.click_action
        if action == "explain":
            self.trigger_explain(via_hotkey=False)
        elif action == "input":
            self.show_manual_input()
        else:
            if self.bubble.isVisible():
                self.bubble.dismiss()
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
        """On-demand capture & contextual analysis of selected/active text."""
        import ctypes
        from ctypes import wintypes

        target_hwnd: int | None = None
        if not via_hotkey:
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
            # Nothing selected — open quick input + OCR shortcut cleanly
            self.show_manual_input()
            return

        self._run_explanation(
            phrase=capture.text,
            context_sentence=capture.context_sentence,
            window_title=capture.window_title,
            source_app=capture.process_name,
        )

    def trigger_ocr_snip(self) -> None:
        """Open on-demand interactive screen region OCR snipper (privacy checked first)."""
        from peekpixel.capture import inspect_foreground_window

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

        self.bubble.hide()
        self.overlay.hide()
        QTimer.singleShot(110, self.snipper.start_capture)

    def _on_snip_cancelled(self) -> None:
        if not self._manually_hidden and not self._auto_hidden_fullscreen:
            self.overlay.show()

    def _on_snip_captured(self, pil_image: Image.Image) -> None:
        if not self._manually_hidden:
            self.overlay.show()
        self.overlay.set_state("thinking")
        self.bubble.show_loading("Распознаю текст с экрана (OCR)…", self.overlay.character_anchor_rect())

        self._ocr_worker = _OcrWorker(pil_image, self.config.capture)
        self._ocr_worker.finished_ocr.connect(self._on_ocr_done)
        self._ocr_worker.start()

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

        # If API key is missing, prefill manual input with recognized text so user still sees OCR output!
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
        self._explain_worker.start()

    def _on_explain_succeeded(self, result: ExplanationResult) -> None:
        self._last_result = result
        saved = False
        if self.config.ai.auto_save_words:
            try:
                self.db.upsert_entry(result.to_vocab_entry())
                saved = True
                if self.vocab_win.isVisible():
                    self.vocab_win.refresh()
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
        if self.vocab_win.isVisible():
            self.vocab_win.refresh()

    # --- Spaced Repetition Reviews ---

    def _configure_srs_timer(self) -> None:
        if self.config.srs.enabled:
            ms = max(5, int(self.config.srs.interval_minutes)) * 60 * 1000
            self._srs_timer.start(ms)
        else:
            self._srs_timer.stop()

    def _on_srs_reminder_tick(self) -> None:
        if (
            not self.config.srs.enabled
            or self.config.privacy.dnd_manual
            or self._manually_hidden
            or self._fullscreen_active
            or self.bubble.isVisible()
            or self._daily_reminders_shown >= self.config.srs.max_daily_reminders
        ):
            return
        self.trigger_review(manual=False)

    def trigger_review(self, *, manual: bool = True) -> None:
        entry = self.db.get_next_review_candidate(include_upcoming=manual)
        if entry is None:
            if manual:
                self._ensure_overlay_visible()
                self.bubble.show_notice(
                    "Словарь пока пуст",
                    "Разберите хотя бы одну английскую фразу — она сохранится в словарь и появится здесь для повторения!",
                    self.overlay.character_anchor_rect(),
                    badge="🧠 ПОВТОРЕНИЕ",
                )
            return

        if not manual:
            self._daily_reminders_shown += 1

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
        )

    def _on_review_rated(self, entry_id: int, quality: int) -> None:
        self.db.record_review(entry_id, quality)
        if self.vocab_win.isVisible():
            self.vocab_win.refresh()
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
            )
        else:
            self.bubble.show_notice(
                "Отличная работа!",
                "Все запланированные на сейчас слова повторены. Я напомню, когда придёт время следующих карточек!",
                self.overlay.character_anchor_rect(),
                badge="✓ ПОВТОРЕНИЕ ЗАВЕРШЕНО",
            )

    # --- Overlay / Window / DND Management ---

    def _on_bubble_closed(self) -> None:
        self.overlay.set_state("dnd" if self.config.privacy.dnd_manual else "idle")

    def _on_overlay_moved(self, x: int, y: int) -> None:
        self.config.overlay.pos_x = x
        self.config.overlay.pos_y = y
        self.config_mgr.save(self.config)
        if self.bubble.isVisible():
            self.bubble.show_near(self.overlay.character_anchor_rect())

    def _on_overlay_scaled(self, scale: float) -> None:
        self.config.overlay.scale = scale
        self.config_mgr.save(self.config)

    def _ensure_overlay_visible(self) -> None:
        if self._manually_hidden:
            self._manually_hidden = False
        if not self.overlay.isVisible():
            self.overlay.show()
        self.overlay.raise_()
        if self.tray is not None:
            self.tray.update_state(
                hidden=self._manually_hidden, dnd=self.config.privacy.dnd_manual
            )

    def toggle_hide_character(self) -> None:
        self._manually_hidden = not self._manually_hidden
        if self._manually_hidden:
            self.bubble.hide()
            self.overlay.hide()
        else:
            self.overlay.show()
            self.overlay.raise_()
        if self.tray is not None:
            self.tray.update_state(
                hidden=self._manually_hidden, dnd=self.config.privacy.dnd_manual
            )

    def set_manual_dnd(self, enabled: bool) -> None:
        self.config.privacy.dnd_manual = bool(enabled)
        self.config_mgr.save(self.config)
        self.overlay.set_dnd(self.config.privacy.dnd_manual)
        if self.tray is not None:
            self.tray.update_state(
                hidden=self._manually_hidden, dnd=self.config.privacy.dnd_manual
            )

    def _check_fullscreen_state(self) -> None:
        # Remember last non-self foreground window handle (never reads text or pixels)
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

        if not self.config.privacy.auto_hide_fullscreen:
            if self._auto_hidden_fullscreen:
                self._auto_hidden_fullscreen = False
                if not self._manually_hidden:
                    self.overlay.show()
            self._fullscreen_active = False
            return

        fs_now = is_fullscreen_or_game_active(own_pid=self._own_pid)
        self._fullscreen_active = fs_now

        if fs_now and self.config.privacy.fullscreen_behavior == "hide":
            if not self._auto_hidden_fullscreen and not self._manually_hidden:
                self._auto_hidden_fullscreen = True
                self.bubble.hide()
                self.overlay.hide()
        elif not fs_now and self._auto_hidden_fullscreen:
            self._auto_hidden_fullscreen = False
            if not self._manually_hidden:
                self.overlay.show()

    def open_settings(self, tab_index: int = 0) -> None:
        self.settings_win.reload_config(self.config)
        self.settings_win.open_tab(tab_index)

    def open_vocabulary(self) -> None:
        self.vocab_win.refresh()
        self.vocab_win.show()
        self.vocab_win.raise_()
        self.vocab_win.activateWindow()

    def _on_character_applied(self, char_settings, anim: SpriteAnimation) -> None:
        self.config.character = char_settings
        self.animation = anim
        self.overlay.set_animation(anim)
        self.overlay.trigger_happy_bounce()
        self.config_mgr.save(self.config)

    def _on_config_saved(self, new_config: AppConfig) -> None:
        self.config = new_config
        self.config_mgr.save(self.config)
        self.privacy_guard.update_settings(self.config.privacy)
        self.qt_app.setStyleSheet(build_stylesheet(self.config.overlay.theme))
        self.bubble.apply_theme(self.config.overlay.theme)

        self.animation = process_character_sprite(self.config.character)
        self.overlay.set_animation(self.animation)
        self.overlay.apply_settings(self.config.overlay)
        self.overlay.set_dnd(self.config.privacy.dnd_manual)

        self._register_hotkeys()
        self._configure_srs_timer()
        if self.tray is not None:
            self.tray.update_state(
                hidden=self._manually_hidden, dnd=self.config.privacy.dnd_manual
            )

    def quit_app(self) -> None:
        self._fs_timer.stop()
        self._srs_timer.stop()
        if self.hotkeys is not None:
            self.hotkeys.cleanup()
        if self.tray is not None:
            self.tray.hide()
        self.bubble.close()
        self.overlay.close()
        self.settings_win.close()
        self.vocab_win.close()
        self.qt_app.quit()


def run_application() -> int:
    """Create Qt application and start PeekPixel event loop."""
    if os.name == "nt":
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
