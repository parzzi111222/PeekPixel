"""Integration tests for local OCR and live PySide6 UI components."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from peekpixel.app import PeekPixelApp
from peekpixel.capture import run_ocr_on_image
from peekpixel.config import CaptureSettings
from peekpixel.database import ExampleSentence
from peekpixel.llm import ExplanationResult, ScreenQuiz


def test_local_ocr_recognizes_dark_subtitle_image() -> None:
    """Simulate a dark YouTube subtitle bar and verify local OCR reads the phrase."""
    img = Image.new("RGB", (520, 110), (18, 20, 28))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 40)
    except Exception:
        font = ImageFont.load_default()
    draw.text((28, 30), "break a leg today", fill=(248, 248, 248), font=font)

    text, engine, err = run_ocr_on_image(img, CaptureSettings(ocr_engine="auto"))
    assert err == ""
    assert engine in ("ocr_tesseract", "ocr_winrt")
    lower = text.lower()
    assert "break" in lower and "leg" in lower


def test_full_app_overlay_bubble_pixelizer_and_vocab_ui(qtbot, tmp_path: Path) -> None:
    from PySide6.QtWidgets import QApplication

    qt_app = QApplication.instance()
    assert qt_app is not None

    controller = PeekPixelApp(
        qt_app,
        data_dir=tmp_path,
        enable_hotkeys=False,
        enable_tray=False,
    )
    controller.start(show_welcome=False)
    qtbot.wait(60)

    # 1. Verify transparent always-on-top overlay renders cleanly
    assert controller.overlay.isVisible()
    grabbed = controller.overlay.grab()
    assert grabbed.width() > 60 and grabbed.height() > 60

    for st in ("idle", "thinking", "talking", "happy", "dnd", "idle"):
        controller.overlay.set_state(st)
        controller.overlay.repaint()

    # 2. Verify SpeechBubble displays explanation & saves to SQLite
    sample_res = ExplanationResult(
        phrase="on the same page",
        translation="на одной волне / понимать друг друга",
        part_of_speech="idiom",
        transcription="/ɒn ðə seɪm peɪdʒ/",
        cefr_level="B2",
        context_explanation="Означает, что участники обсуждения имеют общее понимание ситуации.",
        nuances="Очень популярно в деловом и повседневном английском.",
        examples=[
            ExampleSentence(
                en="Let's make sure we're all on the same page.",
                ru="Давайте убедимся, что мы все понимаем задачу одинаково.",
            )
        ],
        context_sentence="Before we start, let's get on the same page.",
        source_app="chrome.exe",
    )
    controller._on_explain_succeeded(sample_res)
    qtbot.wait(40)
    assert controller.bubble.isVisible()
    assert controller.db.get_by_phrase("on the same page") is not None

    # 3. Verify VocabularyWindow loads the saved word cleanly
    controller.open_vocabulary()
    qtbot.wait(40)
    assert controller.vocab_win.isVisible()
    assert controller.vocab_win._table.rowCount() == 1

    # 4. Verify PixelizerStudio uploads & applies a custom PNG image onto the live overlay
    custom_png = tmp_path / "custom_avatar.png"
    img = Image.new("RGB", (160, 160), (245, 245, 245))
    draw = ImageDraw.Draw(img)
    draw.rectangle((35, 35, 125, 125), fill=(99, 102, 241))
    img.save(custom_png)

    controller.open_settings(0)
    qtbot.wait(40)
    controller.settings_win._studio._import_image_file(str(custom_png))
    controller.settings_win._studio._apply_character()
    qtbot.wait(40)
    assert controller.config.character.source_path != ""
    assert Path(controller.config.character.source_path).exists()
    assert controller.config_mgr.config_path.exists()

    # 5. Verify Screen Context Quiz bubble & auto-save into SRS
    quiz = ScreenQuiz(
        question="Как по-английски «сводная таблица»?",
        phrase="pivot table",
        translation="сводная таблица",
        correct_option="pivot table",
        options=["pivot table", "summary sheet", "data sheet"],
        explanation="Используется в Excel и Google Sheets для анализа данных.",
        cefr_level="B2",
        source_app="EXCEL.EXE",
        context_title="Q4 Report.xlsx",
    )
    controller._on_screen_quiz_ready(quiz, proactive=False)
    qtbot.wait(40)
    assert controller.bubble.isVisible()
    controller._on_screen_quiz_answered(quiz, True)
    assert controller.db.get_by_phrase("pivot table") is not None

    # 6. Verify review mode opens smoothly in SpeechBubble
    controller.trigger_review(manual=True)
    qtbot.wait(40)
    assert controller.bubble.isVisible()

    # Clean teardown
    controller._watchdog_timer.stop()
    controller.bubble.close()
    controller.overlay.close()
    if controller._settings_win is not None:
        controller._settings_win.close()
    if controller._vocab_win is not None:
        controller._vocab_win.close()
