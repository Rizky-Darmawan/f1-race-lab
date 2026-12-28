"""Tests for the recent race-control broadcast feed."""

from datetime import UTC, datetime

from src.historical.race_control import RaceControl
from src.race_state.race_control_state import RaceControlEvent, RaceControlState

START = datetime(2026, 3, 29, 6, 0, 0, tzinfo=UTC)


def _race_control(
    date: str,
    message: str,
    *,
    lap_number: int | None = 1,
) -> RaceControl:
    return RaceControl(
        category="Other",
        date=date,
        driver_number=None,
        flag=None,
        lap_number=lap_number,
        meeting_key=1,
        message=message,
        qualifying_phase=None,
        scope="Track",
        sector=None,
        session_key=2,
    )


def test_a_message_is_added_to_the_feed() -> None:
    """One race-control message becomes one event."""
    state = RaceControlState()
    state.apply_race_control(
        _race_control("2026-03-29T06:05:00+00:00", "SAFETY CAR DEPLOYED", lap_number=12)
    )
    assert state.recent_events == [
        RaceControlEvent(
            date=datetime(2026, 3, 29, 6, 5, 0, tzinfo=UTC),
            lap_number=12,
            message="SAFETY CAR DEPLOYED",
        )
    ]


def test_the_feed_keeps_the_last_ten_messages() -> None:
    """Only the ten newest messages stay in the feed."""
    state = RaceControlState()
    for minute in range(20):
        state.apply_race_control(
            _race_control(f"2026-03-29T06:{minute:02d}:00+00:00", f"MESSAGE {minute}")
        )
    assert len(state.recent_events) == 10
    assert state.recent_events[0].message == "MESSAGE 10"
    assert state.recent_events[-1].message == "MESSAGE 19"


def test_the_feed_stays_in_chronological_order() -> None:
    """The oldest message stays first and the newest stays last."""
    state = RaceControlState()
    state.apply_race_control(_race_control("2026-03-29T06:05:00+00:00", "FIRST MESSAGE"))
    state.apply_race_control(_race_control("2026-03-29T06:06:00+00:00", "SECOND MESSAGE"))
    assert [event.message for event in state.recent_events] == [
        "FIRST MESSAGE",
        "SECOND MESSAGE",
    ]


def test_boilerplate_phrases_are_stripped() -> None:
    """A filler phrase is removed and the rest of the message is kept."""
    state = RaceControlState()
    state.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "CAR 18 (STR) LAP DELETED - TRACK LIMITS - ATTEMPTED LAP TIME DELETED",
        )
    )
    assert state.recent_events[0].message == "CAR 18 (STR) LAP DELETED - TRACK LIMITS"


def test_repeated_whitespace_is_collapsed() -> None:
    """Runs of spaces and newlines become single spaces."""
    state = RaceControlState()
    state.apply_race_control(_race_control("2026-03-29T06:05:00+00:00", "SAFETY   CAR\nDEPLOYED"))
    assert state.recent_events[0].message == "SAFETY CAR DEPLOYED"


def test_a_repeated_message_is_kept() -> None:
    """The feed keeps a message that is published more than once."""
    state = RaceControlState()
    for _ in range(3):
        state.apply_race_control(
            _race_control("2026-03-29T06:05:00+00:00", "WAVED BLUE FLAG FOR CAR 77 (BOT)")
        )
    assert len(state.recent_events) == 3
    assert {event.message for event in state.recent_events} == {"WAVED BLUE FLAG FOR CAR 77 (BOT)"}


def test_a_message_without_a_lap_number_still_becomes_an_event() -> None:
    """A message with no lap number is kept with no lap number."""
    state = RaceControlState()
    state.apply_race_control(
        _race_control("2026-03-29T06:05:00+00:00", "TRACK CLEAR", lap_number=None)
    )
    assert state.recent_events[0].lap_number is None


def test_from_history_replays_messages_at_or_before_start() -> None:
    """History seeds the feed, and later messages stay out of it."""
    state = RaceControlState.from_history(
        [
            _race_control("2026-03-29T05:50:00+00:00", "OLDER MESSAGE"),
            _race_control("2026-03-29T06:10:00+00:00", "NEWER MESSAGE"),
        ],
        START,
    )
    assert [event.message for event in state.recent_events] == ["OLDER MESSAGE"]


def test_from_history_keeps_only_the_last_ten_messages() -> None:
    """A long history still leaves only the ten newest messages."""
    state = RaceControlState.from_history(
        [
            _race_control(f"2026-03-29T05:{minute:02d}:00+00:00", f"MESSAGE {minute}")
            for minute in range(20)
        ],
        START,
    )
    assert len(state.recent_events) == 10
    assert state.recent_events[0].message == "MESSAGE 10"
