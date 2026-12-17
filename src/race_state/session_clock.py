"""Session lap count, track flag, and safety-car ranges."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

from src.historical.lap import Lap
from src.historical.race_control import RaceControl
from src.race_state.driver_registry import DriverRegistry

Flag = Literal["GREEN", "YELLOW", "SC", "VSC", "RED"]
SafetyCarKind = Literal["SC", "VSC"]

_TRACK_SCOPE = "Track"
_VSC_DEPLOYED = "VIRTUAL SAFETY CAR DEPLOYED"
_SC_DEPLOYED = "SAFETY CAR DEPLOYED"
_SC_IN_THIS_LAP = "SAFETY CAR IN THIS LAP"
_VSC_ENDING = "VIRTUAL SAFETY CAR ENDING"
_VSC_ENDING_SHORT = "VSC ENDING"


def _utc(value: str | datetime) -> datetime:
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _leader_lap(laps: list[Lap], start: datetime, registry: DriverRegistry) -> int:
    leader = registry.leader()
    if leader is None:
        return 0
    latest: tuple[datetime, int] | None = None
    for lap in laps:
        if lap.driver_number != leader.driver_number:
            continue
        when = _utc(lap.date_start)
        if when > start:
            continue
        if latest is None or when >= latest[0]:
            latest = (when, lap.lap_number)
    return 0 if latest is None else latest[1]


@dataclass
class SafetyCarRange:
    """Inclusive lap range while the safety car or virtual safety car is out."""

    kind: SafetyCarKind
    start_lap: int
    end_lap: int | None


@dataclass
class SessionClock:
    """Current lap, race distance, flag, and safety-car periods so far."""

    total_laps: int
    current_lap: int = 0
    flag: Flag = "GREEN"
    safety_car_ranges: list[SafetyCarRange] = field(default_factory=list)

    @classmethod
    def from_history(
        cls,
        laps: list[Lap],
        race_controls: list[RaceControl],
        start: datetime,
        registry: DriverRegistry,
    ) -> SessionClock:
        """Seed the clock from laps and race control at or before start.

        ``total_laps`` uses the full lap feed. Current lap is the leader's
        newest lap at or before start. Flag and ranges walk race-control
        messages in time order up to start.
        """
        start = _utc(start)
        total_laps = max((lap.lap_number for lap in laps), default=0)
        current_lap = _leader_lap(laps, start, registry)
        clock = cls(total_laps=total_laps, current_lap=current_lap)
        dated = [row for row in race_controls if _utc(row.date) <= start]
        dated.sort(key=lambda row: _utc(row.date))
        for row in dated:
            clock.apply_race_control(row)
        return clock

    def _open_range(self, kind: SafetyCarKind, lap: int) -> None:
        open_range = self._open_safety_car_range()
        if open_range is not None:
            if open_range.kind == kind:
                return
            open_range.end_lap = lap
        self.safety_car_ranges.append(SafetyCarRange(kind=kind, start_lap=lap, end_lap=None))

    def _close_open_range(self, lap: int) -> None:
        open_range = self._open_safety_car_range()
        if open_range is not None:
            open_range.end_lap = lap

    def _open_safety_car_range(self) -> SafetyCarRange | None:
        if not self.safety_car_ranges:
            return None
        latest = self.safety_car_ranges[-1]
        if latest.end_lap is None:
            return latest
        return None

    def apply_lap(self, lap: Lap, registry: DriverRegistry) -> None:
        """Set current lap when the driver in position 1 starts or completes a lap."""
        row = registry.get(lap.driver_number)
        if row is not None and row.position == 1:
            self.current_lap = lap.lap_number

    def apply_race_control(self, row: RaceControl) -> None:
        """Update the track flag and safety-car ranges from one track-scope message."""
        if row.scope != _TRACK_SCOPE:
            return
        message = (row.message or "").upper()
        flag = (row.flag or "").upper()
        lap = row.lap_number if row.lap_number is not None else self.current_lap
        if _VSC_DEPLOYED in message:
            self.flag = "VSC"
            self._open_range("VSC", lap)
            return
        if _SC_DEPLOYED in message:
            self.flag = "SC"
            self._open_range("SC", lap)
            return
        if _SC_IN_THIS_LAP in message:
            return
        if _VSC_ENDING in message or _VSC_ENDING_SHORT in message:
            self._close_open_range(lap)
            self.flag = "GREEN"
            return
        if flag == "DOUBLE YELLOW":
            if self.flag not in ("SC", "VSC"):
                self.flag = "YELLOW"
            return
        if flag == "RED":
            self._close_open_range(lap)
            self.flag = "RED"
            return
        if flag == "YELLOW":
            if self.flag not in ("SC", "VSC"):
                self.flag = "YELLOW"
            return
        if flag == "GREEN":
            self._close_open_range(lap)
            self.flag = "GREEN"
