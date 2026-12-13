"""On-demand multi-monitor screen region snipper for local OCR (frees screenshot RAM immediately)."""

from __future__ import annotations

from PySide6.QtCore import QBuffer, QIODevice, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QKeyEvent, QMouseEvent, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from peekpixel.platform_utils import IS_WINDOWS


def _qpixmap_to_pil(pixmap: QPixmap):
    """Convert only the cropped small QPixmap snippet to PIL Image lazily."""
    import io
    from PIL import Image

    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    pixmap.save(buf, "PNG")
    data = bytes(buf.data())
    buf.close()
    return Image.open(io.BytesIO(data)).convert("RGB")


class RegionSnipper(QWidget):
    """Fullscreen transparent crosshair selector capturing a user-chosen screen region."""

    region_captured = Signal(object)  # PIL.Image
    cancelled = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._pixmap: QPixmap | None = None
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

        # On Windows use Pillow ImageGrab(all_screens=True) for crisp multi-DPI; on macOS use Qt native grabWindow
        if IS_WINDOWS:
            try:
                from PIL import ImageGrab
                from peekpixel.ui.theme import pil_to_qpixmap

                shot = ImageGrab.grab(all_screens=True)
                self._pixmap = pil_to_qpixmap(shot)
                del shot
            except Exception:
                self._pixmap = QApplication.primaryScreen().grabWindow(0)
        else:
            primary = QApplication.primaryScreen()
            if primary:
                vrect = primary.geometry()
                self._pixmap = primary.grabWindow(0)
            else:
                self.cancelled.emit()
                return

        self._start_pt = None
        self._end_pt = None
        self._selecting = False

        self.setGeometry(vrect)
        self.show()
        self.raise_()
        self.activateWindow()

    def _release_buffers(self) -> None:
        """Immediately release large fullscreen pixmap from RAM."""
        self._pixmap = None

    def _current_selection(self) -> QRect:
        if self._start_pt is None or self._end_pt is None:
            return QRect()
        return QRect(self._start_pt, self._end_pt).normalized()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        if self._pixmap is not None:
            painter.drawPixmap(self.rect(), self._pixmap)

        painter.fillRect(self.rect(), QColor(10, 12, 22, 130))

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
            self._release_buffers()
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

            if sel.width() < 8 or sel.height() < 8 or self._pixmap is None:
                self._release_buffers()
                self.cancelled.emit()
                return

            sx = self._pixmap.width() / max(1, self.width())
            sy = self._pixmap.height() / max(1, self.height())
            crop_rect = QRect(
                max(0, int(round(sel.left() * sx))),
                max(0, int(round(sel.top() * sy))),
                max(1, int(round(sel.width() * sx))),
                max(1, int(round(sel.height() * sy))),
            )
            cropped_pm = self._pixmap.copy(crop_rect)
            self._release_buffers()
            pil_img = _qpixmap_to_pil(cropped_pm)
            del cropped_pm
            self.region_captured.emit(pil_img)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            self._release_buffers()
            self.cancelled.emit()
            return
        super().keyPressEvent(event)
