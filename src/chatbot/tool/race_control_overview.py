"""LLM tools that read live race state."""

from src.race_state.penalty_ledger import (
    _FINAL_TRACK_LIMITS_WARNING,
    DriverViolations,
    PenaltyRecord,
)
from src.race_state.race_state import RaceState

_VALID_CATEGORIES = ("TrackLimits", "Investigation", "Penalty", "Flag")


class _RaceControlOverview:
    """Own the race-control violation query against one live ``RaceState``."""

    def __init__(self, race_state: RaceState) -> None:
        self._race_state = race_state

    def _create_error_payload(self, message: str) -> dict[str, object]:
        return {
            "error": message,
            "driver_number": None,
            "full_name": None,
            "name_acronym": None,
            "position": None,
            "track_limits_warnings": None,
            "black_and_white_flag": None,
            "active_investigations": None,
            "served_and_pending_penalties": None,
        }

    def _validate(self, category: str | None, last_n_events: int) -> str | None:
        if category is not None and category not in _VALID_CATEGORIES:
            return f"category must be one of {', '.join(_VALID_CATEGORIES)}"
        if last_n_events < 1:
            return "last_n_events must be at least 1"
        return None

    def _get_violations(self, driver_number: int) -> DriverViolations:
        violations = self._race_state.penalties.get(driver_number)
        if violations is None:
            return DriverViolations(driver_number=driver_number)
        return violations

    def _serialize_penalty(self, penalty: PenaltyRecord) -> dict[str, object]:
        return {"kind": penalty.kind, "seconds": penalty.seconds, "places": penalty.places}

    def _split_penalties(self, penalties: list[PenaltyRecord]) -> dict[str, object]:
        served = [self._serialize_penalty(p) for p in penalties if p.is_served]
        pending = [self._serialize_penalty(p) for p in penalties if not p.is_served]
        return {"served": served, "pending": pending}

    def _create_driver_payload(self, driver_number: int) -> dict[str, object]:
        """Build one driver's identity, strikes, investigations, and penalties."""
        identity = self._race_state.drivers.get(driver_number)
        violations = self._get_violations(driver_number)
        warnings = violations.track_limits_warnings
        return {
            "error": None,
            "driver_number": driver_number,
            "full_name": None if identity is None else identity.full_name,
            "name_acronym": None if identity is None else identity.name_acronym,
            "position": None if identity is None else identity.position,
            "track_limits_warnings": {"count": warnings, "limit": _FINAL_TRACK_LIMITS_WARNING},
            "black_and_white_flag": warnings >= _FINAL_TRACK_LIMITS_WARNING,
            "active_investigations": list(violations.active_investigations),
            "served_and_pending_penalties": self._split_penalties(violations.penalties),
        }

    def run(
        self,
        driver_number: int | None,
        category: str | None,
        last_n_events: int,
    ) -> dict[str, object]:
        """Collect the driver's ledger violations, or an error payload."""
        error = self._validate(category, last_n_events)
        if error is not None:
            return self._create_error_payload(error)
        if driver_number is None:
            return self._create_error_payload("driver_number is required")
        return self._create_driver_payload(driver_number)


def get_race_control_overview(
    race_state: RaceState,
    driver_number: int | None = None,
    category: str | None = None,
    last_n_events: int = 10,
) -> dict[str, object]:
    """Report one driver's race-control violations so far in the session.

    Reads the penalty ledger from live race state: track-limit warnings against
    the three-strike limit that earns the black-and-white flag, open steward
    investigations, and penalties split into served and pending.

    Args:
        race_state: Live session snapshots used as the source of truth.
        driver_number: The car to report on. Required.
        category: Optional category filter: ``TrackLimits``, ``Investigation``,
            ``Penalty``, or ``Flag``. ``None`` keeps every category.
        last_n_events: Window of recent race-control messages, at least 1.
            Defaults to 10.

    Returns:
        The driver's identity, track-limit warnings as ``count`` against the
        ``limit``, black-and-white flag state, active investigations, and served
        versus pending penalties. Invalid inputs return an ``error`` field. A
        driver with no recorded violations reports zero counts and empty lists.
    """
    return _RaceControlOverview(race_state).run(driver_number, category, last_n_events)
