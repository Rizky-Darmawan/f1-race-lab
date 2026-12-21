"""Active tyre state and completed stint history for every driver."""

from dataclasses import dataclass
from datetime import UTC, datetime

from src.historical.lap import Lap
from src.historical.stint import Stint, stint_publish_dates
from src.race_state.lap_pace import LapPace


def _to_utc(value: str | datetime) -> datetime:
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


@dataclass(frozen=True)
class ActiveTyre:
    """Compound, stint number, and tyre age after the latest completed lap."""

    driver_number: int
    compound: str
    stint_number: int
    current_tyre_age: int


@dataclass(frozen=True)
class CompletedStint:
    """Summary of one finished tyre run."""

    driver_number: int
    stint_number: int
    compound: str
    stint_length: int
    average_clean_pace: float | None


class TyreState:
    """Current tyres per driver, plus summaries of stints that have already ended."""

    def __init__(self) -> None:
        self.active_stint: dict[int, ActiveTyre] = {}
        self.completed_stints: list[CompletedStint] = []
        self._open_stints: dict[int, Stint] = {}

    @classmethod
    def from_history(
        cls,
        stints: list[Stint],
        laps: list[Lap],
        pace: LapPace,
        start: datetime,
    ) -> TyreState:
        """Replay dated stint snapshots at or before ``start``.

        Snapshots are applied in time order. ``pace`` must already include the
        finished laps those snapshots describe.
        """
        tyres = cls()
        start = _to_utc(start)
        dated: list[tuple[datetime, int, int, Stint]] = []
        for stamp, grouped in stint_publish_dates(stints, laps).items():
            when = _to_utc(stamp)
            if when > start:
                continue
            for stint in grouped:
                dated.append((when, stint.driver_number, stint.stint_number, stint))
        dated.sort(key=lambda item: (item[0], item[1], item[2]))
        for _, _, _, stint in dated:
            tyres.apply_stint(stint, pace)
        return tyres

    def _close_stint(self, stint: Stint, pace: LapPace) -> None:
        if stint.lap_end is None:
            return
        clean_times = pace.get_valid_push_durations(
            stint.driver_number,
            stint.lap_start,
            stint.lap_end - 1,
        )
        average = sum(clean_times) / len(clean_times) if clean_times else None
        self.completed_stints.append(
            CompletedStint(
                driver_number=stint.driver_number,
                stint_number=stint.stint_number,
                compound=stint.compound,
                stint_length=stint.lap_end - stint.lap_start + 1,
                average_clean_pace=average,
            )
        )

    def apply_stint(self, stint: Stint, pace: LapPace) -> None:
        """Update the active tyre, and close the previous stint when a new one starts."""
        if stint.lap_end is None:
            return
        driver = stint.driver_number
        previous = self._open_stints.get(driver)
        if previous is not None and stint.stint_number > previous.stint_number:
            self._close_stint(previous, pace)
        self._open_stints[driver] = stint
        laps_completed = stint.lap_end - stint.lap_start + 1
        self.active_stint[driver] = ActiveTyre(
            driver_number=driver,
            compound=stint.compound,
            stint_number=stint.stint_number,
            current_tyre_age=stint.tyre_age_at_start + laps_completed,
        )
