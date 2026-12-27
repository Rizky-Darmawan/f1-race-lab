"""Tests for the tire and stint overview LLM tool."""

import pytest

from src.chatbot.tool.stint_overview import get_tire_and_stint_overview
from src.historical.lap import Lap
from src.historical.pit import Pit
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


def _race_state() -> RaceState:
    return RaceState(
        DriverRegistry(
            {
                1: DriverRow(1, "VER", "Max Verstappen", "Red Bull Racing", 2, 0.4),
                44: DriverRow(44, "HAM", "Lewis Hamilton", "Ferrari", 1, 0.0),
                16: DriverRow(16, "LEC", "Charles Leclerc", "Ferrari", 0, 0.0),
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
    tyre_age_at_start: int = 0,
) -> None:
    for offset, lap_time in enumerate(lap_times):
        lap_number = start_lap + offset
        state.pace.apply_lap(
            _lap(_at(start_minute + offset), driver_number, lap_number, lap_time),
            state.clock,
        )
        state.tyres.apply_stint(
            _stint(
                driver_number,
                stint_number,
                start_lap,
                lap_number,
                compound=compound,
                tyre_age_at_start=tyre_age_at_start,
            ),
            state.pace,
        )


def _apply_pit(
    state: RaceState,
    driver_number: int,
    lap_number: int,
    pit_duration: float,
    minute: int,
) -> None:
    state.pits.apply_pit(
        _pit(_at(minute), driver_number, lap_number, pit_duration),
        state.pace,
        state.clock,
        state.drivers,
    )


def test_default_call_returns_the_active_grid_sorted_by_position() -> None:
    """None driver_numbers returns classified cars in race order with tyre and pit facts."""
    state = _race_state()
    _apply_clean_stint(state, 44, (90.0, 91.0, 92.0), compound="SOFT")
    _apply_pit(state, 44, 3, 22.0, minute=4)
    _apply_clean_stint(
        state,
        44,
        (88.0, 89.0),
        start_lap=4,
        start_minute=5,
        compound="HARD",
        stint_number=2,
    )
    _apply_clean_stint(state, 1, (91.0, 92.0, 93.0, 94.0), start_minute=10, compound="MEDIUM")
    _apply_pit(state, 1, 4, 22.8, minute=14)
    result = get_tire_and_stint_overview(state)
    assert result["session_median_pit_duration"] == pytest.approx(22.4)
    assert [row["driver_number"] for row in result["drivers"]] == [44, 1]
    leader = result["drivers"][0]
    assert leader["position"] == 1
    assert leader["name_acronym"] == "HAM"
    assert leader["compound"] == "HARD"
    assert leader["current_tyre_age"] == 2
    assert leader["stops_completed"] == 1
    assert leader["pit_stops"] == [
        {
            "lap_number": 3,
            "pit_duration": 22.0,
            "delta_to_session_median": pytest.approx(-0.4),
        }
    ]
    assert leader["prior_stints"] == [
        {
            "stint_number": 1,
            "compound": "SOFT",
            "stint_length": 3,
            "average_clean_pace": pytest.approx(90.5),
        }
    ]
    second = result["drivers"][1]
    assert second["position"] == 2
    assert second["name_acronym"] == "VER"
    assert second["compound"] == "MEDIUM"
    assert second["current_tyre_age"] == 4
    assert second["stops_completed"] == 1
    assert second["pit_stops"][0]["delta_to_session_median"] == pytest.approx(0.4)
    assert second["prior_stints"] == []


def test_explicit_driver_numbers_return_that_subset_sorted_by_position() -> None:
    """A requested subset still comes back in race order."""
    state = _race_state()
    _apply_clean_stint(state, 1, (90.0, 91.0), compound="SOFT")
    _apply_clean_stint(state, 44, (89.0, 89.5), start_minute=10, compound="MEDIUM")
    result = get_tire_and_stint_overview(state, [1, 44])
    assert [row["driver_number"] for row in result["drivers"]] == [44, 1]
    assert result["drivers"][0]["compound"] == "MEDIUM"
    assert result["drivers"][1]["compound"] == "SOFT"


def test_compound_filter_keeps_matching_active_compounds() -> None:
    """The compound filter keeps drivers whose current tyre matches."""
    state = _race_state()
    _apply_clean_stint(state, 1, (90.0, 91.0), compound="SOFT")
    _apply_clean_stint(state, 44, (89.0, 89.5), start_minute=10, compound="MEDIUM")
    result = get_tire_and_stint_overview(state, compound_filter="soft")
    assert [row["driver_number"] for row in result["drivers"]] == [1]
    assert result["drivers"][0]["compound"] == "SOFT"


def test_inter_filter_matches_intermediate_compound() -> None:
    """INTER also matches a live INTERMEDIATE compound."""
    state = _race_state()
    _apply_clean_stint(state, 44, (95.0, 96.0), compound="INTERMEDIATE")
    _apply_clean_stint(state, 1, (90.0, 91.0), start_minute=10, compound="SOFT")
    result = get_tire_and_stint_overview(state, compound_filter="INTER")
    assert [row["driver_number"] for row in result["drivers"]] == [44]
    assert result["drivers"][0]["compound"] == "INTERMEDIATE"


def test_driver_with_no_stint_or_pit_returns_empty_lists() -> None:
    """A requested driver with no tyre or pit history still appears with empty metrics."""
    state = _race_state()
    result = get_tire_and_stint_overview(state, [16])
    driver = result["drivers"][0]
    assert driver["driver_number"] == 16
    assert driver["position"] == 0
    assert driver["name_acronym"] == "LEC"
    assert driver["compound"] is None
    assert driver["current_tyre_age"] is None
    assert driver["stops_completed"] == 0
    assert driver["pit_stops"] == []
    assert driver["prior_stints"] == []
    unknown = get_tire_and_stint_overview(state, [63])["drivers"][0]
    assert unknown["driver_number"] == 63
    assert unknown["position"] is None
    assert unknown["name_acronym"] is None
    assert unknown["compound"] is None
    assert unknown["pit_stops"] == []
    assert unknown["prior_stints"] == []


def test_invalid_inputs_return_an_error_payload() -> None:
    """Empty driver lists and unknown compounds do not raise into the model."""
    state = _race_state()
    empty = get_tire_and_stint_overview(state, [])
    assert empty["drivers"] == []
    assert "error" in empty
    bad_compound = get_tire_and_stint_overview(state, compound_filter="SUPERSOFT")
    assert bad_compound["drivers"] == []
    assert "error" in bad_compound


def test_tool_reads_live_updates() -> None:
    """A later stint or pit appears on the next call against the same race state."""
    state = _race_state()
    _apply_clean_stint(state, 44, (90.0, 91.0, 92.0), compound="SOFT")
    before = get_tire_and_stint_overview(state, [44])["drivers"][0]
    assert before["compound"] == "SOFT"
    assert before["current_tyre_age"] == 3
    assert before["stops_completed"] == 0
    assert before["prior_stints"] == []
    _apply_pit(state, 44, 3, 21.5, minute=4)
    _apply_clean_stint(
        state,
        44,
        (88.0,),
        start_lap=4,
        start_minute=5,
        compound="HARD",
        stint_number=2,
    )
    after = get_tire_and_stint_overview(state, [44])
    driver = after["drivers"][0]
    assert after["session_median_pit_duration"] == 21.5
    assert driver["compound"] == "HARD"
    assert driver["current_tyre_age"] == 1
    assert driver["stops_completed"] == 1
    assert driver["pit_stops"][0]["pit_duration"] == 21.5
    assert driver["pit_stops"][0]["delta_to_session_median"] == 0.0
    assert driver["prior_stints"][0]["stint_length"] == 3
    assert driver["prior_stints"][0]["compound"] == "SOFT"
