"""Append-only pace history for every finished lap."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TypeGuard

from src.historical.lap import Lap
from src.historical.position import Position
from src.race_state.session_clock import SessionClock


def _to_utc(value: str | datetime) -> datetime:
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _is_duration(value: object) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _read_duration(value: object) -> float | None:
    if not _is_duration(value):
        return None
    return float(value)


def _is_best_time(current_time: float | None, current_best: float | None) -> bool:
    return current_time is not None and (current_best is None or current_time < current_best)


def _pick_faster(time_one: float | None, time_two: float | None) -> float | None:
    if time_two is None:
        return time_one
    if time_one is None or time_two < time_one:
        return time_two
    return time_one


@dataclass(frozen=True)
class SplitFlags:
    """Whether this lap set a best for the lap and for each sector."""

    lap: bool
    sector_1: bool
    sector_2: bool
    sector_3: bool


@dataclass(frozen=True)
class SectorSplits:
    """One number per sector, or None when that split cannot be compared yet."""

    sector_1: float | None
    sector_2: float | None
    sector_3: float | None


_CLEAR = SplitFlags(False, False, False, False)
_NO_SECTORS = SectorSplits(None, None, None)
_SECTOR_FIELDS = ("sector_1", "sector_2", "sector_3")


@dataclass(frozen=True)
class LapRecord:
    """Pace facts frozen when one driver finished one lap."""

    driver_number: int
    lap_number: int
    is_valid_push_lap: bool
    is_personal_best: SplitFlags
    is_session_best: SplitFlags
    rolling_3_lap_avg: float | None
    rolling_5_lap_avg: float | None
    stint_pace_delta: float | None
    sector_deltas_to_leader: SectorSplits
    sector_deltas_to_ahead: SectorSplits


@dataclass(frozen=True)
class FinishedLap:
    """One finished lap's timing, sectors, stint, and current push-lap status."""

    driver_number: int
    lap_number: int
    stint_id: int
    lap_duration: float
    sector_1: float | None
    sector_2: float | None
    sector_3: float | None
    valid: bool


@dataclass
class _FinishedLap:
    """One finished lap kept so later windows and bests can be rebuilt."""

    driver_number: int
    lap_number: int
    stint_id: int
    lap_duration: float
    sector_1: float | None
    sector_2: float | None
    sector_3: float | None
    valid: bool

    def snapshot(self) -> FinishedLap:
        """Copy the current timing facts, including a later pit-in patch."""
        return FinishedLap(
            driver_number=self.driver_number,
            lap_number=self.lap_number,
            stint_id=self.stint_id,
            lap_duration=self.lap_duration,
            sector_1=self.sector_1,
            sector_2=self.sector_2,
            sector_3=self.sector_3,
            valid=self.valid,
        )


