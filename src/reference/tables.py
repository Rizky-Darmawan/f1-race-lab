"""Load meeting, session, and driver reference data into the shared SQLite database."""

import sqlite3
import types
from dataclasses import fields, is_dataclass
from typing import Any, Union, get_args

from src.message_store import MessageStore
from src.reference.driver import Driver, DriverData
from src.reference.meeting import Meeting, MeetingData
from src.reference.session import Session, SessionData

_SQLITE_TYPES: dict[type, str] = {
    bool: "INTEGER",
    int: "INTEGER",
    float: "REAL",
    str: "TEXT",
}


def _column_type(annotation: Any) -> tuple[str, bool]:
    """Return the SQLite type for a field, and whether the field may be empty."""
    if isinstance(annotation, types.UnionType) or getattr(annotation, "__origin__", None) is Union:
        members = [arg for arg in get_args(annotation) if arg is not type(None)]
        return _SQLITE_TYPES[members[0]], True
    return _SQLITE_TYPES[annotation], False


def _create_and_fill(
    connection: sqlite3.Connection,
    table: str,
    row_type: type,
    primary_key: tuple[str, ...],
    rows: list[Any],
) -> None:
    """Create ``table`` with one column per dataclass field, then insert ``rows``."""
    if not is_dataclass(row_type):
        raise TypeError(f"{row_type.__name__} is not a dataclass")
    definitions = []
    for field in fields(row_type):
        sql_type, nullable = _column_type(field.type)
        definitions.append(f"{field.name} {sql_type}{'' if nullable else ' NOT NULL'}")
    keys = ", ".join(primary_key)
    names = [field.name for field in fields(row_type)]
    connection.execute(f"CREATE TABLE {table} ({', '.join(definitions)}, PRIMARY KEY ({keys}))")
    connection.executemany(
        f"INSERT INTO {table} ({', '.join(names)}) VALUES ({', '.join('?' for _ in names)})",
        [tuple(getattr(row, name) for name in names) for row in rows],
    )
    print(f"reference loaded {len(rows)} row(s) into {table}")


class ReferenceTables:
    """Build the ``meeting``, ``session``, and ``driver`` tables once at startup.

    The tables go in the same in-memory database as the live message tables, so
    one query can join them. The rows are fetched from OpenF1 before anything is
    written, and written in one transaction.
    """

    def __init__(self, store: MessageStore, session_key: int) -> None:
        self._store = store
        self._session_key = session_key

    def load(self) -> None:
        """Fetch the reference rows and create the tables."""
        sessions = SessionData(self._session_key).construct_sessions_from_api()
        meetings: list[Meeting] = []
        for meeting_key in dict.fromkeys(session.meeting_key for session in sessions):
            meetings.extend(MeetingData(meeting_key).construct_meetings_from_api())
        drivers = DriverData(self._session_key).construct_drivers_from_api()
        connection = self._store.connect()
        try:
            with connection:
                _create_and_fill(connection, "meeting", Meeting, ("meeting_key",), meetings)
                _create_and_fill(connection, "session", Session, ("session_key",), sessions)
                _create_and_fill(
                    connection, "driver", Driver, ("session_key", "driver_number"), drivers
                )
        finally:
            connection.close()
