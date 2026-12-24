"""LLM tools that read live race state."""

from src.race_state.driver_registry import DriverRow
from src.race_state.lap_pace import FinishedLap
from src.race_state.race_state import RaceState


def _get_gap_to_leader(row: DriverRow) -> float:
    if row.position == 1:
        return 0.0
    return row.gap_to_leader


class _BattleOutlook:
    """Own the two-driver catch-up query against one live ``RaceState``."""

    def __init__(self, race_state: RaceState) -> None:
        self._race_state = race_state

    def _create_error_payload(self, message: str) -> dict[str, object]:
        return {
            "error": message,
            "current_lap": None,
            "flag": None,
            "laps_remaining": None,
            "ahead": None,
            "chaser": None,
            "gap_seconds": None,
            "cars_between": None,
            "pace_delta_per_lap": None,
            "laps_to_catch": None,
            "can_catch_on_current_pace": None,
        }

    def _get_clean_laps(self, driver_number: int, last_n_laps: int) -> list[FinishedLap]:
        laps = self._race_state.pace.get_finished_laps_of_driver(driver_number)
        selected = [lap for lap in laps if lap.valid]
        return selected[-last_n_laps:]

    def _calculate_average_pace(self, laps: list[FinishedLap]) -> float | None:
        if not laps:
            return None
        return sum(lap.lap_duration for lap in laps) / len(laps)

    def _create_driver_payload(
        self,
        driver_number: int,
        last_n_laps: int,
    ) -> dict[str, object]:
        identity = self._race_state.drivers.get(driver_number)
        laps = self._get_clean_laps(driver_number, last_n_laps)
        return {
            "driver_number": driver_number,
            "full_name": None if identity is None else identity.full_name,
            "name_acronym": None if identity is None else identity.name_acronym,
            "position": None if identity is None else identity.position,
            "average_pace": self._calculate_average_pace(laps),
            "laps": [{"lap_number": lap.lap_number, "lap_time": lap.lap_duration} for lap in laps],
        }

    def _is_classified(self, driver_row: DriverRow | None) -> bool:
        return driver_row is not None and driver_row.position >= 1

    def _count_cars_between_driver(self, first_driver: DriverRow, second_driver: DriverRow) -> int:
        low = min(first_driver.position, second_driver.position)
        high = max(first_driver.position, second_driver.position)
        drivers = self._race_state.drivers
        return sum(
            1 for row in drivers if row.position >= 1 and low < row.position < high
        )

    def _get_ahead_and_chaser(
        self,
        first_driver: DriverRow,
        second_driver: DriverRow,
    ) -> tuple[DriverRow, DriverRow] | None:
        if first_driver.position == second_driver.position:
            return None
        if first_driver.position < second_driver.position:
            return first_driver, second_driver
        return second_driver, first_driver

    def _catch_fields(
        self,
        gap_seconds: float | None,
        pace_delta_per_lap: float | None,
        laps_remaining: int,
    ) -> tuple[float | None, bool | None]:
        if gap_seconds is None or pace_delta_per_lap is None:
            return None, None
        if pace_delta_per_lap <= 0 or gap_seconds <= 0:
            return None, False
        laps_to_catch = gap_seconds / pace_delta_per_lap
        return laps_to_catch, laps_to_catch <= laps_remaining

    def run(self, driver_numbers: list[int], last_n_laps: int) -> dict[str, object]:
        """Collect gap, recent pace, and a simple laps-to-catch estimate."""
        if len(driver_numbers) != 2:
            return self._create_error_payload("driver_numbers must contain exactly two drivers")
        if driver_numbers[0] == driver_numbers[1]:
            return self._create_error_payload("driver_numbers must contain two different drivers")
        if last_n_laps < 1:
            return self._create_error_payload("last_n_laps must be at least 1")
        first_number, second_number = driver_numbers
        first_identity = self._race_state.drivers.get(first_number)
        second_identity = self._race_state.drivers.get(second_number)
        first_payload = self._create_driver_payload(first_number, last_n_laps)
        second_payload = self._create_driver_payload(second_number, last_n_laps)
        clock = self._race_state.clock
        laps_remaining = clock.total_laps - clock.current_lap
        payload: dict[str, object] = {
            "current_lap": clock.current_lap,
            "flag": clock.flag,
            "laps_remaining": laps_remaining,
            "ahead": None,
            "chaser": None,
            "gap_seconds": None,
            "cars_between": None,
            "pace_delta_per_lap": None,
            "laps_to_catch": None,
            "can_catch_on_current_pace": None,
        }
        if not self._is_classified(first_identity) or not self._is_classified(second_identity):
            return payload
        ordered = self._get_ahead_and_chaser(first_identity, second_identity)
        if ordered is None:
            return payload
        ahead_row, chaser_row = ordered
        ahead = first_payload if first_number == ahead_row.driver_number else second_payload
        chaser = first_payload if first_number == chaser_row.driver_number else second_payload
        gap_seconds = _get_gap_to_leader(chaser_row) - _get_gap_to_leader(ahead_row)
        ahead_pace = ahead["average_pace"]
        chaser_pace = chaser["average_pace"]
        pace_delta = None
        if isinstance(ahead_pace, float) and isinstance(chaser_pace, float):
            pace_delta = ahead_pace - chaser_pace
        laps_to_catch, can_catch = self._catch_fields(gap_seconds, pace_delta, laps_remaining)
        payload.update(
            {
                "ahead": ahead,
                "chaser": chaser,
                "gap_seconds": gap_seconds,
                "cars_between": self._count_cars_between_driver(ahead_row, chaser_row),
                "pace_delta_per_lap": pace_delta,
                "laps_to_catch": laps_to_catch,
                "can_catch_on_current_pace": can_catch,
            }
        )
        return payload


def get_battle_outlook(
    race_state: RaceState,
    driver_numbers: list[int],
    last_n_laps: int = 3,
) -> dict[str, object]:
    """Estimate whether the chasing car can close on current gap and recent pace.

    Reads live order, gaps, and clean-lap pace from race state. The tool decides
    who is ahead from position. ``laps_to_catch`` is gap divided by the recent
    pace delta when the chaser is quicker. No catch percentage is returned.

    Args:
        race_state: Live session snapshots used as the source of truth.
        driver_numbers: Exactly two drivers to compare.
        last_n_laps: How many recent clean laps to average. Defaults to 3.

    Returns:
        Ahead and chasing drivers, gap in seconds, cars between, recent pace,
        laps remaining, and a simple catch estimate. Invalid inputs return an
        ``error`` field. Missing laps or unclassified cars leave derived catch
        fields as ``None``.
    """
    return _BattleOutlook(race_state).run(driver_numbers, last_n_laps)
