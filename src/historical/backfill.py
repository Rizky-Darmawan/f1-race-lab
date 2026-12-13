"""Fill the running-data tables with everything that happened up to a start time."""

from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from src.historical.lap import LapData
from src.historical.overtake import OvertakeData
from src.historical.pit import PitData
from src.historical.position import PositionData
from src.historical.stint import StintData, stint_publish_dates
from src.message_store import MessageStore


def _utc(date: str | datetime) -> datetime:
    parsed = datetime.fromisoformat(date) if isinstance(date, str) else date
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


class Backfill:
    """Load each running-data table with the rows dated at or before ``start``.

    A replay or live feed that begins after ``start`` then continues from where
    this stops, with no row repeated and none skipped. Interval is not stored.
    """

    def __init__(self, store: MessageStore, session_key: int, start: datetime) -> None:
        self._store = store
        self._session_key = session_key
        self._start = _utc(start)

    def _up_to_start(self, dated: list[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
        """Keep messages dated at or before the start, oldest first."""
        kept = [(_utc(date), message) for date, message in dated if _utc(date) <= self._start]
        kept.sort(key=lambda item: item[0])
        return [message for _, message in kept]

    def load(self) -> None:
        """Fetch every feed and write what happened up to the start time."""
        laps = LapData(self._session_key).construct_laps_from_api()
        positions = PositionData(self._session_key).construct_positions_from_api()
        overtakes = OvertakeData(self._session_key).construct_overtakes_from_api()
        pits = PitData(self._session_key).construct_pits_from_api()
        stints = StintData(self._session_key).construct_stints_from_api()
        stint_messages = [
            (date, {**asdict(stint), "date": date})
            for date, grouped in stint_publish_dates(stints, laps).items()
            for stint in grouped
        ]
        self._store.backfill("lap", self._up_to_start([(r.date_start, asdict(r)) for r in laps]))
        self._store.backfill(
            "position", self._up_to_start([(r.date, asdict(r)) for r in positions])
        )
        self._store.backfill(
            "overtake", self._up_to_start([(r.date, asdict(r)) for r in overtakes])
        )
        self._store.backfill("pit", self._up_to_start([(r.date, asdict(r)) for r in pits]))
        self._store.backfill("stint", self._up_to_start(stint_messages))
