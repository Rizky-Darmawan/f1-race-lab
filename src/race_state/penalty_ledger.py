"""Per-driver race-control violations: track limits, investigations, penalties.

Race-control messages usually leave ``driver_number`` empty and name the car in
the text instead, so the car number is parsed out of the message first and the
field is only a fallback.
"""

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime

from src.historical.race_control import RaceControl

_CAR_NUMBER = re.compile(r"\bCAR\s*0*(\d+)\b", re.IGNORECASE)
_BLACK_AND_WHITE = re.compile(r"BLACK\s+AND\s+WHITE\s+FLAG", re.IGNORECASE)
_TRACK_LIMITS = re.compile(r"TRACK\s+LIMITS", re.IGNORECASE)
_DELETED = re.compile(r"\bDELETED\b", re.IGNORECASE)
_INCIDENT = re.compile(r"\bINCIDENT\b", re.IGNORECASE)
_PENALTY = re.compile(r"\bPENALTY\b", re.IGNORECASE)

_FINAL_TRACK_LIMITS_WARNING = 3


def _to_utc(value: str | datetime) -> datetime:
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


@dataclass
class PenaltyRecord:
    """One penalty handed to a driver, and whether it has been served."""

    driver_number: int
    kind: str
    seconds: int | None = None
    places: int | None = None
    is_served: bool = False


@dataclass
class DriverViolations:
    """One driver's race-control violations so far in the session."""

    driver_number: int
    track_limits_warnings: int = 0
    active_investigations: list[str] = field(default_factory=list)
    penalties: list[PenaltyRecord] = field(default_factory=list)


class PenaltyLedger:
    """Track each driver's track-limit warnings, investigations, and penalties."""

    def __init__(self) -> None:
        self.ledger: dict[int, DriverViolations] = {}

    @classmethod
    def from_history(
        cls,
        race_controls: list[RaceControl],
        start: datetime,
    ) -> PenaltyLedger:
        """Replay race-control messages at or before ``start`` in time order."""
        ledger = cls()
        start = _to_utc(start)
        dated = [row for row in race_controls if _to_utc(row.date) <= start]
        dated.sort(key=lambda row: _to_utc(row.date))
        for row in dated:
            ledger.apply_race_control(row)
        return ledger

    def get(self, driver_number: int) -> DriverViolations | None:
        """Return this driver's violations, or None if they have none yet."""
        return self.ledger.get(driver_number)

    def _extract_driver_number(self, row: RaceControl) -> int | None:
        match = _CAR_NUMBER.search(row.message or "")
        if match is not None:
            return int(match.group(1))
        return row.driver_number

    def _read_track_limits_warning(self, row: RaceControl) -> int | None:
        message = row.message or ""
        if not _TRACK_LIMITS.search(message):
            return None
        if _INCIDENT.search(message) or _PENALTY.search(message):
            return None
        if _BLACK_AND_WHITE.search(message):
            return _FINAL_TRACK_LIMITS_WARNING
        if _DELETED.search(message):
            return 1
        if _CAR_NUMBER.search(message):
            return 1
        return None

    def _apply_track_limits_warning(self, driver_number: int, warning: int) -> None:
        violations = self.ledger.get(driver_number)
        if violations is None:
            violations = DriverViolations(driver_number=driver_number)
            self.ledger[driver_number] = violations
        if warning >= _FINAL_TRACK_LIMITS_WARNING:
            violations.track_limits_warnings = _FINAL_TRACK_LIMITS_WARNING
            return
        violations.track_limits_warnings = min(
            violations.track_limits_warnings + warning,
            _FINAL_TRACK_LIMITS_WARNING,
        )

    def apply_race_control(self, row: RaceControl) -> None:
        """Apply one race-control message to the ledger."""
        warning = self._read_track_limits_warning(row)
        if warning is None:
            return
        driver_number = self._extract_driver_number(row)
        if driver_number is None:
            return
        self._apply_track_limits_warning(driver_number, warning)