class _BestTimes:
    """Running personal and session bests for the lap and each sector."""

    def __init__(self) -> None:
        self._best_lap: dict[int, float] = {}
        self._best_s1: dict[int, float] = {}
        self._best_s2: dict[int, float] = {}
        self._best_s3: dict[int, float] = {}
        self._session_best_lap: float | None = None
        self._session_best_s1: float | None = None
        self._session_best_s2: float | None = None
        self._session_best_s3: float | None = None

    def flag_personal_best(
        self,
        driver: int,
        current_duration: float,
        current_sectors: tuple[float | None, float | None, float | None],
        valid: bool,
    ) -> SplitFlags:
        if not valid:
            return _CLEAR
        return self._flag_best_split(
            current_duration,
            current_sectors,
            self._best_lap.get(driver),
            self._best_s1.get(driver),
            self._best_s2.get(driver),
            self._best_s3.get(driver),
        )

    def flag_session_best(
        self,
        current_duration: float,
        current_sectors: tuple[float | None, float | None, float | None],
        valid: bool,
    ) -> SplitFlags:
        if not valid:
            return _CLEAR
        return self._flag_best_split(
            current_duration,
            current_sectors,
            self._session_best_lap,
            self._session_best_s1,
            self._session_best_s2,
            self._session_best_s3,
        )

    def _flag_best_split(
        self,
        current_duration: float,
        current_sectors: tuple[float | None, float | None, float | None],
        best_lap: float | None,
        best_s1: float | None,
        best_s2: float | None,
        best_s3: float | None,
    ) -> SplitFlags:
        return SplitFlags(
            lap=_is_best_time(current_duration, best_lap),
            sector_1=_is_best_time(current_sectors[0], best_s1),
            sector_2=_is_best_time(current_sectors[1], best_s2),
            sector_3=_is_best_time(current_sectors[2], best_s3),
        )

    def update_personal_and_session_best(
        self,
        driver: int,
        duration: float,
        sectors: tuple[float | None, float | None, float | None],
        is_personal_best_split: SplitFlags,
        is_session_best_split: SplitFlags,
    ) -> None:
        if is_personal_best_split.lap:
            self._best_lap[driver] = duration
        if is_personal_best_split.sector_1 and sectors[0] is not None:
            self._best_s1[driver] = sectors[0]
        if is_personal_best_split.sector_2 and sectors[1] is not None:
            self._best_s2[driver] = sectors[1]
        if is_personal_best_split.sector_3 and sectors[2] is not None:
            self._best_s3[driver] = sectors[2]
        if is_session_best_split.lap:
            self._session_best_lap = duration
        if is_session_best_split.sector_1 and sectors[0] is not None:
            self._session_best_s1 = sectors[0]
        if is_session_best_split.sector_2 and sectors[1] is not None:
            self._session_best_s2 = sectors[1]
        if is_session_best_split.sector_3 and sectors[2] is not None:
            self._session_best_s3 = sectors[2]

    def rebuild_valid_personal_and_session_best(self, finished_laps: list[_FinishedLap]) -> None:
        self._best_lap.clear()
        self._best_s1.clear()
        self._best_s2.clear()
        self._best_s3.clear()
        self._session_best_lap = None
        self._session_best_s1 = None
        self._session_best_s2 = None
        self._session_best_s3 = None
        for f in finished_laps:
            if not f.valid:
                continue
            self._update_personal_best(self._best_lap, f.driver_number, f.lap_duration)
            self._update_personal_best(self._best_s1, f.driver_number, f.sector_1)
            self._update_personal_best(self._best_s2, f.driver_number, f.sector_2)
            self._update_personal_best(self._best_s3, f.driver_number, f.sector_3)
            self._session_best_lap = _pick_faster(self._session_best_lap, f.lap_duration)
            self._session_best_s1 = _pick_faster(self._session_best_s1, f.sector_1)
            self._session_best_s2 = _pick_faster(self._session_best_s2, f.sector_2)
            self._session_best_s3 = _pick_faster(self._session_best_s3, f.sector_3)

    def _update_personal_best(
        self,
        personal_bests: dict[int, float],
        driver: int,
        current_time: float | None,
    ) -> None:
        if current_time is None:
            return
        current_personal_best = personal_bests.get(driver)
        if current_personal_best is None or current_time < current_personal_best:
            personal_bests[driver] = current_time


