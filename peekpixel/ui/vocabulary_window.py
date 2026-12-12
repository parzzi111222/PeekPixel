"""Dedicated Vocabulary & Spaced Repetition manager window."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from peekpixel.database import VocabEntry, VocabularyDB

STATUS_LABELS = {
    "new": "Новое",
    "learning": "Изучается",
    "review": "Повторение",
    "mastered": "Выучено",
}


def _format_due(iso_str: str) -> str:
    if not iso_str:
        return "Сейчас"
    try:
        dt = datetime.fromisoformat(iso_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        diff = dt - now
        secs = diff.total_seconds()
        if secs <= 0:
            return "Пора повторить"
        if secs < 3600:
            return f"через {max(1, int(secs // 60))} мин"
        if secs < 86400:
            return f"через {int(secs // 3600)} ч"
        return f"через {int(secs // 86400)} дн"
    except Exception:
        return iso_str[:10]


class VocabularyWindow(QDialog):
    """Browse, search, edit, export, and review saved English vocabulary."""

    start_review_requested = Signal()

    def __init__(self, db: VocabularyDB, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._db = db
        self._entries: list[VocabEntry] = []
        self._selected_id: int | None = None

        self.setWindowTitle("PeekPixel — Словарь и повторение")
        self.resize(940, 620)
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        # Header + stats bar
        top = QHBoxLayout()
        title_box = QVBoxLayout()
        title = QLabel("Словарь и интервальное повторение")
        title.setObjectName("Title")
        sub = QLabel("Все разобранные фразы хранятся локально в SQLite и повторяются по алгоритму SM-2")
        sub.setObjectName("Subtitle")
        title_box.addWidget(title)
        title_box.addWidget(sub)
        top.addLayout(title_box, 1)

        btn_review = QPushButton("🧠 Повторить сейчас")
        btn_review.setObjectName("Primary")
        btn_review.clicked.connect(self._on_start_review)
        top.addWidget(btn_review)

        btn_export = QPushButton("⬇ Экспорт CSV")
        btn_export.clicked.connect(self._export_csv)
        top.addWidget(btn_export)
        root.addLayout(top)

        # Stat cards row
        stats_row = QHBoxLayout()
        stats_row.setSpacing(10)
        self._stat_total = self._make_stat_card("Всего фраз", "0")
        self._stat_due = self._make_stat_card("К повторению", "0")
        self._stat_mastered = self._make_stat_card("Выучено", "0")
        self._stat_today = self._make_stat_card("Повторений сегодня", "0")
        for card, _ in (
            self._stat_total,
            self._stat_due,
            self._stat_mastered,
            self._stat_today,
        ):
            stats_row.addWidget(card, 1)
        root.addLayout(stats_row)

        # Search + filter toolbar
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self._search = QLineEdit()
        self._search.setPlaceholderText("Поиск по фразе, переводу или контексту…")
        self._search.textChanged.connect(self.refresh)
        bar.addWidget(self._search, 1)

        self._filter = QComboBox()
        for key, label in [
            ("all", "Все записи"),
            ("due", "Пора повторить"),
            ("new", "Новые"),
            ("learning", "Изучаются"),
            ("review", "В повторении"),
            ("mastered", "Выученные"),
        ]:
            self._filter.addItem(label, key)
        self._filter.currentIndexChanged.connect(self.refresh)
        bar.addWidget(self._filter)
        root.addLayout(bar)

        # Main splitter: Table on left, Editor/Details on right
        splitter = QSplitter(Qt.Orientation.Horizontal)

        self._table = QTableWidget(0, 5)
        self._table.setHorizontalHeaderLabels(
            ["Фраза", "Перевод", "Уровень", "Статус", "След. повтор"]
        )
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setAlternatingRowColors(True)
        self._table.verticalHeader().setVisible(False)
        hdr = self._table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self._table.itemSelectionChanged.connect(self._on_row_selected)
        splitter.addWidget(self._table)

        # Detail / edit card
        detail = QFrame()
        detail.setObjectName("Card")
        d_lay = QVBoxLayout(detail)
        d_lay.setContentsMargins(14, 12, 14, 12)
        d_lay.setSpacing(8)

        d_hdr = QLabel("Карточка записи")
        d_hdr.setObjectName("SectionTitle")
        d_lay.addWidget(d_hdr)

        form = QFormLayout()
        form.setSpacing(6)
        self._ed_phrase = QLineEdit()
        self._ed_translation = QLineEdit()
        self._ed_level = QComboBox()
        self._ed_level.addItems(["A1", "A2", "B1", "B2", "C1", "C2"])
        self._ed_context = QLineEdit()
        self._ed_explanation = QPlainTextEdit()
        self._ed_explanation.setMaximumHeight(95)
        self._ed_nuances = QPlainTextEdit()
        self._ed_nuances.setMaximumHeight(70)

        form.addRow("Фраза:", self._ed_phrase)
        form.addRow("Перевод:", self._ed_translation)
        form.addRow("Уровень:", self._ed_level)
        form.addRow("Контекст:", self._ed_context)
        form.addRow("Объяснение:", self._ed_explanation)
        form.addRow("Нюансы:", self._ed_nuances)
        d_lay.addLayout(form)

        self._lbl_srs_info = QLabel("Выберите запись слева для просмотра или редактирования.")
        self._lbl_srs_info.setObjectName("Muted")
        self._lbl_srs_info.setWordWrap(True)
        d_lay.addWidget(self._lbl_srs_info)

        d_lay.addStretch(1)

        btn_row = QHBoxLayout()
        self._btn_save = QPushButton("Сохранить")
        self._btn_save.setObjectName("Primary")
        self._btn_save.clicked.connect(self._save_selected)

        self._btn_reset = QPushButton("Сбросить SRS")
        self._btn_reset.clicked.connect(self._reset_selected)

        self._btn_delete = QPushButton("Удалить")
        self._btn_delete.setObjectName("Danger")
        self._btn_delete.clicked.connect(self._delete_selected)

        btn_row.addWidget(self._btn_save)
        btn_row.addWidget(self._btn_reset)
        btn_row.addWidget(self._btn_delete)
        d_lay.addLayout(btn_row)

        splitter.addWidget(detail)
        splitter.setSizes([560, 350])
        root.addWidget(splitter, 1)

        self._set_editor_enabled(False)

    def _make_stat_card(self, label: str, val: str) -> tuple[QFrame, QLabel]:
        card = QFrame()
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(2)
        v_lbl = QLabel(val)
        v_lbl.setStyleSheet("font-size: 20px; font-weight: 700;")
        t_lbl = QLabel(label)
        t_lbl.setObjectName("Muted")
        lay.addWidget(v_lbl)
        lay.addWidget(t_lbl)
        return card, v_lbl

    def refresh(self) -> None:
        stats = self._db.get_stats()
        self._stat_total[1].setText(str(stats["total"]))
        self._stat_due[1].setText(str(stats["due"]))
        self._stat_mastered[1].setText(str(stats["mastered"]))
        self._stat_today[1].setText(str(stats["reviewed_today"]))

        self._entries = self._db.list_entries(
            search=self._search.text(),
            status_filter=str(self._filter.currentData() or "all"),
        )
        self._table.setRowCount(len(self._entries))
        for row_idx, entry in enumerate(self._entries):
            items = [
                QTableWidgetItem(entry.phrase),
                QTableWidgetItem(entry.translation),
                QTableWidgetItem(entry.cefr_level),
                QTableWidgetItem(
                    f"{STATUS_LABELS.get(entry.mastery_status, entry.mastery_status)} ({entry.mastery_percent}%)"
                ),
                QTableWidgetItem(_format_due(entry.next_review_at)),
            ]
            items[0].setData(Qt.ItemDataRole.UserRole, entry.id)
            for col_idx, it in enumerate(items):
                self._table.setItem(row_idx, col_idx, it)

        if self._selected_id is not None:
            still_present = any(e.id == self._selected_id for e in self._entries)
            if not still_present:
                self._selected_id = None
                self._set_editor_enabled(False)

    def _set_editor_enabled(self, enabled: bool) -> None:
        for w in (
            self._ed_phrase,
            self._ed_translation,
            self._ed_level,
            self._ed_context,
            self._ed_explanation,
            self._ed_nuances,
            self._btn_save,
            self._btn_reset,
            self._btn_delete,
        ):
            w.setEnabled(enabled)

    def _on_row_selected(self) -> None:
        sel = self._table.selectedItems()
        if not sel:
            self._selected_id = None
            self._set_editor_enabled(False)
            return
        entry_id = self._table.item(sel[0].row(), 0).data(Qt.ItemDataRole.UserRole)
        entry = self._db.get_by_id(int(entry_id))
        if not entry:
            return
        self._selected_id = entry.id
        self._set_editor_enabled(True)
        self._ed_phrase.setText(entry.phrase)
        self._ed_translation.setText(entry.translation)
        idx = self._ed_level.findText(entry.cefr_level)
        self._ed_level.setCurrentIndex(max(0, idx))
        self._ed_context.setText(entry.context_sentence)
        self._ed_explanation.setPlainText(entry.explanation)
        self._ed_nuances.setPlainText(entry.nuances)
        self._lbl_srs_info.setText(
            f"Повторений: {entry.repetitions}  •  Ошибок: {entry.lapses}  •  "
            f"Интервал: {entry.interval_days:.1f} дн.  •  Источник: {entry.source_app or 'ручной ввод'}"
        )

    def _save_selected(self) -> None:
        if self._selected_id is None:
            return
        try:
            self._db.update_entry_fields(
                self._selected_id,
                phrase=self._ed_phrase.text(),
                translation=self._ed_translation.text(),
                context_sentence=self._ed_context.text(),
                explanation=self._ed_explanation.toPlainText(),
                nuances=self._ed_nuances.toPlainText(),
                cefr_level=self._ed_level.currentText(),
            )
            self.refresh()
        except Exception as exc:
            QMessageBox.warning(self, "Ошибка сохранения", str(exc))

    def _reset_selected(self) -> None:
        if self._selected_id is None:
            return
        self._db.reset_progress(self._selected_id)
        self.refresh()

    def _delete_selected(self) -> None:
        if self._selected_id is None:
            return
        reply = QMessageBox.question(
            self,
            "Удалить запись?",
            f"Удалить «{self._ed_phrase.text()}» из словаря?",
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._db.delete_entry(self._selected_id)
            self._selected_id = None
            self._set_editor_enabled(False)
            self.refresh()

    def _on_start_review(self) -> None:
        self.start_review_requested.emit()

    def _export_csv(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Экспортировать словарь в CSV",
            "peekpixel_vocabulary.csv",
            "CSV Files (*.csv)",
        )
        if not path:
            return
        count = self._db.export_csv(Path(path))
        QMessageBox.information(
            self, "Экспорт завершён", f"Экспортировано записей: {count}"
        )
