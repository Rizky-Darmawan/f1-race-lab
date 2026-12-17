"""Canonical driver lookup: identity plus current position and interval."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime

from src.historical.interval import Interval
from src.historical.position import Position
from src.reference.driver import Driver


def _utc(value: str | datetime) -> datetime:
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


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


def _latest_numeric_interval(intervals: list[Interval], start: datetime) -> dict[int, float]:
    latest: dict[int, tuple[datetime, float]] = {}
    for row in intervals:
        if not isinstance(row.interval, (int, float)):
            continue
        when = _utc(row.date)
        if when > start:
            continue
        current = latest.get(row.driver_number)
        if current is None or when >= current[0]:
            latest[row.driver_number] = (when, float(row.interval))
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


class DriverRegistry:
    """Map driver_number to identity, position, and gap to the car ahead."""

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
        latest_interval = _latest_numeric_interval(intervals, start)
        rows = {
            driver.driver_number: DriverRow(
                driver_number=driver.driver_number,
                name_acronym=driver.name_acronym,
                full_name=driver.full_name,
                team_name=driver.team_name,
                position=latest_position.get(driver.driver_number, 0),
                interval=latest_interval.get(driver.driver_number, 0.0),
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
        """Set this driver's gap when the message carries a numeric interval."""
        row = self._rows.get(interval.driver_number)
        if row is not None and isinstance(interval.interval, (int, float)):
            row.interval = float(interval.interval)

    def __iter__(self) -> Iterator[DriverRow]:
        """Yield each registered driver."""
        return iter(self._rows.values())

    def __getitem__(self, driver_number: int) -> DriverRow:
        return self._rows[driver_number]

    def __contains__(self, driver_number: object) -> bool:
        return driver_number in self._rows
