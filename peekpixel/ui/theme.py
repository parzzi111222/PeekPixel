"""Modern minimalist dark/light QSS design system and zero-bloat icon/image helpers."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QImage, QPixmap


def pil_to_qpixmap(img) -> QPixmap:
    """Convert a PIL RGBA image to QPixmap losslessly (no top-level PIL import)."""
    rgba = img.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimg = QImage(
        data,
        rgba.width,
        rgba.height,
        rgba.width * 4,
        QImage.Format.Format_RGBA8888,
    )
    return QPixmap.fromImage(qimg.copy())


def _find_bundled_icon_file() -> Path | None:
    bases: list[Path] = []
    if getattr(sys, "_MEIPASS", None):
        bases.append(Path(sys._MEIPASS) / "assets")  # type: ignore[attr-defined]
    bases.append(Path(__file__).resolve().parents[2] / "assets")
    names = ("peekpixel.icns", "peekpixel.ico", "peekpixel.png") if sys.platform == "darwin" else ("peekpixel.ico", "peekpixel.png")
    for base in bases:
        for name in names:
            p = base / name
            if p.is_file():
                return p
    return None


def build_app_icon(preset_id: str = "cat_wizard") -> QIcon:
    """Load the high-contrast bundled icon without importing Pillow/numpy."""
    icon_file = _find_bundled_icon_file()
    if icon_file is not None:
        icon = QIcon(str(icon_file))
        if not icon.isNull():
            return icon

    # Rare fallback when running without assets/
    from peekpixel.pixelizer import build_preset_animation

    anim = build_preset_animation(preset_id)
    base_pm = pil_to_qpixmap(anim.frames[0])
    icon = QIcon()
    for sz in (16, 24, 32, 48, 64, 128):
        scaled = base_pm.scaled(
            sz,
            sz,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.FastTransformation,
        )
        icon.addPixmap(scaled)
    return icon


def get_theme_palette(theme: str = "dark") -> dict[str, str]:
    if theme == "light":
        return {
            "bg": "#F8FAFC",
            "surface": "#FFFFFF",
            "surface_alt": "#F1F5F9",
            "surface_hover": "#E2E8F0",
            "border": "#CBD5E1",
            "border_subtle": "#E2E8F0",
            "text": "#0F172A",
            "text_muted": "#475569",
            "text_dim": "#64748B",
            "accent": "#6366F1",
            "accent_hover": "#4F46E5",
            "accent_soft": "rgba(99, 102, 241, 0.12)",
            "mint": "#10B981",
            "mint_soft": "rgba(16, 185, 129, 0.14)",
            "amber": "#D97706",
            "amber_soft": "rgba(217, 119, 6, 0.14)",
            "danger": "#EF4444",
            "danger_soft": "rgba(239, 68, 68, 0.12)",
            "bubble_bg": "rgba(255, 255, 255, 248)",
            "bubble_border": "#CBD5E1",
        }
    return {
        "bg": "#0F111A",
        "surface": "#161926",
        "surface_alt": "#1D2234",
        "surface_hover": "#252B42",
        "border": "#2B324D",
        "border_subtle": "#22283E",
        "text": "#F1F5F9",
        "text_muted": "#A3B1CC",
        "text_dim": "#6E7C99",
        "accent": "#818CF8",
        "accent_hover": "#6366F1",
        "accent_soft": "rgba(129, 140, 248, 0.16)",
        "mint": "#34D399",
        "mint_soft": "rgba(52, 211, 153, 0.14)",
        "amber": "#FBBF24",
        "amber_soft": "rgba(251, 191, 36, 0.15)",
        "danger": "#F87171",
        "danger_soft": "rgba(248, 113, 113, 0.15)",
        "bubble_bg": "rgba(22, 25, 38, 246)",
        "bubble_border": "#333C5E",
    }


def build_stylesheet(theme: str = "dark") -> str:
    p = get_theme_palette(theme)
    font_family = (
        '"SF Pro Text", "Helvetica Neue", sans-serif'
        if sys.platform == "darwin"
        else '"Segoe UI", "Inter", sans-serif'
    )
    return f"""
