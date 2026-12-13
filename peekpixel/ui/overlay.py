"""Transparent always-on-top pixel-art desktop companion overlay widget (low-RAM & adaptive FPS)."""

from __future__ import annotations

import math
import time
from typing import Literal

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QCursor,
    QFont,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QMenu,
    QPushButton,
    QWidget,
)

from peekpixel.config import OverlaySettings
from peekpixel.platform_utils import configure_macos_overlay_window
from peekpixel.sprite_cache import CachedSprite
from peekpixel.ui.theme import get_theme_palette, pil_to_qpixmap

CharacterState = Literal["idle", "thinking", "talking", "happy", "dnd"]


class CharacterOverlay(QWidget):
    """Frameless transparent always-on-top pixel companion with adaptive low-CPU animations."""

    explain_requested = Signal()
    ocr_requested = Signal()
    screen_quiz_requested = Signal()
    input_requested = Signal()
    review_requested = Signal()
    vocabulary_requested = Signal()
    settings_requested = Signal(int)  # tab index
    dnd_toggled = Signal(bool)
    hide_requested = Signal()
    quit_requested = Signal()
    position_changed = Signal(int, int)
    scale_changed = Signal(float)
    clicked = Signal()

    def __init__(self, settings: OverlaySettings, sprite_source: CachedSprite | object) -> None:
        super().__init__()
        self._settings = settings
        self._pixel_width = 20
        self._pixel_height = 20
        self._pixmaps: list[QPixmap] = []
        self._durations_ms: list[int] = [300]
        self._frame_index = 0
        self._state: CharacterState = "idle"
        self._state_started = time.monotonic()
        self._happy_until = 0.0
        self._is_dnd = False
        self._hovered = False

        self._dragging = False
        self._drag_origin_global = QPoint()
        self._drag_window_start = QPoint()
        self._drag_moved = False

        self._top_pad = 30
        self._side_pad = 22
        self._dock_height = 38

        self._setup_window()
        self._setup_hover_dock()

        # Adaptive animation timer (75ms in calm idle, 35ms during active states, stopped when hidden)
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(75)
        self._anim_timer.timeout.connect(self._on_anim_tick)

        # Sprite frame cycling timer
        self._frame_timer = QTimer(self)
        self._frame_timer.setSingleShot(True)
        self._frame_timer.timeout.connect(self._advance_frame)

        self.set_sprite(sprite_source)
        self.apply_settings(settings)

    def _setup_window(self) -> None:
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        if self._settings.always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setMouseTracking(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)

    def _setup_hover_dock(self) -> None:
        self._dock = QFrame(self)
        self._dock.setObjectName("HoverDock")
        layout = QHBoxLayout(self._dock)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(4)

        def make_btn(label: str, tip: str, slot) -> QPushButton:
            btn = QPushButton(label, self._dock)
            btn.setToolTip(tip)
            btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            btn.setFixedHeight(26)
            btn.clicked.connect(slot)
            return btn

        self._btn_explain = make_btn("✨", "Объяснить выделенное / текст", self.explain_requested.emit)
        self._btn_ocr = make_btn("📷", "OCR области экрана", self.ocr_requested.emit)
        self._btn_vocab = make_btn("📖", "Открыть словарь", self.vocabulary_requested.emit)
        self._btn_settings = make_btn("⚙", "Настройки и персонаж", lambda: self.settings_requested.emit(0))

        for btn in (self._btn_explain, self._btn_ocr, self._btn_vocab, self._btn_settings):
            layout.addWidget(btn)

        self._dock.hide()
        self._style_dock()

    def _style_dock(self) -> None:
        p = get_theme_palette(self._settings.theme)
        self._dock.setStyleSheet(
            f"""
            QFrame#HoverDock {{
                background-color: {p['bubble_bg']};
                border: 1px solid {p['bubble_border']};
                border-radius: 13px;
            }}
            QFrame#HoverDock QPushButton {{
                background: transparent;
                border: none;
                border-radius: 8px;
                padding: 2px 6px;
                font-size: 13px;
                color: {p['text']};
            }}
            QFrame#HoverDock QPushButton:hover {{
                background-color: {p['accent_soft']};
            }}
            """
        )

    def set_sprite(self, sprite_source: CachedSprite | object) -> None:
        """Load sprite frames either directly from cached PNG files (zero PIL/numpy) or SpriteAnimation."""
        if isinstance(sprite_source, CachedSprite):
            self._pixmaps = [QPixmap(str(p)) for p in sprite_source.frame_paths]
            self._durations_ms = list(sprite_source.durations_ms) or [300]
            self._pixel_width = max(1, sprite_source.pixel_width)
            self._pixel_height = max(1, sprite_source.pixel_height)
        else:
            # SpriteAnimation object
            self._pixmaps = [pil_to_qpixmap(f) for f in sprite_source.frames]  # type: ignore[attr-defined]
            self._durations_ms = list(sprite_source.durations_ms) or [300]  # type: ignore[attr-defined]
            self._pixel_width = max(1, int(sprite_source.pixel_width))  # type: ignore[attr-defined]
            self._pixel_height = max(1, int(sprite_source.pixel_height))  # type: ignore[attr-defined]

        self._frame_index = 0
        self._update_geometry_for_scale()
        if self.isVisible():
            self._schedule_next_frame()
        self.update()

    # Keep backward-compatible alias
    set_animation = set_sprite

    def apply_settings(self, settings: OverlaySettings) -> None:
        prev_on_top = self._settings.always_on_top
        self._settings = settings
        self.setWindowOpacity(float(settings.opacity))
        self._style_dock()
        if prev_on_top != settings.always_on_top:
            was_visible = self.isVisible()
            self._setup_window()
            if was_visible:
                self.show()
        self._update_geometry_for_scale()
        if settings.pos_x is not None and settings.pos_y is not None:
            self.move(self._clamp_to_screens(QPoint(settings.pos_x, settings.pos_y)))
        else:
            self._place_default_corner()
        self.update()

    def _compute_sprite_draw_size(self) -> QSize:
        pw = max(1, self._pixel_width)
        ph = max(1, self._pixel_height)
        target_longest = int(round(self._settings.base_display_px * self._settings.scale))
        target_longest = max(48, min(320, target_longest))
        longest = max(pw, ph)
        ratio = target_longest / float(longest)
        if ratio >= 2.0:
            int_mult = max(1, int(round(ratio)))
            draw_w = pw * int_mult
            draw_h = ph * int_mult
        else:
            draw_w = max(24, int(round(pw * ratio)))
            draw_h = max(24, int(round(ph * ratio)))
        return QSize(draw_w, draw_h)

    def _update_geometry_for_scale(self) -> None:
        draw_sz = self._compute_sprite_draw_size()
        win_w = max(draw_sz.width() + self._side_pad * 2, 168)
        win_h = draw_sz.height() + self._top_pad + self._dock_height + 10
        self.setFixedSize(win_w, win_h)
        self._dock.adjustSize()
        dock_x = (win_w - self._dock.width()) // 2
        dock_y = win_h - self._dock.height() - 2
        self._dock.move(dock_x, dock_y)

    def _place_default_corner(self) -> None:
        screen = QApplication.primaryScreen()
        if not screen:
            return
        avail = screen.availableGeometry()
        x = avail.right() - self.width() - 28
        y = avail.bottom() - self.height() - 28
        self.move(x, y)

    def _clamp_to_screens(self, pt: QPoint) -> QPoint:
        screens = QApplication.screens()
        if not screens:
            return pt
        center = QPoint(pt.x() + self.width() // 2, pt.y() + self.height() // 2)
        target_screen = QApplication.screenAt(center) or QApplication.primaryScreen()
        if not target_screen:
            return pt
        avail = target_screen.availableGeometry()
        x = max(avail.left() - 10, min(pt.x(), avail.right() - self.width() + 10))
        y = max(avail.top() - 10, min(pt.y(), avail.bottom() - self.height() + 10))
        return QPoint(x, y)

    def _sync_timer_cadence(self) -> None:
        if not self.isVisible():
            self._anim_timer.stop()
            self._frame_timer.stop()
            return
        # Lower FPS in idle/dnd saves significant CPU & battery on laptops / MacBooks
        interval = 75 if self._state in ("idle", "dnd") else 35
        if self._anim_timer.interval() != interval:
            self._anim_timer.setInterval(interval)
        if not self._anim_timer.isActive():
            self._anim_timer.start()

    def set_state(self, state: CharacterState) -> None:
        self._state = state
        self._state_started = time.monotonic()
        if state == "happy":
            self._happy_until = self._state_started + 0.9
        self._sync_timer_cadence()
        self.update()

    def set_dnd(self, enabled: bool) -> None:
        self._is_dnd = enabled
        if enabled:
            self.set_state("dnd")
        elif self._state == "dnd":
            self.set_state("idle")

    def trigger_happy_bounce(self) -> None:
        self._happy_until = time.monotonic() + 0.75
        if self._state == "idle":
            self._state = "happy"
            self._state_started = time.monotonic()
            self._sync_timer_cadence()
        self.update()

    def character_anchor_rect(self) -> QRect:
        top_left = self.mapToGlobal(QPoint(0, 0))
        return QRect(top_left, self.size())

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        configure_macos_overlay_window(self)
        self._sync_timer_cadence()
        self._schedule_next_frame()

    def hideEvent(self, event) -> None:  # type: ignore[override]
        # Stop timers completely while hidden -> 0% CPU usage
        self._anim_timer.stop()
        self._frame_timer.stop()
        super().hideEvent(event)

    def _schedule_next_frame(self) -> None:
        if not self.isVisible() or len(self._pixmaps) <= 1:
            self._frame_timer.stop()
            return
        dur = self._durations_ms[self._frame_index % len(self._durations_ms)]
        if self._state == "thinking":
            dur = max(60, int(dur * 0.75))
        elif self._state == "talking":
            dur = max(60, int(dur * 0.8))
        self._frame_timer.start(dur)

    def _advance_frame(self) -> None:
        if len(self._pixmaps) > 1:
            self._frame_index = (self._frame_index + 1) % len(self._pixmaps)
            self.update()
        self._schedule_next_frame()

    def _on_anim_tick(self) -> None:
        now = time.monotonic()
        if self._state == "happy" and now >= self._happy_until:
            self._state = "dnd" if self._is_dnd else "idle"
            self._sync_timer_cadence()
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        if not self._pixmaps:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        now = time.monotonic()
        draw_sz = self._compute_sprite_draw_size()
        base_x = (self.width() - draw_sz.width()) / 2.0
        base_y = float(self._top_pad)

        offset_x = 0.0
        offset_y = 0.0

        if self._state == "idle":
            offset_y = math.sin(now * 2.6) * 2.5
        elif self._state == "thinking":
            offset_x = math.sin(now * 4.5) * 3.0
            offset_y = math.cos(now * 5.0) * 2.0 - 2.0
        elif self._state == "talking":
            offset_y = -abs(math.sin(now * 8.5)) * 5.0
        elif self._state == "happy":
            elapsed = max(0.0, now - self._state_started)
            offset_y = -abs(math.sin(elapsed * 11.0)) * 12.0 * max(0.2, 1.0 - elapsed)
        elif self._state == "dnd":
            offset_y = math.sin(now * 1.2) * 1.2

        # Soft ground shadow
        shadow_w = draw_sz.width() * (0.68 if offset_y >= -2 else 0.54)
        shadow_h = max(8.0, draw_sz.height() * 0.11)
        shadow_x = (self.width() - shadow_w) / 2.0
        shadow_y = base_y + draw_sz.height() - shadow_h * 0.45
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(10, 12, 22, 75))
        painter.drawEllipse(int(shadow_x), int(shadow_y), int(shadow_w), int(shadow_h))

        # Crisp nearest-neighbor sprite
        pm = self._pixmaps[self._frame_index % len(self._pixmaps)]
        target_rect = QRect(
            int(round(base_x + offset_x)),
            int(round(base_y + offset_y)),
            draw_sz.width(),
            draw_sz.height(),
        )
        painter.save()
        if self._state == "dnd":
            painter.setOpacity(0.58)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        painter.drawPixmap(target_rect, pm)
        painter.restore()

        self._paint_state_indicator(painter, now, target_rect)

    def _paint_state_indicator(
        self, painter: QPainter, now: float, sprite_rect: QRect
    ) -> None:
        cx = sprite_rect.center().x()
        top_y = sprite_rect.top() - 8

        if self._state == "thinking":
            pill_w, pill_h = 44, 18
            pill_rect = QRect(cx - pill_w // 2, max(2, top_y - pill_h), pill_w, pill_h)
            painter.setPen(QPen(QColor("#818CF8"), 1.2))
            painter.setBrush(QColor(22, 25, 38, 235))
            painter.drawRoundedRect(pill_rect, 9, 9)
            painter.setPen(Qt.PenStyle.NoPen)
            for idx in range(3):
                phase = now * 5.0 - idx * 0.7
                dy = -abs(math.sin(phase)) * 3.5
                dot_x = pill_rect.left() + 10 + idx * 10
                dot_y = int(pill_rect.center().y() + dy) - 2
                painter.setBrush(QColor("#A5B4FC"))
                painter.drawRect(dot_x, dot_y, 4, 4)

        elif self._state == "talking":
            pill_w, pill_h = 26, 16
            pill_rect = QRect(
                sprite_rect.right() - 18, max(2, top_y - 10), pill_w, pill_h
            )
            painter.setPen(QPen(QColor("#34D399"), 1.2))
            painter.setBrush(QColor(18, 36, 36, 235))
            painter.drawRoundedRect(pill_rect, 7, 7)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#34D399"))
            for i in range(3):
                bar_h = 4 + int((math.sin(now * 12.0 + i * 1.4) + 1.0) * 3.0)
                bx = pill_rect.left() + 6 + i * 6
                by = pill_rect.center().y() - bar_h // 2
                painter.drawRect(bx, by, 3, bar_h)

        elif self._state == "happy":
            elapsed = max(0.0, now - self._state_started)
            alpha = int(max(0.0, min(255.0, (1.0 - elapsed * 1.1) * 255)))
            painter.setPen(Qt.PenStyle.NoPen)
            for idx, (dx, color_hex) in enumerate(
                [(-18, "#F472B6"), (0, "#FBBF24"), (18, "#34D399")]
            ):
                sy = int(top_y - 4 - elapsed * 18 - (idx % 2) * 4)
                sx = cx + dx
                col = QColor(color_hex)
                col.setAlpha(alpha)
                painter.setBrush(col)
                painter.drawRect(sx - 2, sy, 4, 4)
                painter.drawRect(sx, sy - 2, 4, 4)

        elif self._state == "dnd":
            font = QFont("Menlo" if self.font().family().startswith("SF") else "Consolas", 10, QFont.Weight.Bold)
            painter.setFont(font)
            drift = int(math.sin(now * 2.0) * 3)
            painter.setPen(QColor(148, 163, 184, 210))
            painter.drawText(sprite_rect.right() - 14, max(14, top_y + drift), "zZ")

    def enterEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = True
        if self._settings.show_hover_actions:
            self._dock.show()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = False
        self._dock.hide()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._drag_moved = False
            self._drag_origin_global = event.globalPosition().toPoint()
            self._drag_window_start = self.pos()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if self._dragging and (event.buttons() & Qt.MouseButton.LeftButton):
            delta = event.globalPosition().toPoint() - self._drag_origin_global
            if delta.manhattanLength() > 5:
                self._drag_moved = True
                new_pos = self._clamp_to_screens(self._drag_window_start + delta)
                self.move(new_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            if self._drag_moved:
                self.position_changed.emit(self.x(), self.y())
            else:
                self.trigger_happy_bounce()
                self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:  # type: ignore[override]
        if event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier):
            step = 0.15 if event.angleDelta().y() > 0 else -0.15
            new_scale = round(max(0.5, min(3.0, self._settings.scale + step)), 2)
            if new_scale != self._settings.scale:
                self._settings.scale = new_scale
                self._update_geometry_for_scale()
                self.scale_changed.emit(new_scale)
            event.accept()
            return
        super().wheelEvent(event)

    def _show_context_menu(self, pos: QPoint) -> None:
        menu = QMenu(self)
        act_explain = menu.addAction("✨ Объяснить выделенный текст")
        act_explain.triggered.connect(self.explain_requested.emit)

        act_ocr = menu.addAction("📷 Выделить область (OCR)")
        act_ocr.triggered.connect(self.ocr_requested.emit)

        act_quiz = menu.addAction("🎯 Вопрос по открытому окну")
        act_quiz.triggered.connect(self.screen_quiz_requested.emit)

        act_input = menu.addAction("⌨ Ввести фразу вручную…")
        act_input.triggered.connect(self.input_requested.emit)

        menu.addSeparator()

        act_review = menu.addAction("🧠 Повторить слова (SRS)")
        act_review.triggered.connect(self.review_requested.emit)

        act_vocab = menu.addAction("📖 Словарь")
        act_vocab.triggered.connect(self.vocabulary_requested.emit)

        menu.addSeparator()

        scale_menu = menu.addMenu("🔍 Масштаб персонажа")
        for label, val in [("75%", 0.75), ("100%", 1.0), ("135%", 1.35), ("175%", 1.75), ("225%", 2.25)]:
            act = QAction(label, scale_menu)
            act.setCheckable(True)
            act.setChecked(abs(self._settings.scale - val) < 0.08)
            act.triggered.connect(lambda _=False, v=val: self._set_scale_from_menu(v))
            scale_menu.addAction(act)

        act_char = menu.addAction("🎨 Редактор персонажа / Пикселизатор")
        act_char.triggered.connect(lambda: self.settings_requested.emit(0))

        act_settings = menu.addAction("⚙ Настройки")
        act_settings.triggered.connect(lambda: self.settings_requested.emit(1))

        menu.addSeparator()

        act_dnd = QAction("🎮 Игровой режим / DND", menu)
        act_dnd.setCheckable(True)
        act_dnd.setChecked(self._is_dnd)
        act_dnd.triggered.connect(self.dnd_toggled.emit)
        menu.addAction(act_dnd)

        act_hide = menu.addAction("👁 Скрыть персонажа")
        act_hide.triggered.connect(self.hide_requested.emit)

        act_quit = menu.addAction("✕ Выход")
        act_quit.triggered.connect(self.quit_requested.emit)

        menu.exec(self.mapToGlobal(pos))

    def _set_scale_from_menu(self, val: float) -> None:
        self._settings.scale = val
        self._update_geometry_for_scale()
        self.scale_changed.emit(val)
