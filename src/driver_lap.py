"""Accumulate one driver's lap from the live sector snapshots."""

from dataclasses import dataclass

from src.historical.lap import Lap


@dataclass
class DriverLap:
    """Sectors and lap time for one driver on one lap.

    Sector fields stay empty until the snapshot that crossed that split.
    ``lap_time`` stays empty until the lap-complete snapshot.
    """

    driver_number: int
    lap_number: int
    is_pit_out_lap: bool
    sector_1: float | None = None
    sector_2: float | None = None
    sector_3: float | None = None
    lap_time: float | None = None


class DriverLapLog:
    """Keep every driver's laps, filled in as each sector snapshot arrives."""

    def __init__(self) -> None:
        self._laps: dict[tuple[int, int], DriverLap] = {}

    def _duration(self, value: object) -> float | None:
        """Return a sector or lap duration, ignoring missing values and booleans."""
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value)

    def get(self, driver_number: int, lap_number: int) -> DriverLap | None:
        """Return the row for this driver and lap, if a snapshot has created it."""
        return self._laps.get((driver_number, lap_number))

    def apply(self, lap: Lap) -> DriverLap | None:
        """Fold one snapshot into that driver's lap.

        Returns the row only when this snapshot is the one that finishes the lap.
        Earlier sector snapshots return ``None``.
        """
        key = (lap.driver_number, lap.lap_number)
        row = self._laps.get(key)
        if row is None:
            row = DriverLap(
                driver_number=lap.driver_number,
                lap_number=lap.lap_number,
                is_pit_out_lap=lap.is_pit_out_lap,
            )
            self._laps[key] = row
        sector_1 = self._duration(lap.duration_sector_1)
        sector_2 = self._duration(lap.duration_sector_2)
        sector_3 = self._duration(lap.duration_sector_3)
        if sector_1 is not None:
            row.sector_1 = sector_1
        if sector_2 is not None:
            row.sector_2 = sector_2
        if sector_3 is not None:
            row.sector_3 = sector_3
        if row.lap_time is not None:
            return None
        lap_time = self._duration(lap.lap_duration)
        if lap_time is None:
            return None
        row.lap_time = lap_time
        return row