QWidget {{
    font-family: {font_family};
    font-size: 13px;
    color: {p['text']};
}}
QMainWindow, QDialog {{
    background-color: {p['bg']};
}}
QScrollArea {{
    background-color: transparent;
    border: none;
}}
QScrollArea > QWidget > QWidget {{
    background-color: transparent;
}}
QSplitter::handle {{
    background-color: {p['border_subtle']};
    width: 3px;
    margin: 4px 2px;
    border-radius: 1px;
}}
QSplitter::handle:hover {{
    background-color: {p['accent']};
}}
QFrame#Card, QGroupBox {{
    background-color: {p['surface']};
    border: 1px solid {p['border_subtle']};
    border-radius: 12px;
}}
QGroupBox {{
    margin-top: 14px;
    padding: 16px 14px 12px 14px;
    font-weight: 600;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    top: 2px;
    padding: 0 6px;
    background-color: {p['bg']};
    color: {p['text_muted']};
}}
QLabel#Title {{
    font-size: 19px;
    font-weight: 700;
    color: {p['text']};
}}
QLabel#Subtitle {{
    font-size: 12px;
    color: {p['text_muted']};
}}
QLabel#SectionTitle {{
    font-size: 14px;
    font-weight: 600;
    color: {p['text']};
}}
QLabel#Muted {{
    color: {p['text_muted']};
    font-size: 12px;
}}
QPushButton {{
    background-color: {p['surface_alt']};
    color: {p['text']};
    border: 1px solid {p['border']};
    border-radius: 8px;
    padding: 7px 14px;
    font-weight: 500;
}}
QPushButton:hover {{
    background-color: {p['surface_hover']};
    border-color: {p['accent']};
}}
QPushButton:pressed {{
    background-color: {p['accent_soft']};
}}
QPushButton:disabled {{
    opacity: 0.45;
    color: {p['text_dim']};
}}
QPushButton#Primary {{
    background-color: {p['accent']};
    color: #FFFFFF;
    border: 1px solid {p['accent']};
    font-weight: 600;
}}
QPushButton#Primary:hover {{
    background-color: {p['accent_hover']};
    border-color: {p['accent_hover']};
}}
QPushButton#Danger {{
    background-color: {p['danger_soft']};
    color: {p['danger']};
    border: 1px solid {p['danger']};
}}
QPushButton#Danger:hover {{
    background-color: {p['danger']};
    color: #FFFFFF;
}}
QPushButton#Ghost {{
    background-color: transparent;
    border: 1px solid transparent;
    color: {p['text_muted']};
    padding: 4px 8px;
}}
QPushButton#Ghost:hover {{
    background-color: {p['surface_hover']};
    color: {p['text']};
}}
QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background-color: {p['surface_alt']};
    color: {p['text']};
    border: 1px solid {p['border']};
    border-radius: 8px;
    padding: 6px 10px;
    selection-background-color: {p['accent']};
}}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus {{
    border: 1px solid {p['accent']};
}}
QComboBox::drop-down {{
    border: none;
    width: 24px;
}}
QComboBox QAbstractItemView {{
    background-color: {p['surface']};
    color: {p['text']};
    border: 1px solid {p['border']};
    selection-background-color: {p['accent_soft']};
    selection-color: {p['text']};
}}
QTabWidget::pane {{
    border: 1px solid {p['border_subtle']};
    background-color: {p['bg']};
    border-radius: 10px;
    top: -1px;
}}
QTabBar::tab {{
    background-color: transparent;
    color: {p['text_muted']};
    padding: 9px 16px;
    margin-right: 4px;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    font-weight: 500;
}}
QTabBar::tab:selected {{
    background-color: {p['surface']};
    color: {p['text']};
    border: 1px solid {p['border_subtle']};
    border-bottom: 2px solid {p['accent']};
    font-weight: 600;
}}
QTabBar::tab:hover:!selected {{
    background-color: {p['surface_alt']};
    color: {p['text']};
}}
QSlider::groove:horizontal {{
    border: none;
    height: 6px;
    background: {p['surface_hover']};
    border-radius: 3px;
}}
QSlider::handle:horizontal {{
    background: {p['accent']};
    border: 2px solid {p['surface']};
    width: 16px;
    height: 16px;
    margin: -6px 0;
    border-radius: 9px;
}}
QSlider::sub-page:horizontal {{
    background: {p['accent']};
    border-radius: 3px;
}}
QCheckBox {{
    spacing: 8px;
}}
QCheckBox::indicator {{
    width: 18px;
    height: 18px;
    border-radius: 5px;
    border: 1px solid {p['border']};
    background-color: {p['surface_alt']};
}}
QCheckBox::indicator:checked {{
    background-color: {p['accent']};
    border-color: {p['accent']};
}}
QTableWidget, QListWidget {{
    background-color: {p['surface']};
    alternate-background-color: {p['surface_alt']};
    border: 1px solid {p['border_subtle']};
    border-radius: 10px;
    gridline-color: {p['border_subtle']};
    outline: none;
}}
QTableWidget::item {{
    padding: 6px 8px;
}}
QTableWidget::item:selected, QListWidget::item:selected {{
    background-color: {p['accent_soft']};
    color: {p['text']};
}}
QHeaderView::section {{
    background-color: {p['surface_alt']};
    color: {p['text_muted']};
    border: none;
    border-bottom: 1px solid {p['border']};
    padding: 8px 10px;
    font-weight: 600;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {p['border']};
    border-radius: 4px;
    min-height: 24px;
}}
QScrollBar::handle:vertical:hover {{
    background: {p['accent']};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QMenu {{
    background-color: {p['surface']};
    border: 1px solid {p['border']};
    border-radius: 10px;
    padding: 6px;
}}
QMenu::item {{
    padding: 7px 18px;
    border-radius: 6px;
}}
QMenu::item:selected {{
    background-color: {p['accent_soft']};
    color: {p['text']};
}}
QMenu::separator {{
    height: 1px;
    background: {p['border_subtle']};
    margin: 4px 8px;
}}
"""
