"""Tests for the session pit-loss baseline and live rejoin projections."""

from datetime import UTC, datetime

from src.historical.lap import Lap
from src.historical.pit import Pit
from src.race_state.driver_registry import DriverRegistry, DriverRow
from src.race_state.lap_pace import LapPace
from src.race_state.penalty_ledger import PenaltyLedger
from src.race_state.pit_state import PitState, PitStop, RejoinProjection
from src.race_state.race_control_state import RaceControlState
from src.race_state.race_state import RaceState
from src.race_state.session_clock import SessionClock
from src.race_state.tyre_state import TyreState

START = datetime(2026, 3, 29, 6, 0, 0, tzinfo=UTC)


def _at(minute: int, second: int = 0) -> str:
    return f"2026-03-29T06:{minute:02d}:{second:02d}+00:00"


def _clock() -> SessionClock:
    return SessionClock(total_laps=57)


def _row(
    driver_number: int,
    position: int,
    gap_to_leader: float,
    name: str = "Driver",
) -> DriverRow:
    return DriverRow(
        driver_number=driver_number,
        name_acronym=name[:3].upper(),
        full_name=name,
        team_name="Team",
        position=position,
        interval=gap_to_leader,
        gap_to_leader=gap_to_leader,
    )


def _registry(*rows: DriverRow) -> DriverRegistry:
    return DriverRegistry({row.driver_number: row for row in rows})


def _lap(
    finish: str,
    driver_number: int,
    lap_number: int,
    lap_duration: float | None = 90.0,
    *,
    pit_out: bool = False,
) -> Lap:
    sector = None if lap_duration is None else lap_duration / 3
    return Lap(
        date_start=finish,
        driver_number=driver_number,
        duration_sector_1=sector,
        duration_sector_2=sector,
        duration_sector_3=sector,
        i1_speed=None,
        i2_speed=None,
        is_pit_out_lap=pit_out,
        lap_duration=lap_duration,
        lap_number=lap_number,
        meeting_key=1,
        segments_sector_1=None,
        segments_sector_2=None,
        segments_sector_3=None,
        session_key=2,
        st_speed=None,
    )


def _pit(
    date: str,
    driver_number: int,
    lap_number: int,
    pit_duration: float,
) -> Pit:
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


def _apply_lap(
    pace: LapPace,
    pits: PitState,
    clock: SessionClock,
    drivers: DriverRegistry,
    lap: Lap,
) -> None:
    pace.apply_lap(lap, clock)
    pits.apply_lap(lap, pace, clock, drivers)


def _finish_clean_laps(
    pace: LapPace,
    pits: PitState,
    clock: SessionClock,
    drivers: DriverRegistry,
    driver_number: int,
    count: int,
    duration: float,
    start_lap: int = 1,
    start_minute: int = 1,
) -> None:
    for offset in range(count):
        _apply_lap(
            pace,
            pits,
            clock,
            drivers,
            _lap(_at(start_minute + offset), driver_number, start_lap + offset, duration),
        )


def test_baseline_is_none_before_any_pit() -> None:
    """Leave the session baseline unset until the first numeric pit duration."""
    pits = PitState()
    drivers = _registry(_row(1, 1, 0.0, "Max Verstappen"))
    pits.refresh_driver_projected_position(drivers, LapPace())
    assert pits.session_pit_loss_baseline is None
    assert pits.session_median_pit_duration is None
    assert pits.get_pits_of_driver(1) == []
    assert pits.rejoin_projection[1] == RejoinProjection(1, None, None, False)


def test_median_pit_duration_ignores_a_slow_outlier() -> None:
    """Use the session median so one long stop does not set the baseline."""
    pits = PitState()
    pace = LapPace()
    clock = _clock()
    drivers = _registry(_row(1, 1, 0.0, "Max Verstappen"))
    for duration in (22.0, 22.4, 40.0):
        pits.apply_pit(_pit(_at(10), 1, 8, duration), pace, clock, drivers)
    assert pits.session_pit_loss_baseline == 22.4
    assert pits.session_median_pit_duration == 22.4


