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


def test_each_track_limits_deletion_counts_as_a_warning() -> None:
    """Every deleted lap for track limits adds one warning for that car."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "CAR 18 (STR) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 1 14:15:19",
        )
    )
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:06:00+00:00",
            "CAR 18 (STR) TIME 1:37.790 DELETED - TRACK LIMITS AT TURN 13 LAP 11 14:31:24",
        )
    )
    assert ledger.get(18) == DriverViolations(driver_number=18, track_limits_warnings=2)


def test_a_deleted_lap_time_counts_as_a_warning() -> None:
    """The other deletion wording, a deleted lap time, also counts."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "CAR 11 (PER) TIME 1:38.735 DELETED - TRACK LIMITS AT TURN 13 LAP 20 14:46:19",
        )
    )
    assert ledger.get(11) == DriverViolations(driver_number=11, track_limits_warnings=1)


def test_a_bare_track_limits_message_counts_as_a_warning() -> None:
    """A track-limits message without a deletion word still counts."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "CAR 18 (STR) TRACK LIMITS TURN 10 LAP 1",
        )
    )
    assert ledger.get(18) == DriverViolations(driver_number=18, track_limits_warnings=1)


def test_black_and_white_flag_counts_as_the_final_warning() -> None:
    """A black-and-white flag for track limits sets the count to three."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "BLACK AND WHITE FLAG FOR CAR 27 (HUL) - TRACK LIMITS",
        )
    )
    assert ledger.get(27) == DriverViolations(driver_number=27, track_limits_warnings=3)


def test_a_black_and_white_flag_for_another_reason_is_not_a_track_limits_warning() -> None:
    """A black-and-white flag about something else is not a track-limits warning."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "BLACK AND WHITE FLAG FOR CAR 41 (LIN) - MOVING UNDER BRAKING",
        )
    )
    assert ledger.ledger == {}


def test_an_incident_about_track_limits_is_not_a_warning() -> None:
    """An incident message counts as an investigation, not as a track-limit warning."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "INCIDENT INVOLVING CAR 27 (HUL) NOTED - MULTIPLE TRACK LIMITS",
        )
    )
    assert ledger.get(27) is None


def test_a_penalty_for_track_limits_is_not_a_warning() -> None:
    """A penalty message is not a track-limit warning."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "FIA STEWARDS: 5 SECOND TIME PENALTY FOR CAR 44 (HAM) - TRACK LIMITS",
        )
    )
    assert ledger.get(44) is None


def test_car_number_comes_from_the_message_text() -> None:
    """A car number with leading zeros is read from the message, not the field."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "CAR 04 (NOR) LAP DELETED - TRACK LIMITS AT TURN 9 LAP 12 14:15:19",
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
            "LAP DELETED - TRACK LIMITS AT TURN 9 LAP 12 14:15:19",
            driver_number=44,
        )
    )
    assert ledger.get(44) == DriverViolations(driver_number=44, track_limits_warnings=1)


def test_a_car_named_only_by_acronym_is_skipped() -> None:
    """A message naming a car by its acronym alone has no driver number to use."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "CAR LEC TIME 1:36.518 DELETED - TRACK LIMITS AT TURN 14 (NEXT LAP) (Q1)",
        )
    )
    assert ledger.ledger == {}


def test_a_repeated_message_does_not_lower_the_count() -> None:
    """A re-sent message keeps the highest count seen for that driver."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "BLACK AND WHITE FLAG FOR CAR 27 (HUL) - TRACK LIMITS",
        )
    )
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:06:00+00:00",
            "CAR 27 (HUL) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 11 14:31:24",
        )
    )
    assert ledger.get(27) == DriverViolations(driver_number=27, track_limits_warnings=3)


def test_drivers_are_counted_separately() -> None:
    """One driver's strikes do not land on another driver."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "CAR 18 (STR) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 1 14:15:19",
        )
    )
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:06:00+00:00",
            "CAR 11 (PER) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 20 14:46:19",
        )
    )
    assert ledger.get(18) == DriverViolations(driver_number=18, track_limits_warnings=1)
    assert ledger.get(11) == DriverViolations(driver_number=11, track_limits_warnings=1)


def test_messages_without_a_car_number_are_ignored() -> None:
    """A message that names no car leaves the ledger untouched."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "YELLOW IN TRACK SECTOR 21",
        )
    )
    assert ledger.ledger == {}


def test_from_history_replays_messages_at_or_before_start() -> None:
    """History seeds the ledger, and later messages stay out of it."""
    ledger = PenaltyLedger.from_history(
        [
            _race_control(
                "2026-03-29T05:50:00+00:00",
                "CAR 18 (STR) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 1 14:15:19",
            ),
            _race_control(
                "2026-03-29T06:10:00+00:00",
                "CAR 18 (STR) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 11 14:31:24",
            ),
        ],
        START,
    )
    assert ledger.get(18) == DriverViolations(driver_number=18, track_limits_warnings=1)


def test_from_history_applies_every_message_at_or_before_start() -> None:
    """Each replayed message is applied, so the counts add up."""
    ledger = PenaltyLedger.from_history(
        [
            _race_control(
                "2026-03-29T05:50:00+00:00",
                "CAR 18 (STR) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 1 14:15:19",
            ),
            _race_control(
                "2026-03-29T05:58:00+00:00",
                "CAR 18 (STR) TIME 1:37.790 DELETED - TRACK LIMITS AT TURN 13 LAP 11 14:31:24",
            ),
        ],
        START,
    )
    assert ledger.get(18) == DriverViolations(driver_number=18, track_limits_warnings=2)
