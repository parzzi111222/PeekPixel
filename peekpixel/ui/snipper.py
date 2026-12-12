"""On-demand multi-monitor screen region snipper for local OCR capture."""

from __future__ import annotations

from PIL import Image, ImageGrab
from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QKeyEvent, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget

from peekpixel.ui.theme import pil_to_qpixmap


class RegionSnipper(QWidget):
    """Fullscreen transparent crosshair selector capturing a user-chosen screen region."""

    region_captured = Signal(object)  # PIL.Image
    cancelled = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._screenshot: Image.Image | None = None
        self._pixmap = None
        self._virtual_rect = QRect()
        self._start_pt: QPoint | None = None
        self._end_pt: QPoint | None = None
        self._selecting = False

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)

    def start_capture(self) -> None:
        """Take a single on-demand snapshot and open the region selection overlay."""
        screens = QApplication.screens()
        if not screens:
            self.cancelled.emit()
            return

        vrect = QRect()
        for scr in screens:
            vrect = vrect.united(scr.geometry())
        self._virtual_rect = vrect

        try:
            self._screenshot = ImageGrab.grab(all_screens=True)
        except Exception:
            self._screenshot = ImageGrab.grab()

        self._pixmap = pil_to_qpixmap(self._screenshot)
        self._start_pt = None
        self._end_pt = None
        self._selecting = False

        self.setGeometry(vrect)
        self.show()
        self.raise_()
        self.activateWindow()

    def _current_selection(self) -> QRect:
        if self._start_pt is None or self._end_pt is None:
            return QRect()
        return QRect(self._start_pt, self._end_pt).normalized()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        if self._pixmap is not None:
            painter.drawPixmap(self.rect(), self._pixmap)

        # Dim background
        painter.fillRect(self.rect(), QColor(10, 12, 22, 130))

        # Helper banner at top center
        banner_w, banner_h = 370, 34
        banner = QRect((self.width() - banner_w) // 2, 18, banner_w, banner_h)
        painter.setPen(QPen(QColor("#818CF8"), 1.2))
        painter.setBrush(QColor(22, 25, 38, 235))
        painter.drawRoundedRect(banner, 10, 10)
        painter.setPen(QColor("#F1F5F9"))
        painter.setFont(QFont("Segoe UI", 10, QFont.Weight.DemiBold))
        painter.drawText(
            banner,
            Qt.AlignmentFlag.AlignCenter,
            "Выделите текст для OCR  •  Esc — отмена",
        )

        sel = self._current_selection()
        if sel.width() > 3 and sel.height() > 3 and self._pixmap is not None:
            # Show crisp bright cutout inside selection
            sx = self._pixmap.width() / max(1, self.width())
            sy = self._pixmap.height() / max(1, self.height())
            src_rect = QRect(
                int(sel.left() * sx),
                int(sel.top() * sy),
                int(sel.width() * sx),
                int(sel.height() * sy),
            )
            painter.drawPixmap(sel, self._pixmap, src_rect)

            painter.setPen(QPen(QColor("#818CF8"), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(sel)

            # Dimension badge
            badge_txt = f"{sel.width()} × {sel.height()} px"
            badge_rect = QRect(sel.left(), max(4, sel.top() - 24), 96, 20)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(22, 25, 38, 220))
            painter.drawRoundedRect(badge_rect, 5, 5)
            painter.setPen(QColor("#E2E8F0"))
            painter.setFont(QFont("Consolas", 9))
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_txt)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self._selecting = True
            self._start_pt = event.position().toPoint()
            self._end_pt = self._start_pt
            self.update()
        elif event.button() == Qt.MouseButton.RightButton:
            self.hide()
            self.cancelled.emit()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if self._selecting:
            self._end_pt = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton and self._selecting:
            self._selecting = False
            self._end_pt = event.position().toPoint()
            sel = self._current_selection()
            self.hide()

            if sel.width() < 8 or sel.height() < 8 or self._screenshot is None:
                self.cancelled.emit()
                return

            # Map widget coords cleanly to physical screenshot pixels (handles Windows DPI scaling!)
            sx = self._screenshot.width / max(1, self.width())
            sy = self._screenshot.height / max(1, self.height())
            box = (
                max(0, int(round(sel.left() * sx))),
                max(0, int(round(sel.top() * sy))),
                min(self._screenshot.width, int(round(sel.right() * sx))),
                min(self._screenshot.height, int(round(sel.bottom() * sy))),
            )
            cropped = self._screenshot.crop(box)
            self.region_captured.emit(cropped)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            self.cancelled.emit()
            return
        super().keyPressEvent(event)
