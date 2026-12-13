"""Smart-docked companion speech bubble: explanations, Screen Context Quizzes, SRS reviews, notices."""

from __future__ import annotations

import random

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QCursor, QKeyEvent
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from peekpixel.database import VocabEntry
from peekpixel.llm import ExplanationResult, ScreenQuiz
from peekpixel.platform_utils import configure_macos_overlay_window
from peekpixel.ui.theme import get_theme_palette


class SpeechBubble(QWidget):
    """Floating minimalist speech card anchored cleanly next to the pixel companion."""

    manual_query_submitted = Signal(str, str)   # phrase, context
    follow_up_requested = Signal(str)           # follow-up prompt
    ocr_requested = Signal()
    save_toggled = Signal(object)               # ExplanationResult
    review_rated = Signal(int, int)             # entry_id, sm2_quality
    screen_quiz_answered = Signal(object, bool) # ScreenQuiz, is_correct
    screen_quiz_save_clicked = Signal(object)   # ScreenQuiz
    open_settings_requested = Signal(int)
    closed = Signal()

    def __init__(self, theme: str = "dark") -> None:
        super().__init__()
        self._theme = theme
        self._current_result: ExplanationResult | None = None
        self._is_saved = False
        self._review_entry: VocabEntry | None = None
        self._review_revealed = False
        self._screen_quiz: ScreenQuiz | None = None
        self._screen_quiz_answered = False
        self._screen_quiz_saved = False
        self._is_proactive_popup = False

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedWidth(388)

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)

        self._card = QFrame(self)
        self._card.setObjectName("BubbleCard")
        card_layout = QVBoxLayout(self._card)
        card_layout.setContentsMargins(14, 12, 14, 12)
        card_layout.setSpacing(8)
        root.addWidget(self._card)

        # Header
        header = QHBoxLayout()
        header.setSpacing(8)
        self._badge = QLabel("PeekPixel", self._card)
        self._badge.setObjectName("BubbleBadge")
        header.addWidget(self._badge)
        header.addStretch(1)

        self._btn_close = QPushButton("✕", self._card)
        self._btn_close.setObjectName("CloseBtn")
        self._btn_close.setFixedSize(24, 24)
        self._btn_close.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self._btn_close.clicked.connect(self.dismiss)
        header.addWidget(self._btn_close)
        card_layout.addLayout(header)

        self._stack = QStackedWidget(self._card)
        card_layout.addWidget(self._stack)

        self._stack.addWidget(self._build_loading_page())      # 0
        self._stack.addWidget(self._build_explanation_page())  # 1
        self._stack.addWidget(self._build_input_page())        # 2
        self._stack.addWidget(self._build_review_page())       # 3
        self._stack.addWidget(self._build_notice_page())       # 4
        self._stack.addWidget(self._build_screen_quiz_page())  # 5

        self.apply_theme(theme)

    @property
    def is_proactive_popup(self) -> bool:
        return self._is_proactive_popup

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        configure_macos_overlay_window(self)

    # --- Page builders ---

    def _build_loading_page(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(2, 6, 2, 6)
        lay.setSpacing(6)
        self._loading_title = QLabel("Анализирую фразу в контексте…")
        self._loading_title.setObjectName("PhraseTitle")
        self._loading_snippet = QLabel("")
        self._loading_snippet.setObjectName("MutedText")
        self._loading_snippet.setWordWrap(True)
        lay.addWidget(self._loading_title)
        lay.addWidget(self._loading_snippet)
        return w

    def _build_explanation_page(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setMaximumHeight(330)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        inner = QWidget()
        inner_lay = QVBoxLayout(inner)
        inner_lay.setContentsMargins(0, 0, 4, 0)
        inner_lay.setSpacing(8)

        title_row = QHBoxLayout()
        title_row.setSpacing(6)
        self._exp_phrase = QLabel("")
        self._exp_phrase.setObjectName("PhraseTitle")
        self._exp_phrase.setWordWrap(True)
        self._exp_phrase.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        title_row.addWidget(self._exp_phrase, 1)

        self._exp_level = QLabel("B1")
        self._exp_level.setObjectName("LevelPill")
        self._exp_level.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_row.addWidget(self._exp_level)
        inner_lay.addLayout(title_row)

        self._exp_meta = QLabel("")
        self._exp_meta.setObjectName("MutedText")
        self._exp_meta.setWordWrap(True)
        inner_lay.addWidget(self._exp_meta)

        self._exp_translation = QLabel("")
        self._exp_translation.setObjectName("TranslationText")
        self._exp_translation.setWordWrap(True)
        self._exp_translation.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        inner_lay.addWidget(self._exp_translation)

        self._exp_body = QLabel("")
        self._exp_body.setObjectName("BodyText")
        self._exp_body.setWordWrap(True)
        self._exp_body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        inner_lay.addWidget(self._exp_body)

        self._exp_nuance_box = QFrame()
        self._exp_nuance_box.setObjectName("NuanceBox")
        n_lay = QVBoxLayout(self._exp_nuance_box)
        n_lay.setContentsMargins(10, 8, 10, 8)
        self._exp_nuance = QLabel("")
        self._exp_nuance.setObjectName("NuanceText")
        self._exp_nuance.setWordWrap(True)
        n_lay.addWidget(self._exp_nuance)
        inner_lay.addWidget(self._exp_nuance_box)

        self._exp_examples_box = QFrame()
        self._exp_examples_box.setObjectName("ExamplesBox")
        self._exp_examples_lay = QVBoxLayout(self._exp_examples_box)
        self._exp_examples_lay.setContentsMargins(10, 8, 10, 8)
        self._exp_examples_lay.setSpacing(5)
        inner_lay.addWidget(self._exp_examples_box)

        inner_lay.addStretch(1)
        scroll.setWidget(inner)
        lay.addWidget(scroll)

        self._followup_row = QWidget()
        fu_lay = QHBoxLayout(self._followup_row)
        fu_lay.setContentsMargins(0, 0, 0, 0)
        fu_lay.setSpacing(6)
        self._followup_input = QLineEdit()
        self._followup_input.setPlaceholderText("Спросить подробнее (например: синонимы?)…")
        self._followup_input.returnPressed.connect(self._submit_follow_up)
        btn_fu_send = QPushButton("→")
        btn_fu_send.setObjectName("PrimarySmall")
        btn_fu_send.setFixedWidth(34)
        btn_fu_send.clicked.connect(self._submit_follow_up)
        fu_lay.addWidget(self._followup_input, 1)
        fu_lay.addWidget(btn_fu_send)
        self._followup_row.hide()
        lay.addWidget(self._followup_row)

        footer = QHBoxLayout()
        footer.setSpacing(6)
        self._btn_save = QPushButton("✓ В словаре")
        self._btn_save.setObjectName("AccentChip")
        self._btn_save.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self._btn_save.clicked.connect(self._on_save_clicked)

        self._btn_followup = QPushButton("Уточнить")
        self._btn_followup.setObjectName("SubtleChip")
        self._btn_followup.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self._btn_followup.clicked.connect(self._toggle_followup_row)

        self._btn_copy = QPushButton("Копировать")
        self._btn_copy.setObjectName("SubtleChip")
        self._btn_copy.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self._btn_copy.clicked.connect(self._copy_current)

        footer.addWidget(self._btn_save)
        footer.addWidget(self._btn_followup)
        footer.addWidget(self._btn_copy)
        footer.addStretch(1)
        lay.addLayout(footer)
        return w

    def _build_input_page(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 2, 0, 2)
        lay.setSpacing(8)

        lbl = QLabel("Что разобрать?")
        lbl.setObjectName("PhraseTitle")
        lay.addWidget(lbl)

        self._input_phrase = QLineEdit()
        self._input_phrase.setPlaceholderText("Введите английское слово или фразу…")
        self._input_phrase.returnPressed.connect(self._submit_manual_query)
        lay.addWidget(self._input_phrase)

        self._input_context = QLineEdit()
        self._input_context.setPlaceholderText("Предложение-контекст (необязательно)…")
        self._input_context.returnPressed.connect(self._submit_manual_query)
        lay.addWidget(self._input_context)

        row = QHBoxLayout()
        row.setSpacing(6)
        btn_ask = QPushButton("✨ Объяснить")
        btn_ask.setObjectName("PrimarySmall")
        btn_ask.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_ask.clicked.connect(self._submit_manual_query)

        btn_ocr = QPushButton("📷 OCR экрана")
        btn_ocr.setObjectName("SubtleChip")
        btn_ocr.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_ocr.clicked.connect(self.ocr_requested.emit)

        row.addWidget(btn_ask)
        row.addWidget(btn_ocr)
        row.addStretch(1)
        lay.addLayout(row)
        return w

    def _build_review_page(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 2, 0, 2)
        lay.setSpacing(8)

        self._rev_phrase = QLabel("")
        self._rev_phrase.setObjectName("PhraseTitle")
        self._rev_phrase.setWordWrap(True)
        lay.addWidget(self._rev_phrase)

        self._rev_context = QLabel("")
        self._rev_context.setObjectName("MutedText")
        self._rev_context.setWordWrap(True)
        lay.addWidget(self._rev_context)

        # PeekO-style cadence timeline indicator
        self._rev_cadence = QLabel("▪ сегодня  ···  ▫ через 2 дня  ···  ▫ через неделю")
        self._rev_cadence.setObjectName("MutedText")
        lay.addWidget(self._rev_cadence)

        self._rev_quiz_container = QWidget()
        self._rev_quiz_lay = QVBoxLayout(self._rev_quiz_container)
        self._rev_quiz_lay.setContentsMargins(0, 2, 0, 2)
        self._rev_quiz_lay.setSpacing(5)
        lay.addWidget(self._rev_quiz_container)

        self._btn_reveal = QPushButton("Показать перевод и пояснение")
        self._btn_reveal.setObjectName("PrimarySmall")
        self._btn_reveal.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self._btn_reveal.clicked.connect(self._reveal_review_answer)
        lay.addWidget(self._btn_reveal)

        self._rev_answer_box = QFrame()
        self._rev_answer_box.setObjectName("NuanceBox")
        ans_lay = QVBoxLayout(self._rev_answer_box)
        ans_lay.setContentsMargins(10, 8, 10, 8)
        ans_lay.setSpacing(4)
        self._rev_translation = QLabel("")
        self._rev_translation.setObjectName("TranslationText")
        self._rev_translation.setWordWrap(True)
        self._rev_explanation = QLabel("")
        self._rev_explanation.setObjectName("BodyText")
        self._rev_explanation.setWordWrap(True)
        ans_lay.addWidget(self._rev_translation)
        ans_lay.addWidget(self._rev_explanation)
        lay.addWidget(self._rev_answer_box)

        self._rev_rate_bar = QWidget()
        rate_lay = QHBoxLayout(self._rev_rate_bar)
        rate_lay.setContentsMargins(0, 2, 0, 0)
        rate_lay.setSpacing(5)
        for label, q, obj_name in [
            ("Снова", 1, "RateAgain"),
            ("Трудно", 3, "RateHard"),
            ("Хорошо", 4, "RateGood"),
            ("Легко", 5, "RateEasy"),
        ]:
            btn = QPushButton(label)
            btn.setObjectName(obj_name)
            btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            btn.clicked.connect(lambda _=False, qual=q: self._rate_review(qual))
            rate_lay.addWidget(btn)
        lay.addWidget(self._rev_rate_bar)
        return w

    def _build_notice_page(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 2, 0, 2)
        lay.setSpacing(8)

        self._notice_title = QLabel("")
        self._notice_title.setObjectName("PhraseTitle")
        self._notice_title.setWordWrap(True)
        lay.addWidget(self._notice_title)

        self._notice_body = QLabel("")
        self._notice_body.setObjectName("BodyText")
        self._notice_body.setWordWrap(True)
        lay.addWidget(self._notice_body)

        btn_row = QHBoxLayout()
        self._notice_action_btn = QPushButton("Открыть настройки")
        self._notice_action_btn.setObjectName("PrimarySmall")
        self._notice_action_btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self._notice_action_btn.clicked.connect(
            lambda: self.open_settings_requested.emit(self._notice_settings_tab)
        )
        self._notice_settings_tab = 1
        btn_row.addWidget(self._notice_action_btn)
        btn_row.addStretch(1)
        lay.addLayout(btn_row)
        return w

    def _build_screen_quiz_page(self) -> QWidget:
        """PeekO-style non-intrusive pause quiz generated from the user's currently open window."""
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 2, 0, 2)
        lay.setSpacing(8)

        self._sq_context = QLabel("")
        self._sq_context.setObjectName("MutedText")
        self._sq_context.setWordWrap(True)
        lay.addWidget(self._sq_context)

        self._sq_question = QLabel("")
        self._sq_question.setObjectName("PhraseTitle")
        self._sq_question.setWordWrap(True)
        lay.addWidget(self._sq_question)

        self._sq_opts_container = QWidget()
        self._sq_opts_lay = QVBoxLayout(self._sq_opts_container)
        self._sq_opts_lay.setContentsMargins(0, 2, 0, 2)
        self._sq_opts_lay.setSpacing(6)
        lay.addWidget(self._sq_opts_container)

        self._sq_feedback_box = QFrame()
        self._sq_feedback_box.setObjectName("NuanceBox")
        fb_lay = QVBoxLayout(self._sq_feedback_box)
        fb_lay.setContentsMargins(10, 8, 10, 8)
        fb_lay.setSpacing(4)
        self._sq_fb_title = QLabel("")
        self._sq_fb_title.setObjectName("TranslationText")
        self._sq_fb_title.setWordWrap(True)
        self._sq_fb_body = QLabel("")
        self._sq_fb_body.setObjectName("BodyText")
        self._sq_fb_body.setWordWrap(True)
        fb_lay.addWidget(self._sq_fb_title)
        fb_lay.addWidget(self._sq_fb_body)
        self._sq_feedback_box.hide()
        lay.addWidget(self._sq_feedback_box)

        self._sq_footer = QWidget()
        sq_f = QHBoxLayout(self._sq_footer)
        sq_f.setContentsMargins(0, 2, 0, 0)
        sq_f.setSpacing(6)
        self._btn_sq_save = QPushButton("＋ Повторить через 2 дня")
        self._btn_sq_save.setObjectName("AccentChip")
        self._btn_sq_save.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self._btn_sq_save.clicked.connect(self._on_sq_save_clicked)

        btn_sq_done = QPushButton("Готово")
        btn_sq_done.setObjectName("SubtleChip")
        btn_sq_done.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_sq_done.clicked.connect(self.dismiss)

        sq_f.addWidget(self._btn_sq_save)
        sq_f.addWidget(btn_sq_done)
        sq_f.addStretch(1)
        self._sq_footer.hide()
        lay.addWidget(self._sq_footer)
        return w

    # --- Styling ---

    def apply_theme(self, theme: str) -> None:
        self._theme = theme
        p = get_theme_palette(theme)
        self.setStyleSheet(
            f"""
            QFrame#BubbleCard {{
                background-color: {p['bubble_bg']};
                border: 1px solid {p['bubble_border']};
                border-radius: 16px;
            }}
            QLabel#BubbleBadge {{
                color: {p['accent']};
                font-size: 11px;
                font-weight: 700;
                letter-spacing: 0.4px;
            }}
            QLabel#PhraseTitle {{
                color: {p['text']};
                font-size: 15px;
                font-weight: 700;
            }}
            QLabel#LevelPill {{
                background-color: {p['accent_soft']};
                color: {p['accent']};
                border-radius: 6px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 700;
            }}
            QLabel#TranslationText {{
                color: {p['mint']};
                font-size: 14px;
                font-weight: 600;
            }}
            QLabel#BodyText {{
                color: {p['text']};
                font-size: 13px;
                line-height: 1.4;
            }}
            QLabel#MutedText {{
                color: {p['text_muted']};
                font-size: 12px;
            }}
            QFrame#NuanceBox {{
                background-color: {p['accent_soft']};
                border-left: 3px solid {p['accent']};
                border-radius: 8px;
            }}
            QLabel#NuanceText {{
                color: {p['text']};
                font-size: 12px;
            }}
            QFrame#ExamplesBox {{
                background-color: {p['surface_alt']};
                border: 1px solid {p['border_subtle']};
                border-radius: 10px;
            }}
            QPushButton#CloseBtn {{
                background: transparent;
                border: none;
                border-radius: 12px;
                color: {p['text_muted']};
                font-size: 12px;
                padding: 0;
            }}
            QPushButton#CloseBtn:hover {{
                background-color: {p['surface_hover']};
                color: {p['text']};
            }}
            QPushButton#PrimarySmall {{
                background-color: {p['accent']};
                color: #FFFFFF;
                border: none;
                border-radius: 8px;
                padding: 6px 12px;
                font-weight: 600;
                font-size: 12px;
            }}
            QPushButton#PrimarySmall:hover {{
                background-color: {p['accent_hover']};
            }}
            QPushButton#AccentChip {{
                background-color: {p['mint_soft']};
                color: {p['mint']};
                border: 1px solid {p['mint']};
                border-radius: 8px;
                padding: 5px 10px;
                font-weight: 600;
                font-size: 12px;
            }}
            QPushButton#SubtleChip {{
                background-color: {p['surface_alt']};
                color: {p['text_muted']};
                border: 1px solid {p['border']};
                border-radius: 8px;
                padding: 5px 10px;
                font-size: 12px;
            }}
            QPushButton#SubtleChip:hover {{
                color: {p['text']};
                border-color: {p['accent']};
            }}
            QPushButton#QuizOption {{
                background-color: {p['surface_alt']};
                color: {p['text']};
                border: 1px solid {p['border']};
                border-radius: 9px;
                padding: 8px 12px;
                text-align: left;
                font-size: 13px;
                font-weight: 500;
            }}
            QPushButton#QuizOption:hover {{
                border-color: {p['accent']};
                background-color: {p['surface_hover']};
            }}
            QPushButton#RateAgain {{
                background-color: {p['danger_soft']};
                color: {p['danger']};
                border: 1px solid {p['danger']};
                border-radius: 7px;
                padding: 5px 6px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton#RateHard {{
                background-color: {p['amber_soft']};
                color: {p['amber']};
                border: 1px solid {p['amber']};
                border-radius: 7px;
                padding: 5px 6px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton#RateGood {{
                background-color: {p['accent_soft']};
                color: {p['accent']};
                border: 1px solid {p['accent']};
                border-radius: 7px;
                padding: 5px 6px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton#RateEasy {{
                background-color: {p['mint_soft']};
                color: {p['mint']};
                border: 1px solid {p['mint']};
                border-radius: 7px;
                padding: 5px 6px;
                font-size: 12px;
                font-weight: 600;
            }}
            QLineEdit {{
                background-color: {p['surface_alt']};
                color: {p['text']};
                border: 1px solid {p['border']};
                border-radius: 8px;
                padding: 6px 10px;
                font-size: 13px;
            }}
            QLineEdit:focus {{
                border-color: {p['accent']};
            }}
            QScrollArea, QScrollArea > QWidget > QWidget {{
                background: transparent;
            }}
            """
        )

    # --- Positioning ---

    def show_near(self, anchor_rect: QRect) -> None:
        self.adjustSize()
        screen = QApplication.screenAt(anchor_rect.center()) or QApplication.primaryScreen()
        if not screen:
            self.show()
            return
        avail = screen.availableGeometry()
        gap = 10
        w = self.width()
        h = self.sizeHint().height()
        self.resize(w, h)

        if anchor_rect.center().x() > avail.center().x():
            x = anchor_rect.left() - w - gap
            if x < avail.left() + 8:
                x = anchor_rect.right() + gap
        else:
            x = anchor_rect.right() + gap
            if x + w > avail.right() - 8:
                x = anchor_rect.left() - w - gap

        x = max(avail.left() + 8, min(x, avail.right() - w - 8))
        y = anchor_rect.center().y() - h // 2
        y = max(avail.top() + 8, min(y, avail.bottom() - h - 8))

        self.move(QPoint(x, y))
        self.show()
        self.raise_()

    # --- Display Modes ---

    def show_loading(self, snippet: str, anchor_rect: QRect) -> None:
        self._is_proactive_popup = False
        self._badge.setText("PEEKPIXEL • ДУМАЮ…")
        short = snippet.strip()
        if len(short) > 120:
            short = short[:117] + "…"
        self._loading_snippet.setText(f"«{short}»" if short else "")
        self._stack.setCurrentIndex(0)
        self.show_near(anchor_rect)

    def show_explanation(
        self, result: ExplanationResult, *, saved: bool, anchor_rect: QRect
    ) -> None:
        self._is_proactive_popup = False
        self._current_result = result
        self._is_saved = saved
        self._badge.setText("PEEKPIXEL • КОНТЕКСТНЫЙ РАЗБОР")

        self._exp_phrase.setText(result.phrase)
        self._exp_level.setText(result.cefr_level or "B1")

        meta_parts = [p for p in (result.transcription, result.part_of_speech, result.base_form) if p]
        self._exp_meta.setText("  •  ".join(meta_parts))
        self._exp_meta.setVisible(bool(meta_parts))

        self._exp_translation.setText(result.translation or "—")
        self._exp_translation.setVisible(bool(result.translation))

        self._exp_body.setText(result.context_explanation)

        if result.nuances:
            self._exp_nuance.setText(f"💡 {result.nuances}")
            self._exp_nuance_box.show()
        else:
            self._exp_nuance_box.hide()

        while self._exp_examples_lay.count():
            item = self._exp_examples_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        if result.examples:
            hdr = QLabel("Примеры")
            hdr.setObjectName("MutedText")
            self._exp_examples_lay.addWidget(hdr)
            for ex in result.examples[:2]:
                lbl_en = QLabel(f"• {ex.en}")
                lbl_en.setObjectName("BodyText")
                lbl_en.setWordWrap(True)
                self._exp_examples_lay.addWidget(lbl_en)
                if ex.ru:
                    lbl_ru = QLabel(f"  {ex.ru}")
                    lbl_ru.setObjectName("MutedText")
                    lbl_ru.setWordWrap(True)
                    self._exp_examples_lay.addWidget(lbl_ru)
            self._exp_examples_box.show()
        else:
            self._exp_examples_box.hide()

        self._followup_row.hide()
        self._followup_input.clear()
        self._update_save_button()

        self._stack.setCurrentIndex(1)
        self.show_near(anchor_rect)

    def show_manual_input(
        self, anchor_rect: QRect, *, prefill_phrase: str = "", prefill_context: str = ""
    ) -> None:
        self._is_proactive_popup = False
        self._badge.setText("PEEKPIXEL • БЫСТРЫЙ ЗАПРОС")
        self._input_phrase.setText(prefill_phrase)
        self._input_context.setText(prefill_context)
        self._stack.setCurrentIndex(2)
        self.show_near(anchor_rect)
        self.activateWindow()
        self._input_phrase.setFocus()
        self._input_phrase.selectAll()

    def show_review(
        self,
        entry: VocabEntry,
        *,
        distractors: list[str],
        prefer_quiz: bool,
        anchor_rect: QRect,
        proactive: bool = False,
    ) -> None:
        self._is_proactive_popup = proactive
        self._review_entry = entry
        self._review_revealed = False
        self._badge.setText(f"ПОВТОРЕНИЕ БЕЗ УРОКОВ • {entry.cefr_level} • {entry.mastery_percent}%")

        self._rev_phrase.setText(entry.phrase)
        if entry.context_sentence and entry.context_sentence.lower() != entry.phrase.lower():
            self._rev_context.setText(f"Из контекста: «{entry.context_sentence[:140]}»")
            self._rev_context.show()
        else:
            self._rev_context.hide()

        # Highlight current SM-2 stage on the "сегодня • через 2 дня • через неделю" bar
        if entry.repetitions == 0:
            self._rev_cadence.setText("■ сегодня  ···  □ через 2 дня  ···  □ через неделю")
        elif entry.repetitions == 1:
            self._rev_cadence.setText("✓ сегодня  ···  ■ через 2 дня  ···  □ через неделю")
        else:
            self._rev_cadence.setText("✓ сегодня  ···  ✓ через 2 дня  ···  ■ через неделю")

        self._rev_translation.setText(entry.translation or "—")
        self._rev_explanation.setText(entry.explanation or "")
        self._rev_answer_box.hide()
        self._rev_rate_bar.hide()

        while self._rev_quiz_lay.count():
            item = self._rev_quiz_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        use_quiz = prefer_quiz and bool(entry.translation) and len(distractors) >= 2
        if use_quiz:
            options = [entry.translation] + distractors[:3]
            random.shuffle(options)
            for opt in options:
                btn = QPushButton(opt)
                btn.setObjectName("QuizOption")
                btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
                btn.clicked.connect(
                    lambda _=False, choice=opt, b=btn: self._on_quiz_choice(choice, b)
                )
                self._rev_quiz_lay.addWidget(btn)
            self._rev_quiz_container.show()
            self._btn_reveal.hide()
        else:
            self._rev_quiz_container.hide()
            self._btn_reveal.show()

        self._stack.setCurrentIndex(3)
        self.show_near(anchor_rect)

    def show_screen_quiz(
        self, quiz: ScreenQuiz, anchor_rect: QRect, *, proactive: bool = True
    ) -> None:
        self._is_proactive_popup = proactive
        self._screen_quiz = quiz
        self._screen_quiz_answered = False
        self._screen_quiz_saved = False

        self._badge.setText(f"🎯 ВОПРОС ПО ЭКРАНУ • {quiz.cefr_level}")
        src = quiz.context_title.strip() or quiz.source_app.strip()
        if src:
            short_src = src[:64] + ("…" if len(src) > 64 else "")
            self._sq_context.setText(f"По тому, что открыто: {short_src}")
            self._sq_context.show()
        else:
            self._sq_context.hide()

        self._sq_question.setText(quiz.question)
        self._sq_feedback_box.hide()
        self._sq_footer.hide()
        self._btn_sq_save.setText("＋ Повторить через 2 дня")

        while self._sq_opts_lay.count():
            item = self._sq_opts_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        opts = list(quiz.options)
        random.shuffle(opts)
        for opt in opts:
            btn = QPushButton(opt)
            btn.setObjectName("QuizOption")
            btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            btn.clicked.connect(
                lambda _=False, choice=opt, b=btn: self._on_screen_quiz_choice(choice, b)
            )
            self._sq_opts_lay.addWidget(btn)

        self._stack.setCurrentIndex(5)
        self.show_near(anchor_rect)

    def show_notice(
        self,
        title: str,
        body: str,
        anchor_rect: QRect,
        *,
        badge: str = "PEEKPIXEL • УВЕДОМЛЕНИЕ",
        show_settings_btn: bool = False,
        settings_tab: int = 1,
    ) -> None:
        self._is_proactive_popup = False
        self._badge.setText(badge)
        self._notice_title.setText(title)
        self._notice_body.setText(body)
        self._notice_settings_tab = settings_tab
        self._notice_action_btn.setVisible(show_settings_btn)
        self._stack.setCurrentIndex(4)
        self.show_near(anchor_rect)

    # --- Interaction Handlers ---

    def _update_save_button(self) -> None:
        self._btn_save.setText("✓ В словаре" if self._is_saved else "＋ В словарь")

    def set_saved_state(self, saved: bool) -> None:
        self._is_saved = saved
        self._update_save_button()

    def set_screen_quiz_saved(self, saved: bool) -> None:
        self._screen_quiz_saved = saved
        self._btn_sq_save.setText(
            "✓ В словаре (напомню через 2 дня)" if saved else "＋ Повторить через 2 дня"
        )

    def _on_save_clicked(self) -> None:
        if self._current_result is not None:
            self.save_toggled.emit(self._current_result)

    def _on_sq_save_clicked(self) -> None:
        if self._screen_quiz is not None:
            self.screen_quiz_save_clicked.emit(self._screen_quiz)

    def _toggle_followup_row(self) -> None:
        visible = not self._followup_row.isVisible()
        self._followup_row.setVisible(visible)
        if visible:
            self.activateWindow()
            self._followup_input.setFocus()
        self.adjustSize()

    def _submit_follow_up(self) -> None:
        q = self._followup_input.text().strip()
        if q:
            self.follow_up_requested.emit(q)

    def _submit_manual_query(self) -> None:
        phrase = self._input_phrase.text().strip()
        ctx = self._input_context.text().strip()
        if phrase:
            self.manual_query_submitted.emit(phrase, ctx)

    def _copy_current(self) -> None:
        if not self._current_result:
            return
        r = self._current_result
        txt = f"{r.phrase} — {r.translation}\n{r.context_explanation}".strip()
        cb = QApplication.clipboard()
        if cb:
            cb.setText(txt)
        self._btn_copy.setText("✓ Скопировано")

    def _on_quiz_choice(self, chosen: str, btn: QPushButton) -> None:
        if not self._review_entry or self._review_revealed:
            return
        correct = chosen == self._review_entry.translation
        p = get_theme_palette(self._theme)
        for i in range(self._rev_quiz_lay.count()):
            w = self._rev_quiz_lay.itemAt(i).widget()
            if isinstance(w, QPushButton):
                w.setEnabled(False)
                if w.text() == self._review_entry.translation:
                    w.setText(f"{w.text()}   ✓")
                    w.setStyleSheet(
                        f"background:{p['mint_soft']}; color:{p['mint']}; border:1px solid {p['mint']}; border-radius:9px; padding:8px 12px; text-align:left; font-weight:600;"
                    )
        if not correct:
            btn.setStyleSheet(
                f"background:{p['danger_soft']}; color:{p['danger']}; border:1px solid {p['danger']}; border-radius:9px; padding:8px 12px; text-align:left;"
            )
        self._reveal_review_answer()

    def _on_screen_quiz_choice(self, chosen: str, btn: QPushButton) -> None:
        if not self._screen_quiz or self._screen_quiz_answered:
            return
        self._screen_quiz_answered = True
        quiz = self._screen_quiz
        correct = chosen.strip().lower() == quiz.correct_option.strip().lower()
        p = get_theme_palette(self._theme)

        for i in range(self._sq_opts_lay.count()):
            w = self._sq_opts_lay.itemAt(i).widget()
            if isinstance(w, QPushButton):
                w.setEnabled(False)
                if w.text().strip().lower() == quiz.correct_option.strip().lower():
                    w.setText(f"{w.text()}   ✓")
                    w.setStyleSheet(
                        f"background:{p['mint_soft']}; color:{p['mint']}; border:1px solid {p['mint']}; border-radius:9px; padding:8px 12px; text-align:left; font-weight:600;"
                    )
        if not correct:
            btn.setStyleSheet(
                f"background:{p['danger_soft']}; color:{p['danger']}; border:1px solid {p['danger']}; border-radius:9px; padding:8px 12px; text-align:left;"
            )

        prefix = "Верно! " if correct else "Правильный ответ: "
        self._sq_fb_title.setText(f"{prefix}{quiz.phrase} — {quiz.translation}")
        self._sq_fb_body.setText(quiz.explanation)
        self._sq_feedback_box.show()
        self._sq_footer.show()
        self.adjustSize()
        self.screen_quiz_answered.emit(quiz, correct)

    def _reveal_review_answer(self) -> None:
        self._review_revealed = True
        self._btn_reveal.hide()
        self._rev_answer_box.show()
        self._rev_rate_bar.show()
        self.adjustSize()

    def _rate_review(self, quality: int) -> None:
        if self._review_entry and self._review_entry.id is not None:
            self.review_rated.emit(self._review_entry.id, quality)

    def dismiss(self) -> None:
        self._is_proactive_popup = False
        self.hide()
        self.closed.emit()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Escape:
            self.dismiss()
            return
        super().keyPressEvent(event)
