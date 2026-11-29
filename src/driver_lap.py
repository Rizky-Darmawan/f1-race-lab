"""Accumulate one driver's lap from the live sector snapshots and passes."""

from dataclasses import dataclass, field

from src.historical.lap import Lap
from src.historical.overtake import Overtake


@dataclass(frozen=True)
class LapOvertake:
    """One pass this driver made while the lap was still open."""

    overtaken_driver_number: int
    position: int


@dataclass
class DriverLap:
    """Sectors, lap time, and passes for one driver on one lap.

    Sector fields stay empty until the snapshot that crossed that split.
    ``lap_time`` stays empty until the lap-complete snapshot.
    ``overtakes`` collects passes made while this lap is still open.
    """

    driver_number: int
    lap_number: int
    is_pit_out_lap: bool
    sector_1: float | None = None
    sector_2: float | None = None
    sector_3: float | None = None
    lap_time: float | None = None
    overtakes: list[LapOvertake] = field(default_factory=list)


class DriverLapLog:
    """Keep every driver's laps, filled in as each sector snapshot and pass arrives."""

    def __init__(self) -> None:
        self._laps: dict[tuple[int, int], DriverLap] = {}
        self._open: dict[int, DriverLap] = {}
        self._pending: dict[int, list[LapOvertake]] = {}

    def _duration(self, value: object) -> float | None:
        """Return a sector or lap duration, ignoring missing values and booleans."""
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value)

    def _remember_open(self, row: DriverLap) -> None:
        """Track the lap this driver is still running."""
        self._open[row.driver_number] = row

    def _close(self, row: DriverLap) -> None:
        """Drop the open-lap pointer once this row is the one that finished."""
        if self._open.get(row.driver_number) is row:
            del self._open[row.driver_number]

    def _create_lap_row_and_flush_pending_overtakes(self, lap: Lap) -> DriverLap:
        """Start this driver's lap and attach any passes that arrived early."""
        row = DriverLap(
            driver_number=lap.driver_number,
            lap_number=lap.lap_number,
            is_pit_out_lap=lap.is_pit_out_lap,
        )
        self._laps[(lap.driver_number, lap.lap_number)] = row
        row.overtakes.extend(self._pending.pop(lap.driver_number, []))
        return row

    def get(self, driver_number: int, lap_number: int) -> DriverLap | None:
        """Return the row for this driver and lap, if a snapshot has created it."""
        return self._laps.get((driver_number, lap_number))

    def add_overtake(self, overtake: Overtake) -> None:
        """Attach a pass to the overtaker's open lap.

        A pass that arrives before that driver has an open lap waits, and is
        flushed onto the next row created for them. A finished lap is left
        unchanged.
        """
        record = LapOvertake(
            overtaken_driver_number=overtake.overtaken_driver_number,
            position=overtake.position,
        )
        row = self._open.get(overtake.overtaking_driver_number)
        if row is None:
            pending = self._pending.setdefault(overtake.overtaking_driver_number, [])
            pending.append(record)
            return
        row.overtakes.append(record)

    def apply(self, lap: Lap) -> DriverLap | None:
        """Fold one snapshot into that driver's lap.

        Returns the row only when this snapshot is the one that finishes the lap.
        Earlier sector snapshots return ``None``.
        """
        key = (lap.driver_number, lap.lap_number)
        row = self._laps.get(key)
        if row is None:
            row = self._create_lap_row_and_flush_pending_overtakes(lap)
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
            self._remember_open(row)
            return None
        row.lap_time = lap_time
        self._close(row)
        return row
