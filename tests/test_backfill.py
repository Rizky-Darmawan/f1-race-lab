"""Tests for filling the running-data tables up to the start time."""

import asyncio
import sqlite3
from datetime import UTC, datetime

import pytest

from src.historical.backfill import Backfill
from src.historical.lap import Lap, LapData
from src.historical.overtake import Overtake, OvertakeData
from src.historical.pit import Pit, PitData
from src.historical.position import Position, PositionData
from src.historical.stint import Stint, StintData
from src.message_store import MessageStore

START = datetime(2026, 3, 29, 6, 0, 0, tzinfo=UTC)
BEFORE = "2026-03-29T05:59:00+00:00"
AT_START = "2026-03-29T06:00:00+00:00"
AFTER = "2026-03-29T06:00:01+00:00"
NAIVE_BEFORE = "2026-03-29T05:58:00"


def _lap(date_start: str, lap_number: int, lap_duration: float | None) -> Lap:
    return Lap(
        date_start=date_start,
        driver_number=1,
        duration_sector_1=None,
        duration_sector_2=None,
        duration_sector_3=None,
        i1_speed=None,
        i2_speed=None,
        is_pit_out_lap=False,
        lap_duration=lap_duration,
        lap_number=lap_number,
        meeting_key=10,
        segments_sector_1=[2048, 2049],
        segments_sector_2=None,
        segments_sector_3=None,
        session_key=20,
        st_speed=None,
    )


def _position(date: str, position: int) -> Position:
    return Position(date=date, driver_number=1, meeting_key=10, position=position, session_key=20)


def _stint(lap_end: int | None, stint_number: int) -> Stint:
    return Stint(
        compound="SOFT",
        driver_number=1,
        lap_end=lap_end,
        lap_start=1,
        meeting_key=10,
        session_key=20,
        stint_number=stint_number,
        tyre_age_at_start=6,
    )


@pytest.fixture
def fetched(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace the five OpenF1 fetches with rows on both sides of the start."""
    laps = [
        _lap("2026-03-29T06:00:30+00:00", 4, 90.0),
        _lap("2026-03-29T05:58:30+00:00", 3, None),
        _lap("2026-03-29T05:59:30+00:00", 3, 90.0),
    ]
    positions = [
        _position(AFTER, 3),
        _position(AT_START, 2),
        _position(BEFORE, 1),
        _position(NAIVE_BEFORE, 4),
    ]
    overtakes = [
        Overtake(
            date=date,
            meeting_key=10,
            overtaken_driver_number=63,
            overtaking_driver_number=1,
            position=position,
            session_key=20,
        )
        for date, position in [(AFTER, 5), (BEFORE, 6)]
    ]
    pits = [
        Pit(
            date=date,
            driver_number=1,
            lane_duration=21.4,
            lap_number=3,
            meeting_key=10,
            pit_duration=24.1,
            session_key=20,
            stop_duration=None,
        )
        for date in (AFTER, AT_START)
    ]
    stints = [_stint(4, 3), _stint(3, 2), _stint(None, 1), _stint(9, 4)]
    monkeypatch.setattr(LapData, "construct_laps_from_api", lambda self: laps)
    monkeypatch.setattr(PositionData, "construct_positions_from_api", lambda self: positions)
    monkeypatch.setattr(OvertakeData, "construct_overtakes_from_api", lambda self: overtakes)
    monkeypatch.setattr(PitData, "construct_pits_from_api", lambda self: pits)
    monkeypatch.setattr(StintData, "construct_stints_from_api", lambda self: stints)


def _rows(store: MessageStore, sql: str) -> list[tuple[object, ...]]:
    reader = store.connect()
    try:
        return reader.execute(sql).fetchall()
    finally:
        reader.close()


def test_rows_up_to_and_including_the_start_are_loaded_oldest_first(fetched: None) -> None:
    """Keep rows at or before the start, and drop later ones."""
    store = MessageStore()
    Backfill(store, 20, START).load()
    assert _rows(store, "SELECT date, position FROM position ORDER BY id") == [
        (NAIVE_BEFORE, 4),
        (BEFORE, 1),
        (AT_START, 2),
    ]
    assert _rows(store, "SELECT date_start, lap_number FROM lap ORDER BY id") == [
        ("2026-03-29T05:58:30+00:00", 3),
        ("2026-03-29T05:59:30+00:00", 3),
    ]
    assert _rows(store, "SELECT date, position FROM overtake") == [(BEFORE, 6)]
    assert _rows(store, "SELECT date FROM pit") == [(AT_START,)]


def test_lap_segments_are_kept_as_json_text(fetched: None) -> None:
    """Spread lap fields into columns just as live lap messages are."""
    store = MessageStore()
    Backfill(store, 20, START).load()
    assert _rows(store, "SELECT segments_sector_1, segments_sector_2 FROM lap LIMIT 1") == [
        ("[2048, 2049]", None)
    ]


def test_a_start_without_a_timezone_counts_as_utc(fetched: None) -> None:
    """Compare a naive start in UTC, like the rest of the startup code."""
    store = MessageStore()
    Backfill(store, 20, datetime(2026, 3, 29, 6, 0, 0)).load()
    assert len(_rows(store, "SELECT * FROM position")) == 3


def test_stints_are_dated_at_the_lap_they_reached_and_only_if_finished(fetched: None) -> None:
    """Only a stint whose lap finished by the start is kept, dated at that finish."""
    store = MessageStore()
    Backfill(store, 20, START).load()
    assert _rows(store, "SELECT date, lap_end, stint_number FROM stint") == [
        ("2026-03-29T05:59:30+00:00", 3, 2)
    ]


def test_live_rows_follow_the_backfilled_rows(fetched: None) -> None:
    """A message written after the backfill gets a later id than every backfilled row."""

    async def scenario() -> list[tuple[object, ...]]:
        store = MessageStore()
        Backfill(store, 20, START).load()
        store.put("position", _position(AFTER, 3).__dict__)
        await store.flush()
        try:
            return _rows(store, "SELECT position FROM position ORDER BY id")
        finally:
            await store.close()

    assert asyncio.run(scenario()) == [(4,), (1,), (2,), (3,)]


def test_interval_has_no_table(fetched: None) -> None:
    """Interval messages are not stored."""
    store = MessageStore()
    Backfill(store, 20, START).load()
    with pytest.raises(sqlite3.OperationalError):
        _rows(store, "SELECT * FROM interval")
