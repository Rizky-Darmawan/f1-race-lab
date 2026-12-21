"""Session pit-loss baseline and live rejoin projections."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from statistics import median
from typing import TypeGuard

from src.historical.lap import Lap
from src.historical.pit import Pit
from src.race_state.driver_registry import DriverRegistry, DriverRow
from src.race_state.lap_pace import LapPace
from src.race_state.session_clock import SessionClock

_TRAFFIC_GAP_SECONDS = 1.5


def _to_utc(value: str | datetime) -> datetime:
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _is_duration(value: object) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _read_duration(value: object) -> float | None:
    if not _is_duration(value):
        return None
    return float(value)


def _gap_to_leader(row: DriverRow) -> float:
    if row.position == 1:
        return 0.0
    return row.gap_to_leader


@dataclass(frozen=True)
class RejoinProjection:
    """Where one driver would rejoin if they pitted on the current gaps."""

    driver_number: int
    projected_rejoin_gap_to_leader: float | None
    projected_rejoin_position: int | None
    rejoin_traffic_alert: bool


@dataclass(frozen=True)
class PitStop:
    """One recorded pit-lane visit with its lane time."""

    driver_number: int
    lap_number: int
    pit_duration: float


@dataclass
class _FinishedLap:
    """One finished lap kept so a later pit-out can price the stop."""

    driver_number: int
    lap_number: int
    duration: float
    is_pit_out_lap: bool
    finish: datetime


@dataclass
class _FinishedPit:
    """One pit-lane visit waiting for its in-lap and out-lap."""

    driver_number: int
    lap_number: int
    pit_duration: float
    offset_recorded: bool = False


class PitState:
    """Rolling pit-loss baseline for the race, plus a rejoin row per driver."""

    def __init__(self) -> None:
        self.session_pit_loss_baseline: float | None = None
        self.session_median_pit_duration: float | None = None
        self.rejoin_projection: dict[int, RejoinProjection] = {}
        self._pit_durations: list[float] = []
        self._in_out_lap_offsets: list[float] = []
        self._pits: list[_FinishedPit] = []
        self._finished_laps: dict[int, list[_FinishedLap]] = {}

    @classmethod
    def from_history(
        cls,
        pits: list[Pit],
        laps: list[Lap],
        pace: LapPace,
        clock: SessionClock,
        drivers: DriverRegistry,
        start: datetime,
    ) -> PitState:
        """Replay pits and finished laps at or before ``start``.

        ``pace`` and ``clock`` must already include those same laps. Pit and lap
        events are applied in time order, with a pit before a lap that shares
        its timestamp.
        """
        state = cls()
        start = _to_utc(start)
        events: list[tuple[datetime, int, int, Pit | Lap]] = []
        for pit in pits:
            when = _to_utc(pit.date)
            if when <= start:
                events.append((when, 0, pit.driver_number, pit))
        for lap in laps:
            if _read_duration(lap.lap_duration) is None:
                continue
            when = _to_utc(lap.date_start)
            if when <= start:
                events.append((when, 1, lap.driver_number, lap))
        events.sort(key=lambda item: (item[0], item[1], item[2]))
        for _, _, _, event in events:
            if isinstance(event, Pit):
                state.apply_pit(event, pace, clock, drivers)
            else:
                state.apply_lap(event, pace, clock, drivers)
        return state

    def _get_rolling_3_pace(self, pace: LapPace, driver_number: int) -> float | None:
        for record in reversed(pace.laps):
            if record.driver_number == driver_number:
                return record.rolling_3_lap_avg
        return None

    def _get_driver_ahead_after_rejoin(
        self,
        others: list[DriverRow],
        projected_gap: float,
    ) -> DriverRow | None:
        ahead: DriverRow | None = None
        for other in others:
            gap = _gap_to_leader(other)
            if gap > projected_gap:
                continue
            if ahead is None or gap > _gap_to_leader(ahead):
                ahead = other
                continue
            if gap == _gap_to_leader(ahead) and other.position < ahead.position:
                ahead = other
        return ahead

    def _get_specific_finsihed_lap(
        self,
        laps: list[_FinishedLap],
        lap_number: int,
    ) -> _FinishedLap | None:
        for lap in laps:
            if lap.lap_number == lap_number:
                return lap
        return None

    def _get_out_lap_after(
        self,
        laps: list[_FinishedLap],
        in_lap_number: int,
    ) -> _FinishedLap | None:
        for lap in laps:
            if lap.is_pit_out_lap and lap.lap_number > in_lap_number:
                return lap
        return None

    def _is_lap_in_caution(self, lap: _FinishedLap, clock: SessionClock) -> bool:
        start = lap.finish - timedelta(seconds=lap.duration)
        return clock.is_caution_during(start, lap.finish)

    def _is_on_traffic(
        self,
        row: DriverRow,
        others: list[DriverRow],
        projected_gap: float,
        pace: LapPace,
    ) -> bool:
        driver_ahead = self._get_driver_ahead_after_rejoin(others, projected_gap)
        if driver_ahead is None:
            return False
        gap_behind = projected_gap - _gap_to_leader(driver_ahead)
        if gap_behind >= _TRAFFIC_GAP_SECONDS:
            return False
        mine = self._get_rolling_3_pace(pace, row.driver_number)
        theirs = self._get_rolling_3_pace(pace, driver_ahead.driver_number)
        if mine is None or theirs is None:
            return False
        return theirs > mine

    def _create_in_out_lap_offset(
        self,
        pit: _FinishedPit,
        in_lap: _FinishedLap,
        out_lap: _FinishedLap,
        pace: LapPace,
        clock: SessionClock,
    ) -> float | None:
        clean_times = pace.get_valid_push_durations(pit.driver_number, 1, in_lap.lap_number - 1)
        if not clean_times:
            return None
        if self._is_lap_in_caution(in_lap, clock) or self._is_lap_in_caution(out_lap, clock):
            return None
        clean_pace = median(clean_times)
        return (in_lap.duration - clean_pace) + (out_lap.duration - clean_pace) - pit.pit_duration

    def _refresh_pit_loss_baseline(self) -> None:
        if not self._pit_durations:
            self.session_median_pit_duration = None
            self.session_pit_loss_baseline = None
            return
        median_duration = median(self._pit_durations)
        self.session_median_pit_duration = median_duration
        offset = median(self._in_out_lap_offsets) if self._in_out_lap_offsets else 0.0
        self.session_pit_loss_baseline = median_duration + offset

    def _project_driver_position(
        self,
        row: DriverRow,
        on_track: list[DriverRow],
        pace: LapPace,
    ) -> RejoinProjection:
        baseline = self.session_pit_loss_baseline
        if baseline is None:
            return RejoinProjection(row.driver_number, None, None, False)
        projected_gap = _gap_to_leader(row) + baseline
        others = [other for other in on_track if other.driver_number != row.driver_number]
        ahead_count = sum(1 for other in others if _gap_to_leader(other) < projected_gap)
        return RejoinProjection(
            driver_number=row.driver_number,
            projected_rejoin_gap_to_leader=projected_gap,
            projected_rejoin_position=1 + ahead_count,
            rejoin_traffic_alert=self._is_on_traffic(row, others, projected_gap, pace),
        )

    def _append_in_out_lap_offset(
        self,
        driver_number: int,
        pace: LapPace,
        clock: SessionClock,
    ) -> None:
        finsihed_laps = self._finished_laps.get(driver_number, [])
        for pit in self._pits:
            if pit.driver_number != driver_number or pit.offset_recorded:
                continue
            in_lap = self._get_specific_finsihed_lap(finsihed_laps, pit.lap_number)
            out_lap = self._get_out_lap_after(finsihed_laps, pit.lap_number)
            if in_lap is None or out_lap is None:
                continue
            offset = self._create_in_out_lap_offset(pit, in_lap, out_lap, pace, clock)
            pit.offset_recorded = True
            if offset is not None:
                self._in_out_lap_offsets.append(offset)

    def get_pits_of_driver(self, driver_number: int) -> list[PitStop]:
        """Return this driver's recorded pit stops, oldest first."""
        return [
            PitStop(
                driver_number=pit.driver_number,
                lap_number=pit.lap_number,
                pit_duration=pit.pit_duration,
            )
            for pit in self._pits
            if pit.driver_number == driver_number
        ]

    def refresh_driver_projected_position(self, drivers: DriverRegistry, pace: LapPace) -> None:
        """Rebuild every on-track driver's rejoin row from the current gaps."""
        on_track = [row for row in drivers if row.position >= 1]
        self.rejoin_projection = {
            row.driver_number: self._project_driver_position(row, on_track, pace)
            for row in on_track
        }

    def apply_pit(
        self,
        pit: Pit,
        pace: LapPace,
        clock: SessionClock,
        drivers: DriverRegistry,
    ) -> None:
        """Record a numeric pit-lane time, then refresh the baseline and rejoins."""
        duration = _read_duration(pit.pit_duration)
        if duration is not None:
            self._pit_durations.append(duration)
            self._pits.append(
                _FinishedPit(
                    driver_number=pit.driver_number,
                    lap_number=pit.lap_number,
                    pit_duration=duration,
                )
            )
            self._append_in_out_lap_offset(pit.driver_number, pace, clock)
        self._refresh_pit_loss_baseline()
        self.refresh_driver_projected_position(drivers, pace)

    def apply_lap(
        self,
        lap: Lap,
        pace: LapPace,
        clock: SessionClock,
        drivers: DriverRegistry,
    ) -> None:
        """Keep a finished lap, price a completed pit-out, then refresh rejoins."""
        duration = _read_duration(lap.lap_duration)
        if duration is None:
            return
        finished_lap = _FinishedLap(
            driver_number=lap.driver_number,
            lap_number=lap.lap_number,
            duration=duration,
            is_pit_out_lap=lap.is_pit_out_lap,
            finish=_to_utc(lap.date_start),
        )
        self._finished_laps.setdefault(lap.driver_number, []).append(finished_lap)
        if lap.is_pit_out_lap:
            self._append_in_out_lap_offset(lap.driver_number, pace, clock)
            self._refresh_pit_loss_baseline()
        self.refresh_driver_projected_position(drivers, pace)
