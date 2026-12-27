"""Recent race-control events, kept as a broadcast feed for the session."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime

from src.historical.race_control import RaceControl

_BOILERPLATE_PHRASES = (
    "attempted lap time deleted",
    "time deleted",
)

_EVENT_LIMIT = 10


def _to_utc(value: str | datetime) -> datetime:
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


@dataclass(frozen=True)
class RaceControlEvent:
    """One race-control message as it was broadcast."""

    date: datetime
    lap_number: int | None
    message: str


class RaceControlState:
    """The last few race-control events, oldest first."""

    def __init__(self) -> None:
        self.recent_events: list[RaceControlEvent] = []

    @classmethod
    def from_history(
        cls,
        race_controls: list[RaceControl],
        start: datetime,
    ) -> RaceControlState:
        """Replay race-control messages at or before ``start`` in time order."""
        state = cls()
        start = _to_utc(start)
        dated = [row for row in race_controls if _to_utc(row.date) <= start]
        dated.sort(key=lambda row: _to_utc(row.date))
        for row in dated:
            state.apply_race_control(row)
        return state

    def _clean_message(self, message: str) -> str:
        cleaned = " ".join((message or "").split())
        for phrase in _BOILERPLATE_PHRASES:
            cleaned = re.sub(re.escape(phrase), "", cleaned, flags=re.IGNORECASE)
        return " ".join(cleaned.split()).strip(" -–:")

    def apply_race_control(self, row: RaceControl) -> None:
        """Append one race-control message to the feed, keeping the newest few."""
        self.recent_events.append(
            RaceControlEvent(
                date=_to_utc(row.date),
                lap_number=row.lap_number,
                message=self._clean_message(row.message),
            )
        )
        if len(self.recent_events) > _EVENT_LIMIT:
            del self.recent_events[:-_EVENT_LIMIT]
