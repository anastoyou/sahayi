"""Tasks that start by themselves at a set time, while Sahayi is open."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from .config import data_dir

Repeat = Literal["once", "hourly", "daily", "weekly"]
STEPS = {
    "hourly": timedelta(hours=1),
    "daily": timedelta(days=1),
    "weekly": timedelta(weeks=1),
}
# A task such as "shut down at 11 pm" must not run when the app opens next morning.
LATE_LIMIT = timedelta(minutes=15)
MAX_SCHEDULES = 50

SCHEMA = """
CREATE TABLE IF NOT EXISTS schedules (
    id INTEGER PRIMARY KEY, task TEXT NOT NULL, due TEXT NOT NULL, repeat TEXT NOT NULL);
"""


class ScheduleStore:
    """Times are this PC's local time, to the second."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or data_dir() / "memory.db"
        with self._connect() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def add(self, task: str, due: datetime, repeat: Repeat = "once") -> int:
        if due.tzinfo is not None:
            due = due.astimezone().replace(tzinfo=None)
        if not task.strip():
            raise ValueError("The task is empty.")
        if due <= datetime.now():
            raise ValueError("That time has already passed.")
        if len(self.all()) >= MAX_SCHEDULES:
            raise ValueError("There are too many scheduled tasks. Cancel some first.")
        with self._connect() as db:
            return db.execute(
                "INSERT INTO schedules (task, due, repeat) VALUES (?, ?, ?)",
                (task.strip(), due.isoformat(timespec="seconds"), repeat),
            ).lastrowid

    def all(self) -> list[dict[str, Any]]:
        with self._connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM schedules ORDER BY due")]

    def cancel(self, identifier: int) -> bool:
        with self._connect() as db:
            query = "DELETE FROM schedules WHERE id = ?"
            return db.execute(query, (identifier,)).rowcount > 0

    def take_due(self, now: datetime | None = None) -> dict[str, Any] | None:
        """The next task whose time has come, moved on first so it runs only once."""
        now = now or datetime.now()
        row = next(iter(self.all()), None)
        if row is None:
            return None
        due = datetime.fromisoformat(row["due"])
        if due > now:
            return None
        late = now - due > LATE_LIMIT
        if row["repeat"] == "once":
            self.cancel(row["id"])
        else:
            step = STEPS[row["repeat"]]
            due += step * ((now - due) // step + 1)
            with self._connect() as db:
                db.execute(
                    "UPDATE schedules SET due = ? WHERE id = ?",
                    (due.isoformat(timespec="seconds"), row["id"]),
                )
        return {**row, "late": late}
