"""Long-term memory and conversation history in a local SQLite database."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import data_dir

SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY, text TEXT NOT NULL UNIQUE, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    conversation INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS checkpoints (
    conversation INTEGER PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
    summary TEXT NOT NULL, covered INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS messages_by_conversation ON messages(conversation, id);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class MemoryStore:
    """Opens a connection per operation, so any thread may use it."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or data_dir() / "memory.db"
        with self._connect() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def remember(self, text: str) -> int:
        text = text.strip()
        if not text:
            raise ValueError("There is nothing to remember")
        with self._connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO memories (text, created) VALUES (?, ?)",
                (text, _now()),
            )
            row = db.execute("SELECT id FROM memories WHERE text = ?", (text,))
            return row.fetchone()["id"]

    def recall(self, search: str = "", limit: int = 20) -> list[dict[str, Any]]:
        """Best matches first. Without search words, the newest memories."""
        with self._connect() as db:
            rows = [
                dict(row) for row in db.execute("SELECT * FROM memories ORDER BY id DESC")
            ]
        # Split on spaces and punctuation only: \\w would break Malayalam vowel signs.
        words = [w for w in re.split(r"[\s.,;:!?\"'()]+", search.casefold()) if w]
        if words:
            scored = [
                (sum(word in row["text"].casefold() for word in words), row)
                for row in rows
            ]
            scored.sort(key=lambda pair: -pair[0])
            rows = [row for score, row in scored if score]
        return rows[:limit]

    def forget(self, memory: int) -> bool:
        with self._connect() as db:
            return db.execute("DELETE FROM memories WHERE id = ?", (memory,)).rowcount > 0

    def new_conversation(self, title: str) -> int:
        with self._connect() as db:
            return db.execute(
                "INSERT INTO conversations (title, updated) VALUES (?, ?)",
                (title.strip()[:80] or "New chat", _now()),
            ).lastrowid

    def conversations(self) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM conversations ORDER BY updated DESC, id DESC")
            return [dict(row) for row in rows]

    def add_message(self, conversation: int, message: dict[str, Any]) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO messages (conversation, data) VALUES (?, ?)",
                (conversation, json.dumps(message, ensure_ascii=False)),
            )
            db.execute(
                "UPDATE conversations SET updated = ? WHERE id = ?",
                (_now(), conversation),
            )

    def messages(self, conversation: int) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT data FROM messages WHERE conversation = ? ORDER BY id",
                (conversation,),
            )
            return [json.loads(row["data"]) for row in rows]

    def checkpoint(self, conversation: int) -> tuple[str, int]:
        """The summary of the oldest messages, and how many messages it covers."""
        with self._connect() as db:
            row = db.execute(
                "SELECT summary, covered FROM checkpoints WHERE conversation = ?",
                (conversation,),
            ).fetchone()
        return (row["summary"], row["covered"]) if row else ("", 0)

    def save_checkpoint(self, conversation: int, summary: str, covered: int) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO checkpoints VALUES (?, ?, ?)",
                (conversation, summary, covered),
            )

    def delete_conversation(self, conversation: int) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM conversations WHERE id = ?", (conversation,))