"""Tabbed Settings window: Character Studio, AI/Learning & Smart Pauses, Hotkeys/OCR, Privacy, Overlay/DND."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from peekpixel.capture import find_tesseract_executable
from peekpixel.config import (
    AISettings,
    AppConfig,
    DEFAULT_EXCLUDED_PROCESSES,
    DEFAULT_EXCLUDED_TITLE_KEYWORDS,
)
from peekpixel.llm import AVAILABLE_MODELS, GeminiClient
from peekpixel.platform_utils import IS_MACOS, open_directory
from peekpixel.privacy import PrivacyGuard
from peekpixel.ui.pixelizer_studio import PixelizerStudioWidget


class _ApiTestWorker(QThread):
    finished_test = Signal(bool, str, list)

    def __init__(self, settings: AISettings) -> None:
        super().__init__()
        self._settings = settings

    def run(self) -> None:
        client = GeminiClient(self._settings)
        ok, msg = client.test_connection()
        models = client.list_available_models()
        self.finished_test.emit(ok, msg, models)


class SettingsWindow(QDialog):
    """Modern tabbed settings window for PeekPixel (destroyed on close to keep idle RAM minimal)."""

    config_saved = Signal(object)               # AppConfig
    character_applied = Signal(object, object)  # PixelizerSettings, SpriteAnimation
    window_closed = Signal()

    def __init__(
        self,
        config: AppConfig,
        *,
        data_dir: Path,
        sprites_dir: Path,
        privacy_guard: PrivacyGuard,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config.model_copy(deep=True)
        self._data_dir = data_dir
        self._sprites_dir = sprites_dir
        self._privacy_guard = privacy_guard
        self._test_worker: _ApiTestWorker | None = None

        self.setWindowTitle("PeekPixel — Настройки и персонаж")
        self.resize(940, 680)
        self._build_ui()
        self._load_values()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        self._tabs = QTabWidget()
        root.addWidget(self._tabs, 1)

        # Tab 0: Character Studio
        self._studio = PixelizerStudioWidget(self._config.character, self._sprites_dir)
        self._studio.character_applied.connect(self._on_character_applied)
        self._tabs.addTab(self._studio, "🎨 Персонаж")

        # Tab 1: AI, Smart Pauses & SRS
        self._tabs.addTab(self._build_ai_tab(), "🤖 ИИ и обучение")

        # Tab 2: Hotkeys & OCR
        self._tabs.addTab(self._build_capture_tab(), "⌨ Хоткеи и OCR")

        # Tab 3: Privacy & Exclusions
        self._tabs.addTab(self._build_privacy_tab(), "🛡 Приватность")

        # Tab 4: Overlay & Gaming/DND
        self._tabs.addTab(self._build_overlay_tab(), "🎮 Оверлей и DND")

        footer = QHBoxLayout()
        btn_data_dir = QPushButton("📂 Папка данных")
        btn_data_dir.clicked.connect(lambda: open_directory(self._data_dir))
        footer.addWidget(btn_data_dir)
        footer.addStretch(1)

        btn_cancel = QPushButton("Отмена")
        btn_cancel.clicked.connect(self.close)
        btn_save = QPushButton("✓ Сохранить настройки")
        btn_save.setObjectName("Primary")
        btn_save.clicked.connect(self._save_all)
        footer.addWidget(btn_cancel)
        footer.addWidget(btn_save)
        root.addLayout(footer)

    def _wrap_scroll(self, widget: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(widget)
        return scroll

    # --- Tab 1: AI, Smart Pause Quizzes & SRS ---

    def _build_ai_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(12)

        grp_api = QGroupBox("Gemini API")
        f_api = QFormLayout(grp_api)
        f_api.setSpacing(8)

        key_row = QHBoxLayout()
        self._ed_api_key = QLineEdit()
        self._ed_api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self._ed_api_key.setPlaceholderText("API-ключ Gemini (хранится только локально)")
        self._btn_toggle_key = QPushButton("👁")
        self._btn_toggle_key.setFixedWidth(38)
        self._btn_toggle_key.setCheckable(True)
        self._btn_toggle_key.toggled.connect(
            lambda checked: self._ed_api_key.setEchoMode(
                QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
            )
        )
        self._btn_test_api = QPushButton("Проверить")
        self._btn_test_api.clicked.connect(self._test_api_connection)
        key_row.addWidget(self._ed_api_key, 1)
        key_row.addWidget(self._btn_toggle_key)
        key_row.addWidget(self._btn_test_api)
        f_api.addRow("API-ключ Gemini:", key_row)

        self._lbl_api_status = QLabel("Получить бесплатный ключ можно в Google AI Studio (aistudio.google.com)")
        self._lbl_api_status.setObjectName("Muted")
        self._lbl_api_status.setWordWrap(True)
        f_api.addRow("", self._lbl_api_status)

        self._cmb_model = QComboBox()
        self._cmb_model.setEditable(True)
        for m in AVAILABLE_MODELS:
            self._cmb_model.addItem(m)
        f_api.addRow("Модель:", self._cmb_model)

        proxy_row = QHBoxLayout()
        self._ed_proxy = QLineEdit()
        self._ed_proxy.setPlaceholderText(
            "http://user:pass@host:port  или  socks5://127.0.0.1:10808 (необязательно)"
        )
        self._btn_clear_proxy = QPushButton("✕")
        self._btn_clear_proxy.setToolTip("Очистить прокси")
        self._btn_clear_proxy.setFixedWidth(34)
        self._btn_clear_proxy.clicked.connect(self._ed_proxy.clear)
        proxy_row.addWidget(self._ed_proxy, 1)
        proxy_row.addWidget(self._btn_clear_proxy)
        f_api.addRow("Прокси (HTTP/SOCKS5):", proxy_row)

        proxy_hint = QLabel(
            "Нужен, если Gemini API недоступен в вашем регионе без VPN. Поддерживаются HTTP, HTTPS и SOCKS5."
        )
        proxy_hint.setObjectName("Muted")
        proxy_hint.setWordWrap(True)
        f_api.addRow("", proxy_hint)

        self._cmb_level = QComboBox()
        for lvl, desc in [
            ("A1", "A1 — Beginner"),
            ("A2", "A2 — Elementary"),
            ("B1", "B1 — Intermediate"),
            ("B2", "B2 — Upper-Intermediate"),
            ("C1", "C1 — Advanced"),
            ("C2", "C2 — Proficiency"),
        ]:
            self._cmb_level.addItem(desc, lvl)
        f_api.addRow("Уровень английского:", self._cmb_level)

        self._cmb_lang = QComboBox()
        self._cmb_lang.setEditable(True)
        self._cmb_lang.addItems(["Русский", "English", "Українська", "Қазақша", "Deutsch", "Español"])
        f_api.addRow("Язык объяснений:", self._cmb_lang)

        self._ed_custom_prompt = QPlainTextEdit()
        self._ed_custom_prompt.setMaximumHeight(82)
        self._ed_custom_prompt.setPlaceholderText(
            "Дополнительные инструкции для ИИ (например: «Указывай американский сленг и примеры из IT»)"
        )
        f_api.addRow("Доп. промпт:", self._ed_custom_prompt)

        self._chk_autosave = QCheckBox("Автоматически сохранять разобранные фразы в словарь")
        f_api.addRow(self._chk_autosave)
        lay.addWidget(grp_api)

        # Smart non-intrusive pause assistant ("Вопросы по экрану" + "Пока печатаешь, кот молчит")
        grp_pro = QGroupBox("Умное появление в паузах («Пока печатаешь — молчит»)")
        f_pro = QFormLayout(grp_pro)
        f_pro.setSpacing(8)

        self._chk_pro_enabled = QCheckBox(
            "Самостоятельно появляться в паузах (не мешает, пока печатаете)"
        )
        f_pro.addRow(self._chk_pro_enabled)

        self._chk_screen_quiz = QCheckBox(
            "«Вопросы по экрану» — в паузе спрашивать слово по теме открытого окна"
        )
        f_pro.addRow(self._chk_screen_quiz)

        self._spn_idle_sec = QSpinBox()
        self._spn_idle_sec.setRange(3, 180)
        self._spn_idle_sec.setSuffix(" сек")
        f_pro.addRow("Пауза без ввода перед вопросом:", self._spn_idle_sec)

        self._spn_pro_interval = QSpinBox()
        self._spn_pro_interval.setRange(2, 240)
        self._spn_pro_interval.setSuffix(" мин")
        f_pro.addRow("Интервал между авто-вопросами:", self._spn_pro_interval)

        self._chk_auto_hide_work = QCheckBox(
            "Скрывать персонажа во время работы (появляется только в паузах или по хоткею)"
        )
        f_pro.addRow(self._chk_auto_hide_work)

        self._chk_dismiss_typing = QCheckBox(
            "Мягко убирать авто-вопрос, если вы снова начали печатать"
        )
        f_pro.addRow(self._chk_dismiss_typing)

        self._chk_save_quiz = QCheckBox(
            "Автоматически сохранять слова из квизов в словарь (повторение через 2 дня → неделю)"
        )
        f_pro.addRow(self._chk_save_quiz)
        lay.addWidget(grp_pro)

        grp_srs = QGroupBox("Повторение без уроков (SM-2: сегодня → 2 дня → неделя)")
        f_srs = QFormLayout(grp_srs)
        f_srs.setSpacing(8)

        self._chk_srs_enabled = QCheckBox("Напоминать о повторении уточнённых слов в паузах")
        f_srs.addRow(self._chk_srs_enabled)

        self._spn_srs_interval = QSpinBox()
        self._spn_srs_interval.setRange(5, 720)
        self._spn_srs_interval.setSuffix(" мин")
        f_srs.addRow("Интервал напоминаний:", self._spn_srs_interval)

        self._chk_srs_quiz = QCheckBox("Показывать мини-квиз с вариантами ответа (если в словаре ≥ 3 слов)")
        f_srs.addRow(self._chk_srs_quiz)
        lay.addWidget(grp_srs)

        lay.addStretch(1)
        return self._wrap_scroll(page)

    # --- Tab 2: Hotkeys & OCR ---

    def _build_capture_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(12)

        grp_hk = QGroupBox("Глобальные горячие клавиши")
        f_hk = QFormLayout(grp_hk)
        f_hk.setSpacing(8)

        self._ed_hk_explain = QLineEdit()
        self._ed_hk_ocr = QLineEdit()
        self._ed_hk_hide = QLineEdit()

        f_hk.addRow("Объяснить выделенный текст:", self._ed_hk_explain)
        f_hk.addRow("Выделить область экрана (OCR):", self._ed_hk_ocr)
        f_hk.addRow("Скрыть / показать персонажа:", self._ed_hk_hide)

        hk_hint = (
            "Формат для macOS: Cmd+Shift+E, Option+X, F8 и т.п."
            if IS_MACOS
            else "Формат для Windows: Ctrl+Shift+E, Alt+X, Ctrl+Alt+Q, F8 и т.п."
        )
        hk_note = QLabel(hk_hint)
        hk_note.setObjectName("Muted")
        f_hk.addRow("", hk_note)

        self._chk_clipboard = QCheckBox(
            "Использовать безопасный захват выделения через буфер (с восстановлением), если Accessibility/UIA недоступен"
        )
        f_hk.addRow(self._chk_clipboard)
        lay.addWidget(grp_hk)

        grp_ocr = QGroupBox("Локальный OCR (для видео, YouTube, картинок и PDF)")
        f_ocr = QFormLayout(grp_ocr)
        f_ocr.setSpacing(8)

        self._cmb_ocr_engine = QComboBox()
        self._cmb_ocr_engine.addItem("Авто (Системный OCR / Tesseract)", "auto")
        if IS_MACOS:
            self._cmb_ocr_engine.addItem("Встроенный macOS Apple Vision OCR", "macos_vision")
        else:
            self._cmb_ocr_engine.addItem("Встроенный Windows 10/11 OCR (WinRT)", "winrt")
        self._cmb_ocr_engine.addItem("Tesseract OCR", "tesseract")
        f_ocr.addRow("Движок OCR:", self._cmb_ocr_engine)

        tess_row = QHBoxLayout()
        self._ed_tess_path = QLineEdit()
        self._ed_tess_path.setPlaceholderText("Автопоиск tesseract…")
        btn_tess = QPushButton("Обзор…")
        btn_tess.clicked.connect(self._browse_tesseract)
        tess_row.addWidget(self._ed_tess_path, 1)
        tess_row.addWidget(btn_tess)
        f_ocr.addRow("Путь к Tesseract:", tess_row)

        detected = find_tesseract_executable(self._config.capture.tesseract_path)
        fallback_name = "Apple Vision OCR" if IS_MACOS else "встроенный Windows OCR"
        status_txt = (
            f"✓ Обнаружен Tesseract: {detected}"
            if detected
            else f"ℹ Tesseract не найден — используется {fallback_name}."
        )
        lbl_tess = QLabel(status_txt)
        lbl_tess.setObjectName("Muted")
        lbl_tess.setWordWrap(True)
        f_ocr.addRow("", lbl_tess)

        self._ed_ocr_langs = QLineEdit()
        self._ed_ocr_langs.setPlaceholderText("eng+rus")
        f_ocr.addRow("Языки Tesseract:", self._ed_ocr_langs)

        lay.addWidget(grp_ocr)
        lay.addStretch(1)
        return self._wrap_scroll(page)

    # --- Tab 3: Privacy & Exclusions ---

    def _build_privacy_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(12)

        banner = QFrame()
        banner.setObjectName("Card")
        b_lay = QVBoxLayout(banner)
        b_lay.setContentsMargins(12, 10, 12, 10)
        b_title = QLabel("🛡 Приватность и защита чувствительных окон")
        b_title.setObjectName("SectionTitle")
        b_desc = QLabel(
            "PeekPixel никогда не записывает экран в фоне и не логирует нажатия клавиш. "
            "Даже в режиме «Вопросы по экрану» приложения из чёрного списка (мессенджеры, банки, пароли) "
            "и поля ввода паролей блокируются автоматически до чтения контекста."
        )
        b_desc.setObjectName("Muted")
        b_desc.setWordWrap(True)
        b_lay.addWidget(b_title)
        b_lay.addWidget(b_desc)
        lay.addWidget(banner)

        self._chk_block_pw = QCheckBox(
            "Автоматически блокировать захват из полей ввода паролей (IsPassword / AXSecureTextField)"
        )
        lay.addWidget(self._chk_block_pw)

        lists_row = QHBoxLayout()
        lists_row.setSpacing(12)

        grp_proc = QGroupBox("Исключённые приложения / процессы")
        p_lay = QVBoxLayout(grp_proc)
        self._lst_procs = QListWidget()
        self._lst_procs.setMinimumHeight(180)
        p_lay.addWidget(self._lst_procs)
        p_add = QHBoxLayout()
        self._ed_add_proc = QLineEdit()
        self._ed_add_proc.setPlaceholderText("например: telegram, keepass.exe")
        btn_p_add = QPushButton("+")
        btn_p_add.setFixedWidth(34)
        btn_p_add.clicked.connect(self._add_process)
        btn_p_del = QPushButton("Удалить")
        btn_p_del.clicked.connect(self._remove_process)
        p_add.addWidget(self._ed_add_proc, 1)
        p_add.addWidget(btn_p_add)
        p_add.addWidget(btn_p_del)
        p_lay.addLayout(p_add)
        lists_row.addWidget(grp_proc, 1)

        grp_kw = QGroupBox("Ключевые слова заголовков окон")
        k_lay = QVBoxLayout(grp_kw)
        self._lst_keywords = QListWidget()
        self._lst_keywords.setMinimumHeight(180)
        k_lay.addWidget(self._lst_keywords)
        k_add = QHBoxLayout()
        self._ed_add_kw = QLineEdit()
        self._ed_add_kw.setPlaceholderText("например: банк, password")
        btn_k_add = QPushButton("+")
        btn_k_add.setFixedWidth(34)
        btn_k_add.clicked.connect(self._add_keyword)
        btn_k_del = QPushButton("Удалить")
        btn_k_del.clicked.connect(self._remove_keyword)
        k_add.addWidget(self._ed_add_kw, 1)
        k_add.addWidget(btn_k_add)
        k_add.addWidget(btn_k_del)
        k_lay.addLayout(k_add)
        lists_row.addWidget(grp_kw, 1)

        lay.addLayout(lists_row)

        reset_row = QHBoxLayout()
        btn_defaults = QPushButton("Восстановить стандартные исключения")
        btn_defaults.clicked.connect(self._restore_default_exclusions)
        reset_row.addWidget(btn_defaults)
        reset_row.addStretch(1)
        lay.addLayout(reset_row)

        self._lbl_audit = QLabel("")
        self._lbl_audit.setObjectName("Muted")
        self._lbl_audit.setWordWrap(True)
        lay.addWidget(self._lbl_audit)

        lay.addStretch(1)
        return self._wrap_scroll(page)

    # --- Tab 4: Overlay & Gaming/DND ---

    def _build_overlay_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(12)

        grp_ov = QGroupBox("Внешний вид и поведение оверлея")
        f_ov = QFormLayout(grp_ov)
        f_ov.setSpacing(8)

        scale_row = QHBoxLayout()
        self._sld_scale = QSlider(Qt.Orientation.Horizontal)
        self._sld_scale.setRange(50, 260)
        self._sld_scale.valueChanged.connect(lambda v: self._lbl_scale.setText(f"{v}%"))
        self._lbl_scale = QLabel("100%")
        self._lbl_scale.setFixedWidth(44)
        scale_row.addWidget(self._sld_scale, 1)
        scale_row.addWidget(self._lbl_scale)
        f_ov.addRow("Масштаб персонажа:", scale_row)

        op_row = QHBoxLayout()
        self._sld_opacity = QSlider(Qt.Orientation.Horizontal)
        self._sld_opacity.setRange(40, 100)
        self._sld_opacity.valueChanged.connect(lambda v: self._lbl_opacity.setText(f"{v}%"))
        self._lbl_opacity = QLabel("100%")
        self._lbl_opacity.setFixedWidth(44)
        op_row.addWidget(self._sld_opacity, 1)
        op_row.addWidget(self._lbl_opacity)
        f_ov.addRow("Прозрачность:", op_row)

        self._cmb_theme = QComboBox()
        self._cmb_theme.addItem("Тёмная (Dark)", "dark")
        self._cmb_theme.addItem("Светлая (Light)", "light")
        f_ov.addRow("Тема интерфейса:", self._cmb_theme)

        self._cmb_click = QComboBox()
        self._cmb_click.addItem("Открыть быстрый ввод / облачко", "bubble")
        self._cmb_click.addItem("Сразу объяснить выделенный текст", "explain")
        self._cmb_click.addItem("Открыть форму ввода фразы", "input")
        f_ov.addRow("Действие при клике:", self._cmb_click)

        self._chk_ontop = QCheckBox("Всегда поверх всех окон (Always-on-top)")
        f_ov.addRow(self._chk_ontop)

        self._chk_hover = QCheckBox("Показывать мини-панель действий при наведении на персонажа")
        f_ov.addRow(self._chk_hover)
        lay.addWidget(grp_ov)

        grp_dnd = QGroupBox("Игровой режим и «Не беспокоить» (DND)")
        f_dnd = QFormLayout(grp_dnd)
        f_dnd.setSpacing(8)

        self._chk_dnd_manual = QCheckBox("Включить режим «Не беспокоить» (отключить все авто-вопросы и напоминания)")
        f_dnd.addRow(self._chk_dnd_manual)

        self._chk_auto_fs = QCheckBox("Автоматически обнаруживать полноэкранные игры и видео")
        f_dnd.addRow(self._chk_auto_fs)

        self._cmb_fs_behavior = QComboBox()
        self._cmb_fs_behavior.addItem("Скрывать персонажа и все всплывашки", "hide")
        self._cmb_fs_behavior.addItem("Только отключить напоминания (персонаж остаётся)", "pause_popups")
        f_dnd.addRow("Поведение в полноэкранном режиме:", self._cmb_fs_behavior)
        lay.addWidget(grp_dnd)

        lay.addStretch(1)
        return self._wrap_scroll(page)

    # --- Data Loading / Saving ---

    def open_tab(self, tab_index: int = 0) -> None:
        self._refresh_audit_label()
        self._tabs.setCurrentIndex(max(0, min(tab_index, self._tabs.count() - 1)))
        self.show()
        self.raise_()
        self.activateWindow()

    def reload_config(self, config: AppConfig) -> None:
        self._config = config.model_copy(deep=True)
        self._load_values()

    def _load_values(self) -> None:
        c = self._config
        # AI & Proactive & SRS
        self._ed_api_key.setText(c.ai.api_key)
        self._cmb_model.setCurrentText(c.ai.model)
        self._ed_proxy.setText(c.ai.proxy_url)
        idx = self._cmb_level.findData(c.ai.english_level)
        self._cmb_level.setCurrentIndex(max(0, idx))
        self._cmb_lang.setCurrentText(c.ai.native_language)
        self._ed_custom_prompt.setPlainText(c.ai.custom_prompt)
        self._chk_autosave.setChecked(c.ai.auto_save_words)

        self._chk_pro_enabled.setChecked(c.proactive.enabled)
        self._chk_screen_quiz.setChecked(c.proactive.screen_quiz_enabled)
        self._spn_idle_sec.setValue(c.proactive.min_idle_seconds)
        self._spn_pro_interval.setValue(c.proactive.question_interval_minutes)
        self._chk_auto_hide_work.setChecked(c.proactive.auto_hide_while_working)
        self._chk_dismiss_typing.setChecked(c.proactive.dismiss_on_typing)
        self._chk_save_quiz.setChecked(c.proactive.auto_save_quiz_words)

        self._chk_srs_enabled.setChecked(c.srs.enabled)
        self._spn_srs_interval.setValue(c.srs.interval_minutes)
        self._chk_srs_quiz.setChecked(c.srs.prefer_quiz)

        # Capture & OCR
        self._ed_hk_explain.setText(c.capture.hotkey_explain)
        self._ed_hk_ocr.setText(c.capture.hotkey_ocr)
        self._ed_hk_hide.setText(c.capture.hotkey_toggle_hide)
        self._chk_clipboard.setChecked(c.capture.allow_clipboard_fallback)
        o_idx = self._cmb_ocr_engine.findData(c.capture.ocr_engine)
        self._cmb_ocr_engine.setCurrentIndex(max(0, o_idx))
        self._ed_tess_path.setText(c.capture.tesseract_path)
        self._ed_ocr_langs.setText(c.capture.ocr_languages)

        # Privacy
        self._chk_block_pw.setChecked(c.privacy.block_password_fields)
        self._lst_procs.clear()
        self._lst_procs.addItems(c.privacy.excluded_processes)
        self._lst_keywords.clear()
        self._lst_keywords.addItems(c.privacy.excluded_title_keywords)
        self._refresh_audit_label()

        # Overlay & DND
        self._sld_scale.setValue(int(round(c.overlay.scale * 100)))
        self._sld_opacity.setValue(int(round(c.overlay.opacity * 100)))
        t_idx = self._cmb_theme.findData(c.overlay.theme)
        self._cmb_theme.setCurrentIndex(max(0, t_idx))
        cl_idx = self._cmb_click.findData(c.overlay.click_action)
        self._cmb_click.setCurrentIndex(max(0, cl_idx))
        self._chk_ontop.setChecked(c.overlay.always_on_top)
        self._chk_hover.setChecked(c.overlay.show_hover_actions)
        self._chk_dnd_manual.setChecked(c.privacy.dnd_manual)
        self._chk_auto_fs.setChecked(c.privacy.auto_hide_fullscreen)
        fs_idx = self._cmb_fs_behavior.findData(c.privacy.fullscreen_behavior)
        self._cmb_fs_behavior.setCurrentIndex(max(0, fs_idx))

    def _refresh_audit_label(self) -> None:
        if not self._privacy_guard.audit_log:
            self._lbl_audit.setText("Журнал блокировок: срабатываний за текущую сессию пока не было.")
            return
        recent = self._privacy_guard.audit_log[-3:]
        lines = [f"[{e.timestamp}] {e.reason}" for e in reversed(recent)]
        self._lbl_audit.setText("Последние блокировки приватности:\n" + "\n".join(lines))

    def _collect_config(self) -> AppConfig:
        c = self._config.model_copy(deep=True)
        c.character = self._studio.current_settings()

        c.ai.api_key = self._ed_api_key.text().strip()
        c.ai.model = self._cmb_model.currentText().strip() or "gemini-3.5-flash-lite"
        c.ai.proxy_url = self._ed_proxy.text().strip()
        c.ai.english_level = self._cmb_level.currentData() or "B1"
        c.ai.native_language = self._cmb_lang.currentText().strip() or "Русский"
        c.ai.custom_prompt = self._ed_custom_prompt.toPlainText().strip()
        c.ai.auto_save_words = self._chk_autosave.isChecked()

        c.proactive.enabled = self._chk_pro_enabled.isChecked()
        c.proactive.screen_quiz_enabled = self._chk_screen_quiz.isChecked()
        c.proactive.min_idle_seconds = self._spn_idle_sec.value()
        c.proactive.question_interval_minutes = self._spn_pro_interval.value()
        c.proactive.auto_hide_while_working = self._chk_auto_hide_work.isChecked()
        c.proactive.dismiss_on_typing = self._chk_dismiss_typing.isChecked()
        c.proactive.auto_save_quiz_words = self._chk_save_quiz.isChecked()

        c.srs.enabled = self._chk_srs_enabled.isChecked()
        c.srs.interval_minutes = self._spn_srs_interval.value()
        c.srs.prefer_quiz = self._chk_srs_quiz.isChecked()

        c.capture.hotkey_explain = self._ed_hk_explain.text().strip() or c.capture.hotkey_explain
        c.capture.hotkey_ocr = self._ed_hk_ocr.text().strip() or c.capture.hotkey_ocr
        c.capture.hotkey_toggle_hide = self._ed_hk_hide.text().strip() or c.capture.hotkey_toggle_hide
        c.capture.allow_clipboard_fallback = self._chk_clipboard.isChecked()
        c.capture.ocr_engine = self._cmb_ocr_engine.currentData() or "auto"
        c.capture.tesseract_path = self._ed_tess_path.text().strip()
        c.capture.ocr_languages = self._ed_ocr_langs.text().strip() or "eng+rus"

        c.privacy.block_password_fields = self._chk_block_pw.isChecked()
        c.privacy.excluded_processes = [
            self._lst_procs.item(i).text().strip()
            for i in range(self._lst_procs.count())
            if self._lst_procs.item(i).text().strip()
        ]
        c.privacy.excluded_title_keywords = [
            self._lst_keywords.item(i).text().strip()
            for i in range(self._lst_keywords.count())
            if self._lst_keywords.item(i).text().strip()
        ]
        c.privacy.dnd_manual = self._chk_dnd_manual.isChecked()
        c.privacy.auto_hide_fullscreen = self._chk_auto_fs.isChecked()
        c.privacy.fullscreen_behavior = self._cmb_fs_behavior.currentData() or "hide"

        c.overlay.scale = round(self._sld_scale.value() / 100.0, 2)
        c.overlay.opacity = round(self._sld_opacity.value() / 100.0, 2)
        c.overlay.theme = self._cmb_theme.currentData() or "dark"
        c.overlay.click_action = self._cmb_click.currentData() or "bubble"
        c.overlay.always_on_top = self._chk_ontop.isChecked()
        c.overlay.show_hover_actions = self._chk_hover.isChecked()
        return c

    def _on_character_applied(self, char_settings, anim) -> None:
        self._config.character = char_settings
        self.character_applied.emit(char_settings, anim)

    def _save_all(self) -> None:
        updated = self._collect_config()
        self._config = updated
        self.config_saved.emit(updated)
        self.close()

    def closeEvent(self, event) -> None:  # type: ignore[override]
        super().closeEvent(event)
        self.window_closed.emit()

    # --- Helpers ---

    def _test_api_connection(self) -> None:
        temp_ai = self._config.ai.model_copy(deep=True)
        temp_ai.api_key = self._ed_api_key.text().strip()
        temp_ai.model = self._cmb_model.currentText().strip() or "gemini-3.5-flash-lite"
        temp_ai.proxy_url = self._ed_proxy.text().strip()

        self._btn_test_api.setEnabled(False)
        self._lbl_api_status.setText("Проверка подключения к Gemini API…")

        self._test_worker = _ApiTestWorker(temp_ai)
        self._test_worker.finished_test.connect(self._on_api_test_done)
        self._test_worker.finished.connect(self._test_worker.deleteLater)
        self._test_worker.start()

    def _on_api_test_done(self, ok: bool, msg: str, models: list) -> None:
        self._btn_test_api.setEnabled(True)
        if models:
            current = self._cmb_model.currentText().strip()
            self._cmb_model.blockSignals(True)
            self._cmb_model.clear()
            for m in models:
                self._cmb_model.addItem(m)
            if current:
                self._cmb_model.setCurrentText(current)
            self._cmb_model.blockSignals(False)
        prefix = "✓ " if ok else "✕ "
        self._lbl_api_status.setText(prefix + msg)

    def _browse_tesseract(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Выберите tesseract", "", "All (*.*)")
        if path:
            self._ed_tess_path.setText(path)

    def _add_process(self) -> None:
        val = self._ed_add_proc.text().strip().lower()
        if not val:
            return
        existing = {self._lst_procs.item(i).text().lower() for i in range(self._lst_procs.count())}
        if val not in existing:
            self._lst_procs.addItem(val)
        self._ed_add_proc.clear()

    def _remove_process(self) -> None:
        for item in self._lst_procs.selectedItems():
            self._lst_procs.takeItem(self._lst_procs.row(item))

    def _add_keyword(self) -> None:
        val = self._ed_add_kw.text().strip().lower()
        if not val:
            return
        existing = {self._lst_keywords.item(i).text().lower() for i in range(self._lst_keywords.count())}
        if val not in existing:
            self._lst_keywords.addItem(val)
        self._ed_add_kw.clear()

    def _remove_keyword(self) -> None:
        for item in self._lst_keywords.selectedItems():
            self._lst_keywords.takeItem(self._lst_keywords.row(item))

    def _restore_default_exclusions(self) -> None:
        self._lst_procs.clear()
        self._lst_procs.addItems(DEFAULT_EXCLUDED_PROCESSES)
        self._lst_keywords.clear()
        self._lst_keywords.addItems(DEFAULT_EXCLUDED_TITLE_KEYWORDS)
