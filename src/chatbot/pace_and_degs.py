"""LLM tools that read live race state."""

from src.race_state.lap_pace import FinishedLap, LapRecord
from src.race_state.race_state import RaceState


class _LapPaceAndDegradation:
    """Own the pace-query steps against one live ``RaceState``."""

    def __init__(self, race_state: RaceState) -> None:
        self._race_state = race_state

    def _get_lap_records_by_driver_and_lap(
        self,
        lap_records: list[LapRecord],
    ) -> dict[tuple[int, int], LapRecord]:
        indexed: dict[tuple[int, int], LapRecord] = {}
        for record in lap_records:
            indexed[(record.driver_number, record.lap_number)] = record
        return indexed

    def _get_driver_finished_laps(
        self,
        laps: list[FinishedLap],
        last_n_laps: int,
        stint_number: int | None,
        include_invalid_laps: bool,
    ) -> list[FinishedLap]:
        selected = laps
        if stint_number is not None:
            selected = [lap for lap in selected if lap.stint_id == stint_number]
        if not include_invalid_laps:
            selected = [lap for lap in selected if lap.valid]
        return selected[-last_n_laps:]

    def _lap_payload(
        self,
        finished_lap: FinishedLap,
        lap_record: LapRecord | None,
    ) -> dict[str, object]:
        return {
            "lap_number": finished_lap.lap_number,
            "lap_time": finished_lap.lap_duration,
            "sector_1": finished_lap.sector_1,
            "sector_2": finished_lap.sector_2,
            "sector_3": finished_lap.sector_3,
            "is_valid_push_lap": finished_lap.valid,
            "rolling_3_lap_avg": None if lap_record is None else lap_record.rolling_3_lap_avg,
            "rolling_5_lap_avg": None if lap_record is None else lap_record.rolling_5_lap_avg,
            "stint_pace_delta": None if lap_record is None else lap_record.stint_pace_delta,
        }

    def _create_driver_payload(
        self,
        driver_number: int,
        last_n_laps: int,
        stint_number: int | None,
        include_invalid_laps: bool,
        lap_records: dict[tuple[int, int], LapRecord],
    ) -> dict[str, object]:
        """Build one driver's recent pace, sectors, degradation, and active tyre."""
        driver_identity = self._race_state.drivers.get(driver_number)
        tyre = self._race_state.tyres.active_stint.get(driver_number)
        selected_laps = self._get_driver_finished_laps(
            self._race_state.pace.get_finished_laps_of_driver(driver_number),
            last_n_laps,
            stint_number,
            include_invalid_laps,
        )
        laps = [
            self._lap_payload(lap, lap_records.get((lap.driver_number, lap.lap_number)))
            for lap in selected_laps
        ]
        latest = laps[-1] if laps else None
        return {
            "driver_number": driver_number,
            "name_acronym": None if driver_identity is None else driver_identity.name_acronym,
            "full_name": None if driver_identity is None else driver_identity.full_name,
            "compound": None if tyre is None else tyre.compound,
            "stint_number": None if tyre is None else tyre.stint_number,
            "tyre_age": None if tyre is None else tyre.current_tyre_age,
            "rolling_3_lap_avg": None if latest is None else latest["rolling_3_lap_avg"],
            "rolling_5_lap_avg": None if latest is None else latest["rolling_5_lap_avg"],
            "stint_pace_delta": None if latest is None else latest["stint_pace_delta"],
            "laps": laps,
        }

    def run(
        self,
        driver_numbers: list[int],
        last_n_laps: int,
        stint_number: int | None,
        include_invalid_laps: bool,
    ) -> dict[str, object]:
        """Collect the requested drivers' recent laps and pace metrics."""
        if not driver_numbers:
            return {"error": "driver_numbers must contain at least one driver", "drivers": []}
        if last_n_laps < 1:
            return {"error": "last_n_laps must be at least 1", "drivers": []}
        lap_records = self._get_lap_records_by_driver_and_lap(self._race_state.pace.laps)
        return {
            "drivers": [
                self._create_driver_payload(
                    driver_number,
                    last_n_laps,
                    stint_number,
                    include_invalid_laps,
                    lap_records,
                )
                for driver_number in driver_numbers
            ]
        }


def get_lap_pace_and_degradation(
    race_state: RaceState,
    driver_numbers: list[int],
    last_n_laps: int = 5,
    stint_number: int | None = None,
    include_invalid_laps: bool = False,
) -> dict[str, object]:
    """Analyze driver pace, tire fall-off, management vs pushing, and sector performance.

    Reads clean-lap pace metrics and the tyre and stint ledger from live race state.
    By default this uses the last five clean laps. Set ``include_invalid_laps`` to
    True only when investigating pit-in, pit-out, or safety-car lap times.

    Args:
        race_state: Live session snapshots used as the source of truth.
        driver_numbers: One or more drivers to pull or compare.
        last_n_laps: How many recent matching laps to return. Defaults to 5.
        stint_number: Optional stint filter. ``None`` uses every matching stint.
        include_invalid_laps: Include pit-in, pit-out, and caution laps when True.

    Returns:
        Per-driver recent lap times, sector splits, rolling averages,
        stint pace delta, and active compound and tyre age. Invalid inputs
        return an ``error`` field instead of driver rows.
    """
    return _LapPaceAndDegradation(race_state).run(
        driver_numbers,
        last_n_laps,
        stint_number,
        include_invalid_laps,
    )
