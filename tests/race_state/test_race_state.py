"""Tests for the RaceState umbrella."""

from datetime import UTC, datetime

from src.historical.interval import Interval, IntervalData
from src.historical.lap import Lap, LapData
from src.historical.pit import Pit, PitData
from src.historical.position import Position, PositionData
from src.historical.race_control import RaceControl, RaceControlData
from src.historical.stint import Stint, StintData
from src.race_state.driver_registry import DriverRegistry, DriverRow
from src.race_state.lap_pace import LapPace, SectorSplits, SplitFlags
from src.race_state.penalty_ledger import DriverViolations, PenaltyLedger
from src.race_state.pit_state import PitState, RejoinProjection
from src.race_state.race_control_state import RaceControlState
from src.race_state.race_state import RaceState
from src.race_state.session_clock import SafetyCarPeriod, SessionClock
from src.race_state.tyre_state import ActiveTyre, TyreState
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


def _lap(
    date_start: str,
    driver_number: int,
    lap_number: int,
    *,
    lap_duration: float | None = None,
    duration_sector_1: float | None = None,
    duration_sector_2: float | None = None,
    duration_sector_3: float | None = None,
) -> Lap:
    return Lap(
        date_start=date_start,
        driver_number=driver_number,
        duration_sector_1=duration_sector_1,
        duration_sector_2=duration_sector_2,
        duration_sector_3=duration_sector_3,
        i1_speed=None,
        i2_speed=None,
        is_pit_out_lap=False,
        lap_duration=lap_duration,
        lap_number=lap_number,
        meeting_key=1,
        segments_sector_1=None,
        segments_sector_2=None,
        segments_sector_3=None,
        session_key=2,
        st_speed=None,
    )


def _pit(date: str, driver_number: int, lap_number: int, pit_duration: float) -> Pit:
    return Pit(
        date=date,
        driver_number=driver_number,
        lane_duration=pit_duration,
        lap_number=lap_number,
        meeting_key=1,
        pit_duration=pit_duration,
        session_key=2,
        stop_duration=2.3,
    )


