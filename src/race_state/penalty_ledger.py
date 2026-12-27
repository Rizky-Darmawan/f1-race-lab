"""Per-driver race-control violations: track limits, investigations, penalties.

Race-control messages usually leave ``driver_number`` empty and name the car in
the text instead, so the car number is parsed out of the message first and the
field is only a fallback.
"""

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from src.historical.race_control import RaceControl


class PenaltyKind(StrEnum):
    """The kind of penalty a driver was handed."""

    TIME = "TIME"
    STOP_AND_GO = "STOP_AND_GO"
    DRIVE_THROUGH = "DRIVE_THROUGH"
    GRID_POSITION = "GRID_POSITION"


_CAR_NUMBER = re.compile(r"\bCAR\s*0*(\d+)\b", re.IGNORECASE)
_CARS_REFERENCE = re.compile(
    r"\bCARS?\s+((?:\d+\s*(?:\([^)]*\))?)(?:\s*(?:,|AND)\s*\d+\s*(?:\([^)]*\))?)*)",
    re.IGNORECASE,
)

_FINAL_TRACK_LIMITS_WARNING = 3


def _to_utc(value: str | datetime) -> datetime:
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


@dataclass
class PenaltyRecord:
    """One penalty handed to a driver, and whether it has been served."""

    driver_number: int
    kind: PenaltyKind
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


def _violations_for(
    ledger: dict[int, DriverViolations],
    driver_number: int,
) -> DriverViolations:
    violations = ledger.get(driver_number)
    if violations is None:
        violations = DriverViolations(driver_number=driver_number)
        ledger[driver_number] = violations
    return violations


class _TrackLimits:
    """Read track-limit warnings out of race-control messages.

    The feed does not publish a strike counter, so a warning is one deleted lap
    and the black-and-white flag marks the final warning for that car.
    """

    _BLACK_AND_WHITE = re.compile(r"BLACK\s+AND\s+WHITE\s+FLAG", re.IGNORECASE)
    _TRACK_LIMITS = re.compile(r"TRACK\s+LIMITS", re.IGNORECASE)
    _DELETED = re.compile(r"\bDELETED\b", re.IGNORECASE)
    _INCIDENT = re.compile(r"\bINCIDENT\b", re.IGNORECASE)
    _PENALTY = re.compile(r"\bPENALTY\b", re.IGNORECASE)

    def __init__(self, ledger: dict[int, DriverViolations]) -> None:
        self._ledger = ledger

    def _read_warning(self, row: RaceControl) -> int | None:
        message = row.message or ""
        if not self._TRACK_LIMITS.search(message):
            return None
        if self._INCIDENT.search(message) or self._PENALTY.search(message):
            return None
        if self._BLACK_AND_WHITE.search(message):
            return _FINAL_TRACK_LIMITS_WARNING
        if self._DELETED.search(message) or _CAR_NUMBER.search(message):
            return 1
        return None

    def _driver_number(self, row: RaceControl) -> int | None:
        match = _CAR_NUMBER.search(row.message or "")
        if match is not None:
            return int(match.group(1))
        return row.driver_number

    def apply(self, row: RaceControl) -> bool:
        """Apply one message, returning whether it was a track-limits warning."""
        warning = self._read_warning(row)
        if warning is None:
            return False
        driver_number = self._driver_number(row)
        if driver_number is None:
            return True
        violations = _violations_for(self._ledger, driver_number)
        if warning >= _FINAL_TRACK_LIMITS_WARNING:
            violations.track_limits_warnings = _FINAL_TRACK_LIMITS_WARNING
            return True
        violations.track_limits_warnings = min(
            violations.track_limits_warnings + warning,
            _FINAL_TRACK_LIMITS_WARNING,
        )
        return True


class _Investigations:
    """Read steward investigations out of race-control messages.

    An incident is noted for one or more cars, and a later decision closes the
    investigations of the cars that decision names.
    """

    _NOTED = re.compile(
        r"\bNOTED\b|\bUNDER\s+INVESTIGATION\b|\bWILL\s+BE\s+INVESTIGATED\b",
        re.IGNORECASE,
    )
    _RESOLVED = re.compile(
        r"NO\s+FURTHER\s+ACTION|NO\s+FURTHER\s+INVESTIGATION|NO\s+INVESTIGATION\s+NECESSARY"
        r"|\bREVIEWED\b\s+NO\s+FURTHER",
        re.IGNORECASE,
    )
    _INCIDENT = re.compile(r"\bINCIDENT\b", re.IGNORECASE)
    _TAILING_CLAUSE = re.compile(
        r"\b(?:AFTER\s+THE\s+(?:RACE|SESSION|SPRINT))\b\s*-?\s*",
        re.IGNORECASE,
    )

    def __init__(self, ledger: dict[int, DriverViolations]) -> None:
        self._ledger = ledger

    def _get_flagged_driver_numbers(self, row: RaceControl) -> list[int]:
        match = _CARS_REFERENCE.search(row.message or "")
        if match is None:
            return [row.driver_number] if row.driver_number is not None else []
        return [int(number) for number in re.findall(r"\d+", match.group(1))]

    def _read_reason(self, row: RaceControl) -> str | None:
        message = row.message or ""
        marker = self._NOTED.search(message)
        if marker is None:
            return None
        reason = message[marker.end() :].strip(" -–:")
        reason = self._TAILING_CLAUSE.sub("", reason).strip(" -–:")
        return reason or None

    def apply(self, row: RaceControl) -> None:
        """Apply one message, opening or closing investigations as it describes."""
        message = row.message or ""
        if not self._INCIDENT.search(message) and not self._NOTED.search(message):
            return
        if self._RESOLVED.search(message):
            reason = None
        elif self._NOTED.search(message):
            reason = self._read_reason(row)
        else:
            return
        for driver_number in self._get_flagged_driver_numbers(row):
            violations = _violations_for(self._ledger, driver_number)
            if reason is None:
                violations.active_investigations.clear()
                continue
            if reason not in violations.active_investigations:
                violations.active_investigations.append(reason)


