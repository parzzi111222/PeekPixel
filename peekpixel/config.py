"""Application configuration and persistent local storage paths."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

DEFAULT_EXCLUDED_PROCESSES: list[str] = [
    # Messengers
    "telegram.exe",
    "discord.exe",
    "whatsapp.exe",
    "whatsapp.root.exe",
    "signal.exe",
    "viber.exe",
    "skype.exe",
    "slack.exe",
    "teams.exe",
    "ms-teams.exe",
    "element.exe",
    # Password managers & authenticators
    "1password.exe",
    "keepass.exe",
    "keepassxc.exe",
    "bitwarden.exe",
    "lastpass.exe",
    "dashlane.exe",
    "enpass.exe",
    "protonpass.exe",
    "roboform.exe",
    # Crypto wallets / banking desktop clients
    "ledger live.exe",
    "exodus.exe",
    "electrum.exe",
    "metamask.exe",
]

DEFAULT_EXCLUDED_TITLE_KEYWORDS: list[str] = [
    # Passwords & auth
    "password",
    "пароль",
    "passcode",
    "sign in",
    "log in",
    "login",
    "вход в аккаунт",
    "авторизация",
    "two-factor",
    "2fa",
    "authenticator",
    # Banking & payments
    "bank",
    "banking",
    "банк",
    "сбербанк",
    "сбер онлайн",
    "sberbank",
    "тинькофф",
    "t-bank",
    "т-банк",
    "альфа-банк",
    "alfabank",
    "втб",
    "vtb",
    "райффайзен",
    "raiffeisen",
    "paypal",
    "stripe",
    "checkout",
    "оплата",
    "payment",
    "credit card",
    "debit card",
    "cvv",
    "wallet",
    "кошелёк",
    "кошелек",
    "госуслуги",
    "gosuslugi",
    # Private browsing & web messengers
    "incognito",
    "инкогнито",
    "inprivate",
    "private browsing",
    "telegram web",
    "web.telegram",
    "whatsapp web",
    "discord",
]


def get_data_dir() -> Path:
    """Return local application data directory (outside git repo)."""
    override = os.environ.get("PEEKPIXEL_DATA_DIR")
    if override:
        base = Path(override)
    else:
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            base = Path(local_app_data) / "PeekPixel"
        else:
            base = Path.home() / ".peekpixel"
    base.mkdir(parents=True, exist_ok=True)
    (base / "sprites").mkdir(parents=True, exist_ok=True)
    return base


class PixelizerSettings(BaseModel):
    source_path: str = ""
    preset_id: str = "cat_wizard"
    raw_pixel_art: bool = False
    target_resolution: int = Field(default=36, ge=12, le=128)
    quantize_enabled: bool = True
    palette_colors: int = Field(default=16, ge=2, le=64)
    palette_preset: Literal[
        "adaptive", "pico8", "sweetie16", "gameboy", "endesga32", "pastel16"
    ] = "adaptive"
    dithering: Literal["none", "bayer", "floyd"] = "none"
    remove_bg: bool = True
    bg_mode: Literal["auto_corners", "chroma_key"] = "auto_corners"
    bg_color: list[int] = Field(default_factory=lambda: [255, 255, 255])
    bg_tolerance: int = Field(default=38, ge=0, le=150)
    outline_mode: Literal["none", "dark", "light"] = "dark"
    auto_crop: bool = True
    is_spritesheet: bool = False
    sheet_cols: int = Field(default=4, ge=1, le=32)
    sheet_rows: int = Field(default=1, ge=1, le=32)
    sheet_max_frames: int = Field(default=0, ge=0, le=256)
    animation_fps: float = Field(default=6.0, ge=1.0, le=24.0)


class OverlaySettings(BaseModel):
    scale: float = Field(default=1.0, ge=0.5, le=3.0)
    base_display_px: int = Field(default=120, ge=64, le=240)
    pos_x: int | None = None
    pos_y: int | None = None
    opacity: float = Field(default=1.0, ge=0.35, le=1.0)
    always_on_top: bool = True
    show_hover_actions: bool = True
    click_action: Literal["bubble", "explain", "input"] = "bubble"
    theme: Literal["dark", "light"] = "dark"


class AISettings(BaseModel):
    api_key: str = ""
    model: str = "gemini-3.5-flash-lite"
    proxy_url: str = ""
    english_level: Literal["A1", "A2", "B1", "B2", "C1", "C2"] = "B1"
    native_language: str = "Русский"
    custom_prompt: str = ""
    temperature: float = Field(default=0.3, ge=0.0, le=1.2)
    timeout_seconds: int = Field(default=25, ge=5, le=90)
    auto_save_words: bool = True


class CaptureSettings(BaseModel):
    hotkey_explain: str = "Ctrl+Shift+E"
    hotkey_ocr: str = "Ctrl+Shift+S"
    hotkey_toggle_hide: str = "Ctrl+Shift+H"
    ocr_engine: Literal["auto", "tesseract", "winrt"] = "auto"
    tesseract_path: str = ""
    ocr_languages: str = "eng+rus"
    allow_clipboard_fallback: bool = True


class SRSReminderSettings(BaseModel):
    enabled: bool = True
    interval_minutes: int = Field(default=45, ge=5, le=720)
    prefer_quiz: bool = True
    max_daily_reminders: int = Field(default=15, ge=1, le=100)


class PrivacySettings(BaseModel):
    block_password_fields: bool = True
    excluded_processes: list[str] = Field(
        default_factory=lambda: list(DEFAULT_EXCLUDED_PROCESSES)
    )
    excluded_title_keywords: list[str] = Field(
        default_factory=lambda: list(DEFAULT_EXCLUDED_TITLE_KEYWORDS)
    )
    dnd_manual: bool = False
    auto_hide_fullscreen: bool = True
    fullscreen_behavior: Literal["hide", "pause_popups"] = "hide"


class AppConfig(BaseModel):
    character: PixelizerSettings = Field(default_factory=PixelizerSettings)
    overlay: OverlaySettings = Field(default_factory=OverlaySettings)
    ai: AISettings = Field(default_factory=AISettings)
    capture: CaptureSettings = Field(default_factory=CaptureSettings)
    srs: SRSReminderSettings = Field(default_factory=SRSReminderSettings)
    privacy: PrivacySettings = Field(default_factory=PrivacySettings)


class ConfigManager:
    """Loads and atomically saves AppConfig to local disk."""

    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = data_dir if data_dir is not None else get_data_dir()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "sprites").mkdir(parents=True, exist_ok=True)
        self.config_path = self.data_dir / "config.json"
        self.config = self.load()

    def load(self) -> AppConfig:
        if not self.config_path.exists():
            cfg = AppConfig()
            self._apply_env_fallback(cfg)
            return cfg
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            cfg = AppConfig.model_validate(raw)
        except Exception:
            cfg = AppConfig()
        # Migrate deprecated default models automatically
        if cfg.ai.model in ("gemini-2.5-flash", "gemini-2.0-flash", "gemini-2.5-flash-lite"):
            cfg.ai.model = "gemini-3.5-flash-lite"
        self._apply_env_fallback(cfg)
        return cfg

    @staticmethod
    def _apply_env_fallback(cfg: AppConfig) -> None:
        if not cfg.ai.api_key:
            env_key = os.environ.get("GEMINI_API_KEY", "").strip()
            if env_key:
                cfg.ai.api_key = env_key

    def save(self, config: AppConfig | None = None) -> None:
        if config is not None:
            self.config = config
        tmp_path = self.config_path.with_suffix(".json.tmp")
        payload = self.config.model_dump_json(indent=2)
        tmp_path.write_text(payload, encoding="utf-8")
        tmp_path.replace(self.config_path)

    @property
    def sprites_dir(self) -> Path:
        path = self.data_dir / "sprites"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def db_path(self) -> Path:
        return self.data_dir / "vocabulary.db"
