"""Session lap count, track flag, safety-car ranges, and caution intervals."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

from src.historical.lap import Lap
from src.historical.race_control import RaceControl
from src.race_state.driver_registry import DriverRegistry

Flag = Literal["GREEN", "YELLOW", "SC", "VSC", "RED"]
SafetyCarKind = Literal["SC", "VSC"]
CautionKind = Literal["YELLOW", "SC", "VSC"]

_OPEN_ENDED = datetime.max.replace(tzinfo=UTC)

_TRACK_SCOPE = "Track"
_VSC_DEPLOYED = "VIRTUAL SAFETY CAR DEPLOYED"
_SC_DEPLOYED = "SAFETY CAR DEPLOYED"
_SC_IN_THIS_LAP = "SAFETY CAR IN THIS LAP"
_VSC_ENDING = "VIRTUAL SAFETY CAR ENDING"
_VSC_ENDING_SHORT = "VSC ENDING"


def _to_utc(value: str | datetime) -> datetime:
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _get_leader_lap(laps: list[Lap], start: datetime, registry: DriverRegistry) -> int:
    leader = registry.leader()
    if leader is None:
        return 0
    latest: tuple[datetime, int] | None = None
    for lap in laps:
        if lap.driver_number != leader.driver_number:
            continue
        when = _to_utc(lap.date_start)
        if when > start:
            continue
        if latest is None or when >= latest[0]:
            latest = (when, lap.lap_number)
    return 0 if latest is None else latest[1]


@dataclass
class SafetyCarPeriod:
    """Inclusive lap range while the safety car or virtual safety car is out."""

    kind: SafetyCarKind
    start_lap: int
    end_lap: int | None


@dataclass
class CautionInterval:
    """Time span while a track yellow, safety car, or virtual safety car is out.

    ``end`` is exclusive. ``None`` means the caution is still open.
    """

    kind: CautionKind
    start: datetime
    end: datetime | None = None


@dataclass
class SessionClock:
    """Current lap, race distance, flag, and safety-car periods so far."""

    total_laps: int
    current_lap: int = 0
    flag: Flag = "GREEN"
    safety_car_periods: list[SafetyCarPeriod] = field(default_factory=list)
    caution_intervals: list[CautionInterval] = field(default_factory=list)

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
        start = _to_utc(start)
        total_laps = max((lap.lap_number for lap in laps), default=0)
        current_lap = _get_leader_lap(laps, start, registry)
        clock = cls(total_laps=total_laps, current_lap=current_lap)
        dated = [row for row in race_controls if _to_utc(row.date) <= start]
        dated.sort(key=lambda row: _to_utc(row.date))
        for row in dated:
            clock.apply_race_control(row)
        return clock

    def _current_safety_car_period(self) -> SafetyCarPeriod | None:
        if not self.safety_car_periods:
            return None
        latest_safety_car_period = self.safety_car_periods[-1]
        if latest_safety_car_period.end_lap is None:
            return latest_safety_car_period
        return None

    def _open_safety_car_period(self, kind: SafetyCarKind, lap: int) -> None:
        current_period = self._current_safety_car_period()
        if current_period is not None:
            if current_period.kind == kind:
                return
            current_period.end_lap = lap
        self.safety_car_periods.append(SafetyCarPeriod(kind=kind, start_lap=lap, end_lap=None))

    def _close_safety_car_period(self, lap: int) -> None:
        current_period = self._current_safety_car_period()
        if current_period is not None:
            current_period.end_lap = lap

    def _current_caution_interval(self) -> CautionInterval | None:
        if not self.caution_intervals:
            return None
        latest = self.caution_intervals[-1]
        if latest.end is None:
            return latest
        return None

    def _open_caution_interval(self, kind: CautionKind, when: datetime) -> None:
        current_interval = self._current_caution_interval()
        if current_interval is not None:
            if current_interval.kind == kind:
                return
            current_interval.end = when
        self.caution_intervals.append(CautionInterval(kind=kind, start=when))

    def _close_caution_interval(self, when: datetime) -> None:
        current_interval = self._current_caution_interval()
        if current_interval is not None:
            current_interval.end = when

    def is_caution_during(self, start: datetime, end: datetime) -> bool:
        """Return whether a yellow, SC, or VSC interval overlaps ``[start, end)``."""
        start = _to_utc(start)
        end = _to_utc(end)
        for interval in self.caution_intervals:
            interval_end = _OPEN_ENDED if interval.end is None else interval.end
            if interval.start < end and start < interval_end:
                return True
        return False

    def apply_lap(self, lap: Lap, driver_registry: DriverRegistry) -> None:
        """Set current lap when the driver in position 1 starts or completes a lap."""
        row = driver_registry.get(lap.driver_number)
        if row is not None and row.position == 1:
            self.current_lap = lap.lap_number

    def apply_race_control(self, row: RaceControl) -> None:
        """Update the track flag, safety-car ranges, and caution intervals."""
        if row.scope != _TRACK_SCOPE:
            return
        message = (row.message or "").upper()
        flag = (row.flag or "").upper()
        lap = row.lap_number if row.lap_number is not None else self.current_lap
        when = _to_utc(row.date)
        if _VSC_DEPLOYED in message:
            self.flag = "VSC"
            self._open_safety_car_period("VSC", lap)
            self._open_caution_interval("VSC", when)
            return
        if _SC_DEPLOYED in message:
            self.flag = "SC"
            self._open_safety_car_period("SC", lap)
            self._open_caution_interval("SC", when)
            return
        if _SC_IN_THIS_LAP in message:
            return
        if _VSC_ENDING in message or _VSC_ENDING_SHORT in message:
            self._close_safety_car_period(lap)
            self._close_caution_interval(when)
            self.flag = "GREEN"
            return
        if flag == "DOUBLE YELLOW":
            if self.flag not in ("SC", "VSC"):
                self.flag = "YELLOW"
                self._open_caution_interval("YELLOW", when)
            return
        if flag == "RED":
            self._close_safety_car_period(lap)
            self._close_caution_interval(when)
            self.flag = "RED"
            return
        if flag == "YELLOW":
            if self.flag not in ("SC", "VSC"):
                self.flag = "YELLOW"
                self._open_caution_interval("YELLOW", when)
            return
        if flag == "GREEN":
            self._close_safety_car_period(lap)
            self._close_caution_interval(when)
            self.flag = "GREEN"
