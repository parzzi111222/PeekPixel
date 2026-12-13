"""Tests for SQLite vocabulary repository and SM-2 spaced repetition scheduling."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from peekpixel.database import ExampleSentence, VocabEntry, VocabularyDB, compute_sm2_update


def test_sm2_progression_and_lapse() -> None:
    t0 = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)

    # First good review -> 2 days ("через 2 дня")
    u1 = compute_sm2_update(
        quality=4, repetitions=0, interval_days=0.0, ease_factor=2.5, lapses=0, now=t0
    )
    assert u1["repetitions"] == 1
    assert u1["interval_days"] == 2.0
    assert u1["mastery_status"] == "learning"

    # Second good review -> 7 days ("через неделю")
    u2 = compute_sm2_update(
        quality=4,
        repetitions=u1["repetitions"],
        interval_days=u1["interval_days"],
        ease_factor=u1["ease_factor"],
        lapses=u1["lapses"],
        now=t0 + timedelta(days=2),
    )
    assert u2["repetitions"] == 2
    assert u2["interval_days"] == 7.0
    assert u2["mastery_status"] == "review"

    # Again (quality=1) resets repetitions and increments lapses
    u_fail = compute_sm2_update(
        quality=1,
        repetitions=u2["repetitions"],
        interval_days=u2["interval_days"],
        ease_factor=u2["ease_factor"],
        lapses=u2["lapses"],
        now=t0 + timedelta(days=5),
    )
    assert u_fail["repetitions"] == 0
    assert u_fail["lapses"] == 1
    assert u_fail["interval_days"] < 0.02


def test_vocabulary_crud_review_and_export(tmp_path: Path) -> None:
    db = VocabularyDB(tmp_path / "vocab.db")
    now = datetime(2026, 5, 1, 10, 0, tzinfo=timezone.utc)

    saved = db.upsert_entry(
        VocabEntry(
            phrase="break a leg",
            translation="ни пуха ни пера",
            cefr_level="B2",
            context_sentence="You're going to do great on stage—break a leg!",
            explanation="An idiom used to wish someone good luck before a performance.",
            nuances="Informal, theatrical origin.",
            examples=[
                ExampleSentence(
                    en="Break a leg in your interview tomorrow!",
                    ru="Ни пуха ни пера на завтрашнем собеседовании!",
                )
            ],
            next_review_at=(now - timedelta(minutes=5)).isoformat(),
        )
    )
    assert saved.id is not None
    assert len(saved.examples) == 1

    # Add extra words for distractors
    for phrase, tr in [
        ("cut corners", "срезать углы / схалтурить"),
        ("under the weather", "приболевший"),
        ("once in a blue moon", "раз в сто лет"),
    ]:
        db.upsert_entry(VocabEntry(phrase=phrase, translation=tr))

    # Search & due check
    found = db.list_entries(search="break a leg")
    assert len(found) == 1
    assert found[0].translation == "ни пуха ни пера"

    due = db.get_due_entries(now=now)
    assert len(due) == 1
    assert due[0].id == saved.id

    distractors = db.get_distractors(saved.id, count=3)
    assert len(distractors) == 3
    assert "ни пуха ни пера" not in distractors

    # Record a Good review -> no longer due immediately
    updated = db.record_review(saved.id, quality=4, now=now)
    assert updated is not None
    assert updated.repetitions == 1
    assert len(db.get_due_entries(now=now)) == 0

    # Edit fields
    edited = db.update_entry_fields(
        saved.id,
        phrase="break a leg",
        translation="удачи! (ни пуха ни пера)",
        context_sentence="Break a leg tonight!",
        explanation="Idiom wishing good luck.",
        nuances="Friendly",
        cefr_level="B2",
    )
    assert edited is not None
    assert edited.translation == "удачи! (ни пуха ни пера)"

    # Stats & CSV export
    stats = db.get_stats()
    assert stats["total"] == 4
    assert stats["reviewed_today"] >= 0

    csv_path = tmp_path / "export.csv"
    count = db.export_csv(csv_path)
    assert count == 4
    assert "break a leg" in csv_path.read_text(encoding="utf-8-sig")

    # Delete
    assert db.delete_entry(saved.id) is True
    assert db.get_by_id(saved.id) is None