def test_get_pits_of_driver_returns_only_that_drivers_stops() -> None:
    """Keep each recorded stop on the driver who made it, oldest first."""
    pits = PitState()
    pace = LapPace()
    clock = _clock()
    drivers = _registry(
        _row(1, 1, 0.0, "Max Verstappen"),
        _row(44, 2, 5.0, "Lewis Hamilton"),
    )
    pits.apply_pit(_pit(_at(10), 1, 8, 22.0), pace, clock, drivers)
    pits.apply_pit(_pit(_at(11), 44, 9, 23.1), pace, clock, drivers)
    pits.apply_pit(_pit(_at(12), 1, 20, 21.8), pace, clock, drivers)
    assert pits.get_pits_of_driver(1) == [
        PitStop(driver_number=1, lap_number=8, pit_duration=22.0),
        PitStop(driver_number=1, lap_number=20, pit_duration=21.8),
    ]
    assert pits.get_pits_of_driver(44) == [
        PitStop(driver_number=44, lap_number=9, pit_duration=23.1),
    ]
    assert pits.get_pits_of_driver(16) == []


def test_in_out_lap_offset_compares_in_and_out_laps_with_clean_pace() -> None:
    """Add the in-lap and out-lap loss beyond clean pace, minus pit-lane time."""
    pits = PitState()
    pace = LapPace()
    clock = _clock()
    drivers = _registry(_row(44, 1, 0.0, "Lewis Hamilton"))
    _finish_clean_laps(pace, pits, clock, drivers, 44, 3, 90.0)
    _apply_lap(pace, pits, clock, drivers, _lap(_at(4), 44, 4, 110.0))
    pits.apply_pit(_pit(_at(5), 44, 4, 22.0), pace, clock, drivers)
    assert pits.session_pit_loss_baseline == 22.0
    _apply_lap(pace, pits, clock, drivers, _lap(_at(6), 44, 5, None, pit_out=True))
    _apply_lap(pace, pits, clock, drivers, _lap(_at(8), 44, 5, 112.0, pit_out=True))
    # clean 90; in-lap +20; out-lap +22; minus 22s lane time => offset 20
    assert pits.session_pit_loss_baseline == 42.0
    assert pits.session_median_pit_duration == 22.0


def test_rejoin_gap_adds_the_baseline_to_the_gap_to_leader() -> None:
    """Project each on-track driver to their current gap plus the pit-loss baseline."""
    pits = PitState()
    pace = LapPace()
    clock = _clock()
    drivers = _registry(
        _row(1, 1, 0.0, "Max Verstappen"),
        _row(44, 2, 5.0, "Lewis Hamilton"),
        _row(16, 3, 12.0, "Charles Leclerc"),
    )
    pits.apply_pit(_pit(_at(10), 1, 8, 22.0), pace, clock, drivers)
    assert pits.rejoin_projection[1].projected_rejoin_gap_to_leader == 22.0
    assert pits.rejoin_projection[44].projected_rejoin_gap_to_leader == 27.0
    assert pits.rejoin_projection[16].projected_rejoin_gap_to_leader == 34.0


def test_rejoin_position_counts_cars_still_ahead_on_frozen_gaps() -> None:
    """Place the pitting driver by how many other cars still have a smaller gap."""
    pits = PitState()
    pace = LapPace()
    clock = _clock()
    drivers = _registry(
        _row(1, 1, 0.0, "Max Verstappen"),
        _row(44, 2, 5.0, "Lewis Hamilton"),
        _row(16, 3, 12.0, "Charles Leclerc"),
    )
    pits.apply_pit(_pit(_at(10), 44, 8, 22.0), pace, clock, drivers)
    assert pits.rejoin_projection[44].projected_rejoin_position == 3
    assert pits.rejoin_projection[1].projected_rejoin_position == 3
    assert pits.rejoin_projection[16].projected_rejoin_position == 3


def test_traffic_alert_when_rejoin_is_within_1_5s_of_a_slower_car() -> None:
    """Flag traffic only when the car ahead is slower on rolling-3 push pace."""
    pits = PitState()
    pace = LapPace()
    clock = _clock()
    drivers = _registry(
        _row(1, 1, 0.0, "Max Verstappen"),
        _row(44, 2, 21.6, "Lewis Hamilton"),
    )
    _finish_clean_laps(pace, pits, clock, drivers, 1, 3, 92.0, start_minute=1)
    _finish_clean_laps(pace, pits, clock, drivers, 44, 3, 90.0, start_minute=1)
    pits.apply_pit(_pit(_at(10), 44, 8, 22.0), pace, clock, drivers)
    # HAM projected 43.6, more than 1.5s behind the leader
    assert pits.rejoin_projection[44].rejoin_traffic_alert is False

    drivers[1].position = 2
    drivers[1].gap_to_leader = 21.6
    drivers[44].position = 1
    drivers[44].gap_to_leader = 0.0
    pits.apply_lap(_lap(_at(11), 44, 4, 90.0), pace, clock, drivers)
    # HAM projected 22.0; VER at 21.6 is 0.4s ahead and slower (92 vs 90)
    assert pits.rejoin_projection[44].projected_rejoin_gap_to_leader == 22.0
    assert pits.rejoin_projection[44].rejoin_traffic_alert is True


