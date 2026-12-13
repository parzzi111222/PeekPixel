"""Tests for PrivacyGuard exclusions, hotkey parsing, and Gemini LLM prompt/JSON parsing."""

from __future__ import annotations

from peekpixel.config import AISettings, PrivacySettings
from peekpixel.hotkeys import MOD_CONTROL, MOD_SHIFT, parse_hotkey, parse_macos_hotkey
from peekpixel.llm import (
    build_system_prompt,
    format_gemini_http_error,
    normalize_proxy_url,
    parse_explanation_json,
    parse_screen_quiz_json,
)
from peekpixel.privacy import PrivacyGuard, WindowContext


def test_privacy_guard_blocks_messengers_banks_and_passwords() -> None:
    guard = PrivacyGuard(PrivacySettings())

    # Blocked messengers
    for proc in ("Telegram.exe", "Discord.exe", "WhatsApp.exe", "1password.exe"):
        dec = guard.check(WindowContext(process_name=proc, window_title="Chat"))
        assert dec.allowed is False

    # Blocked banking / password titles in a regular browser
    for title in (
        "СберБанк Онлайн — Google Chrome",
        "Sign in to your account - Chrome",
        "Вход в аккаунт — Яндекс Браузер",
        "Incognito — New Tab",
    ):
        dec = guard.check(WindowContext(process_name="chrome.exe", window_title=title))
        assert dec.allowed is False

    # Blocked password input field even on normal page
    dec_pw = guard.check(
        WindowContext(
            process_name="chrome.exe",
            window_title="Example App",
            is_password_field=True,
        )
    )
    assert dec_pw.allowed is False
    assert dec_pw.matched_rule == "password_field"

    # Allowed normal reading / YouTube / docs
    dec_ok = guard.check(
        WindowContext(
            process_name="chrome.exe",
            window_title="How to Learn English with YouTube — Mozilla Firefox",
            is_password_field=False,
        )
    )
    assert dec_ok.allowed is True
    assert len(guard.audit_log) >= 5


def test_parse_hotkey_combinations() -> None:
    parsed = parse_hotkey("Ctrl+Shift+E")
    assert parsed == (MOD_CONTROL | MOD_SHIFT, ord("E"))
    assert parse_hotkey("F9") == (0, 0x78)
    assert parse_hotkey("InvalidKeyCombo") is None


def test_llm_prompt_and_json_parser() -> None:
    settings = AISettings(
        english_level="C1",
        native_language="Русский",
        custom_prompt="Highlight British vs American differences.",
    )
    sys_prompt = build_system_prompt(settings)
    assert "C1" in sys_prompt
    assert "Русский" in sys_prompt
    assert "Highlight British vs American differences." in sys_prompt

    raw_fenced = """```json
    {
      "phrase": "call it a day",
      "base_form": "call it a day",
      "translation": "закругляться на сегодня",
      "part_of_speech": "idiom",
      "transcription": "/kɔːl ɪt ə deɪ/",
      "cefr_level": "B2",
      "context_explanation": "Означает закончить работу или занятие до следующего дня.",
      "nuances": "Разговорное, дружелюбное выражение.",
      "examples": [
        {"en": "We've been coding for six hours—let's call it a day.", "ru": "Мы кодим уже шесть часов — давай закругляться."}
      ]
    }
    ```"""
    parsed = parse_explanation_json(raw_fenced, original_phrase="call it a day")
    assert parsed.phrase == "call it a day"
    assert parsed.translation == "закругляться на сегодня"
    assert parsed.cefr_level == "B2"
    assert len(parsed.examples) == 1
    assert "coding" in parsed.examples[0].en

    # Resilient fallback when LLM returns plain text
    fallback = parse_explanation_json("Plain fallback text", original_phrase="hello")
    assert fallback.phrase == "hello"
    assert "Plain fallback text" in fallback.context_explanation


def test_proxy_normalization_and_403_html_error_message() -> None:
    import httpx

    assert normalize_proxy_url("") is None
    assert normalize_proxy_url("  ") is None
    assert normalize_proxy_url("127.0.0.1:10809") == "http://127.0.0.1:10809"
    assert (
        normalize_proxy_url("user:pass@1.2.3.4:8080")
        == "http://user:pass@1.2.3.4:8080"
    )
    assert (
        normalize_proxy_url("socks5://127.0.0.1:10808")
        == "socks5://127.0.0.1:10808"
    )

    fake_resp = httpx.Response(
        status_code=403,
        headers={"content-type": "text/html; charset=UTF-8"},
        text="<!DOCTYPE html><html lang=en><title>Error 403 (Forbidden)!!1</title></html>",
    )
    msg = format_gemini_http_error(fake_resp, "gemini-3.5-flash-lite")
    assert "заблокирован" in msg.lower()
    assert "прокси" in msg.lower()


def test_screen_quiz_parser_and_macos_hotkeys() -> None:
    raw = """{
      "question": "Как по-английски «сводная таблица»?",
      "phrase": "pivot table",
      "translation": "сводная таблица",
      "correct_option": "pivot table",
      "options": ["pivot table", "summary sheet", "cross grid"],
      "explanation": "Стандартный термин в Excel и Google Sheets для сводных таблиц.",
      "cefr_level": "B2"
    }"""
    quiz = parse_screen_quiz_json(raw, source_app="EXCEL.EXE", context_title="Sales.xlsx")
    assert quiz is not None
    assert quiz.phrase == "pivot table"
    assert quiz.correct_option == "pivot table"
    assert len(quiz.options) == 3

    mac = parse_macos_hotkey("Cmd+Shift+E")
    assert mac is not None
    assert mac[1] == 0x0E
    assert parse_macos_hotkey("BadCombo") is None


