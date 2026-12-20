"""Tests for active tyre state and completed stint history."""

from datetime import UTC, datetime

import pytest

from src.historical.lap import Lap
from src.historical.race_control import RaceControl
from src.historical.stint import Stint
from src.race_state.lap_pace import LapPace
from src.race_state.session_clock import SessionClock
from src.race_state.tyre_state import ActiveTyre, CompletedStint, TyreState

START = datetime(2026, 3, 29, 6, 0, 0, tzinfo=UTC)


def _clock() -> SessionClock:
    return SessionClock(total_laps=57)


def _at(minute: int, second: int = 0) -> str:
    return f"2026-03-29T06:{minute:02d}:{second:02d}+00:00"


def _before(minute: int) -> str:
    return f"2026-03-29T05:{minute:02d}:00+00:00"


def _lap(
    finish: str,
    driver_number: int,
    lap_number: int,
    lap_duration: float | None = 90.0,
    *,
    pit_out: bool = False,
) -> Lap:
    sector = 30.0 if lap_duration is not None else None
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


def _stint(
    driver_number: int,
    stint_number: int,
    lap_start: int,
    lap_end: int | None,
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


def _flag(date: str) -> RaceControl:
    return RaceControl(
        category="Flag",
        date=date,
        driver_number=None,
        flag="YELLOW",
        lap_number=1,
        meeting_key=1,
        message="",
        qualifying_phase=None,
        scope="Track",
        sector=None,
        session_key=2,
    )


def test_first_snapshot_sets_compound_stint_and_age() -> None:
    """The opening completed lap sets compound, stint number, and age of one."""
    tyres = TyreState()
    tyres.apply_stint(_stint(1, 1, 1, 1), LapPace())
    assert tyres.active_stint[1] == ActiveTyre(
        driver_number=1,
        compound="SOFT",
        stint_number=1,
        current_tyre_age=1,
    )
    assert tyres.completed_stints == []


def test_later_snapshots_of_the_same_stint_only_advance_age() -> None:
    """A later lap of the same stint keeps compound and stint number, and adds one lap of age."""
    tyres = TyreState()
    pace = LapPace()
    tyres.apply_stint(_stint(1, 1, 1, 1), pace)
    tyres.apply_stint(_stint(1, 1, 1, 2), pace)
    tyres.apply_stint(_stint(1, 1, 1, 3), pace)
    assert tyres.active_stint[1] == ActiveTyre(
        driver_number=1,
        compound="SOFT",
        stint_number=1,
        current_tyre_age=3,
    )
    assert tyres.completed_stints == []


def test_used_tyres_keep_age_at_start() -> None:
    """A used set starts from tyre_age_at_start and then counts completed laps."""
    tyres = TyreState()
    tyres.apply_stint(_stint(1, 2, 12, 12, compound="MEDIUM", tyre_age_at_start=6), LapPace())
    assert tyres.active_stint[1].current_tyre_age == 7
    tyres.apply_stint(_stint(1, 2, 12, 14, compound="MEDIUM", tyre_age_at_start=6), LapPace())
    assert tyres.active_stint[1] == ActiveTyre(
        driver_number=1,
        compound="MEDIUM",
        stint_number=2,
        current_tyre_age=9,
    )


def test_new_stint_appends_the_previous_stint_summary() -> None:
    """A new stint number closes the previous run with length and average clean pace."""
    pace = LapPace()
    clock = _clock()
    tyres = TyreState()
    pace.apply_lap(_lap(_at(1), 1, 1, 120, pit_out=True), clock)
    tyres.apply_stint(_stint(1, 1, 1, 1), pace)
    pace.apply_lap(_lap(_at(2), 1, 2, 90), clock)
    tyres.apply_stint(_stint(1, 1, 1, 2), pace)
    pace.apply_lap(_lap(_at(3), 1, 3, 92), clock)
    tyres.apply_stint(_stint(1, 1, 1, 3), pace)
    pace.apply_lap(_lap(_at(4), 1, 4, 110), clock)
    tyres.apply_stint(_stint(1, 1, 1, 4), pace)
    tyres.apply_stint(_stint(1, 2, 5, 5, compound="HARD"), pace)
    assert tyres.completed_stints == [
        CompletedStint(
            driver_number=1,
            stint_number=1,
            compound="SOFT",
            stint_length=4,
            average_clean_pace=91,
        )
    ]
    assert tyres.active_stint[1] == ActiveTyre(
        driver_number=1,
        compound="HARD",
        stint_number=2,
        current_tyre_age=1,
    )


def test_clean_pace_excludes_pit_out_caution_and_pit_in() -> None:
    """Pit-out, caution, and the inferred pit-in lap stay out of the closed-stint average."""
    pace = LapPace()
    clock = _clock()
    tyres = TyreState()
    pace.apply_lap(_lap(_at(1), 1, 1, 120, pit_out=True), clock)
    tyres.apply_stint(_stint(1, 1, 1, 1), pace)
    clock.apply_race_control(_flag(_at(1, 30)))
    pace.apply_lap(_lap(_at(3), 1, 2, 80), clock)
    tyres.apply_stint(_stint(1, 1, 1, 2), pace)
    clock.apply_race_control(
        RaceControl(
            category="Flag",
            date=_at(3, 30),
            driver_number=None,
            flag="GREEN",
            lap_number=2,
            meeting_key=1,
            message="",
            qualifying_phase=None,
            scope="Track",
            sector=None,
            session_key=2,
        )
    )
    pace.apply_lap(_lap(_at(5), 1, 3, 90), clock)
    tyres.apply_stint(_stint(1, 1, 1, 3), pace)
    pace.apply_lap(_lap(_at(6), 1, 4, 94), clock)
    tyres.apply_stint(_stint(1, 1, 1, 4), pace)
    pace.apply_lap(_lap(_at(7), 1, 5, 130), clock)
    tyres.apply_stint(_stint(1, 1, 1, 5), pace)
    assert pace.laps[-1].is_valid_push_lap
    tyres.apply_stint(_stint(1, 2, 6, 6, compound="HARD"), pace)
    assert tyres.completed_stints[0].average_clean_pace == pytest.approx(92)
    assert tyres.completed_stints[0].stint_length == 5


def test_missing_lap_end_does_not_change_state() -> None:
    """A snapshot with no lap_end leaves the active tyre and history untouched."""
    tyres = TyreState()
    pace = LapPace()
    tyres.apply_stint(_stint(1, 1, 1, 1), pace)
    before = tyres.active_stint[1]
    tyres.apply_stint(_stint(1, 1, 1, None), pace)
    tyres.apply_stint(_stint(1, 2, 2, None, compound="HARD"), pace)
    assert tyres.active_stint[1] == before
    assert tyres.completed_stints == []


def test_from_history_ignores_stints_after_start() -> None:
    """Keep dated snapshots at or before start and leave later finishes out."""
    laps = [
        _lap(_before(10), 1, 1, 90),
        _lap(_before(20), 1, 2, 91),
        _lap("2026-03-29T06:10:00+00:00", 1, 3, 92),
    ]
    stints = [
        _stint(1, 1, 1, 1),
        _stint(1, 1, 1, 2),
        _stint(1, 1, 1, 3),
    ]
    pace = LapPace.from_history(laps, [], _clock(), START)
    tyres = TyreState.from_history(stints, laps, pace, START)
    assert tyres.active_stint[1] == ActiveTyre(
        driver_number=1,
        compound="SOFT",
        stint_number=1,
        current_tyre_age=2,
    )
    assert tyres.completed_stints == []
