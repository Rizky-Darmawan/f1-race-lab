"""Tests for the lap pace and degradation LLM tool."""

import pytest

from src.chatbot.tool.pace_and_degs import get_lap_pace_and_degradation
from src.historical.lap import Lap
from src.historical.stint import Stint
from src.race_state.driver_registry import DriverRegistry, DriverRow
from src.race_state.lap_pace import LapPace
from src.race_state.penalty_ledger import PenaltyLedger
from src.race_state.pit_state import PitState
from src.race_state.race_control_state import RaceControlState
from src.race_state.race_state import RaceState
from src.race_state.session_clock import SessionClock
from src.race_state.tyre_state import TyreState


def _clock() -> SessionClock:
    return SessionClock(total_laps=57)


def _at(minute: int, second: int = 0) -> str:
    return f"2026-03-29T06:{minute:02d}:{second:02d}+00:00"


def _lap(
    finish: str,
    driver_number: int,
    lap_number: int,
    lap_duration: float | None = 90.0,
    *,
    sector_1: float | None = 30.0,
    sector_2: float | None = 30.0,
    sector_3: float | None = 30.0,
    pit_out: bool = False,
) -> Lap:
    return Lap(
        date_start=finish,
        driver_number=driver_number,
        duration_sector_1=sector_1,
        duration_sector_2=sector_2,
        duration_sector_3=sector_3,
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


def _race_state() -> RaceState:
    return RaceState(
        DriverRegistry(
            {
                1: DriverRow(1, "VER", "Max Verstappen", "Red Bull Racing", 2, 0.4),
                44: DriverRow(44, "HAM", "Lewis Hamilton", "Ferrari", 1, 0.0),
            }
        ),
        _clock(),
        LapPace(),
        TyreState(),
        PitState(),
        PenaltyLedger(),
        RaceControlState(),
    )


def _apply_clean_stint(
    state: RaceState,
    driver_number: int,
    lap_times: tuple[float, ...],
    *,
    start_lap: int = 1,
    start_minute: int = 1,
    compound: str = "SOFT",
    stint_number: int = 1,
) -> None:
    for offset, lap_time in enumerate(lap_times):
        lap_number = start_lap + offset
        sector = lap_time / 3
        state.pace.apply_lap(
            _lap(
                _at(start_minute + offset),
                driver_number,
                lap_number,
                lap_time,
                sector_1=sector,
                sector_2=sector,
                sector_3=sector,
            ),
            state.clock,
        )
        state.tyres.apply_stint(
            _stint(
                driver_number,
                stint_number,
                start_lap,
                lap_number,
                compound=compound,
            ),
            state.pace,
        )


def test_default_call_returns_last_five_clean_laps() -> None:
    """The default window is the last five clean laps plus tyre and pace metrics."""
    state = _race_state()
    _apply_clean_stint(state, 1, (90.0, 91.0, 92.0, 93.0, 94.0, 95.0))
    result = get_lap_pace_and_degradation(state, [1])
    driver = result["drivers"][0]
    assert driver["driver_number"] == 1
    assert driver["name_acronym"] == "VER"
    assert driver["full_name"] == "Max Verstappen"
    assert driver["compound"] == "SOFT"
    assert driver["stint_number"] == 1
    assert driver["tyre_age"] == 6
    assert [lap["lap_number"] for lap in driver["laps"]] == [2, 3, 4, 5, 6]
    assert [lap["lap_time"] for lap in driver["laps"]] == [91.0, 92.0, 93.0, 94.0, 95.0]
    last = driver["laps"][-1]
    assert last["sector_1"] == pytest.approx(95.0 / 3)
    assert last["sector_2"] == pytest.approx(95.0 / 3)
    assert last["sector_3"] == pytest.approx(95.0 / 3)
    assert last["is_valid_push_lap"]
    assert driver["rolling_3_lap_avg"] == pytest.approx((93.0 + 94.0 + 95.0) / 3)
    assert driver["rolling_5_lap_avg"] == pytest.approx((91.0 + 92.0 + 93.0 + 94.0 + 95.0) / 5)
    assert driver["stint_pace_delta"] == pytest.approx(
        ((93.0 + 94.0 + 95.0) / 3) - ((90.0 + 91.0 + 92.0) / 3)
    )
    assert last["rolling_3_lap_avg"] == driver["rolling_3_lap_avg"]
    assert last["stint_pace_delta"] == driver["stint_pace_delta"]


def test_invalid_laps_are_omitted_unless_requested() -> None:
    """Pit-out and caution laps stay out of the default clean-lap window."""
    state = _race_state()
    state.pace.apply_lap(_lap(_at(1), 1, 1, 120, pit_out=True), state.clock)
    state.tyres.apply_stint(_stint(1, 1, 1, 1), state.pace)
    _apply_clean_stint(state, 1, (90.0, 91.0), start_lap=2, start_minute=2)
    result = get_lap_pace_and_degradation(state, [1], last_n_laps=5)
    assert [lap["lap_number"] for lap in result["drivers"][0]["laps"]] == [2, 3]
    with_invalid = get_lap_pace_and_degradation(
        state,
        [1],
        last_n_laps=5,
        include_invalid_laps=True,
    )
    laps = with_invalid["drivers"][0]["laps"]
    assert [lap["lap_number"] for lap in laps] == [1, 2, 3]
    assert not laps[0]["is_valid_push_lap"]
    assert laps[0]["lap_time"] == 120


def test_stint_number_limits_the_window() -> None:
    """A stint filter keeps only laps from that tyre run."""
    state = _race_state()
    _apply_clean_stint(state, 1, (90.0, 91.0, 92.0))
    state.pace.apply_lap(_lap(_at(4), 1, 4, None, pit_out=True), state.clock)
    state.pace.apply_lap(_lap(_at(5), 1, 4, 120, pit_out=True), state.clock)
    state.tyres.apply_stint(_stint(1, 2, 4, 4, compound="HARD"), state.pace)
    for offset, lap_time in enumerate((88.0, 89.0)):
        lap_number = 5 + offset
        state.pace.apply_lap(_lap(_at(6 + offset), 1, lap_number, lap_time), state.clock)
        state.tyres.apply_stint(
            _stint(1, 2, 4, lap_number, compound="HARD"),
            state.pace,
        )
    first = get_lap_pace_and_degradation(state, [1], last_n_laps=5, stint_number=1)
    second = get_lap_pace_and_degradation(state, [1], last_n_laps=5, stint_number=2)
    assert [lap["lap_number"] for lap in first["drivers"][0]["laps"]] == [1, 2]
    assert [lap["lap_time"] for lap in first["drivers"][0]["laps"]] == [90.0, 91.0]
    assert [lap["lap_number"] for lap in second["drivers"][0]["laps"]] == [5, 6]
    assert second["drivers"][0]["compound"] == "HARD"
    assert second["drivers"][0]["stint_number"] == 2
    assert second["drivers"][0]["tyre_age"] == 3


def test_two_drivers_can_be_compared() -> None:
    """One call returns a row for each requested driver."""
    state = _race_state()
    _apply_clean_stint(state, 1, (90.0, 91.0, 92.0))
    _apply_clean_stint(state, 44, (89.0, 89.5, 90.0), start_minute=10, compound="MEDIUM")
    result = get_lap_pace_and_degradation(state, [1, 44], last_n_laps=3)
    assert [row["driver_number"] for row in result["drivers"]] == [1, 44]
    assert result["drivers"][0]["laps"][-1]["lap_time"] == 92.0
    assert result["drivers"][1]["laps"][-1]["lap_time"] == 90.0
    assert result["drivers"][1]["compound"] == "MEDIUM"
    assert result["drivers"][1]["name_acronym"] == "HAM"


def test_driver_with_no_laps_returns_an_empty_list() -> None:
    """A requested driver with no finished laps still appears with empty metrics."""
    state = _race_state()
    result = get_lap_pace_and_degradation(state, [16])
    driver = result["drivers"][0]
    assert driver["driver_number"] == 16
    assert driver["name_acronym"] is None
    assert driver["laps"] == []
    assert driver["rolling_3_lap_avg"] is None
    assert driver["rolling_5_lap_avg"] is None
    assert driver["stint_pace_delta"] is None
    assert driver["compound"] is None
    assert driver["tyre_age"] is None


def test_invalid_inputs_return_an_error_payload() -> None:
    """Empty driver lists and a non-positive window do not raise into the model."""
    state = _race_state()
    empty = get_lap_pace_and_degradation(state, [])
    assert empty["drivers"] == []
    assert "error" in empty
    bad_window = get_lap_pace_and_degradation(state, [1], last_n_laps=0)
    assert bad_window["drivers"] == []
    assert "error" in bad_window


def test_tool_reads_live_updates() -> None:
    """A later finished lap appears on the next call against the same race state."""
    state = _race_state()
    _apply_clean_stint(state, 1, (90.0, 91.0, 92.0, 93.0, 94.0))
    result = get_lap_pace_and_degradation(state, [1])
    assert [lap["lap_number"] for lap in result["drivers"][0]["laps"]] == [1, 2, 3, 4, 5]
