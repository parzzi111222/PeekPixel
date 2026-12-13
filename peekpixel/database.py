"""Local SQLite vocabulary storage with SM-2 Spaced Repetition."""

from __future__ import annotations

import csv
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _to_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).isoformat()


def _from_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


@dataclass
class ExampleSentence:
    en: str
    ru: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"en": self.en, "ru": self.ru}


@dataclass
class VocabEntry:
    id: int | None = None
    phrase: str = ""
    base_form: str = ""
    translation: str = ""
    part_of_speech: str = ""
    transcription: str = ""
    cefr_level: str = "B1"
    context_sentence: str = ""
    explanation: str = ""
    nuances: str = ""
    examples: list[ExampleSentence] = field(default_factory=list)
    source_app: str = ""
    created_at: str = ""
    last_reviewed_at: str | None = None
    next_review_at: str = ""
    interval_days: float = 0.0
    ease_factor: float = 2.5
    repetitions: int = 0
    lapses: int = 0
    mastery_status: str = "new"  # new | learning | review | mastered

    @property
    def is_due(self) -> bool:
        due_dt = _from_iso(self.next_review_at)
        if due_dt is None:
            return True
        return due_dt <= _utc_now()

    @property
    def mastery_percent(self) -> int:
        if self.mastery_status == "mastered":
            return 100
        if self.repetitions <= 0:
            return 10
        score = min(95, int(20 + self.repetitions * 18 + min(self.interval_days, 30) * 1.1))
        return max(10, score)