def _stint(
    driver_number: int,
    stint_number: int,
    lap_start: int,
    lap_end: int,
    *,
    compound: str = "SOFT",
    tyre_age_at_start: int = 0,
) -> Stint:
    return Stint(
        compound=compound,
        driver_number=driver_number,
        lap_end=lap_end,
        lap_start=lap_start,
        meeting_key=1,
        session_key=2,
        stint_number=stint_number,
        tyre_age_at_start=tyre_age_at_start,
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
    monkeypatch.setattr(StintData, "construct_stints_from_api", lambda self: [])
    monkeypatch.setattr(PitData, "construct_pits_from_api", lambda self: [])
    state = RaceState.create(11253, START)
    assert state.drivers[1] == DriverRow(
        driver_number=1,
        name_acronym="VER",
        full_name="Max Verstappen",
        team_name="Red Bull Racing",
        position=2,
        interval=0.8,
        gap_to_leader=0.8,
    )
    assert state.clock.current_lap == 4
    assert state.clock.total_laps == 12
    assert state.clock.flag == "GREEN"
    assert state.clock.safety_car_periods == [SafetyCarPeriod(kind="SC", start_lap=3, end_lap=5)]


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
    monkeypatch.setattr(StintData, "construct_stints_from_api", lambda self: [])
    monkeypatch.setattr(PitData, "construct_pits_from_api", lambda self: [])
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
    assert state.drivers[44].gap_to_leader == 0.4
    assert state.clock.current_lap == 5
    assert state.clock.flag == "YELLOW"


def test_apply_race_control_fills_the_violation_ledger_and_the_feed() -> None:
    """A live race-control message reaches the ledger and the broadcast feed."""
    state = RaceState(
        DriverRegistry({}),
        SessionClock(total_laps=57),
        LapPace(),
        TyreState(),
        PitState(),
        PenaltyLedger(),
        RaceControlState(),
    )
    state.apply(
        "race_control",
        {
            "category": "Other",
            "date": "2026-03-29T06:02:00+00:00",
            "driver_number": None,
            "flag": None,
            "lap_number": 5,
            "meeting_key": 1,
            "message": "INCIDENT INVOLVING CAR 44 (HAM) NOTED - CAUSING A COLLISION",
            "qualifying_phase": None,
            "scope": "Driver",
            "sector": None,
            "session_key": 2,
        },
    )
    assert state.penalties.get(44) == DriverViolations(
        driver_number=44,
        active_investigations=[(None, "CAUSING A COLLISION")],
    )
    assert [event.message for event in state.race_control.recent_events] == [
        "INCIDENT INVOLVING CAR 44 (HAM) NOTED - CAUSING A COLLISION"
    ]


def test_create_seeds_the_violation_ledger_and_the_feed(monkeypatch) -> None:
    """The ledger and the feed are seeded from race-control rows at or before start."""
    monkeypatch.setattr(
        DriverData,
        "construct_drivers_from_api",
        lambda self: [_driver(44, "Lewis Hamilton", "HAM", "Ferrari")],
    )
    monkeypatch.setattr(PositionData, "construct_positions_from_api", lambda self: [])
    monkeypatch.setattr(IntervalData, "construct_intervals_from_api", lambda self: [])
    monkeypatch.setattr(LapData, "construct_laps_from_api", lambda self: [])
    monkeypatch.setattr(
        RaceControlData,
        "construct_race_controls_from_api",
        lambda self: [
            _race_control(
                "2026-03-29T05:50:00+00:00",
                message="INCIDENT INVOLVING CAR 44 (HAM) NOTED - CAUSING A COLLISION",
                lap_number=8,
            ),
            _race_control(
                "2026-03-29T06:10:00+00:00",
                message="SAFETY CAR DEPLOYED",
                lap_number=12,
            ),
        ],
    )
    monkeypatch.setattr(StintData, "construct_stints_from_api", lambda self: [])
    monkeypatch.setattr(PitData, "construct_pits_from_api", lambda self: [])
    state = RaceState.create(11253, START)
    assert state.penalties.get(44) == DriverViolations(
        driver_number=44,
        active_investigations=[(None, "CAUSING A COLLISION")],
    )
    assert [event.message for event in state.race_control.recent_events] == [
        "INCIDENT INVOLVING CAR 44 (HAM) NOTED - CAUSING A COLLISION"
    ]


def _lap_message(
    driver_number: int,
    lap_number: int,
    date_start: str,
    lap_duration: float | None,
) -> dict:
    sector = 30.0 if lap_duration is not None else None
    return {
        "date_start": date_start,
        "driver_number": driver_number,
        "duration_sector_1": sector,
        "duration_sector_2": sector,
        "duration_sector_3": sector,
        "i1_speed": None,
        "i2_speed": None,
        "is_pit_out_lap": False,
        "lap_duration": lap_duration,
        "lap_number": lap_number,
        "meeting_key": 1,
        "segments_sector_1": None,
        "segments_sector_2": None,
        "segments_sector_3": None,
        "session_key": 2,
        "st_speed": None,
    }


def test_apply_appends_a_finished_lap_and_uses_the_new_order() -> None:
    """A finished lap joins the pace list, and a later pass changes who is ahead."""
    state = RaceState(
        DriverRegistry(
            {
                1: DriverRow(1, "VER", "Max Verstappen", "Red Bull Racing", 2, 0.0),
                44: DriverRow(44, "HAM", "Lewis Hamilton", "Ferrari", 1, 0.0),
            }
        ),
        SessionClock(total_laps=57),
        LapPace(),
        TyreState(),
        PitState(),
        PenaltyLedger(),
        RaceControlState(),
    )
    state.apply("lap", _lap_message(1, 1, "2026-03-29T06:01:00+00:00", None))
    assert state.pace.laps == []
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
        "position",
        {
            "date": "2026-03-29T06:01:00+00:00",
            "driver_number": 44,
            "meeting_key": 1,
            "position": 2,
            "session_key": 2,
        },
    )
    for lap_number in range(1, 4):
        minute = lap_number
        state.apply("lap", _lap_message(1, lap_number, f"2026-03-29T06:0{minute}:00+00:00", 90))
        state.apply("lap", _lap_message(44, lap_number, f"2026-03-29T06:1{minute}:00+00:00", 90))
    leader = [row for row in state.pace.laps if row.driver_number == 1][-1]
    behind = [row for row in state.pace.laps if row.driver_number == 44][-1]
    assert leader.lap_number == 3
    assert leader.is_valid_push_lap
    assert leader.sector_deltas_to_ahead == SectorSplits(None, None, None)
    assert behind.sector_deltas_to_leader == SectorSplits(0, 0, 0)
    assert behind.sector_deltas_to_ahead == SectorSplits(0, 0, 0)