class _PaceMeasures:
    """Windowed pace numbers read against the current order."""

    def __init__(self) -> None:
        self._driver_positions: dict[int, int] = {}

    def update_driver_position(self, driver: int, position: int) -> None:
        self._driver_positions[driver] = position

    def _find_driver_by_position(self, position: int) -> int | None:
        for driver_number, current in self._driver_positions.items():
            if current == position:
                return driver_number
        return None

    def _collect_lap_times(
        self,
        finished_laps: list[_FinishedLap],
        driver: int,
        stint_id: int | None = None,
    ) -> list[float]:
        lap_times: list[float] = []
        for lap in finished_laps:
            if lap.driver_number != driver or not lap.valid:
                continue
            if stint_id is not None and lap.stint_id != stint_id:
                continue
            lap_times.append(lap.lap_duration)
        return lap_times

    def _average_last_three_laps(
        self,
        finished_laps: list[_FinishedLap],
        driver: int,
        sector_name: str,
    ) -> float | None:
        sector_times: list[float] = []
        for lap in finished_laps:
            if lap.driver_number != driver or not lap.valid:
                continue
            sector_time = _read_duration(getattr(lap, sector_name))
            if sector_time is not None:
                sector_times.append(sector_time)
        if len(sector_times) < 3:
            return None
        window = sector_times[-3:]
        return sum(window) / 3

    def average_recent_laps(
        self,
        finished_laps: list[_FinishedLap],
        driver: int,
        recent_lap_count: int,
    ) -> float | None:
        lap_times = self._collect_lap_times(finished_laps, driver)
        if len(lap_times) < recent_lap_count:
            return None
        window = lap_times[-recent_lap_count:]
        return sum(window) / recent_lap_count

    def calculate_stint_pace_delta(
        self,
        finished_laps: list[_FinishedLap],
        driver: int,
        stint_id: int,
        rolling_3_time: float | None,
    ) -> float | None:
        if rolling_3_time is None:
            return None
        values = self._collect_lap_times(finished_laps, driver, stint_id)
        if len(values) < 3:
            return None
        best_rolling_3 = min(sum(values[i : i + 3]) / 3 for i in range(len(values) - 2))
        return rolling_3_time - best_rolling_3

    def _compare_driver_sectors(
        self,
        finished_laps: list[_FinishedLap],
        driver_number: int,
        reference_driver_number: int | None,
    ) -> SectorSplits:
        if reference_driver_number is None:
            return _NO_SECTORS
        deltas: list[float | None] = []
        for field in _SECTOR_FIELDS:
            mine = self._average_last_three_laps(finished_laps, driver_number, field)
            theirs = self._average_last_three_laps(finished_laps, reference_driver_number, field)
            deltas.append(None if mine is None or theirs is None else mine - theirs)
        return SectorSplits(deltas[0], deltas[1], deltas[2])

    def compare_to_leader(self, samples: list[_FinishedLap], driver: int) -> SectorSplits:
        leader = self._find_driver_by_position(1)
        return self._compare_driver_sectors(samples, driver, leader)

    def compare_to_car_ahead(self, samples: list[_FinishedLap], driver: int) -> SectorSplits:
        position = self._driver_positions.get(driver)
        if position is None or position <= 1:
            return _NO_SECTORS
        driver_ahead = self._find_driver_by_position(position - 1)
        return self._compare_driver_sectors(samples, driver, driver_ahead)


