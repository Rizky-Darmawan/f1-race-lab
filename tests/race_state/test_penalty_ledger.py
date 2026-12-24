"""Tests for the per-driver race-control violation ledger."""

from datetime import UTC, datetime

from src.historical.race_control import RaceControl
from src.race_state.penalty_ledger import DriverViolations, PenaltyLedger

START = datetime(2026, 3, 29, 6, 0, 0, tzinfo=UTC)


def _race_control(
    date: str,
    message: str,
    *,
    driver_number: int | None = None,
    lap_number: int | None = 1,
) -> RaceControl:
    return RaceControl(
        category="Other",
        date=date,
        driver_number=driver_number,
        flag=None,
        lap_number=lap_number,
        meeting_key=1,
        message=message,
        qualifying_phase=None,
        scope="Driver",
        sector=None,
        session_key=2,
    )


def test_track_limits_strikes_are_counted_per_driver() -> None:
    """Each strike message raises that driver's warning count."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "TRACK LIMITS - CAR 04 - LAP 12 - TURN 9 - ATTEMPTED LAP TIME DELETED (1/3)",
        )
    )
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:06:00+00:00",
            "TRACK LIMITS - CAR 04 - LAP 13 - TURN 9 - ATTEMPTED LAP TIME DELETED (2/3)",
        )
    )
    assert ledger.get(4) == DriverViolations(driver_number=4, track_limits_warnings=2)


def test_black_and_white_flag_counts_as_the_third_warning() -> None:
    """A black-and-white flag message sets the count to three."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "BLACK AND WHITE FLAG FOR CAR 4 - TRACK LIMITS",
        )
    )
    assert ledger.get(4) == DriverViolations(driver_number=4, track_limits_warnings=3)


def test_car_number_comes_from_the_message_text() -> None:
    """A car number with leading zeros is read from the message, not the field."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "TRACK LIMITS - CAR 04 - LAP 12 - TURN 9 - ATTEMPTED LAP TIME DELETED (1/3)",
        )
    )
    assert ledger.get(4) is not None
    assert ledger.get(44) is None


def test_the_row_driver_number_is_used_when_the_message_names_no_car() -> None:
    """A message without a car number falls back to the row's own field."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "TRACK LIMITS - LAP 12 - TURN 9 - ATTEMPTED LAP TIME DELETED (1/3)",
            driver_number=44,
        )
    )
    assert ledger.get(44) == DriverViolations(driver_number=44, track_limits_warnings=1)


def test_a_repeated_strike_message_does_not_lower_the_count() -> None:
    """A re-sent message keeps the highest count seen for that driver."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "TRACK LIMITS - CAR 04 - LAP 12 - TURN 9 - ATTEMPTED LAP TIME DELETED (3/3)",
        )
    )
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:06:00+00:00",
            "TRACK LIMITS - CAR 04 - LAP 12 - TURN 9 - ATTEMPTED LAP TIME DELETED (1/3)",
        )
    )
    assert ledger.get(4) == DriverViolations(driver_number=4, track_limits_warnings=3)


def test_drivers_are_counted_separately() -> None:
    """One driver's strikes do not land on another driver."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "TRACK LIMITS - CAR 04 - LAP 12 - TURN 9 - ATTEMPTED LAP TIME DELETED (1/3)",
        )
    )
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:06:00+00:00",
            "TRACK LIMITS - CAR 44 - LAP 13 - TURN 4 - ATTEMPTED LAP TIME DELETED (2/3)",
        )
    )
    assert ledger.get(4) == DriverViolations(driver_number=4, track_limits_warnings=1)
    assert ledger.get(44) == DriverViolations(driver_number=44, track_limits_warnings=2)


def test_messages_without_a_car_number_are_ignored() -> None:
    """A message that names no car leaves the ledger untouched."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "YELLOW FLAG IN SECTOR 2",
        )
    )
    assert ledger.ledger == {}


def test_from_history_replays_messages_at_or_before_start() -> None:
    """History seeds the ledger, and later messages stay out of it."""
    ledger = PenaltyLedger.from_history(
        [
            _race_control(
                "2026-03-29T05:50:00+00:00",
                "TRACK LIMITS - CAR 04 - LAP 8 - TURN 9 - ATTEMPTED LAP TIME DELETED (1/3)",
            ),
            _race_control(
                "2026-03-29T06:10:00+00:00",
                "TRACK LIMITS - CAR 04 - LAP 12 - TURN 9 - ATTEMPTED LAP TIME DELETED (2/3)",
            ),
        ],
        START,
    )
    assert ledger.get(4) == DriverViolations(driver_number=4, track_limits_warnings=1)


def test_from_history_applies_every_message_at_or_before_start() -> None:
    """Each replayed message is applied, so the last strike seen wins."""
    ledger = PenaltyLedger.from_history(
        [
            _race_control(
                "2026-03-29T05:50:00+00:00",
                "TRACK LIMITS - CAR 04 - LAP 8 - TURN 9 - ATTEMPTED LAP TIME DELETED (1/3)",
            ),
            _race_control(
                "2026-03-29T05:58:00+00:00",
                "TRACK LIMITS - CAR 04 - LAP 12 - TURN 9 - ATTEMPTED LAP TIME DELETED (2/3)",
            ),
        ],
        START,
    )
    assert ledger.get(4) == DriverViolations(driver_number=4, track_limits_warnings=2)
