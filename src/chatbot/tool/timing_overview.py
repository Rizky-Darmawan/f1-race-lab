"""LLM tools that read live race state."""

from src.race_state.driver_registry import DriverRow
from src.race_state.race_state import RaceState

_UNKNOWN_POSITION = 10**9


class _TimingOverview:
    """Own the timing-tower query against one live ``RaceState``."""

    def __init__(self, race_state: RaceState) -> None:
        self._race_state = race_state

    def _get_position_sort_key(self, driver_number: int) -> tuple[int, int]:
        identity = self._race_state.drivers.get(driver_number)
        if identity is None or identity.position < 1:
            return (_UNKNOWN_POSITION, driver_number)
        return (identity.position, driver_number)

    def _select_driver_numbers(self, driver_numbers: list[int] | None) -> list[int]:
        if driver_numbers is None:
            selected = [r.driver_number for r in self._race_state.drivers if r.position >= 1]
        else:
            selected = list(driver_numbers)
        selected.sort(key=self._get_position_sort_key)
        return selected

    def _get_interval(self, identity: DriverRow | None) -> float | None:
        if identity is None or identity.position == 1:
            return None
        return identity.interval

    def _get_gap_to_leader(self, identity: DriverRow | None) -> float | None:
        if identity is None:
            return None
        if identity.position == 1:
            return 0.0
        return identity.gap_to_leader

    def _create_driver_payload(self, driver_number: int) -> dict[str, object]:
        """Build one driver's order, identity, interval, and gap to the leader."""
        identity = self._race_state.drivers.get(driver_number)
        return {
            "position": None if identity is None else identity.position,
            "driver_number": driver_number,
            "full_name": None if identity is None else identity.full_name,
            "name_acronym": None if identity is None else identity.name_acronym,
            "interval": self._get_interval(identity),
            "gap_to_leader": self._get_gap_to_leader(identity),
        }

    def run(self, driver_numbers: list[int] | None) -> dict[str, object]:
        """Collect timing-tower rows for the requested drivers."""
        if driver_numbers is not None and not driver_numbers:
            return {"error": "driver_numbers must contain at least one driver", "drivers": []}
        selected_driver_numbers = self._select_driver_numbers(driver_numbers)
        return {
            "drivers": [self._create_driver_payload(i) for i in selected_driver_numbers],
        }


def get_timing_overview(
    race_state: RaceState,
    driver_numbers: list[int] | None = None,
) -> dict[str, object]:
    """Give a grid-wide or subset view of order, names, intervals, and gaps.

    Reads live position and gap fields from race state. ``driver_numbers`` of
    ``None`` returns every driver currently on the classified grid, sorted by
    position.

    Args:
        race_state: Live session snapshots used as the source of truth.
        driver_numbers: Drivers to include. ``None`` uses the active grid.

    Returns:
        Per-driver position, full name, acronym, interval to the car ahead, and
        gap to the leader. The leader interval is ``None``. Invalid inputs
        return an ``error`` field instead of driver rows.
    """
    return _TimingOverview(race_state).run(driver_numbers)
