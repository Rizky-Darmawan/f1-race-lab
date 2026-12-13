"""Keep every live message in an in-memory SQLite database, written in batches."""

import asyncio
import json
import sqlite3
import uuid
from typing import Any

_FLUSH_INTERVAL_SECONDS = 10.0
_MAX_PENDING = 5000

_SCHEMA: dict[str, dict[str, str]] = {
    "lap": {
        "date_start": "TEXT NOT NULL",
        "driver_number": "INTEGER NOT NULL",
        "duration_sector_1": "REAL",
        "duration_sector_2": "REAL",
        "duration_sector_3": "REAL",
        "i1_speed": "INTEGER",
        "i2_speed": "INTEGER",
        "is_pit_out_lap": "INTEGER NOT NULL",
        "lap_duration": "REAL",
        "lap_number": "INTEGER NOT NULL",
        "meeting_key": "INTEGER NOT NULL",
        "segments_sector_1": "TEXT",
        "segments_sector_2": "TEXT",
        "segments_sector_3": "TEXT",
        "session_key": "INTEGER NOT NULL",
        "st_speed": "INTEGER",
    },
    "position": {
        "date": "TEXT NOT NULL",
        "driver_number": "INTEGER NOT NULL",
        "meeting_key": "INTEGER NOT NULL",
        "position": "INTEGER NOT NULL",
        "session_key": "INTEGER NOT NULL",
    },
    "overtake": {
        "date": "TEXT NOT NULL",
        "meeting_key": "INTEGER NOT NULL",
        "overtaken_driver_number": "INTEGER NOT NULL",
        "overtaking_driver_number": "INTEGER NOT NULL",
        "position": "INTEGER NOT NULL",
        "session_key": "INTEGER NOT NULL",
    },
    "pit": {
        "date": "TEXT NOT NULL",
        "driver_number": "INTEGER NOT NULL",
        "lane_duration": "REAL NOT NULL",
        "lap_number": "INTEGER NOT NULL",
        "meeting_key": "INTEGER NOT NULL",
        "pit_duration": "REAL NOT NULL",
        "session_key": "INTEGER NOT NULL",
        "stop_duration": "REAL",
    },
    "stint": {
        "date": "TEXT",
        "compound": "TEXT NOT NULL",
        "driver_number": "INTEGER NOT NULL",
        "lap_end": "INTEGER",
        "lap_start": "INTEGER NOT NULL",
        "meeting_key": "INTEGER NOT NULL",
        "session_key": "INTEGER NOT NULL",
        "stint_number": "INTEGER NOT NULL",
        "tyre_age_at_start": "INTEGER NOT NULL",
    },
}

# The columns a reader filters on most: who, and when.
_INDEX: dict[str, tuple[str, str]] = {
    "lap": ("driver_number", "date_start"),
    "position": ("driver_number", "date"),
    "overtake": ("overtaking_driver_number", "date"),
    "pit": ("driver_number", "date"),
    "stint": ("driver_number", "date"),
}

TABLES = tuple(_SCHEMA)

_Row = tuple[str, tuple[Any, ...]]


def _encode(value: Any) -> Any:
    """Keep scalars as they are and store list fields, such as lap segments, as JSON text."""
    if isinstance(value, (list, dict)):
        return json.dumps(value)
    return value


class MessageStore:
    """Queue messages and write them to SQLite on a timer.

    Each topic in ``TABLES`` has its own table, with one column per message field.
    List fields, such as lap ``segments_sector_*``, are stored as JSON text.

    ``put`` only appends to a queue, so the caller never waits on the database.
    ``run`` wakes every ``flush_interval`` seconds, drains the queue, and writes
    the batch in one transaction on a worker thread. Readers can open their own
    connection with ``connect`` and see data up to one interval old.
    """

    def __init__(self, flush_interval: float = _FLUSH_INTERVAL_SECONDS) -> None:
        self._flush_interval = flush_interval
        self._uri = f"file:f1_{uuid.uuid4().hex}?mode=memory&cache=shared"
        self._connection = sqlite3.connect(self._uri, uri=True, check_same_thread=False)
        self._connection.execute("PRAGMA synchronous=OFF")
        self._connection.execute("PRAGMA journal_mode=MEMORY")
        self._inserts: dict[str, str] = {}
        for table, columns in _SCHEMA.items():
            definitions = ", ".join(f"{name} {kind}" for name, kind in columns.items())
            self._connection.execute(
                f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, {definitions})"
            )
            who, when = _INDEX[table]
            self._connection.execute(f"CREATE INDEX {table}_lookup ON {table} ({who}, {when})")
            names = ", ".join(columns)
            marks = ", ".join("?" for _ in columns)
            self._inserts[table] = f"INSERT INTO {table} ({names}) VALUES ({marks})"
        self._connection.commit()
        self._queue: asyncio.Queue[_Row] = asyncio.Queue()
        self._flush_lock = asyncio.Lock()

    def connect(self) -> sqlite3.Connection:
        """Open a reader connection to the same in-memory database."""
        return sqlite3.connect(self._uri, uri=True, check_same_thread=False)

    def put(self, topic: str, message: dict[str, Any]) -> None:
        """Queue one message for the table named after its topic.

        Fields the table has no column for are ignored. Columns the message
        lacks are stored as NULL.
        """
        self._queue.put_nowait(self._encode_row(topic, message))

    def _encode_row(self, topic: str, message: dict[str, Any]) -> _Row:
        columns = _SCHEMA.get(topic)
        if columns is None:
            raise ValueError(f"no table for topic {topic!r}")
        return topic, tuple(_encode(message.get(name)) for name in columns)

    def backfill(self, topic: str, messages: list[dict[str, Any]]) -> None:
        """Write earlier messages straight into the table for ``topic``.

        Meant for startup, before ``run`` starts. The rows go in the order
        given, so pass them oldest first and later live rows get higher ids.
        """
        rows = [self._encode_row(topic, message) for message in messages]
        if rows:
            self._write(rows, "backfilled")

    def _drain(self) -> list[_Row]:
        rows: list[_Row] = []
        while True:
            try:
                rows.append(self._queue.get_nowait())
            except asyncio.QueueEmpty:
                return rows

    def _write(self, rows: list[_Row], verb: str = "wrote") -> None:
        by_table: dict[str, list[tuple[Any, ...]]] = {}
        for topic, values in rows:
            by_table.setdefault(topic, []).append(values)
        with self._connection:
            for table, values in by_table.items():
                self._connection.executemany(self._inserts[table], values)
                print(f"store {verb} {len(values)} row(s) to {table}")

    async def flush(self) -> None:
        """Write everything queued so far."""
        async with self._flush_lock:
            rows = self._drain()
            if rows:
                await asyncio.to_thread(self._write, rows)

    async def run(self) -> None:
        """Flush on a timer until cancelled."""
        while True:
            waited = 0.0
            while waited < self._flush_interval and self._queue.qsize() < _MAX_PENDING:
                step = min(1.0, self._flush_interval - waited)
                await asyncio.sleep(step)
                waited += step
            try:
                await self.flush()
            except sqlite3.Error as error:
                print(f"message store flush failed: {error}")

    async def close(self) -> None:
        """Write what is left and close the connection."""
        await self.flush()
        self._connection.close()
