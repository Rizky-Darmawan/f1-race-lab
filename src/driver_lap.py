"""Accumulate one driver's lap from live snapshots, passes, stops, and tyres."""

from dataclasses import dataclass, field

from src.historical.lap import Lap
from src.historical.overtake import Overtake
from src.historical.pit import Pit
from src.historical.stint import Stint


@dataclass(frozen=True)
class LapOvertake:
    """One pass this driver made while the lap was still open."""

    overtaken_driver_number: int
    position: int
    overtaken_driver_name: str = ""


@dataclass(frozen=True)
class LapPit:
    """The one pit stop that arrived while this lap was still open."""

    lane_duration: float
    pit_duration: float
    stop_duration: float | None


@dataclass(frozen=True)
class LapStint:
    """Tyre state for this lap."""

    compound: str
    stint_number: int
    tyre_age: int


@dataclass
class DriverLap:
    """Sectors, lap time, passes, one stop, and the tyre for one driver on one lap.

    Sector fields stay empty until the snapshot that crossed that split.
    ``lap_time`` stays empty until the lap-complete snapshot.
    ``overtakes`` collects passes made while this lap is still open.
    ``pit`` and ``stint`` keep the latest stop and tyre that arrived then.
    ``position`` is the latest place held while this lap is still open.
    """

    driver_number: int
    lap_number: int
    is_pit_out_lap: bool
    sector_1: float | None = None
    sector_2: float | None = None
    sector_3: float | None = None
    lap_time: float | None = None
    driver_name: str = ""
    position: int | None = None
    overtakes: list[LapOvertake] = field(default_factory=list)
    pit: LapPit | None = None
    stint: LapStint | None = None


class DriverLapLog:
    """Keep every driver's laps, filled in as each snapshot, pass, stop, and tyre arrives."""

    def __init__(self, driver_names: dict[int, str] | None = None) -> None:
        self._driver_names = {} if driver_names is None else driver_names
        self._laps: dict[tuple[int, int], DriverLap] = {}
        self._open: dict[int, DriverLap] = {}
        self._positions: dict[int, int] = {}
        self._pending_overtakes: dict[int, list[LapOvertake]] = {}
        self._pending_pits: dict[int, LapPit] = {}
        self._pending_stints: dict[int, LapStint] = {}

    def _duration(self, value: object) -> float | None:
        """Return a sector or lap duration, ignoring missing values and booleans."""
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value)

    def _tyre_age(self, stint: Stint) -> int:
        """Return how old the tyre is on the lap this snapshot describes."""
        if stint.lap_end is None:
            return stint.tyre_age_at_start
        return stint.tyre_age_at_start + (stint.lap_end - stint.lap_start)

    def _remember_lap_still_open(self, row: DriverLap) -> None:
        """Track the lap this driver is still running."""
        self._open[row.driver_number] = row

    def _close_running_lap(self, row: DriverLap) -> None:
        """Drop the open-lap pointer once this row is the one that finished."""
        if self._open.get(row.driver_number) is row:
            del self._open[row.driver_number]

    def _create_lap_row_and_flush_pending_overtakes_pit_and_stint(self, lap: Lap) -> DriverLap:
        """Start this driver's lap and attach anything that arrived early."""
        row = DriverLap(
            driver_number=lap.driver_number,
            lap_number=lap.lap_number,
            is_pit_out_lap=lap.is_pit_out_lap,
            driver_name=self._driver_names.get(lap.driver_number, ""),
            position=self._positions.get(lap.driver_number),
        )
        self._laps[(lap.driver_number, lap.lap_number)] = row
        row.overtakes.extend(self._pending_overtakes.pop(lap.driver_number, []))
        row.pit = self._pending_pits.pop(lap.driver_number, None)
        row.stint = self._pending_stints.pop(lap.driver_number, None)
        return row

    def get(self, driver_number: int, lap_number: int) -> DriverLap | None:
        """Return the row for this driver and lap, if a snapshot has created it."""
        return self._laps.get((driver_number, lap_number))

    def add_position(self, driver_number: int, position: int) -> None:
        """Remember this driver's place and put it on the open lap.

        The next row created for them starts from the latest place. A finished
        lap keeps the place it held when it closed.
        """
        self._positions[driver_number] = position
        row = self._open.get(driver_number)
        if row is not None:
            row.position = position

    def add_overtake(self, overtake: Overtake) -> None:
        """Attach a pass to the overtaker's open lap.

        A pass that arrives before that driver has an open lap waits, and is
        flushed onto the next row created for them. A finished lap is left
        unchanged.
        """
        record = LapOvertake(
            overtaken_driver_number=overtake.overtaken_driver_number,
            position=overtake.position,
            overtaken_driver_name=self._driver_names.get(overtake.overtaken_driver_number, ""),
        )
        row = self._open.get(overtake.overtaking_driver_number)
        if row is None:
            pending = self._pending_overtakes.setdefault(overtake.overtaking_driver_number, [])
            pending.append(record)
            return
        row.overtakes.append(record)

    def add_pit(self, pit: Pit) -> None:
        """Attach one stop to the driver's open lap.

        A stop that arrives before that driver has an open lap waits, and is
        flushed onto the next row created for them. A later stop for the same
        open lap replaces the earlier one. A finished lap is left unchanged.
        """
        record = LapPit(
            lane_duration=pit.lane_duration,
            pit_duration=pit.pit_duration,
            stop_duration=pit.stop_duration,
        )
        row = self._open.get(pit.driver_number)
        if row is None:
            self._pending_pits[pit.driver_number] = record
            return
        row.pit = record

    def add_stint(self, stint: Stint) -> None:
        """Attach the tyre to the driver's open lap.

        A snapshot that arrives before that driver has an open lap waits, and is
        flushed onto the next row created for them. A later snapshot for the same
        open lap replaces the earlier one. A finished lap is left unchanged.
        """
        record = LapStint(
            compound=stint.compound,
            stint_number=stint.stint_number,
            tyre_age=self._tyre_age(stint),
        )
        row = self._open.get(stint.driver_number)
        if row is None:
            self._pending_stints[stint.driver_number] = record
            return
        row.stint = record

    def apply(self, lap: Lap) -> DriverLap | None:
        """Fold one snapshot into that driver's lap.

        Returns the row only when this snapshot is the one that finishes the lap.
        Earlier sector snapshots return ``None``.
        """
        lookup_key = (lap.driver_number, lap.lap_number)
        row = self._laps.get(lookup_key)
        if row is None:
            row = self._create_lap_row_and_flush_pending_overtakes_pit_and_stint(lap)
        sector_1_duration = self._duration(lap.duration_sector_1)
        sector_2_duration = self._duration(lap.duration_sector_2)
        sector_3_duration = self._duration(lap.duration_sector_3)
        if sector_1_duration is not None:
            row.sector_1 = sector_1_duration
        if sector_2_duration is not None:
            row.sector_2 = sector_2_duration
        if sector_3_duration is not None:
            row.sector_3 = sector_3_duration
        if row.lap_time is not None:
            return None
        total_lap_time = self._duration(lap.lap_duration)
        if total_lap_time is None:
            self._remember_lap_still_open(row)
            return None
        row.lap_time = total_lap_time
        self._close_running_lap(row)
        return row
