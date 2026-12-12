"""Interactive Character Uploader & Built-In Pixelizer Studio widget."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from peekpixel.config import PixelizerSettings
from peekpixel.pixelizer import SpriteAnimation, list_presets, process_character_sprite
from peekpixel.ui.theme import pil_to_qpixmap

SUPPORTED_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}


class PixelPreviewCanvas(QFrame):
    """Checkerboard live nearest-neighbor animated sprite preview supporting file drop & color pick."""

    file_dropped = Signal(str)
    color_picked = Signal(int, int, int)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("Card")
        self.setMinimumSize(250, 250)
        self.setAcceptDrops(True)
        self._pixmaps: list[QPixmap] = []
        self._pil_frames: list[Image.Image] = []
        self._durations: list[int] = [300]
        self._idx = 0
        self._pick_mode = False
        self._last_draw_rect = QRect()

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._next_frame)

    def set_animation(self, anim: SpriteAnimation) -> None:
        self._pil_frames = anim.frames
        self._pixmaps = [pil_to_qpixmap(f) for f in anim.frames]
        self._durations = anim.durations_ms or [300]
        self._idx = 0
        self._schedule()
        self.update()

    def set_pick_mode(self, enabled: bool) -> None:
        self._pick_mode = enabled
        self.setCursor(
            Qt.CursorShape.CrossCursor if enabled else Qt.CursorShape.ArrowCursor
        )

    def _schedule(self) -> None:
        if len(self._pixmaps) <= 1:
            self._timer.stop()
            return
        self._timer.start(self._durations[self._idx % len(self._durations)])

    def _next_frame(self) -> None:
        if len(self._pixmaps) > 1:
            self._idx = (self._idx + 1) % len(self._pixmaps)
            self.update()
        self._schedule()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        super().paintEvent(event)
        painter = QPainter(self)
        inner = self.rect().adjusted(8, 8, -8, -8)

        # Draw crisp transparency checkerboard
        cell = 12
        c1 = QColor(34, 39, 58)
        c2 = QColor(44, 50, 74)
        painter.setPen(Qt.PenStyle.NoPen)
        for y in range(inner.top(), inner.bottom(), cell):
            for x in range(inner.left(), inner.right(), cell):
                alt = ((x - inner.left()) // cell + (y - inner.top()) // cell) % 2 == 0
                painter.setBrush(c1 if alt else c2)
                w = min(cell, inner.right() - x + 1)
                h = min(cell, inner.bottom() - y + 1)
                painter.drawRect(x, y, w, h)

        if not self._pixmaps:
            return

        pm = self._pixmaps[self._idx % len(self._pixmaps)]
        max_w = inner.width() - 24
        max_h = inner.height() - 24
        ratio = min(max_w / max(1, pm.width()), max_h / max(1, pm.height()))
        if ratio >= 2.0:
            ratio = float(int(ratio))
        dw = max(16, int(round(pm.width() * ratio)))
        dh = max(16, int(round(pm.height() * ratio)))
        dx = inner.center().x() - dw // 2
        dy = inner.center().y() - dh // 2
        self._last_draw_rect = QRect(dx, dy, dw, dh)

        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        painter.drawPixmap(self._last_draw_rect, pm)

        if self._pick_mode:
            painter.setPen(QPen(QColor("#FBBF24"), 2, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(inner.adjusted(1, 1, -1, -1))

    def mousePressEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if (
            self._pick_mode
            and event.button() == Qt.MouseButton.LeftButton
            and self._pil_frames
            and self._last_draw_rect.contains(event.position().toPoint())
        ):
            pt: QPoint = event.position().toPoint()
            frame = self._pil_frames[self._idx % len(self._pil_frames)]
            rel_x = (pt.x() - self._last_draw_rect.left()) / max(1, self._last_draw_rect.width())
            rel_y = (pt.y() - self._last_draw_rect.top()) / max(1, self._last_draw_rect.height())
            px = max(0, min(frame.width - 1, int(rel_x * frame.width)))
            py = max(0, min(frame.height - 1, int(rel_y * frame.height)))
            r, g, b, _ = frame.convert("RGBA").getpixel((px, py))
            self.color_picked.emit(int(r), int(g), int(b))
            self.set_pick_mode(False)
            return
        super().mousePressEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # type: ignore[override]
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if Path(url.toLocalFile()).suffix.lower() in SUPPORTED_EXTS:
                    event.acceptProposedAction()
                    return

    def dropEvent(self, event: QDropEvent) -> None:  # type: ignore[override]
        for url in event.mimeData().urls():
            path = Path(url.toLocalFile())
            if path.suffix.lower() in SUPPORTED_EXTS:
                self.file_dropped.emit(str(path))
                event.acceptProposedAction()
                return


class PixelizerStudioWidget(QWidget):
    """Complete Character Studio: upload, pixelize, quantize, remove bg, slice sprite sheets."""

    character_applied = Signal(object, object)  # PixelizerSettings, SpriteAnimation

    def __init__(self, settings: PixelizerSettings, sprites_dir: Path) -> None:
        super().__init__()
        self._settings = settings.model_copy(deep=True)
        self._sprites_dir = sprites_dir
        self._current_anim: SpriteAnimation | None = None
        self._loading_ui = False

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(70)
        self._debounce.timeout.connect(self._reprocess_preview)

        self._build_ui()
        self._sync_ui_from_settings()
        self._reprocess_preview()

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(14)

        # --- Left column: Live Preview + Source selection ---
        left = QVBoxLayout()
        left.setSpacing(10)

        self._canvas = PixelPreviewCanvas()
        self._canvas.file_dropped.connect(self._import_image_file)
        self._canvas.color_picked.connect(self._on_color_picked_from_canvas)
        left.addWidget(self._canvas, 1)

        self._info_lbl = QLabel("Предпросмотр спрайта")
        self._info_lbl.setObjectName("Muted")
        self._info_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        left.addWidget(self._info_lbl)

        hint_lbl = QLabel("Перетащите PNG / JPG / WebP / GIF прямо на область превью")
        hint_lbl.setObjectName("Muted")
        hint_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint_lbl.setWordWrap(True)
        left.addWidget(hint_lbl)

        upload_row = QHBoxLayout()
        btn_upload = QPushButton("📁 Загрузить картинку")
        btn_upload.setObjectName("Primary")
        btn_upload.clicked.connect(self._browse_image)
        upload_row.addWidget(btn_upload, 1)
        left.addLayout(upload_row)

        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel("Встроенный:"))
        self._cmb_preset = QComboBox()
        for pid, title in list_presets():
            self._cmb_preset.addItem(title, pid)
        self._cmb_preset.currentIndexChanged.connect(self._on_preset_selected)
        preset_row.addWidget(self._cmb_preset, 1)

        btn_use_preset = QPushButton("Сбросить на пресет")
        btn_use_preset.clicked.connect(self._reset_to_preset)
        preset_row.addWidget(btn_use_preset)
        left.addLayout(preset_row)

        root.addLayout(left, 5)

        # --- Right column: Scrollable Pixelizer Controls ---
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        controls_container = QWidget()
        ctrl_lay = QVBoxLayout(controls_container)
        ctrl_lay.setContentsMargins(2, 0, 10, 0)
        ctrl_lay.setSpacing(10)

        # Group 1: Pixelizer Mode & Grid
        grp_pix = QGroupBox("Пикселизатор")
        f_pix = QFormLayout(grp_pix)
        f_pix.setSpacing(8)

        self._chk_raw = QCheckBox("Готовый пиксель-арт (без искажений, 1:1)")
        self._chk_raw.toggled.connect(self._on_control_changed)
        f_pix.addRow(self._chk_raw)

        res_row = QHBoxLayout()
        self._sld_res = QSlider(Qt.Orientation.Horizontal)
        self._sld_res.setRange(16, 128)
        self._sld_res.valueChanged.connect(self._on_control_changed)
        self._lbl_res = QLabel("36 px")
        self._lbl_res.setFixedWidth(48)
        res_row.addWidget(self._sld_res, 1)
        res_row.addWidget(self._lbl_res)
        f_pix.addRow("Разрешение сетки:", res_row)

        self._chk_quant = QCheckBox("Квантование палитры")
        self._chk_quant.toggled.connect(self._on_control_changed)
        f_pix.addRow(self._chk_quant)

        self._cmb_palette = QComboBox()
        for key, label in [
            ("adaptive", "Адаптивная (авто)"),
            ("pico8", "PICO-8 (16 цветов)"),
            ("sweetie16", "Sweetie-16"),
            ("endesga32", "Endesga-32"),
            ("pastel16", "Pastel-16"),
            ("gameboy", "GameBoy (4 цвета)"),
        ]:
            self._cmb_palette.addItem(label, key)
        self._cmb_palette.currentIndexChanged.connect(self._on_control_changed)
        f_pix.addRow("Палитра:", self._cmb_palette)

        col_row = QHBoxLayout()
        self._sld_colors = QSlider(Qt.Orientation.Horizontal)
        self._sld_colors.setRange(4, 64)
        self._sld_colors.valueChanged.connect(self._on_control_changed)
        self._lbl_colors = QLabel("16")
        self._lbl_colors.setFixedWidth(36)
        col_row.addWidget(self._sld_colors, 1)
        col_row.addWidget(self._lbl_colors)
        f_pix.addRow("Кол-во цветов:", col_row)

        self._cmb_dither = QComboBox()
        for key, label in [
            ("none", "Нет (чистые цвета)"),
            ("bayer", "Упорядоченный (Bayer 4×4)"),
            ("floyd", "Floyd-Steinberg"),
        ]:
            self._cmb_dither.addItem(label, key)
        self._cmb_dither.currentIndexChanged.connect(self._on_control_changed)
        f_pix.addRow("Дизеринг:", self._cmb_dither)

        ctrl_lay.addWidget(grp_pix)

        # Group 2: Background Removal & Outline
        grp_bg = QGroupBox("Удаление фона и контур")
        f_bg = QFormLayout(grp_bg)
        f_bg.setSpacing(8)

        self._chk_rmbg = QCheckBox("Удалять фон автоматически")
        self._chk_rmbg.toggled.connect(self._on_control_changed)
        f_bg.addRow(self._chk_rmbg)

        self._cmb_bg_mode = QComboBox()
        self._cmb_bg_mode.addItem("Авто-заливка от краёв", "auto_corners")
        self._cmb_bg_mode.addItem("Ключевой цвет (Chroma Key)", "chroma_key")
        self._cmb_bg_mode.currentIndexChanged.connect(self._on_control_changed)
        f_bg.addRow("Способ:", self._cmb_bg_mode)

        chroma_row = QHBoxLayout()
        self._btn_bg_color = QPushButton("Цвет фона")
        self._btn_bg_color.clicked.connect(self._choose_bg_color)
        self._btn_eyedropper = QPushButton("🎯 Пипетка")
        self._btn_eyedropper.setToolTip("Нажмите и кликните на цвет фона в превью слева")
        self._btn_eyedropper.clicked.connect(lambda: self._canvas.set_pick_mode(True))
        chroma_row.addWidget(self._btn_bg_color)
        chroma_row.addWidget(self._btn_eyedropper)
        f_bg.addRow("Ключевой цвет:", chroma_row)

        tol_row = QHBoxLayout()
        self._sld_tol = QSlider(Qt.Orientation.Horizontal)
        self._sld_tol.setRange(0, 140)
        self._sld_tol.valueChanged.connect(self._on_control_changed)
        self._lbl_tol = QLabel("38")
        self._lbl_tol.setFixedWidth(36)
        tol_row.addWidget(self._sld_tol, 1)
        tol_row.addWidget(self._lbl_tol)
        f_bg.addRow("Допуск цвета:", tol_row)

        self._cmb_outline = QComboBox()
        self._cmb_outline.addItem("Без контура", "none")
        self._cmb_outline.addItem("Тёмный пиксельный контур (1px)", "dark")
        self._cmb_outline.addItem("Светлый пиксельный контур (1px)", "light")
        self._cmb_outline.currentIndexChanged.connect(self._on_control_changed)
        f_bg.addRow("Обводка спрайта:", self._cmb_outline)

        self._chk_crop = QCheckBox("Обрезать прозрачные поля")
        self._chk_crop.toggled.connect(self._on_control_changed)
        f_bg.addRow(self._chk_crop)

        ctrl_lay.addWidget(grp_bg)

        # Group 3: Sprite Sheet / Animation
        grp_sheet = QGroupBox("Спрайт-лист и анимация")
        f_sheet = QFormLayout(grp_sheet)
        f_sheet.setSpacing(8)

        self._chk_sheet = QCheckBox("Нарезать изображение как спрайт-лист")
        self._chk_sheet.toggled.connect(self._on_control_changed)
        f_sheet.addRow(self._chk_sheet)

        grid_row = QHBoxLayout()
        self._spn_cols = QSpinBox()
        self._spn_cols.setRange(1, 32)
        self._spn_cols.valueChanged.connect(self._on_control_changed)
        self._spn_rows = QSpinBox()
        self._spn_rows.setRange(1, 32)
        self._spn_rows.valueChanged.connect(self._on_control_changed)
        grid_row.addWidget(QLabel("Колонки:"))
        grid_row.addWidget(self._spn_cols)
        grid_row.addWidget(QLabel("Строки:"))
        grid_row.addWidget(self._spn_rows)
        f_sheet.addRow("Сетка:", grid_row)

        anim_row = QHBoxLayout()
        self._spn_max_frames = QSpinBox()
        self._spn_max_frames.setRange(0, 256)
        self._spn_max_frames.setSpecialValueText("Все")
        self._spn_max_frames.valueChanged.connect(self._on_control_changed)
        self._spn_fps = QDoubleSpinBox()
        self._spn_fps.setRange(1.0, 24.0)
        self._spn_fps.setSingleStep(1.0)
        self._spn_fps.valueChanged.connect(self._on_control_changed)
        anim_row.addWidget(QLabel("Макс. кадров:"))
        anim_row.addWidget(self._spn_max_frames)
        anim_row.addWidget(QLabel("FPS:"))
        anim_row.addWidget(self._spn_fps)
        f_sheet.addRow("Кадры:", anim_row)

        ctrl_lay.addWidget(grp_sheet)
        ctrl_lay.addStretch(1)

        scroll.setWidget(controls_container)
        right = QVBoxLayout()
        right.setSpacing(8)
        right.addWidget(scroll, 1)

        apply_btn = QPushButton("✓ Применить персонажа на рабочий стол")
        apply_btn.setObjectName("Primary")
        apply_btn.clicked.connect(self._apply_character)
        right.addWidget(apply_btn)

        root.addLayout(right, 7)

    def _sync_ui_from_settings(self) -> None:
        self._loading_ui = True
        s = self._settings
        idx = self._cmb_preset.findData(s.preset_id)
        if idx >= 0:
            self._cmb_preset.setCurrentIndex(idx)

        self._chk_raw.setChecked(s.raw_pixel_art)
        self._sld_res.setValue(s.target_resolution)
        self._lbl_res.setText(f"{s.target_resolution} px")
        self._chk_quant.setChecked(s.quantize_enabled)
        p_idx = self._cmb_palette.findData(s.palette_preset)
        if p_idx >= 0:
            self._cmb_palette.setCurrentIndex(p_idx)
        self._sld_colors.setValue(s.palette_colors)
        self._lbl_colors.setText(str(s.palette_colors))
        d_idx = self._cmb_dither.findData(s.dithering)
        if d_idx >= 0:
            self._cmb_dither.setCurrentIndex(d_idx)

        self._chk_rmbg.setChecked(s.remove_bg)
        bg_idx = self._cmb_bg_mode.findData(s.bg_mode)
        if bg_idx >= 0:
            self._cmb_bg_mode.setCurrentIndex(bg_idx)
        self._sld_tol.setValue(s.bg_tolerance)
        self._lbl_tol.setText(str(s.bg_tolerance))
        self._update_bg_color_swatch()

        o_idx = self._cmb_outline.findData(s.outline_mode)
        if o_idx >= 0:
            self._cmb_outline.setCurrentIndex(o_idx)
        self._chk_crop.setChecked(s.auto_crop)

        self._chk_sheet.setChecked(s.is_spritesheet)
        self._spn_cols.setValue(s.sheet_cols)
        self._spn_rows.setValue(s.sheet_rows)
        self._spn_max_frames.setValue(s.sheet_max_frames)
        self._spn_fps.setValue(s.animation_fps)

        self._loading_ui = False
        self._update_enabled_states()

    def _read_settings_from_ui(self) -> PixelizerSettings:
        self._settings.preset_id = str(self._cmb_preset.currentData() or "cat_wizard")
        self._settings.raw_pixel_art = self._chk_raw.isChecked()
        self._settings.target_resolution = self._sld_res.value()
        self._settings.quantize_enabled = self._chk_quant.isChecked()
        self._settings.palette_preset = self._cmb_palette.currentData() or "adaptive"
        self._settings.palette_colors = self._sld_colors.value()
        self._settings.dithering = self._cmb_dither.currentData() or "none"
        self._settings.remove_bg = self._chk_rmbg.isChecked()
        self._settings.bg_mode = self._cmb_bg_mode.currentData() or "auto_corners"
        self._settings.bg_tolerance = self._sld_tol.value()
        self._settings.outline_mode = self._cmb_outline.currentData() or "dark"
        self._settings.auto_crop = self._chk_crop.isChecked()
        self._settings.is_spritesheet = self._chk_sheet.isChecked()
        self._settings.sheet_cols = self._spn_cols.value()
        self._settings.sheet_rows = self._spn_rows.value()
        self._settings.sheet_max_frames = self._spn_max_frames.value()
        self._settings.animation_fps = float(self._spn_fps.value())
        return self._settings

    def _update_enabled_states(self) -> None:
        has_custom = bool(self._settings.source_path and Path(self._settings.source_path).exists())
        raw = self._chk_raw.isChecked()
        quant = self._chk_quant.isChecked() and not raw
        adaptive = (self._cmb_palette.currentData() == "adaptive")
        rmbg = self._chk_rmbg.isChecked()
        chroma = (self._cmb_bg_mode.currentData() == "chroma_key")
        sheet = self._chk_sheet.isChecked()

        self._chk_raw.setEnabled(has_custom)
        self._sld_res.setEnabled(has_custom and not raw)
        self._chk_quant.setEnabled(has_custom and not raw)
        self._cmb_palette.setEnabled(has_custom and quant)
        self._sld_colors.setEnabled(has_custom and quant and adaptive)
        self._cmb_dither.setEnabled(has_custom and quant)

        self._chk_rmbg.setEnabled(has_custom)
        self._cmb_bg_mode.setEnabled(has_custom and rmbg)
        self._btn_bg_color.setEnabled(has_custom and rmbg and chroma)
        self._btn_eyedropper.setEnabled(has_custom and rmbg and chroma)
        self._sld_tol.setEnabled(has_custom and rmbg)
        self._cmb_outline.setEnabled(has_custom)
        self._chk_crop.setEnabled(has_custom)

        self._chk_sheet.setEnabled(has_custom)
        self._spn_cols.setEnabled(has_custom and sheet)
        self._spn_rows.setEnabled(has_custom and sheet)
        self._spn_max_frames.setEnabled(has_custom and sheet)
        self._spn_fps.setEnabled(has_custom and sheet)

    def _update_bg_color_swatch(self) -> None:
        r, g, b = (self._settings.bg_color + [255, 255, 255])[:3]
        lum = 0.299 * r + 0.587 * g + 0.114 * b
        fg = "#0F172A" if lum > 140 else "#F8FAFC"
        self._btn_bg_color.setStyleSheet(
            f"background-color: rgb({r},{g},{b}); color: {fg}; border-radius: 6px; padding: 5px 10px;"
        )

    def _on_control_changed(self) -> None:
        if self._loading_ui:
            return
        self._lbl_res.setText(f"{self._sld_res.value()} px")
        self._lbl_colors.setText(str(self._sld_colors.value()))
        self._lbl_tol.setText(str(self._sld_tol.value()))
        self._read_settings_from_ui()
        self._update_enabled_states()
        self._debounce.start()

    def _on_preset_selected(self) -> None:
        if self._loading_ui:
            return
        self._settings.preset_id = str(self._cmb_preset.currentData() or "cat_wizard")
        if not self._settings.source_path:
            self._debounce.start()

    def _reset_to_preset(self) -> None:
        self._settings.source_path = ""
        self._settings.preset_id = str(self._cmb_preset.currentData() or "cat_wizard")
        self._update_enabled_states()
        self._reprocess_preview()

    def _browse_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Выберите изображение персонажа или спрайт-лист",
            "",
            "Изображения (*.png *.jpg *.jpeg *.webp *.gif *.bmp);;Все файлы (*.*)",
        )
        if path:
            self._import_image_file(path)

    def _import_image_file(self, src_path: str) -> None:
        src = Path(src_path)
        if not src.exists():
            return
        self._sprites_dir.mkdir(parents=True, exist_ok=True)
        dest_name = f"custom_{int(time.time())}{src.suffix.lower()}"
        dest = self._sprites_dir / dest_name
        shutil.copy2(src, dest)
        self._settings.source_path = str(dest)
        self._update_enabled_states()
        self._reprocess_preview()

    def _choose_bg_color(self) -> None:
        r, g, b = (self._settings.bg_color + [255, 255, 255])[:3]
        col = QColorDialog.getColor(QColor(r, g, b), self, "Выберите цвет фона")
        if col.isValid():
            self._settings.bg_color = [col.red(), col.green(), col.blue()]
            self._update_bg_color_swatch()
            self._debounce.start()

    def _on_color_picked_from_canvas(self, r: int, g: int, b: int) -> None:
        self._settings.bg_color = [r, g, b]
        self._cmb_bg_mode.setCurrentIndex(self._cmb_bg_mode.findData("chroma_key"))
        self._update_bg_color_swatch()
        self._debounce.start()

    def _reprocess_preview(self) -> None:
        try:
            anim = process_character_sprite(self._settings)
            self._current_anim = anim
            self._canvas.set_animation(anim)
            self._info_lbl.setText(
                f"{anim.pixel_width} × {anim.pixel_height} px  •  "
                f"{len(anim.frames)} кадр(ов)  •  {anim.source_label}"
            )
        except Exception as exc:
            self._info_lbl.setText(f"Ошибка обработки: {exc}")

    def _apply_character(self) -> None:
        self._read_settings_from_ui()
        anim = process_character_sprite(self._settings)
        self._current_anim = anim
        self._canvas.set_animation(anim)
        self.character_applied.emit(self._settings.model_copy(deep=True), anim)

    def current_settings(self) -> PixelizerSettings:
        return self._read_settings_from_ui().model_copy(deep=True)
