"""LLM tools that read live race state."""

from src.race_state.pit_state import PitStop
from src.race_state.race_state import RaceState
from src.race_state.tyre_state import CompletedStint

_ALLOWED_COMPOUNDS = frozenset({"SOFT", "MEDIUM", "HARD", "INTER", "WET"})
_UNKNOWN_POSITION = 10**9


class _TireAndStintOverview:
    """Own the tyre, stint, and pit-stop overview against one live ``RaceState``."""

    def __init__(self, race_state: RaceState) -> None:
        self._race_state = race_state

    def _normalize_compound(self, compound: str) -> str:
        value = compound.strip().upper()
        if value == "INTERMEDIATE":
            return "INTER"
        return value

    def _get_active_compound(self, driver_number: int) -> str | None:
        tyre = self._race_state.tyres.active_stint.get(driver_number)
        if tyre is None:
            return None
        return self._normalize_compound(tyre.compound)

    def _get_position_sort_key(self, driver_number: int) -> tuple[int, int]:
        identity = self._race_state.drivers.get(driver_number)
        if identity is None or identity.position < 1:
            return (_UNKNOWN_POSITION, driver_number)
        return (identity.position, driver_number)

    def _select_driver_numbers(
        self,
        driver_numbers: list[int] | None,
        compound_filter: str | None,
    ) -> list[int]:
        if driver_numbers is None:
            selected = [r.driver_number for r in self._race_state.drivers if r.position >= 1]
        else:
            selected = list(driver_numbers)
        if compound_filter is not None:
            selected = [
                driver_number
                for driver_number in selected
                if self._get_active_compound(driver_number) == compound_filter
            ]
        selected.sort(key=self._get_position_sort_key)
        return selected

    def _create_pit_stop_payload(
        self,
        pit: PitStop,
        session_median: float | None,
    ) -> dict[str, object]:
        delta = None if session_median is None else pit.pit_duration - session_median
        return {
            "lap_number": pit.lap_number,
            "pit_duration": pit.pit_duration,
            "delta_to_session_median": delta,
        }

    def _create_prior_stint_payload(self, stint: CompletedStint) -> dict[str, object]:
        return {
            "stint_number": stint.stint_number,
            "compound": stint.compound,
            "stint_length": stint.stint_length,
            "average_clean_pace": stint.average_clean_pace,
        }

    def _create_driver_payload(self, driver_number: int) -> dict[str, object]:
        """Build one driver's position, active tyre, stops, and prior stints."""
        identity = self._race_state.drivers.get(driver_number)
        tyre = self._race_state.tyres.active_stint.get(driver_number)
        pits = self._race_state.pits.get_pits_of_driver(driver_number)
        session_median = self._race_state.pits.session_median_pit_duration
        prior_stints = [
            stint
            for stint in self._race_state.tyres.completed_stints
            if stint.driver_number == driver_number
        ]
        prior_stints.sort(key=lambda stint: stint.stint_number)
        return {
            "position": None if identity is None else identity.position,
            "driver_number": driver_number,
            "name_acronym": None if identity is None else identity.name_acronym,
            "compound": None if tyre is None else tyre.compound,
            "current_tyre_age": None if tyre is None else tyre.current_tyre_age,
            "stops_completed": len(pits),
            "pit_stops": [self._create_pit_stop_payload(pit, session_median) for pit in pits],
            "prior_stints": [self._create_prior_stint_payload(stint) for stint in prior_stints],
        }

    def run(
        self,
        driver_numbers: list[int] | None,
        compound_filter: str | None,
    ) -> dict[str, object]:
        """Collect tyre, stint, and pit-stop rows for the requested drivers."""
        if driver_numbers is not None and not driver_numbers:
            return {"error": "driver_numbers must contain at least one driver", "drivers": []}
        normalized_filter = None
        if compound_filter is not None:
            normalized_filter = self._normalize_compound(compound_filter)
            if normalized_filter not in _ALLOWED_COMPOUNDS:
                return {
                    "error": "compound_filter must be SOFT, MEDIUM, HARD, INTER, or WET",
                    "drivers": [],
                }
        selected_driver_numbers = self._select_driver_numbers(driver_numbers, normalized_filter)
        return {
            "session_median_pit_duration": self._race_state.pits.session_median_pit_duration,
            "drivers": [self._create_driver_payload(i) for i in selected_driver_numbers],
        }


def get_tire_and_stint_overview(
    race_state: RaceState,
    driver_numbers: list[int] | None = None,
    compound_filter: str | None = None,
) -> dict[str, object]:
    """Give a grid-wide or subset view of compounds, tyre ages, pits, and stints.

    Reads the stint and tyre inventory ledger plus recorded pit-stop durations
    from live race state. ``driver_numbers`` of ``None`` returns every driver
    currently on the classified grid, sorted by position.

    Args:
        race_state: Live session snapshots used as the source of truth.
        driver_numbers: Drivers to include. ``None`` uses the active grid.
        compound_filter: Optional active-compound filter: ``SOFT``, ``MEDIUM``,
            ``HARD``, ``INTER``, or ``WET``.

    Returns:
        Per-driver position, acronym, active compound, exact current tyre age,
        stops completed, each pit duration versus the session median, and prior
        stint summaries. Invalid inputs return an ``error`` field instead of
        driver rows.
    """
    return _TireAndStintOverview(race_state).run(driver_numbers, compound_filter)
