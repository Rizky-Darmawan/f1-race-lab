"""Tests for the RaceState umbrella."""

from datetime import UTC, datetime

from src.historical.interval import Interval, IntervalData
from src.historical.lap import Lap, LapData
from src.historical.position import Position, PositionData
from src.historical.race_control import RaceControl, RaceControlData
from src.race_state.driver_registry import DriverRow
from src.race_state.race_state import RaceState
from src.race_state.session_clock import SafetyCarRange
from src.reference.driver import Driver, DriverData

START = datetime(2026, 3, 29, 6, 0, 0, tzinfo=UTC)


def _driver(driver_number: int, full_name: str, name_acronym: str, team_name: str) -> Driver:
    return Driver(
        broadcast_name=full_name,
        driver_number=driver_number,
        first_name="",
        full_name=full_name,
        headshot_url="",
        last_name="",
        meeting_key=1,
        name_acronym=name_acronym,
        session_key=2,
        team_colour="",
        team_name=team_name,
    )


def _position(date: str, driver_number: int, position: int) -> Position:
    return Position(
        date=date,
        driver_number=driver_number,
        meeting_key=1,
        position=position,
        session_key=2,
    )


def _interval(date: str, driver_number: int, interval: float) -> Interval:
    return Interval(
        date=date,
        driver_number=driver_number,
        gap_to_leader=interval,
        interval=interval,
        meeting_key=1,
        session_key=2,
    )


def _lap(date_start: str, driver_number: int, lap_number: int) -> Lap:
    return Lap(
        date_start=date_start,
        driver_number=driver_number,
        duration_sector_1=None,
        duration_sector_2=None,
        duration_sector_3=None,
        i1_speed=None,
        i2_speed=None,
        is_pit_out_lap=False,
        lap_duration=None,
        lap_number=lap_number,
        meeting_key=1,
        segments_sector_1=None,
        segments_sector_2=None,
        segments_sector_3=None,
        session_key=2,
        st_speed=None,
    )


def _race_control(
    date: str,
    *,
    flag: str | None = None,
    message: str = "",
    lap_number: int | None = 1,
) -> RaceControl:
    return RaceControl(
        category="Flag",
        date=date,
        driver_number=None,
        flag=flag,
        lap_number=lap_number,
        meeting_key=1,
        message=message,
        qualifying_phase=None,
        scope="Track",
        sector=None,
        session_key=2,
    )


def test_create_seeds_registry_and_clock_from_history(monkeypatch) -> None:
    """Load both snapshots from rows at or before start, with total laps from the full feed."""
    monkeypatch.setattr(
        DriverData,
        "construct_drivers_from_api",
        lambda self: [
            _driver(1, "Max Verstappen", "VER", "Red Bull Racing"),
            _driver(44, "Lewis Hamilton", "HAM", "Ferrari"),
        ],
    )
    monkeypatch.setattr(
        PositionData,
        "construct_positions_from_api",
        lambda self: [
            _position("2026-03-29T05:10:00+00:00", 1, 2),
            _position("2026-03-29T05:10:00+00:00", 44, 1),
        ],
    )
    monkeypatch.setattr(
        IntervalData,
        "construct_intervals_from_api",
        lambda self: [_interval("2026-03-29T05:14:00+00:00", 1, 0.8)],
    )
    monkeypatch.setattr(
        LapData,
        "construct_laps_from_api",
        lambda self: [
            _lap("2026-03-29T05:13:00+00:00", 44, 4),
            _lap("2026-03-29T06:10:00+00:00", 44, 12),
        ],
    )
    monkeypatch.setattr(
        RaceControlData,
        "construct_race_controls_from_api",
        lambda self: [
            _race_control(
                "2026-03-29T05:20:00+00:00",
                message="SAFETY CAR DEPLOYED",
                lap_number=3,
            ),
            _race_control("2026-03-29T05:30:00+00:00", flag="GREEN", lap_number=5),
        ],
    )
    state = RaceState.create(11253, START)
    assert state.drivers[1] == DriverRow(
        driver_number=1,
        name_acronym="VER",
        full_name="Max Verstappen",
        team_name="Red Bull Racing",
        position=2,
        interval=0.8,
    )
    assert state.clock.current_lap == 4
    assert state.clock.total_laps == 12
    assert state.clock.flag == "GREEN"
    assert state.clock.safety_car_ranges == [SafetyCarRange(kind="SC", start_lap=3, end_lap=5)]


def test_apply_forwards_position_interval_lap_and_race_control(monkeypatch) -> None:
    """Each topic updates the child snapshot that owns that field."""
    monkeypatch.setattr(
        DriverData,
        "construct_drivers_from_api",
        lambda self: [
            _driver(1, "Max Verstappen", "VER", "Red Bull Racing"),
            _driver(44, "Lewis Hamilton", "HAM", "Ferrari"),
        ],
    )
    monkeypatch.setattr(
        PositionData,
        "construct_positions_from_api",
        lambda self: [
            _position("2026-03-29T05:10:00+00:00", 1, 2),
            _position("2026-03-29T05:10:00+00:00", 44, 1),
        ],
    )
    monkeypatch.setattr(IntervalData, "construct_intervals_from_api", lambda self: [])
    monkeypatch.setattr(
        LapData,
        "construct_laps_from_api",
        lambda self: [_lap("2026-03-29T05:13:00+00:00", 44, 3)],
    )
    monkeypatch.setattr(RaceControlData, "construct_race_controls_from_api", lambda self: [])
    state = RaceState.create(11253, START)
    state.apply(
        "position",
        {
            "date": "2026-03-29T06:01:00+00:00",
            "driver_number": 1,
            "meeting_key": 1,
            "position": 1,
            "session_key": 2,
        },
    )
    state.apply(
        "interval",
        {
            "date": "2026-03-29T06:01:00+00:00",
            "driver_number": 44,
            "gap_to_leader": 0.4,
            "interval": 0.4,
            "meeting_key": 1,
            "session_key": 2,
        },
    )
    state.apply(
        "lap",
        {
            "date_start": "2026-03-29T06:01:00+00:00",
            "driver_number": 1,
            "duration_sector_1": None,
            "duration_sector_2": None,
            "duration_sector_3": None,
            "i1_speed": None,
            "i2_speed": None,
            "is_pit_out_lap": False,
            "lap_duration": None,
            "lap_number": 5,
            "meeting_key": 1,
            "segments_sector_1": None,
            "segments_sector_2": None,
            "segments_sector_3": None,
            "session_key": 2,
            "st_speed": None,
        },
    )
    state.apply(
        "race_control",
        {
            "category": "Flag",
            "date": "2026-03-29T06:02:00+00:00",
            "driver_number": None,
            "flag": "YELLOW",
            "lap_number": 5,
            "meeting_key": 1,
            "message": "YELLOW FLAG",
            "qualifying_phase": None,
            "scope": "Track",
            "sector": None,
            "session_key": 2,
        },
    )
    assert state.drivers[1].position == 1
    assert state.drivers[44].interval == 0.4
    assert state.clock.current_lap == 5
    assert state.clock.flag == "YELLOW"
