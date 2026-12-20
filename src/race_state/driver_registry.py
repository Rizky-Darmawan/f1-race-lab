"""Canonical driver lookup: identity plus current position and gaps."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TypeGuard

from src.historical.interval import Interval
from src.historical.position import Position
from src.reference.driver import Driver


def _utc(value: str | datetime) -> datetime:
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _is_numeric_gap(value: object) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _latest_position(positions: list[Position], start: datetime) -> dict[int, int]:
    latest: dict[int, tuple[datetime, int]] = {}
    for row in positions:
        when = _utc(row.date)
        if when > start:
            continue
        current = latest.get(row.driver_number)
        if current is None or when >= current[0]:
            latest[row.driver_number] = (when, row.position)
    return {driver_number: value for driver_number, (_, value) in latest.items()}


def _latest_numeric_gap(
    intervals: list[Interval],
    start: datetime,
    field: str,
) -> dict[int, float]:
    latest: dict[int, tuple[datetime, float]] = {}
    for row in intervals:
        value = getattr(row, field)
        if not _is_numeric_gap(value):
            continue
        when = _utc(row.date)
        if when > start:
            continue
        current = latest.get(row.driver_number)
        if current is None or when >= current[0]:
            latest[row.driver_number] = (when, float(value))
    return {driver_number: value for driver_number, (_, value) in latest.items()}


@dataclass
class DriverRow:
    """One driver's identity and live order fields."""

    driver_number: int
    name_acronym: str
    full_name: str
    team_name: str
    position: int
    interval: float
    gap_to_leader: float = 0.0


class DriverRegistry:
    """Map driver_number to identity, position, gap ahead, and gap to the leader."""

    def __init__(self, rows: dict[int, DriverRow]) -> None:
        self._rows = rows

    @classmethod
    def from_history(
        cls,
        drivers: list[Driver],
        positions: list[Position],
        intervals: list[Interval],
        start: datetime,
    ) -> DriverRegistry:
        """Build the registry from reference drivers and rows at or before start."""
        start = _utc(start)
        latest_position = _latest_position(positions, start)
        latest_interval = _latest_numeric_gap(intervals, start, "interval")
        latest_gap_to_leader = _latest_numeric_gap(intervals, start, "gap_to_leader")
        rows = {
            driver.driver_number: DriverRow(
                driver_number=driver.driver_number,
                name_acronym=driver.name_acronym,
                full_name=driver.full_name,
                team_name=driver.team_name,
                position=latest_position.get(driver.driver_number, 0),
                interval=latest_interval.get(driver.driver_number, 0.0),
                gap_to_leader=latest_gap_to_leader.get(driver.driver_number, 0.0),
            )
            for driver in drivers
        }
        return cls(rows)

    def get(self, driver_number: int) -> DriverRow | None:
        """Return the row for ``driver_number``, or None if they are not registered."""
        return self._rows.get(driver_number)

    def leader(self) -> DriverRow | None:
        """Return the driver in position 1, if any."""
        for row in self._rows.values():
            if row.position == 1:
                return row
        return None

    def apply_position(self, position: Position) -> None:
        """Set this driver's current position when they are already registered."""
        row = self._rows.get(position.driver_number)
        if row is not None:
            row.position = position.position

    def apply_interval(self, interval: Interval) -> None:
        """Set this driver's gaps when the message carries numeric values."""
        row = self._rows.get(interval.driver_number)
        if row is None:
            return
        if _is_numeric_gap(interval.interval):
            row.interval = float(interval.interval)
        if _is_numeric_gap(interval.gap_to_leader):
            row.gap_to_leader = float(interval.gap_to_leader)

    def __iter__(self) -> Iterator[DriverRow]:
        """Yield each registered driver."""
        return iter(self._rows.values())

    def __getitem__(self, driver_number: int) -> DriverRow:
        return self._rows[driver_number]

    def __contains__(self, driver_number: object) -> bool:
        return driver_number in self._rows