def compute_sm2_update(
    *,
    quality: int,
    repetitions: int,
    interval_days: float,
    ease_factor: float,
    lapses: int,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Compute next SM-2 interval and status.

    Quality ratings:
      1 = Again (forgot -> review in 10 minutes)
      3 = Hard  (remembered with difficulty)
      4 = Good  (normal recall)
      5 = Easy  (instant recall)
    """
    now_dt = now or _utc_now()
    q = max(0, min(5, int(quality)))
    ef = float(ease_factor)

    if q < 3:
        new_reps = 0
        new_lapses = lapses + 1
        new_interval = 10.0 / (24.0 * 60.0)  # 10 minutes
        ef = max(1.3, ef - 0.2)
        status = "learning"
        next_review = now_dt + timedelta(minutes=10)
    else:
        new_lapses = lapses
        if repetitions == 0:
            # Cadence: today -> in 2 days -> in 7 days (like PeekO "сегодня / через 2 дня / через неделю")
            new_interval = 1.0 if q == 3 else (2.0 if q == 4 else 4.0)
        elif repetitions == 1:
            new_interval = 4.0 if q == 3 else (7.0 if q == 4 else 10.0)
        else:
            mult = ef * (0.85 if q == 3 else (1.0 if q == 4 else 1.25))
            new_interval = max(1.0, round(interval_days * mult, 2))
        new_reps = repetitions + 1
        ef = ef + (0.1 - (5 - q) * (0.08 + (5 - q) * 0.02))
        ef = round(max(1.3, min(3.0, ef)), 3)

        if new_reps >= 5 and new_interval >= 21.0:
            status = "mastered"
        elif new_reps >= 2:
            status = "review"
        else:
            status = "learning"
        next_review = now_dt + timedelta(days=new_interval)

    return {
        "repetitions": new_reps,
        "interval_days": round(new_interval, 4),
        "ease_factor": ef,
        "lapses": new_lapses,
        "mastery_status": status,
        "last_reviewed_at": _to_iso(now_dt),
        "next_review_at": _to_iso(next_review),
    }


class VocabularyDB:
    """Thread-safe SQLite repository for saved phrases and SRS scheduling."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS vocabulary (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    phrase TEXT NOT NULL,
                    phrase_norm TEXT NOT NULL UNIQUE,
                    base_form TEXT NOT NULL DEFAULT '',
                    translation TEXT NOT NULL DEFAULT '',
                    part_of_speech TEXT NOT NULL DEFAULT '',
                    transcription TEXT NOT NULL DEFAULT '',
                    cefr_level TEXT NOT NULL DEFAULT 'B1',
                    context_sentence TEXT NOT NULL DEFAULT '',
                    explanation TEXT NOT NULL DEFAULT '',
                    nuances TEXT NOT NULL DEFAULT '',
                    examples_json TEXT NOT NULL DEFAULT '[]',
                    source_app TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    last_reviewed_at TEXT,
                    next_review_at TEXT NOT NULL,
                    interval_days REAL NOT NULL DEFAULT 0.0,
                    ease_factor REAL NOT NULL DEFAULT 2.5,
                    repetitions INTEGER NOT NULL DEFAULT 0,
                    lapses INTEGER NOT NULL DEFAULT 0,
                    mastery_status TEXT NOT NULL DEFAULT 'new'
                );
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_vocab_next_review
                ON vocabulary(next_review_at);
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS review_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    vocab_id INTEGER NOT NULL,
                    quality INTEGER NOT NULL,
                    reviewed_at TEXT NOT NULL,
                    FOREIGN KEY(vocab_id) REFERENCES vocabulary(id) ON DELETE CASCADE
                );
                """
            )

    @staticmethod
    def _normalize(phrase: str) -> str:
        return " ".join(phrase.strip().lower().split())

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> VocabEntry:
        examples_raw: list[dict[str, Any]] = []
        try:
            examples_raw = json.loads(row["examples_json"] or "[]")
        except json.JSONDecodeError:
            examples_raw = []
        examples = [
            ExampleSentence(en=str(item.get("en", "")), ru=str(item.get("ru", "")))
            for item in examples_raw
            if isinstance(item, dict) and item.get("en")
        ]
        return VocabEntry(
            id=row["id"],
            phrase=row["phrase"],
            base_form=row["base_form"],
            translation=row["translation"],
            part_of_speech=row["part_of_speech"],
            transcription=row["transcription"],
            cefr_level=row["cefr_level"],
            context_sentence=row["context_sentence"],
            explanation=row["explanation"],
            nuances=row["nuances"],
            examples=examples,
            source_app=row["source_app"],
            created_at=row["created_at"],
            last_reviewed_at=row["last_reviewed_at"],
            next_review_at=row["next_review_at"],
            interval_days=float(row["interval_days"]),
            ease_factor=float(row["ease_factor"]),
            repetitions=int(row["repetitions"]),
            lapses=int(row["lapses"]),
            mastery_status=row["mastery_status"],
        )

    def upsert_entry(self, entry: VocabEntry) -> VocabEntry:
        """Insert a new phrase or update existing entry while preserving SRS stats."""
        phrase_clean = " ".join(entry.phrase.strip().split())
        if not phrase_clean:
            raise ValueError("Phrase must not be empty")
        norm = self._normalize(phrase_clean)
        now = _utc_now()
        now_iso = _to_iso(now) or ""
        # First review reminder scheduled 4 hours after first save
        initial_due = _to_iso(now + timedelta(hours=4)) or now_iso
        examples_json = json.dumps(
            [e.to_dict() for e in entry.examples], ensure_ascii=False
        )

        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM vocabulary WHERE phrase_norm = ?", (norm,)
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE vocabulary
                    SET phrase = ?,
                        base_form = ?,
                        translation = ?,
                        part_of_speech = ?,
                        transcription = ?,
                        cefr_level = ?,
                        context_sentence = CASE WHEN ? != '' THEN ? ELSE context_sentence END,
                        explanation = ?,
                        nuances = ?,
                        examples_json = ?,
                        source_app = CASE WHEN ? != '' THEN ? ELSE source_app END
                    WHERE id = ?
                    """,
                    (
                        phrase_clean,
                        entry.base_form,
                        entry.translation,
                        entry.part_of_speech,
                        entry.transcription,
                        entry.cefr_level,
                        entry.context_sentence,
                        entry.context_sentence,
                        entry.explanation,
                        entry.nuances,
                        examples_json,
                        entry.source_app,
                        entry.source_app,
                        existing["id"],
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM vocabulary WHERE id = ?", (existing["id"],)
                ).fetchone()
            else:
                cur = conn.execute(
                    """
                    INSERT INTO vocabulary (
                        phrase, phrase_norm, base_form, translation, part_of_speech,
                        transcription, cefr_level, context_sentence, explanation,
                        nuances, examples_json, source_app, created_at,
                        last_reviewed_at, next_review_at, interval_days,
                        ease_factor, repetitions, lapses, mastery_status
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, 0.0, 2.5, 0, 0, 'new')
                    """,
                    (
                        phrase_clean,
                        norm,
                        entry.base_form,
                        entry.translation,
                        entry.part_of_speech,
                        entry.transcription,
                        entry.cefr_level,
                        entry.context_sentence,
                        entry.explanation,
                        entry.nuances,
                        examples_json,
                        entry.source_app,
                        now_iso,
                        entry.next_review_at or initial_due,
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM vocabulary WHERE id = ?", (cur.lastrowid,)
                ).fetchone()
        return self._row_to_entry(row)

    def get_by_id(self, entry_id: int) -> VocabEntry | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM vocabulary WHERE id = ?", (entry_id,)
            ).fetchone()
        return self._row_to_entry(row) if row else None

    def get_by_phrase(self, phrase: str) -> VocabEntry | None:
        norm = self._normalize(phrase)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM vocabulary WHERE phrase_norm = ?", (norm,)
            ).fetchone()
        return self._row_to_entry(row) if row else None

    def list_entries(
        self,
        *,
        search: str = "",
        status_filter: str = "all",
        limit: int = 500,
    ) -> list[VocabEntry]:
        clauses: list[str] = []
        params: list[Any] = []
        if search.strip():
            like = f"%{search.strip()}%"
            clauses.append(
                "(phrase LIKE ? OR translation LIKE ? OR context_sentence LIKE ? OR explanation LIKE ?)"
            )
            params.extend([like, like, like, like])
        if status_filter == "due":
            clauses.append("next_review_at <= ?")
            params.append(_to_iso(_utc_now()))
        elif status_filter in {"new", "learning", "review", "mastered"}:
            clauses.append("mastery_status = ?")
            params.append(status_filter)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM vocabulary {where_sql} ORDER BY created_at DESC LIMIT ?"
        params.append(limit)

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def get_due_entries(self, limit: int = 20, now: datetime | None = None) -> list[VocabEntry]:
        now_iso = _to_iso(now or _utc_now())
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM vocabulary
                WHERE next_review_at <= ?
                ORDER BY next_review_at ASC
                LIMIT ?
                """,
                (now_iso, limit),
            ).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def get_next_review_candidate(
        self, *, include_upcoming: bool = False, now: datetime | None = None
    ) -> VocabEntry | None:
        due = self.get_due_entries(limit=1, now=now)
        if due:
            return due[0]
        if not include_upcoming:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM vocabulary ORDER BY next_review_at ASC LIMIT 1"
            ).fetchone()
        return self._row_to_entry(row) if row else None

    def get_distractors(self, exclude_id: int, count: int = 3) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT translation FROM vocabulary
                WHERE id != ? AND translation != ''
                ORDER BY RANDOM()
                LIMIT ?
                """,
                (exclude_id, count),
            ).fetchall()
        return [str(r["translation"]) for r in rows]

    def get_recent_phrases(self, limit: int = 25) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT phrase FROM vocabulary ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [str(r["phrase"]) for r in rows]

    def record_review(
        self, entry_id: int, quality: int, now: datetime | None = None
    ) -> VocabEntry | None:
        entry = self.get_by_id(entry_id)
        if entry is None:
            return None
        update = compute_sm2_update(
            quality=quality,
            repetitions=entry.repetitions,
            interval_days=entry.interval_days,
            ease_factor=entry.ease_factor,
            lapses=entry.lapses,
            now=now,
        )
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE vocabulary
                SET repetitions = ?,
                    interval_days = ?,
                    ease_factor = ?,
                    lapses = ?,
                    mastery_status = ?,
                    last_reviewed_at = ?,
                    next_review_at = ?
                WHERE id = ?
                """,
                (
                    update["repetitions"],
                    update["interval_days"],
                    update["ease_factor"],
                    update["lapses"],
                    update["mastery_status"],
                    update["last_reviewed_at"],
                    update["next_review_at"],
                    entry_id,
                ),
            )
            conn.execute(
                "INSERT INTO review_log (vocab_id, quality, reviewed_at) VALUES (?, ?, ?)",
                (entry_id, int(quality), update["last_reviewed_at"]),
            )
        return self.get_by_id(entry_id)

    def update_entry_fields(
        self,
        entry_id: int,
        *,
        phrase: str,
        translation: str,
        context_sentence: str,
        explanation: str,
        nuances: str,
        cefr_level: str,
    ) -> VocabEntry | None:
        phrase_clean = " ".join(phrase.strip().split())
        if not phrase_clean:
            raise ValueError("Phrase cannot be empty")
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE vocabulary
                SET phrase = ?,
                    phrase_norm = ?,
                    translation = ?,
                    context_sentence = ?,
                    explanation = ?,
                    nuances = ?,
                    cefr_level = ?
                WHERE id = ?
                """,
                (
                    phrase_clean,
                    self._normalize(phrase_clean),
                    translation.strip(),
                    context_sentence.strip(),
                    explanation.strip(),
                    nuances.strip(),
                    cefr_level.strip() or "B1",
                    entry_id,
                ),
            )
        return self.get_by_id(entry_id)

    def reset_progress(self, entry_id: int) -> VocabEntry | None:
        now_iso = _to_iso(_utc_now())
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE vocabulary
                SET repetitions = 0,
                    interval_days = 0.0,
                    ease_factor = 2.5,
                    lapses = 0,
                    mastery_status = 'new',
                    last_reviewed_at = NULL,
                    next_review_at = ?
                WHERE id = ?
                """,
                (now_iso, entry_id),
            )
        return self.get_by_id(entry_id)

    def delete_entry(self, entry_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM vocabulary WHERE id = ?", (entry_id,))
            return cur.rowcount > 0

    def get_stats(self) -> dict[str, int]:
        now_iso = _to_iso(_utc_now())
        today_prefix = (_utc_now().date()).isoformat()
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM vocabulary").fetchone()[0]
            due = conn.execute(
                "SELECT COUNT(*) FROM vocabulary WHERE next_review_at <= ?",
                (now_iso,),
            ).fetchone()[0]
            mastered = conn.execute(
                "SELECT COUNT(*) FROM vocabulary WHERE mastery_status = 'mastered'"
            ).fetchone()[0]
            learning = conn.execute(
                "SELECT COUNT(*) FROM vocabulary WHERE mastery_status IN ('new', 'learning', 'review')"
            ).fetchone()[0]
            reviewed_today = conn.execute(
                "SELECT COUNT(*) FROM review_log WHERE reviewed_at LIKE ?",
                (f"{today_prefix}%",),
            ).fetchone()[0]
        return {
            "total": int(total),
            "due": int(due),
            "mastered": int(mastered),
            "learning": int(learning),
            "reviewed_today": int(reviewed_today),
        }

    def export_csv(self, destination: Path) -> int:
        entries = self.list_entries(limit=10000)
        with Path(destination).open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(
                [
                    "Phrase",
                    "Translation",
                    "Level",
                    "Context",
                    "Explanation",
                    "Nuances",
                    "Status",
                    "Repetitions",
                    "Next Review",
                ]
            )
            for e in entries:
                writer.writerow(
                    [
                        e.phrase,
                        e.translation,
                        e.cefr_level,
                        e.context_sentence,
                        e.explanation,
                        e.nuances,
                        e.mastery_status,
                        e.repetitions,
                        e.next_review_at,
                    ]
                )
        return len(entries)