class _Penalties:
    """Read penalties out of race-control messages.

    A penalty is handed to a car and then served later, and the served message
    repeats the penalty it settles.
    """

    _TIME_PENALTY = re.compile(r"\b(\d+)\s*SECOND\s+TIME\s+PENALTY\b", re.IGNORECASE)
    _STOP_AND_GO = re.compile(
        r"\b(?:(\d+)\s*SECOND\s+)?STOP[\s\-/]*(?:AND|&|/)[\s\-/]*GO\s+PENALTY\b",
        re.IGNORECASE,
    )
    _DRIVE_THROUGH = re.compile(r"\bDRIVE[\s\-]*THROUGH\s+PENALTY\b", re.IGNORECASE)
    _GRID_POSITION = re.compile(
        r"\b(?:(\d+)\s*PLACE\s+)?GRID\s+(?:POSITION\s+)?PENALTY\b",
        re.IGNORECASE,
    )
    _SERVED = re.compile(r"\bPENALTY\s+SERVED\b|\bSERVED\s+PENALTY\b", re.IGNORECASE)

    def __init__(self, ledger: dict[int, DriverViolations]) -> None:
        self._ledger = ledger

    def _driver_number(self, row: RaceControl) -> int | None:
        match = _CAR_NUMBER.search(row.message or "")
        if match is not None:
            return int(match.group(1))
        return row.driver_number

    def _read_penalty(self, row: RaceControl) -> tuple[PenaltyKind, int | None, int | None] | None:
        message = row.message or ""
        stop_and_go = self._STOP_AND_GO.search(message)
        if stop_and_go is not None:
            seconds = int(stop_and_go.group(1)) if stop_and_go.group(1) else None
            return (PenaltyKind.STOP_AND_GO, seconds, None)
        time_penalty = self._TIME_PENALTY.search(message)
        if time_penalty is not None:
            return (PenaltyKind.TIME, int(time_penalty.group(1)), None)
        if self._DRIVE_THROUGH.search(message):
            return (PenaltyKind.DRIVE_THROUGH, None, None)
        grid = self._GRID_POSITION.search(message)
        if grid is not None:
            places = int(grid.group(1)) if grid.group(1) else None
            return (PenaltyKind.GRID_POSITION, None, places)
        return None

    def _find_unserved_penalty(
        self,
        driver_number: int,
        kind: PenaltyKind,
        seconds: int | None,
    ) -> PenaltyRecord | None:
        violations = self._ledger.get(driver_number)
        if violations is None:
            return None
        for penalty in violations.penalties:
            if penalty.is_served:
                continue
            if penalty.kind != kind:
                continue
            if seconds is not None and penalty.seconds != seconds:
                continue
            return penalty
        return None

    def apply(self, row: RaceControl) -> None:
        """Apply one message, handing out or settling a penalty as it describes."""
        message = row.message or ""
        penalty = self._read_penalty(row)
        if penalty is None:
            return
        penalty_kind, seconds, places = penalty
        driver_number = self._driver_number(row)
        if driver_number is None:
            return
        if self._SERVED.search(message):
            record = self._find_unserved_penalty(driver_number, penalty_kind, seconds)
            if record is not None:
                record.is_served = True
            return
        violations = _violations_for(self._ledger, driver_number)
        violations.penalties.append(
            PenaltyRecord(
                driver_number=driver_number,
                kind=penalty_kind,
                seconds=seconds,
                places=places,
                is_served=False,
            )
        )


class PenaltyLedger:
    """Track each driver's track-limit warnings, investigations, and penalties."""

    def __init__(self) -> None:
        self.ledger: dict[int, DriverViolations] = {}
        self._track_limits = _TrackLimits(self.ledger)
        self._investigations = _Investigations(self.ledger)
        self._penalties = _Penalties(self.ledger)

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

    def apply_race_control(self, row: RaceControl) -> None:
        """Apply one race-control message to the ledger."""
        if self._track_limits.apply(row):
            return
        self._investigations.apply(row)
        self._penalties.apply(row)
