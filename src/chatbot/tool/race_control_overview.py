"""LLM tools that read live race state."""

import re

from src.race_state.penalty_ledger import (
    _CAR_NUMBER,
    FINAL_TRACK_LIMITS_WARNING,
    DriverViolations,
    PenaltyRecord,
)
from src.race_state.race_state import RaceState
from src.race_state.session_clock import CautionInterval, SafetyCarPeriod

_VALID_CATEGORIES = ("TrackLimits", "Investigation", "Penalty", "Flag", "BlackWhiteFlag")

_UNKNOWN_POSITION = 10**9

_CATEGORY_PATTERNS: dict[str, re.Pattern[str]] = {
    "TrackLimits": re.compile(r"TRACK\s+LIMITS", re.IGNORECASE),
    "Investigation": re.compile(
        r"\bNOTED\b|UNDER\s+INVESTIGATION|INVESTIGATED|NO\s+FURTHER\s+ACTION|REVIEWED",
        re.IGNORECASE,
    ),
    "Penalty": re.compile(
        r"\bPENALTY\b|STOP[\s\-/]*(?:AND|&|/)[\s\-/]*GO|DRIVE[\s\-]*THROUGH|GRID\s+POSITION",
        re.IGNORECASE,
    ),
    # The lookbehind keeps black-and-white flag messages out of the Flag
    # category; it relies on feed messages being whitespace-normalized.
    "Flag": re.compile(
        r"(?<!BLACK\sAND\sWHITE\s)FLAG\b|\bYELLOW\b|SAFETY\s+CAR|\bVSC\b|TRACK\s+GREEN",
        re.IGNORECASE,
    ),
    "BlackWhiteFlag": re.compile(r"BLACK\s+AND\s+WHITE", re.IGNORECASE),
}


