"""Windows System Tray icon and quick menu controller."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon


class TrayController(QObject):
    """Manages the System Tray icon and quick-access actions."""

    explain_requested = Signal()
    ocr_requested = Signal()
    review_requested = Signal()
    vocabulary_requested = Signal()
    settings_requested = Signal(int)
    toggle_visibility_requested = Signal()
    dnd_toggled = Signal(bool)
    quit_requested = Signal()

    def __init__(self, icon: QIcon, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._tray = QSystemTrayIcon(icon, self)
        self._tray.setToolTip("PeekPixel — Экранный компаньон для английского")

        self._menu = QMenu()

        act_explain = self._menu.addAction("✨ Объяснить выделенный текст")
        act_explain.triggered.connect(self.explain_requested.emit)

        act_ocr = self._menu.addAction("📷 OCR области экрана")
        act_ocr.triggered.connect(self.ocr_requested.emit)

        self._menu.addSeparator()

        act_review = self._menu.addAction("🧠 Повторить слова")
        act_review.triggered.connect(self.review_requested.emit)

        act_vocab = self._menu.addAction("📖 Словарь")
        act_vocab.triggered.connect(self.vocabulary_requested.emit)

        act_settings = self._menu.addAction("⚙ Настройки и персонаж")
        act_settings.triggered.connect(lambda: self.settings_requested.emit(0))

        self._menu.addSeparator()

        self._act_dnd = QAction("🎮 Игровой режим / DND", self._menu)
        self._act_dnd.setCheckable(True)
        self._act_dnd.triggered.connect(self.dnd_toggled.emit)
        self._menu.addAction(self._act_dnd)

        self._act_hide = QAction("👁 Скрыть персонажа", self._menu)
        self._act_hide.triggered.connect(self.toggle_visibility_requested.emit)
        self._menu.addAction(self._act_hide)

        self._menu.addSeparator()

        act_quit = self._menu.addAction("✕ Выход")
        act_quit.triggered.connect(self.quit_requested.emit)

        self._tray.setContextMenu(self._menu)
        self._tray.activated.connect(self._on_activated)

    def show(self) -> None:
        if QSystemTrayIcon.isSystemTrayAvailable():
            self._tray.show()

    def hide(self) -> None:
        self._tray.hide()

    def update_state(self, *, hidden: bool, dnd: bool) -> None:
        self._act_hide.setText("👁 Показать персонажа" if hidden else "👁 Скрыть персонажа")
        self._act_dnd.blockSignals(True)
        self._act_dnd.setChecked(dnd)
        self._act_dnd.blockSignals(False)

    def notify(self, title: str, message: str) -> None:
        if self._tray.isVisible():
            self._tray.showMessage(
                title, message, QSystemTrayIcon.MessageIcon.Information, 3200
            )

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.toggle_visibility_requested.emit()
