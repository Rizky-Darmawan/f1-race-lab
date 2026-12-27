"""Tests for the timing overview LLM tool."""

from src.chatbot.tool.timing_overview import get_timing_overview
from src.historical.interval import Interval
from src.race_state.driver_registry import DriverRegistry, DriverRow
from src.race_state.lap_pace import LapPace
from src.race_state.penalty_ledger import PenaltyLedger
from src.race_state.pit_state import PitState
from src.race_state.race_control_state import RaceControlState
from src.race_state.race_state import RaceState
from src.race_state.session_clock import SessionClock
from src.race_state.tyre_state import TyreState


def _race_state() -> RaceState:
    return RaceState(
        DriverRegistry(
            {
                1: DriverRow(1, "VER", "Max Verstappen", "Red Bull Racing", 2, 0.4, 0.4),
                44: DriverRow(44, "HAM", "Lewis Hamilton", "Ferrari", 1, 0.0, 0.0),
                16: DriverRow(16, "LEC", "Charles Leclerc", "Ferrari", 3, 1.1, 1.5),
                63: DriverRow(63, "RUS", "George Russell", "Mercedes", 0, 0.0, 0.0),
            }
        ),
        SessionClock(total_laps=57),
        LapPace(),
        TyreState(),
        PitState(),
        PenaltyLedger(),
        RaceControlState(),
    )


def test_default_call_returns_the_classified_grid_sorted_by_position() -> None:
    """None driver_numbers returns classified cars in race order with names and gaps."""
    result = get_timing_overview(_race_state())
    assert [row["driver_number"] for row in result["drivers"]] == [44, 1, 16]
    leader = result["drivers"][0]
    assert leader["position"] == 1
    assert leader["full_name"] == "Lewis Hamilton"
    assert leader["name_acronym"] == "HAM"
    assert leader["interval"] is None
    assert leader["gap_to_leader"] == 0.0
    second = result["drivers"][1]
    assert second["position"] == 2
    assert second["full_name"] == "Max Verstappen"
    assert second["interval"] == 0.4
    assert second["gap_to_leader"] == 0.4
    third = result["drivers"][2]
    assert third["name_acronym"] == "LEC"
    assert third["interval"] == 1.1
    assert third["gap_to_leader"] == 1.5


def test_explicit_driver_numbers_return_that_subset_sorted_by_position() -> None:
    """A requested subset still comes back in race order."""
    result = get_timing_overview(_race_state(), [16, 44])
    assert [row["driver_number"] for row in result["drivers"]] == [44, 16]
    assert result["drivers"][0]["full_name"] == "Lewis Hamilton"
    assert result["drivers"][1]["gap_to_leader"] == 1.5


def test_unknown_driver_returns_null_identity_and_gaps() -> None:
    """A requested unknown driver still appears with empty timing fields."""
    unknown = get_timing_overview(_race_state(), [81])["drivers"][0]
    assert unknown["driver_number"] == 81
    assert unknown["position"] is None
    assert unknown["full_name"] is None
    assert unknown["name_acronym"] is None
    assert unknown["interval"] is None
    assert unknown["gap_to_leader"] is None


def test_empty_driver_numbers_return_an_error_payload() -> None:
    """An empty driver list does not raise into the model."""
    empty = get_timing_overview(_race_state(), [])
    assert empty["drivers"] == []
    assert "error" in empty


def test_tool_reads_live_interval_updates() -> None:
    """A later interval appears on the next call against the same race state."""
    state = _race_state()
    before = get_timing_overview(state, [1])["drivers"][0]
    assert before["interval"] == 0.4
    assert before["gap_to_leader"] == 0.4
    state.drivers.apply_interval(
        Interval(
            date="2026-03-29T06:12:00+00:00",
            driver_number=1,
            gap_to_leader=1.8,
            interval=1.8,
            meeting_key=1,
            session_key=2,
        )
    )
    after = get_timing_overview(state, [1])["drivers"][0]
    assert after["interval"] == 1.8
    assert after["gap_to_leader"] == 1.8