class _RaceControlOverview:
    """Own the race-control query against one live ``RaceState``."""

    def __init__(self, race_state: RaceState) -> None:
        self._race_state = race_state

    def _create_payload(self, error: str | None = None) -> dict[str, object]:
        return {
            "error": error,
            "driver_number": None,
            "full_name": None,
            "name_acronym": None,
            "position": None,
            "track_limits_warnings": None,
            "black_and_white_flag": None,
            "active_investigations": None,
            "served_and_pending_penalties": None,
            "current_flag": None,
            "safety_car_periods": None,
            "caution_intervals": None,
            "grid_steward_summary": None,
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
        return {
            "lap": penalty.lap,
            "kind": penalty.kind,
            "seconds": penalty.seconds,
            "places": penalty.places,
        }

    def _split_penalties(self, penalties: list[PenaltyRecord]) -> dict[str, object]:
        served = [self._serialize_penalty(p) for p in penalties if p.is_served]
        pending = [self._serialize_penalty(p) for p in penalties if not p.is_served]
        return {"served": served, "pending": pending}

    def _is_selected_driver(
        self,
        message: str,
        driver_number: int | None,
        category: str | None,
    ) -> bool:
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
                "laps": violations.track_limits_warning_laps,
                "count": len(violations.track_limits_warning_laps),
                "limit": FINAL_TRACK_LIMITS_WARNING,
            }
        if category in (None, "BlackWhiteFlag"):
            payload["black_and_white_flag"] = [
                {"lap": lap, "reason": reason} for lap, reason in violations.black_and_white_flags
            ]
        if category in (None, "Investigation"):
            payload["active_investigations"] = [
                {"lap": lap, "reason": reason} for lap, reason in violations.active_investigations
            ]
        if category in (None, "Penalty"):
            payload["served_and_pending_penalties"] = self._split_penalties(violations.penalties)

    def _create_driver_payload(
        self,
        payload: dict[str, object],
        driver_number: int,
        category: str | None,
        last_n_events: int,
    ) -> dict[str, object]:
        identity = self._race_state.drivers.get(driver_number)
        violations = self._get_violations(driver_number)
        payload["driver_number"] = driver_number
        payload["full_name"] = None if identity is None else identity.full_name
        payload["name_acronym"] = None if identity is None else identity.name_acronym
        payload["position"] = None if identity is None else identity.position
        self._apply_category_sections(payload, violations, category)
        payload["feed"] = self._build_feed(driver_number, category, last_n_events)
        return payload

    def _serialize_safety_car_period(self, period: SafetyCarPeriod) -> dict[str, object]:
        return {"kind": period.kind, "start_lap": period.start_lap, "end_lap": period.end_lap}

    def _serialize_caution_interval(self, interval: CautionInterval) -> dict[str, object]:
        return {
            "kind": interval.kind,
            "start": interval.start.isoformat(),
            "end": None if interval.end is None else interval.end.isoformat(),
        }

    def _get_position_sort_key(self, driver_number: int) -> tuple[int, int]:
        identity = self._race_state.drivers.get(driver_number)
        if identity is None or identity.position < 1:
            return (_UNKNOWN_POSITION, driver_number)
        return (identity.position, driver_number)

    def _has_steward_interest(self, violations: DriverViolations, category: str | None) -> bool:
        if category in (None, "TrackLimits") and len(violations.track_limits_warning_laps) > 0:
            return True
        if category in (None, "Investigation") and violations.active_investigations:
            return True
        if category in (None, "BlackWhiteFlag") and violations.black_and_white_flags:
            return True
        return category in (None, "Penalty") and any(not p.is_served for p in violations.penalties)

    def _create_grid_row(
        self,
        driver_number: int,
        violations: DriverViolations,
        category: str | None,
    ) -> dict[str, object]:
        identity = self._race_state.drivers.get(driver_number)
        row: dict[str, object] = {
            "driver_number": driver_number,
            "name_acronym": None if identity is None else identity.name_acronym,
            "position": None if identity is None else identity.position,
            "track_limits_warnings": None,
            "black_and_white_flag": None,
            "active_investigations": None,
            "served_and_pending_penalties": None,
        }
        self._apply_category_sections(row, violations, category)
        return row

    def _create_grid_summary(self, category: str | None) -> list[dict[str, object]]:
        ledger = self._race_state.penalties.ledger
        selected = [
            number
            for number, violations in ledger.items()
            if self._has_steward_interest(violations, category)
        ]
        selected.sort(key=self._get_position_sort_key)
        return [self._create_grid_row(number, ledger[number], category) for number in selected]

    def _create_global_payload(
        self,
        payload: dict[str, object],
        category: str | None,
        last_n_events: int,
    ) -> dict[str, object]:
        if category in (None, "Flag"):
            clock = self._race_state.clock
            payload["current_flag"] = clock.flag
            payload["safety_car_periods"] = [
                self._serialize_safety_car_period(period) for period in clock.safety_car_periods
            ]
            payload["caution_intervals"] = [
                self._serialize_caution_interval(interval) for interval in clock.caution_intervals
            ]
        if category != "Flag":
            payload["grid_steward_summary"] = self._create_grid_summary(category)
        payload["feed"] = self._build_feed(None, category, last_n_events)
        return payload

    def run(
        self,
        driver_number: int | None,
        category: str | None,
        last_n_events: int,
    ) -> dict[str, object]:
        """Fill an explicit base payload with the driver, global, or error view."""
        error = self._validate(category, last_n_events)
        if error is not None:
            return self._create_payload(error)
        payload = self._create_payload()
        if driver_number is None:
            return self._create_global_payload(payload, category, last_n_events)
        return self._create_driver_payload(payload, driver_number, category, last_n_events)


def get_race_control_overview(
    race_state: RaceState,
    driver_number: int | None = None,
    category: str | None = None,
    last_n_events: int = 10,
) -> dict[str, object]:
    """Report race-control violations, flags, and steward events for the session.

    With ``driver_number`` this reads that car's penalty ledger: track-limit
    strikes against the three-strike limit, the black-and-white flags shown
    to the car, open steward investigations, and penalties split into served
    and pending, plus a feed of the recent race-control messages that name
    the car.
    Without ``driver_number`` it returns the global track flag, safety-car and
    caution periods, a grid-wide steward summary, and the full feed.

    Args:
        race_state: Live session snapshots used as the source of truth.
        driver_number: The car to report on. ``None`` returns the global view.
        category: Optional category filter: ``TrackLimits``, ``Investigation``,
            ``Penalty``, ``Flag`` or ``BlackWhiteFlag``. It narrows the returned sections and
            the feed; ``None`` keeps every category.
        last_n_events: How many of the newest feed messages to keep, at least 1.
            Defaults to 10.

    Returns:
        Driver queries return identity, track-limit warning ``laps`` and
        their ``count`` against the ``limit``, the black-and-white flags
        shown to the car as ``{lap, reason}`` entries, active
        investigations as ``{lap, reason}`` entries, and served versus
        pending penalties each carrying its ``lap``. Global queries
        return ``current_flag``, safety-car and caution periods, and the
        ``grid_steward_summary`` of drivers with active steward business in
        race order. Both return the ``feed`` of matching race-control
        messages, oldest first. Invalid inputs return an ``error`` field. The
        race-control state keeps the newest 10 messages, so the feed never
        holds more than 10.
    """
    return _RaceControlOverview(race_state).run(driver_number, category, last_n_events)