def test_create_seeds_pace_from_finished_laps_before_start(monkeypatch) -> None:
    """Keep finished laps at or before start and leave later finishes out of the list."""
    monkeypatch.setattr(
        DriverData,
        "construct_drivers_from_api",
        lambda self: [_driver(44, "Lewis Hamilton", "HAM", "Ferrari")],
    )
    monkeypatch.setattr(
        PositionData,
        "construct_positions_from_api",
        lambda self: [_position("2026-03-29T05:10:00+00:00", 44, 1)],
    )
    monkeypatch.setattr(IntervalData, "construct_intervals_from_api", lambda self: [])
    monkeypatch.setattr(
        LapData,
        "construct_laps_from_api",
        lambda self: [
            _lap("2026-03-29T05:10:00+00:00", 44, 3),
            _lap(
                "2026-03-29T05:13:00+00:00",
                44,
                4,
                lap_duration=90,
                duration_sector_1=30,
                duration_sector_2=30,
                duration_sector_3=30,
            ),
            _lap(
                "2026-03-29T06:10:00+00:00",
                44,
                5,
                lap_duration=91,
                duration_sector_1=30,
                duration_sector_2=30,
                duration_sector_3=31,
            ),
        ],
    )
    monkeypatch.setattr(RaceControlData, "construct_race_controls_from_api", lambda self: [])
    monkeypatch.setattr(StintData, "construct_stints_from_api", lambda self: [])
    monkeypatch.setattr(PitData, "construct_pits_from_api", lambda self: [])
    state = RaceState.create(11253, START)
    assert [row.lap_number for row in state.pace.laps] == [4]
    assert state.pace.laps[0].is_valid_push_lap
    assert state.pace.laps[0].is_personal_best == SplitFlags(True, True, True, True)
    assert state.pace.laps[0].is_session_best == SplitFlags(True, True, True, True)


def test_create_seeds_tyres_from_stints_before_start(monkeypatch) -> None:
    """Keep dated stint snapshots at or before start and leave later finishes out."""
    monkeypatch.setattr(
        DriverData,
        "construct_drivers_from_api",
        lambda self: [_driver(44, "Lewis Hamilton", "HAM", "Ferrari")],
    )
    monkeypatch.setattr(
        PositionData,
        "construct_positions_from_api",
        lambda self: [_position("2026-03-29T05:10:00+00:00", 44, 1)],
    )
    monkeypatch.setattr(IntervalData, "construct_intervals_from_api", lambda self: [])
    monkeypatch.setattr(
        LapData,
        "construct_laps_from_api",
        lambda self: [
            _lap(
                "2026-03-29T05:13:00+00:00",
                44,
                4,
                lap_duration=90,
                duration_sector_1=30,
                duration_sector_2=30,
                duration_sector_3=30,
            ),
            _lap(
                "2026-03-29T06:10:00+00:00",
                44,
                5,
                lap_duration=91,
                duration_sector_1=30,
                duration_sector_2=30,
                duration_sector_3=31,
            ),
        ],
    )
    monkeypatch.setattr(RaceControlData, "construct_race_controls_from_api", lambda self: [])
    monkeypatch.setattr(
        StintData,
        "construct_stints_from_api",
        lambda self: [
            _stint(44, 1, 1, 4, compound="MEDIUM", tyre_age_at_start=3),
            _stint(44, 1, 1, 5, compound="MEDIUM", tyre_age_at_start=3),
        ],
    )
    monkeypatch.setattr(PitData, "construct_pits_from_api", lambda self: [])
    state = RaceState.create(11253, START)
    assert state.tyres.active_stint[44] == ActiveTyre(
        driver_number=44,
        compound="MEDIUM",
        stint_number=1,
        current_tyre_age=7,
    )
    assert state.tyres.completed_stints == []


