"""Tests for the in-memory SQLite message store."""

import asyncio
import sqlite3

import pytest

from src.message_store import TABLES, MessageStore

_POSITION = {
    "date": "2026-03-29T05:15:00+00:00",
    "driver_number": 1,
    "meeting_key": 10,
    "position": 3,
    "session_key": 20,
}
_PIT = {
    "date": "2026-03-29T05:15:01+00:00",
    "driver_number": 44,
    "lane_duration": 21.4,
    "lap_number": 4,
    "meeting_key": 10,
    "pit_duration": 24.1,
    "session_key": 20,
    "stop_duration": None,
}


def _query(store: MessageStore, sql: str) -> list[sqlite3.Row]:
    connection = store.connect()
    connection.row_factory = sqlite3.Row
    try:
        return connection.execute(sql).fetchall()
    finally:
        connection.close()


def test_every_topic_has_a_table() -> None:
    """One table per topic, and no interval table."""
    assert TABLES == ("lap", "position", "overtake", "pit", "stint")


def test_nothing_is_written_until_a_flush() -> None:
    """Queued messages stay out of the database until the writer runs."""
    store = MessageStore()
    store.put("position", _POSITION)
    assert _query(store, "SELECT * FROM position") == []


def test_flush_writes_each_field_to_its_own_column() -> None:
    """Spread each message across the columns of the table for its topic."""

    async def scenario() -> None:
        store = MessageStore()
        store.put("position", _POSITION)
        store.put("position", {**_POSITION, "position": 2})
        store.put("pit", _PIT)
        await store.flush()
        positions = _query(store, "SELECT * FROM position ORDER BY id")
        assert [dict(row) | {"id": 0} for row in positions] == [
            _POSITION | {"id": 0},
            _POSITION | {"position": 2, "id": 0},
        ]
        pit = _query(store, "SELECT * FROM pit")
        assert [dict(row) | {"id": 0} for row in pit] == [_PIT | {"id": 0}]
        assert _query(store, "SELECT * FROM stint") == []
        await store.flush()
        assert len(_query(store, "SELECT * FROM position")) == 2
        await store.close()

    asyncio.run(scenario())


def test_lists_become_json_text_and_nulls_stay_null() -> None:
    """Lap segments are stored as JSON text, and missing durations as NULL."""

    async def scenario() -> None:
        store = MessageStore()
        store.put(
            "lap",
            {
                "date_start": "2026-03-29T05:15:00+00:00",
                "driver_number": 1,
                "duration_sector_1": 30.5,
                "duration_sector_2": None,
                "duration_sector_3": None,
                "i1_speed": None,
                "i2_speed": None,
                "is_pit_out_lap": True,
                "lap_duration": None,
                "lap_number": 5,
                "meeting_key": 10,
                "segments_sector_1": [2048, 2049],
                "segments_sector_2": None,
                "segments_sector_3": None,
                "session_key": 20,
                "st_speed": None,
            },
        )
        await store.flush()
        (row,) = _query(store, "SELECT * FROM lap")
        assert row["duration_sector_1"] == 30.5
        assert row["duration_sector_2"] is None
        assert row["is_pit_out_lap"] == 1
        assert row["segments_sector_1"] == "[2048, 2049]"
        assert row["segments_sector_2"] is None
        await store.close()

    asyncio.run(scenario())


def test_run_flushes_on_the_interval() -> None:
    """The background task writes the queue without an explicit flush."""

    async def scenario() -> None:
        store = MessageStore(flush_interval=0.05)
        task = asyncio.create_task(store.run())
        store.put("position", _POSITION)
        await asyncio.sleep(0.3)
        assert len(_query(store, "SELECT * FROM position")) == 1
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        await store.close()

    asyncio.run(scenario())


def test_close_flushes_pending_messages() -> None:
    """Messages queued just before shutdown are still written."""

    async def scenario() -> None:
        store = MessageStore()
        reader = store.connect()
        store.put("position", _POSITION)
        await store.close()
        assert reader.execute("SELECT COUNT(*) FROM position").fetchone() == (1,)
        reader.close()

    asyncio.run(scenario())


def test_unknown_topic_is_rejected() -> None:
    """Only topics with a table can be queued."""
    store = MessageStore()
    with pytest.raises(ValueError, match="no table"):
        store.put("interval", {})


def test_backfill_writes_all_rows_in_the_given_order() -> None:
    """Insert earlier messages immediately, oldest first, without the queue."""
    store = MessageStore()
    store.backfill("position", [_POSITION, {**_POSITION, "position": 2}])
    rows = _query(store, "SELECT position FROM position ORDER BY id")
    assert [row["position"] for row in rows] == [3, 2]


def test_backfill_encodes_lists_as_json_text() -> None:
    """Use the same column mapping as live messages."""
    store = MessageStore()
    store.backfill(
        "lap",
        [
            {
                "date_start": "2026-03-29T05:15:00+00:00",
                "driver_number": 1,
                "is_pit_out_lap": False,
                "lap_number": 5,
                "meeting_key": 10,
                "segments_sector_1": [2048, 2049],
                "session_key": 20,
            }
        ],
    )
    (row,) = _query(store, "SELECT segments_sector_1, segments_sector_2 FROM lap")
    assert row["segments_sector_1"] == "[2048, 2049]"
    assert row["segments_sector_2"] is None


def test_backfill_rejects_an_unknown_topic() -> None:
    """Only topics with a table can be backfilled."""
    store = MessageStore()
    with pytest.raises(ValueError, match="no table"):
        store.backfill("interval", [{}])
