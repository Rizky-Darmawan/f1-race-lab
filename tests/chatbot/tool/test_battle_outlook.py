"""Tests for the battle outlook LLM tool."""

import pytest

from src.chatbot.tool.battle_outlook import get_battle_outlook
from src.historical.lap import Lap
from src.race_state.driver_registry import DriverRegistry, DriverRow
from src.race_state.lap_pace import LapPace
from src.race_state.penalty_ledger import PenaltyLedger
from src.race_state.pit_state import PitState
from src.race_state.race_control_state import RaceControlState
from src.race_state.race_state import RaceState
from src.race_state.session_clock import SessionClock
from src.race_state.tyre_state import TyreState


def _clock(current_lap: int = 40) -> SessionClock:
    return SessionClock(total_laps=57, current_lap=current_lap)


def _at(minute: int) -> str:
    return f"2026-03-29T06:{minute:02d}:00+00:00"


def _lap(driver_number: int, lap_number: int, lap_duration: float) -> Lap:
    sector = lap_duration / 3
    return Lap(
        date_start=_at(lap_number),
        driver_number=driver_number,
        duration_sector_1=sector,
        duration_sector_2=sector,
        duration_sector_3=sector,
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


def _race_state(*, current_lap: int = 40) -> RaceState:
    return RaceState(
        DriverRegistry(
            {
                12: DriverRow(12, "ANT", "Kimi Antonelli", "Mercedes", 2, 1.2, 1.2),
                63: DriverRow(63, "RUS", "George Russell", "Mercedes", 4, 0.8, 4.2),
                1: DriverRow(1, "VER", "Max Verstappen", "Red Bull Racing", 1, 0.0, 0.0),
                16: DriverRow(16, "LEC", "Charles Leclerc", "Ferrari", 3, 2.2, 3.4),
                44: DriverRow(44, "HAM", "Lewis Hamilton", "Ferrari", 0, 0.0, 0.0),
            }
        ),
        _clock(current_lap),
        LapPace(),
        TyreState(),
        PitState(),
        PenaltyLedger(),
        RaceControlState(),
    )


def _apply_clean_laps(
    state: RaceState,
    driver_number: int,
    lap_times: tuple[float, ...],
) -> None:
    for lap_number, lap_time in enumerate(lap_times, start=1):
        state.pace.apply_lap(_lap(driver_number, lap_number, lap_time), state.clock)


def test_consecutive_cars_use_the_chaser_interval_as_the_gap() -> None:
    """When the two cars are consecutive, the gap matches the chaser interval."""
    state = _race_state()
    _apply_clean_laps(state, 12, (90.4, 90.3, 90.2))
    _apply_clean_laps(state, 16, (90.1, 90.0, 89.9))
    result = get_battle_outlook(state, [16, 12])
    assert result["ahead"]["driver_number"] == 12
    assert result["chaser"]["driver_number"] == 16
    assert result["gap_seconds"] == pytest.approx(2.2)
    assert result["cars_between"] == 0
    assert result["ahead"]["full_name"] == "Kimi Antonelli"
    assert result["chaser"]["name_acronym"] == "LEC"


def test_non_consecutive_cars_use_gap_to_leader_difference() -> None:
    """Cars with traffic between them use gap-to-leader, not the chaser interval."""
    state = _race_state()
    _apply_clean_laps(state, 12, (90.4, 90.3, 90.2))
    _apply_clean_laps(state, 63, (90.0, 89.9, 89.8))
    result = get_battle_outlook(state, [63, 12])
    assert result["ahead"]["driver_number"] == 12
    assert result["chaser"]["driver_number"] == 63
    assert result["gap_seconds"] == pytest.approx(3.0)
    assert result["chaser"]["position"] == 4
    assert result["cars_between"] == 1
    assert result["gap_seconds"] != 0.8


def test_faster_chaser_gets_laps_to_catch_and_can_catch() -> None:
    """A quicker chaser gets a laps-to-catch estimate against laps remaining."""
    state = _race_state(current_lap=40)
    _apply_clean_laps(state, 12, (90.5, 90.5, 90.5))
    _apply_clean_laps(state, 63, (90.0, 90.0, 90.0))
    result = get_battle_outlook(state, [63, 12], last_n_laps=3)
    assert result["current_lap"] == 40
    assert result["flag"] == "GREEN"
    assert result["laps_remaining"] == 17
    assert [lap["lap_time"] for lap in result["chaser"]["laps"]] == [90.0, 90.0, 90.0]
    assert result["ahead"]["average_pace"] == pytest.approx(90.5)
    assert result["chaser"]["average_pace"] == pytest.approx(90.0)
    assert result["pace_delta_per_lap"] == pytest.approx(0.5)
    assert result["laps_to_catch"] == pytest.approx(6.0)
    assert result["can_catch_on_current_pace"] is True


def test_faster_chaser_cannot_catch_when_too_few_laps_remain() -> None:
    """A quicker chaser still cannot catch if the remaining laps are too few."""
    state = _race_state(current_lap=54)
    _apply_clean_laps(state, 12, (90.5, 90.5, 90.5))
    _apply_clean_laps(state, 63, (90.0, 90.0, 90.0))
    result = get_battle_outlook(state, [63, 12])
    assert result["laps_remaining"] == 3
    assert result["laps_to_catch"] == pytest.approx(6.0)
    assert result["can_catch_on_current_pace"] is False


def test_slower_or_equal_chaser_leaves_catch_fields_empty() -> None:
    """If the chaser is not quicker, laps-to-catch stays empty."""
    state = _race_state()
    _apply_clean_laps(state, 12, (90.0, 90.0, 90.0))
    _apply_clean_laps(state, 63, (90.2, 90.2, 90.2))
    slower = get_battle_outlook(state, [63, 12])
    assert slower["pace_delta_per_lap"] == pytest.approx(-0.2)
    assert slower["laps_to_catch"] is None
    assert slower["can_catch_on_current_pace"] is False

    equal_state = _race_state()
    _apply_clean_laps(equal_state, 12, (90.0, 90.0, 90.0))
    _apply_clean_laps(equal_state, 63, (90.0, 90.0, 90.0))
    equal = get_battle_outlook(equal_state, [63, 12])
    assert equal["pace_delta_per_lap"] == pytest.approx(0.0)
    assert equal["laps_to_catch"] is None
    assert equal["can_catch_on_current_pace"] is False


def test_invalid_inputs_return_an_error_payload() -> None:
    """Wrong driver counts, duplicate drivers, and a bad window do not raise."""
    state = _race_state()
    one_driver = get_battle_outlook(state, [63])
    assert "error" in one_driver
    same_driver = get_battle_outlook(state, [63, 63])
    assert "error" in same_driver
    bad_window = get_battle_outlook(state, [63, 12], last_n_laps=0)
    assert "error" in bad_window


def test_missing_laps_or_unclassified_cars_leave_catch_fields_empty() -> None:
    """Missing pace or an unclassified car leaves derived catch fields empty."""
    state = _race_state()
    missing_laps = get_battle_outlook(state, [63, 12])
    assert missing_laps["ahead"]["driver_number"] == 12
    assert missing_laps["chaser"]["laps"] == []
    assert missing_laps["pace_delta_per_lap"] is None
    assert missing_laps["laps_to_catch"] is None
    assert missing_laps["can_catch_on_current_pace"] is None

    unclassified = get_battle_outlook(state, [44, 12])
    assert unclassified["ahead"] is None
    assert unclassified["chaser"] is None
    assert unclassified["gap_seconds"] is None
    assert unclassified["laps_to_catch"] is None
    assert unclassified["can_catch_on_current_pace"] is None