def test_traffic_alert_stays_clear_when_the_car_ahead_is_faster() -> None:
    """Do not flag traffic when the projected gap is close but the car ahead is faster."""
    pits = PitState()
    pace = LapPace()
    clock = _clock()
    drivers = _registry(
        _row(1, 1, 0.0, "Max Verstappen"),
        _row(44, 2, 21.6, "Lewis Hamilton"),
    )
    _finish_clean_laps(pace, pits, clock, drivers, 1, 3, 91.0, start_minute=1)
    _finish_clean_laps(pace, pits, clock, drivers, 44, 3, 89.0, start_minute=1)
    pits.apply_pit(_pit(_at(10), 1, 8, 22.0), pace, clock, drivers)
    # VER projected 22.0, HAM at 21.6 is 0.4s ahead and faster (89 vs 91)
    assert pits.rejoin_projection[1].rejoin_traffic_alert is False


def test_interval_only_does_not_refresh_rejoin_projections() -> None:
    """Keep the last rejoin snapshot until the next finished lap or pit event."""
    state = RaceState(
        _registry(
            _row(1, 1, 0.0, "Max Verstappen"),
            _row(44, 2, 5.0, "Lewis Hamilton"),
        ),
        _clock(),
        LapPace(),
        TyreState(),
        PitState(),
        PenaltyLedger(),
        RaceControlState(),
    )
    state.apply(
        "pit",
        {
            "date": _at(10),
            "driver_number": 1,
            "lane_duration": 22.0,
            "lap_number": 8,
            "meeting_key": 1,
            "pit_duration": 22.0,
            "session_key": 2,
            "stop_duration": 2.3,
        },
    )
    before = state.pits.rejoin_projection[44]
    state.apply(
        "interval",
        {
            "date": _at(11),
            "driver_number": 44,
            "gap_to_leader": 9.0,
            "interval": 9.0,
            "meeting_key": 1,
            "session_key": 2,
        },
    )
    assert state.drivers[44].gap_to_leader == 9.0
    assert state.pits.rejoin_projection[44] == before
    state.apply(
        "lap",
        {
            "date_start": _at(12),
            "driver_number": 1,
            "duration_sector_1": 30.0,
            "duration_sector_2": 30.0,
            "duration_sector_3": 30.0,
            "i1_speed": None,
            "i2_speed": None,
            "is_pit_out_lap": False,
            "lap_duration": 90.0,
            "lap_number": 4,
            "meeting_key": 1,
            "segments_sector_1": None,
            "segments_sector_2": None,
            "segments_sector_3": None,
            "session_key": 2,
            "st_speed": None,
        },
    )
    assert state.pits.rejoin_projection[44].projected_rejoin_gap_to_leader == 31.0


def test_from_history_ignores_pits_and_laps_after_start() -> None:
    """Seed the baseline from stops and out-laps at or before start only."""
    pace = LapPace()
    clock = _clock()
    drivers = _registry(_row(44, 1, 0.0, "Lewis Hamilton"))
    laps = [
        _lap("2026-03-29T05:10:00+00:00", 44, 1, 90.0),
        _lap("2026-03-29T05:12:00+00:00", 44, 2, 90.0),
        _lap("2026-03-29T05:14:00+00:00", 44, 3, 90.0),
        _lap("2026-03-29T05:16:00+00:00", 44, 4, 110.0),
        _lap("2026-03-29T05:18:00+00:00", 44, 5, 112.0, pit_out=True),
        _lap("2026-03-29T06:10:00+00:00", 44, 6, 91.0),
    ]
    pits = [
        _pit("2026-03-29T05:17:00+00:00", 44, 4, 22.0),
        _pit("2026-03-29T06:20:00+00:00", 44, 12, 40.0),
    ]
    for lap in laps:
        if datetime.fromisoformat(lap.date_start) <= START:
            pace.apply_lap(lap, clock)
    state = PitState.from_history(pits, laps, pace, clock, drivers, START)
    assert state.session_pit_loss_baseline == 42.0