def test_apply_stint_updates_active_tyre_state() -> None:
    """A live stint message, including the publisher date, updates the active tyre."""
    state = RaceState(
        DriverRegistry(
            {
                1: DriverRow(1, "VER", "Max Verstappen", "Red Bull Racing", 1, 0.0),
            }
        ),
        SessionClock(total_laps=57),
        LapPace(),
        TyreState(),
        PitState(),
        PenaltyLedger(),
        RaceControlState(),
    )
    state.apply(
        "stint",
        {
            "compound": "SOFT",
            "driver_number": 1,
            "lap_end": 1,
            "lap_start": 1,
            "meeting_key": 1,
            "session_key": 2,
            "stint_number": 1,
            "tyre_age_at_start": 0,
            "date": "2026-03-29T06:01:00+00:00",
        },
    )
    assert state.tyres.active_stint[1] == ActiveTyre(
        driver_number=1,
        compound="SOFT",
        stint_number=1,
        current_tyre_age=1,
    )


def test_apply_pit_updates_the_session_baseline() -> None:
    """A live pit message sets the pit-loss baseline and rebuilds rejoin rows."""
    state = RaceState(
        DriverRegistry(
            {
                1: DriverRow(1, "VER", "Max Verstappen", "Red Bull Racing", 1, 0.0, 0.0),
                44: DriverRow(44, "HAM", "Lewis Hamilton", "Ferrari", 2, 1.2, 1.2),
            }
        ),
        SessionClock(total_laps=57),
        LapPace(),
        TyreState(),
        PitState(),
        PenaltyLedger(),
        RaceControlState(),
    )
    state.apply(
        "pit",
        {
            "date": "2026-03-29T06:01:00+00:00",
            "driver_number": 44,
            "lane_duration": 22.0,
            "lap_number": 8,
            "meeting_key": 1,
            "pit_duration": 22.0,
            "session_key": 2,
            "stop_duration": 2.4,
        },
    )
    assert state.pits.session_pit_loss_baseline == 22.0
    assert state.pits.rejoin_projection[1] == RejoinProjection(1, 22.0, 2, False)
    assert state.pits.rejoin_projection[44] == RejoinProjection(44, 23.2, 2, False)


def test_create_seeds_pits_from_stops_before_start(monkeypatch) -> None:
    """Keep pit stops at or before start and leave later stops out of the baseline."""
    monkeypatch.setattr(
        DriverData,
        "construct_drivers_from_api",
        lambda self: [_driver(44, "Lewis Hamilton", "HAM", "Ferrari")],
    )
    monkeypatch.setattr(
        PositionData,
        "construct_positions_from_api",
        lambda self: [_position("2026-03-29T05:10:00+00:00", 44, 1)],
    )
    monkeypatch.setattr(IntervalData, "construct_intervals_from_api", lambda self: [])
    monkeypatch.setattr(LapData, "construct_laps_from_api", lambda self: [])
    monkeypatch.setattr(RaceControlData, "construct_race_controls_from_api", lambda self: [])
    monkeypatch.setattr(StintData, "construct_stints_from_api", lambda self: [])
    monkeypatch.setattr(
        PitData,
        "construct_pits_from_api",
        lambda self: [
            _pit("2026-03-29T05:40:00+00:00", 44, 8, 21.5),
            _pit("2026-03-29T06:10:00+00:00", 44, 20, 30.0),
        ],
    )
    state = RaceState.create(11253, START)
    assert state.pits.session_pit_loss_baseline == 21.5
    assert state.pits.rejoin_projection[44] == RejoinProjection(44, 21.5, 1, False)
