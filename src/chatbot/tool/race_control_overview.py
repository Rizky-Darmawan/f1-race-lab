"""LLM tools that read live race state."""

import re

from src.race_state.penalty_ledger import (
    _CAR_NUMBER,
    _FINAL_TRACK_LIMITS_WARNING,
    DriverViolations,
    PenaltyRecord,
)
from src.race_state.race_state import RaceState

_VALID_CATEGORIES = ("TrackLimits", "Investigation", "Penalty", "Flag")

_CATEGORY_PATTERNS: dict[str, re.Pattern[str]] = {
    "TrackLimits": re.compile(r"TRACK\s+LIMITS|BLACK\s+AND\s+WHITE\s+FLAG", re.IGNORECASE),
    "Investigation": re.compile(
        r"\bNOTED\b|UNDER\s+INVESTIGATION|INVESTIGATED|NO\s+FURTHER\s+ACTION|REVIEWED",
        re.IGNORECASE,
    ),
    "Penalty": re.compile(
        r"\bPENALTY\b|STOP[\s\-/]*(?:AND|&|/)[\s\-/]*GO|DRIVE[\s\-]*THROUGH|GRID\s+POSITION",
        re.IGNORECASE,
    ),
    "Flag": re.compile(r"\bFLAG\b|\bYELLOW\b|SAFETY\s+CAR|\bVSC\b|TRACK\s+GREEN", re.IGNORECASE),
}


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
            "feed": None,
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

    def _is_selected_driver(self, message: str, driver_number: int | None, category: str | None) -> bool:
        if driver_number is not None:
            match = _CAR_NUMBER.search(message)
            if match is None or int(match.group(1)) != driver_number:
                return False
        if category is None:
            return True
        return _CATEGORY_PATTERNS[category].search(message) is not None

    def _build_feed(
        self,
        driver_number: int | None,
        category: str | None,
        last_n_events: int,
    ) -> list[dict[str, object]]:
        feed: list[dict[str, object]] = []
        for event in self._race_state.race_control.recent_events:
            if not self._is_selected_driver(event.message, driver_number, category):
                continue
            feed.append(
                {
                    "date": event.date.isoformat(),
                    "lap_number": event.lap_number,
                    "message": event.message,
                }
            )
        return feed[-last_n_events:]

    def _apply_category_sections(
        self,
        payload: dict[str, object],
        violations: DriverViolations,
        category: str | None,
    ) -> None:
        if category in (None, "TrackLimits"):
            payload["track_limits_warnings"] = {
                "count": violations.track_limits_warnings,
                "limit": _FINAL_TRACK_LIMITS_WARNING,
            }
            payload["black_and_white_flag"] = (
                violations.track_limits_warnings >= _FINAL_TRACK_LIMITS_WARNING
            )
        if category in (None, "Investigation"):
            payload["active_investigations"] = list(violations.active_investigations)
        if category in (None, "Penalty"):
            payload["served_and_pending_penalties"] = self._split_penalties(violations.penalties)

    def _create_driver_payload(
        self,
        driver_number: int,
        category: str | None,
        last_n_events: int,
    ) -> dict[str, object]:
        identity = self._race_state.drivers.get(driver_number)
        violations = self._get_violations(driver_number)
        payload: dict[str, object] = {
            "error": None,
            "driver_number": driver_number,
            "full_name": None if identity is None else identity.full_name,
            "name_acronym": None if identity is None else identity.name_acronym,
            "position": None if identity is None else identity.position,
            "track_limits_warnings": None,
            "black_and_white_flag": None,
            "active_investigations": None,
            "served_and_pending_penalties": None,
        }
        self._apply_category_sections(payload, violations, category)
        payload["feed"] = self._build_feed(driver_number, category, last_n_events)
        return payload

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
        return self._create_driver_payload(driver_number, category, last_n_events)


def get_race_control_overview(
    race_state: RaceState,
    driver_number: int | None = None,
    category: str | None = None,
    last_n_events: int = 10,
) -> dict[str, object]:
    """Report one driver's race-control violations so far in the session.

    Reads the penalty ledger from live race state: track-limit warnings against
    the three-strike limit that earns the black-and-white flag, open steward
    investigations, and penalties split into served and pending. The feed holds
    the recent race-control messages that name that car.

    Args:
        race_state: Live session snapshots used as the source of truth.
        driver_number: The car to report on. Required.
        category: Optional category filter: ``TrackLimits``, ``Investigation``,
            ``Penalty``, or ``Flag``. It narrows the returned sections and the
            feed; ``None`` keeps every category.
        last_n_events: How many of the newest feed messages to keep, at least 1.
            Defaults to 10.

    Returns:
        The driver's identity, track-limit warnings as ``count`` against the
        ``limit``, black-and-white flag state, active investigations, and served
        versus pending penalties, plus the ``feed`` of matching race-control
        messages, oldest first. Invalid inputs return an ``error`` field. A
        driver with no recorded violations reports zero counts and empty lists.
        The race-control state keeps the newest 10 messages, so the feed never
        holds more than 10.
    """
    return _RaceControlOverview(race_state).run(driver_number, category, last_n_events)