class LapPace:
    """Finished-lap history, newest record last.

    A record stays as it was written. The lap before an out-lap is the exception:
    that pit-in is only known when the out-lap message arrives, and its record is
    replaced so the slow lap leaves the push-lap windows.
    """

    def __init__(self) -> None:
        self.laps: list[LapRecord] = []
        self._finished_laps: list[_FinishedLap] = []
        self._last_finished_lap: dict[int, int] = {}
        self._stint: dict[int, int] = {}
        self._out_laps: dict[int, set[int]] = {}
        self._best_times = _BestTimes()
        self._pace_measures = _PaceMeasures()

    @classmethod
    def from_history(
        cls,
        laps: list[Lap],
        positions: list[Position],
        clock: SessionClock,
        start: datetime,
    ) -> LapPace:
        """Replay positions and laps at or before ``start``.

        Order is time, then lap number, then driver number. A position has no lap
        number, so it is applied before a lap that shares its timestamp.
        """
        pace = cls()
        start = _to_utc(start)
        events: list[tuple[datetime, int, int, Position | Lap]] = []
        for position in positions:
            when = _to_utc(position.date)
            if when <= start:
                events.append((when, 0, position.driver_number, position))
        for lap in laps:
            when = _to_utc(lap.date_start)
            if when <= start:
                events.append((when, lap.lap_number, lap.driver_number, lap))
        events.sort(key=lambda item: (item[0], item[1], item[2]))
        for _, _, _, event in events:
            if isinstance(event, Position):
                pace.apply_position(event)
            else:
                pace.apply_lap(event, clock)
        return pace

    def _build_lap_record(
        self,
        lap: _FinishedLap,
        is_personal_best_split: SplitFlags,
        is_session_best_split: SplitFlags,
    ) -> LapRecord:
        rolling_3_laps = self._pace_measures.average_recent_laps(
            self._finished_laps,
            lap.driver_number,
            3,
        )
        return LapRecord(
            lap.driver_number,
            lap.lap_number,
            lap.valid,
            is_personal_best_split,
            is_session_best_split,
            rolling_3_laps,
            self._pace_measures.average_recent_laps(self._finished_laps, lap.driver_number, 5),
            self._pace_measures.calculate_stint_pace_delta(
                self._finished_laps,
                lap.driver_number,
                lap.stint_id,
                rolling_3_laps,
            ),
            self._pace_measures.compare_to_leader(self._finished_laps, lap.driver_number),
            self._pace_measures.compare_to_car_ahead(self._finished_laps, lap.driver_number),
        )

    def _apply_new_stint(self, driver: int) -> None:
        index = self._last_finished_lap.get(driver)
        if index is None:
            return
        finished_lap = self._finished_laps[index]
        if finished_lap.valid:
            finished_lap.valid = False
            self._best_times.rebuild_valid_personal_and_session_best(self._finished_laps)
            self.laps[index] = self._build_lap_record(finished_lap, _CLEAR, _CLEAR)
        self._stint[driver] = self._stint.get(driver, 1) + 1

    def apply_position(self, position: Position) -> None:
        """Remember this driver's order for the car ahead on later laps."""
        self._pace_measures.update_driver_position(position.driver_number, position.position)

    def get_valid_push_durations(
        self,
        driver_number: int,
        lap_start: int,
        lap_end: int,
    ) -> list[float]:
        """Return valid push-lap durations for this driver in the inclusive lap range."""
        if lap_end < lap_start:
            return []
        return [
            lap.lap_duration
            for lap in self._finished_laps
            if lap.driver_number == driver_number
            and lap.valid
            and lap_start <= lap.lap_number <= lap_end
        ]

    def get_finished_laps_of_driver(self, driver_number: int) -> list[FinishedLap]:
        """Return this driver's finished laps, oldest first, with current validity."""
        return [
            lap.snapshot()
            for lap in self._finished_laps
            if lap.driver_number == driver_number
        ]

    def apply_lap(self, lap: Lap, clock: SessionClock) -> None:
        """Append a finished lap, and open a stint when a new out-lap appears."""
        driver = lap.driver_number
        seen_out_laps = self._out_laps.setdefault(driver, set())
        if lap.is_pit_out_lap and lap.lap_number not in seen_out_laps:
            seen_out_laps.add(lap.lap_number)
            self._apply_new_stint(driver)
        duration = _read_duration(lap.lap_duration)
        if duration is None:
            return
        lap_finish = _to_utc(lap.date_start)
        lap_start = lap_finish - timedelta(seconds=duration)
        valid_lap = not lap.is_pit_out_lap and not clock.is_caution_during(lap_start, lap_finish)
        sector_1 = _read_duration(lap.duration_sector_1)
        sector_2 = _read_duration(lap.duration_sector_2)
        sector_3 = _read_duration(lap.duration_sector_3)
        sectors = (sector_1, sector_2, sector_3)
        personal_best = self._best_times.flag_personal_best(driver, duration, sectors, valid_lap)
        session_best = self._best_times.flag_session_best(duration, sectors, valid_lap)
        if valid_lap:
            self._best_times.update_personal_and_session_best(
                driver,
                duration,
                sectors,
                personal_best,
                session_best,
            )
        finished_lap = _FinishedLap(
            driver_number=driver,
            lap_number=lap.lap_number,
            stint_id=self._stint.get(driver, 1),
            lap_duration=duration,
            sector_1=sectors[0],
            sector_2=sectors[1],
            sector_3=sectors[2],
            valid=valid_lap,
        )
        self._finished_laps.append(finished_lap)
        self._last_finished_lap[driver] = len(self._finished_laps) - 1
        self.laps.append(self._build_lap_record(finished_lap, personal_best, session_best))
