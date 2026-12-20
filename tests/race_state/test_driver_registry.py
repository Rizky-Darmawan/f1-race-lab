"""Tests for the canonical driver registry."""

from datetime import UTC, datetime

from src.historical.interval import Interval
from src.historical.position import Position
from src.race_state.driver_registry import DriverRegistry, DriverRow
from src.reference.driver import Driver

START = datetime(2026, 3, 29, 6, 0, 0, tzinfo=UTC)


def _driver(
    driver_number: int,
    full_name: str,
    name_acronym: str,
    team_name: str,
) -> Driver:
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


def _interval(
    date: str,
    driver_number: int,
    interval: float | None,
    gap_to_leader: float | None = None,
) -> Interval:
    gap = interval if gap_to_leader is None else gap_to_leader
    return Interval(
        date=date,
        driver_number=driver_number,
        gap_to_leader=gap,  # type: ignore[arg-type]
        interval=interval,  # type: ignore[arg-type]
        meeting_key=1,
        session_key=2,
    )


def _registry() -> DriverRegistry:
    return DriverRegistry.from_history(
        [
            _driver(1, "Max Verstappen", "VER", "Red Bull Racing"),
            _driver(44, "Lewis Hamilton", "HAM", "Ferrari"),
        ],
        [
            _position("2026-03-29T05:10:00+00:00", 1, 2),
            _position("2026-03-29T05:10:00+00:00", 44, 1),
            _position("2026-03-29T06:10:00+00:00", 1, 1),
        ],
        [
            _interval("2026-03-29T05:10:00+00:00", 1, 0.4),
            _interval("2026-03-29T05:14:00+00:00", 1, 0.8),
            _interval("2026-03-29T06:10:00+00:00", 1, 2.0),
        ],
        START,
    )


def test_from_history_keeps_identity_and_latest_order_before_start() -> None:
    """Take names from the driver list and the newest position and interval at or before start."""
    registry = _registry()
    assert registry[1] == DriverRow(
        driver_number=1,
        name_acronym="VER",
        full_name="Max Verstappen",
        team_name="Red Bull Racing",
        position=2,
        interval=0.8,
        gap_to_leader=0.8,
    )
    assert registry[44].name_acronym == "HAM"
    assert registry[44].position == 1
    assert registry[44].interval == 0.0
    assert registry[44].gap_to_leader == 0.0


def test_from_history_defaults_missing_position_and_interval_to_zero() -> None:
    """A driver with no history yet starts at position 0 and interval 0."""
    registry = DriverRegistry.from_history(
        [_driver(63, "George Russell", "RUS", "Mercedes")],
        [],
        [],
        START,
    )
    assert registry[63].position == 0
    assert registry[63].interval == 0.0
    assert registry[63].gap_to_leader == 0.0


def test_from_history_skips_a_null_interval() -> None:
    """A null gap is not treated as the latest interval."""
    registry = DriverRegistry.from_history(
        [_driver(1, "Max Verstappen", "VER", "Red Bull Racing")],
        [],
        [
            _interval("2026-03-29T05:10:00+00:00", 1, 0.4),
            _interval("2026-03-29T05:14:00+00:00", 1, None),
        ],
        START,
    )
    assert registry[1].interval == 0.4


def test_apply_position_updates_only_that_driver() -> None:
    """A position message changes one registered driver."""
    registry = _registry()
    registry.apply_position(_position("2026-03-29T06:01:00+00:00", 1, 1))
    assert registry[1].position == 1
    assert registry[44].position == 1


def test_apply_interval_ignores_a_null_gap() -> None:
    """A null gap leaves the last numeric interval in place."""
    registry = _registry()
    registry.apply_interval(_interval("2026-03-29T06:01:00+00:00", 1, None))
    assert registry[1].interval == 0.8
    registry.apply_interval(_interval("2026-03-29T06:02:00+00:00", 1, 1.2))
    assert registry[1].interval == 1.2
    assert registry[1].gap_to_leader == 1.2


def test_from_history_keeps_the_latest_numeric_gap_to_leader() -> None:
    """Seed gap to the leader from the newest numeric interval row at or before start."""
    registry = DriverRegistry.from_history(
        [_driver(1, "Max Verstappen", "VER", "Red Bull Racing")],
        [],
        [
            _interval("2026-03-29T05:10:00+00:00", 1, 0.4, gap_to_leader=1.5),
            _interval("2026-03-29T05:14:00+00:00", 1, 0.8, gap_to_leader=2.1),
            _interval("2026-03-29T06:10:00+00:00", 1, 2.0, gap_to_leader=4.0),
        ],
        START,
    )
    assert registry[1].gap_to_leader == 2.1


def test_apply_interval_keeps_gap_to_leader_when_the_new_value_is_null() -> None:
    """A null gap to the leader leaves the last numeric value in place."""
    registry = _registry()
    registry.apply_interval(_interval("2026-03-29T06:01:00+00:00", 1, 0.8, gap_to_leader=3.4))
    registry.apply_interval(_interval("2026-03-29T06:02:00+00:00", 1, None, gap_to_leader=None))
    assert registry[1].gap_to_leader == 3.4
    registry.apply_interval(_interval("2026-03-29T06:03:00+00:00", 1, 1.1, gap_to_leader=3.9))
    assert registry[1].gap_to_leader == 3.9


def test_unknown_driver_is_not_added() -> None:
    """A message for a driver who is not registered does not create a row."""
    registry = _registry()
    registry.apply_position(_position("2026-03-29T06:01:00+00:00", 63, 3))
    assert 63 not in registry


def test_leader_is_position_one() -> None:
    """The leader is the registered driver in position 1."""
    registry = _registry()
    assert registry.leader() is not None
    assert registry.leader().driver_number == 44


def test_iteration_yields_each_registered_driver() -> None:
    """Walking the registry returns every row, and nobody else."""
    registry = _registry()
    assert {row.driver_number for row in registry} == {1, 44}
