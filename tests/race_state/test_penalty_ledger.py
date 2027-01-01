"""Tests for the per-driver race-control violation ledger."""

from datetime import UTC, datetime

from src.historical.race_control import RaceControl
from src.race_state.penalty_ledger import (
    DriverViolations,
    PenaltyKind,
    PenaltyLedger,
    PenaltyRecord,
    _parse_lap_number,
)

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


def test_the_violation_lap_is_parsed_from_the_message() -> None:
    """The violation lap is read from LAP followed by a number, regardless of case."""
    assert _parse_lap_number("CAR 4 (NOR) LAP DELETED - TRACK LIMITS AT TURN 4 LAP 3") == 3
    assert _parse_lap_number("lap 12 turn 3 incident noted") == 12


def test_the_violation_lap_is_unknown_without_a_number_in_the_message() -> None:
    """LAP DELETED and NEXT LAP do not identify a numeric violation lap."""
    assert (
        _parse_lap_number("CAR 44 (HAM) TIME DELETED - TRACK LIMITS AT TURN 10 (NEXT LAP)") is None
    )
    assert _parse_lap_number(None) is None


def test_each_track_limits_deletion_counts_as_a_warning() -> None:
    """Every deleted lap for track limits adds one strike lap for that car."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "CAR 18 (STR) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 1 14:15:19",
            lap_number=1,
        )
    )
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:06:00+00:00",
            "CAR 18 (STR) TIME 1:37.790 DELETED - TRACK LIMITS AT TURN 13 LAP 11 14:31:24",
            lap_number=11,
        )
    )
    assert ledger.get(18) == DriverViolations(
        driver_number=18,
        track_limits_warning_laps=[1, 11],
    )


def test_a_strike_uses_the_message_lap_instead_of_the_announcement_lap() -> None:
    """The row records when the deletion was announced, not the deleted lap."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "CAR 4 (NOR) TIME 1:39.777 DELETED - TRACK LIMITS AT TURN 4 LAP 3 18:07:34",
            lap_number=4,
        )
    )
    assert ledger.get(4) == DriverViolations(
        driver_number=4,
        track_limits_warning_laps=[3],
    )


def test_a_deleted_lap_time_counts_as_a_warning() -> None:
    """The other deletion wording, a deleted lap time, also counts."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "CAR 11 (PER) TIME 1:38.735 DELETED - TRACK LIMITS AT TURN 13 LAP 20 14:46:19",
            lap_number=20,
        )
    )
    assert ledger.get(11) == DriverViolations(
        driver_number=11,
        track_limits_warning_laps=[20],
    )


def test_a_bare_track_limits_message_counts_as_a_warning() -> None:
    """A track-limits message without a deletion word still counts."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "CAR 18 (STR) TRACK LIMITS TURN 10 LAP 1",
            lap_number=1,
        )
    )
    assert ledger.get(18) == DriverViolations(
        driver_number=18,
        track_limits_warning_laps=[1],
    )


def test_a_strike_without_a_lap_number_is_still_counted() -> None:
    """A strike message with no numeric lap is kept with no lap, not the row's lap."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "CAR 18 (STR) LAP DELETED - TRACK LIMITS AT TURN 13",
            lap_number=8,
        )
    )
    assert ledger.get(18) == DriverViolations(
        driver_number=18,
        track_limits_warning_laps=[None],
    )


def test_a_black_and_white_flag_is_not_a_strike() -> None:
    """A black-and-white flag for track limits is a flag entry, not a strike."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "LAP 3 BLACK AND WHITE FLAG FOR CAR 27 (HUL) - TRACK LIMITS",
            lap_number=8,
        )
    )
    assert ledger.get(27) == DriverViolations(
        driver_number=27,
        black_and_white_flags=[(3, "TRACK LIMITS")],
    )


def test_a_black_and_white_flag_for_another_reason_is_still_a_flag() -> None:
    """A black-and-white flag about something else is recorded with its reason."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "BLACK AND WHITE FLAG FOR CAR 41 (LIN) - MOVING UNDER BRAKING",
            lap_number=2,
        )
    )
    assert ledger.get(41) == DriverViolations(
        driver_number=41,
        black_and_white_flags=[(None, "MOVING UNDER BRAKING")],
    )


def test_a_black_and_white_flag_strips_the_trailing_timestamp() -> None:
    """The broadcast timestamp after the reason is not part of the reason."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "BLACK AND WHITE FLAG FOR CAR 27 (HUL) - TRACK LIMITS 14:31:24",
            lap_number=3,
        )
    )
    assert ledger.get(27) == DriverViolations(
        driver_number=27,
        black_and_white_flags=[(None, "TRACK LIMITS")],
    )


def test_a_black_and_white_flag_without_a_reason_keeps_an_empty_reason() -> None:
    """A flag message that names no reason is still kept, with no reason."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "BLACK AND WHITE FLAG FOR CAR 10 (GAS) - 14:31:24",
            lap_number=2,
        )
    )
    assert ledger.get(10) == DriverViolations(
        driver_number=10,
        black_and_white_flags=[(None, "")],
    )


def test_a_black_and_white_flag_with_unexpected_wording_is_ignored() -> None:
    """A flag message worded unlike the feed standard is dropped, not a strike."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "BLACK AND WHITE FLAG SHOWN TO CAR 27 (HUL) - TRACK LIMITS",
            lap_number=3,
        )
    )
    assert ledger.ledger == {}


def test_a_black_and_white_flag_does_not_add_a_strike() -> None:
    """A flag shown after earlier strikes records only the flag itself."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "CAR 27 (HUL) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 11 14:31:24",
            lap_number=11,
        )
    )
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:06:00+00:00",
            "BLACK AND WHITE FLAG FOR CAR 27 (HUL) - TRACK LIMITS",
            lap_number=13,
        )
    )
    assert ledger.get(27) == DriverViolations(
        driver_number=27,
        track_limits_warning_laps=[11],
        black_and_white_flags=[(None, "TRACK LIMITS")],
    )


def test_an_incident_about_track_limits_is_not_a_warning() -> None:
    """An incident message counts as an investigation, not as a track-limit warning."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "INCIDENT INVOLVING CAR 27 (HUL) NOTED - MULTIPLE TRACK LIMITS",
            lap_number=4,
        )
    )
    assert ledger.get(27) == DriverViolations(
        driver_number=27,
        active_investigations=[(None, "MULTIPLE TRACK LIMITS")],
    )


def test_a_penalty_for_track_limits_is_not_a_warning() -> None:
    """A penalty message is not a track-limit warning."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "FIA STEWARDS: 5 SECOND TIME PENALTY FOR CAR 44 (HAM) - TRACK LIMITS",
            lap_number=5,
        )
    )
    assert ledger.get(44).track_limits_warning_laps == []


def test_car_number_comes_from_the_message_text() -> None:
    """A car number with leading zeros is read from the message, not the field."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "CAR 04 (NOR) LAP DELETED - TRACK LIMITS AT TURN 9 LAP 12 14:15:19",
            lap_number=12,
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
            lap_number=12,
        )
    )
    assert ledger.get(44) == DriverViolations(
        driver_number=44,
        track_limits_warning_laps=[12],
    )


def test_a_car_named_only_by_acronym_is_skipped() -> None:
    """A message naming a car by its acronym alone has no driver number to use."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "CAR LEC TIME 1:36.518 DELETED - TRACK LIMITS AT TURN 14 (NEXT LAP) (Q1)",
            lap_number=1,
        )
    )
    assert ledger.ledger == {}


def test_drivers_are_counted_separately() -> None:
    """One driver's strikes do not land on another driver."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "CAR 18 (STR) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 1 14:15:19",
            lap_number=1,
        )
    )
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:06:00+00:00",
            "CAR 11 (PER) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 20 14:46:19",
            lap_number=20,
        )
    )
    assert ledger.get(18) == DriverViolations(
        driver_number=18,
        track_limits_warning_laps=[1],
    )
    assert ledger.get(11) == DriverViolations(
        driver_number=11,
        track_limits_warning_laps=[20],
    )


def test_messages_without_a_car_number_are_ignored() -> None:
    """A message that names no car leaves the ledger untouched."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "YELLOW IN TRACK SECTOR 21",
            lap_number=1,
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
                lap_number=1,
            ),
            _race_control(
                "2026-03-29T06:10:00+00:00",
                "CAR 18 (STR) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 11 14:31:24",
                lap_number=11,
            ),
        ],
        START,
    )
    assert ledger.get(18) == DriverViolations(
        driver_number=18,
        track_limits_warning_laps=[1],
    )


def test_from_history_applies_every_message_at_or_before_start() -> None:
    """Each replayed message is applied, so the strike laps add up."""
    ledger = PenaltyLedger.from_history(
        [
            _race_control(
                "2026-03-29T05:50:00+00:00",
                "CAR 18 (STR) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 1 14:15:19",
                lap_number=1,
            ),
            _race_control(
                "2026-03-29T05:58:00+00:00",
                "CAR 18 (STR) TIME 1:37.790 DELETED - TRACK LIMITS AT TURN 13 LAP 11 14:31:24",
                lap_number=11,
            ),
        ],
        START,
    )
    assert ledger.get(18) == DriverViolations(
        driver_number=18,
        track_limits_warning_laps=[1, 11],
    )


def test_a_noted_incident_becomes_an_active_investigation() -> None:
    """An incident noted for a car is held with the lap it was noted on."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "LAP 4 INCIDENT INVOLVING CAR 46 (OLA) NOTED - WRONG RACING NUMBER",
            lap_number=9,
        )
    )
    assert ledger.get(46) == DriverViolations(
        driver_number=46,
        active_investigations=[(4, "WRONG RACING NUMBER")],
    )


def test_an_incident_without_a_reason_has_no_description() -> None:
    """A noted incident with no reason after it is still an active investigation."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "TURN 3 INCIDENT INVOLVING CARS 43 (COL) AND 87 (BEA) NOTED",
            lap_number=1,
        )
    )
    assert ledger.get(43) == DriverViolations(driver_number=43)
    assert ledger.get(87) == DriverViolations(driver_number=87)


def test_an_incident_naming_two_cars_is_held_for_both() -> None:
    """A shared incident opens an investigation for each car it names."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "TURN 3 INCIDENT INVOLVING CARS 12 (ANT) AND 1 (VER) NOTED - CAUSING A COLLISION",
            lap_number=3,
        )
    )
    assert ledger.get(12) == DriverViolations(
        driver_number=12,
        active_investigations=[(None, "CAUSING A COLLISION")],
    )
    assert ledger.get(1) == DriverViolations(
        driver_number=1,
        active_investigations=[(None, "CAUSING A COLLISION")],
    )


def test_an_incident_under_investigation_is_held_open() -> None:
    """A car placed under investigation is kept as an active investigation."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "FIA STEWARDS: INCIDENT INVOLVING CAR 31 (OCO) UNDER INVESTIGATION"
            " - INACCURATE GRID POSITION",
            lap_number=5,
        )
    )
    assert ledger.get(31) == DriverViolations(
        driver_number=31,
        active_investigations=[(None, "INACCURATE GRID POSITION")],
    )


def test_the_same_incident_noted_twice_is_only_held_once() -> None:
    """A re-noted incident keeps the lap it was first held on."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "TURN 3 INCIDENT INVOLVING CARS 12 (ANT) AND 1 (VER) NOTED - CAUSING A COLLISION",
            lap_number=3,
        )
    )
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:06:00+00:00",
            "FIA STEWARDS: TURN 3 INCIDENT INVOLVING CARS 12 (ANT) AND 1 (VER)"
            " WILL BE INVESTIGATED AFTER THE RACE - CAUSING A COLLISION",
            lap_number=7,
        )
    )
    assert ledger.get(12) == DriverViolations(
        driver_number=12,
        active_investigations=[(None, "CAUSING A COLLISION")],
    )


def test_different_incidents_for_one_driver_are_both_held() -> None:
    """Two separate incidents leave two active investigations, in message order."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "TURN 3 INCIDENT INVOLVING CAR 22 (TSU) NOTED - CAUSING A COLLISION",
            lap_number=2,
        )
    )
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:06:00+00:00",
            "TURN 4 INCIDENT INVOLVING CAR 22 (TSU) NOTED - FORCING ANOTHER DRIVER OFF THE TRACK",
            lap_number=9,
        )
    )
    assert ledger.get(22) == DriverViolations(
        driver_number=22,
        active_investigations=[
            (None, "CAUSING A COLLISION"),
            (None, "FORCING ANOTHER DRIVER OFF THE TRACK"),
        ],
    )


def test_no_further_action_clears_the_active_investigations() -> None:
    """A no-further-action message clears that car's active investigations."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "TURN 3 INCIDENT INVOLVING CARS 22 (TSU) AND 18 (STR) NOTED - CAUSING A COLLISION",
            lap_number=3,
        )
    )
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:20:00+00:00",
            "FIA STEWARDS: TURN 3 INCIDENT INVOLVING CARS 22 (TSU) AND 18 (STR) NO FURTHER ACTION"
            " - CAUSING A COLLISION",
            lap_number=7,
        )
    )
    assert ledger.get(22) == DriverViolations(driver_number=22)
    assert ledger.get(18) == DriverViolations(driver_number=18)


def test_reviewed_no_further_investigation_clears_the_active_investigations() -> None:
    """A reviewed incident with no further investigation closes the cars it names."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "TURN 3 INCIDENT INVOLVING CARS 43 (COL) AND 87 (BEA) NOTED",
            lap_number=2,
        )
    )
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:20:00+00:00",
            "FIA STEWARDS: TURN 3 INCIDENT INVOLVING CARS 43 (COL) AND 87 (BEA)"
            " REVIEWED NO FURTHER INVESTIGATION",
            lap_number=8,
        )
    )
    assert ledger.get(43) == DriverViolations(driver_number=43)
    assert ledger.get(87) == DriverViolations(driver_number=87)


def test_a_resolution_only_clears_the_cars_it_names() -> None:
    """One car's decision leaves another car's investigation open."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "TURN 3 INCIDENT INVOLVING CARS 43 (COL) AND 87 (BEA) NOTED - CAUSING A COLLISION",
            lap_number=3,
        )
    )
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:20:00+00:00",
            "FIA STEWARDS: INCIDENT INVOLVING CAR 43 (COL) REVIEWED NO FURTHER INVESTIGATION"
            " - CAUSING A COLLISION",
            lap_number=8,
        )
    )
    assert ledger.get(43) == DriverViolations(driver_number=43)
    assert ledger.get(87) == DriverViolations(
        driver_number=87,
        active_investigations=[(None, "CAUSING A COLLISION")],
    )


def test_an_incident_naming_no_car_is_skipped() -> None:
    """An incident that names no car cannot be attributed to a driver."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "LAP 1 TURN 2 INCIDENT NOTED - CAUSING A COLLISION",
            lap_number=1,
        )
    )
    assert ledger.ledger == {}


def test_an_incident_naming_three_cars_is_held_for_all_of_them() -> None:
    """A comma-separated list of cars opens an investigation for each one."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "PIT EXIT INCIDENT INVOLVING CARS 31 (OCO), 77 (BOT) AND 20 (MAG) NOTED"
            " - OVERTAKING UNDER SAFETY CAR",
            lap_number=1,
        )
    )
    for number in (31, 77, 20):
        assert ledger.get(number) == DriverViolations(
            driver_number=number,
            active_investigations=[(None, "OVERTAKING UNDER SAFETY CAR")],
        )


def test_an_incident_naming_cars_without_acronyms_is_held_for_all_of_them() -> None:
    """A car list written as bare numbers is still read as one incident."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "TURN 1 INCIDENT INVOLVING CARS 243 AND 246 NOTED - CAUSING A COLLISION",
            lap_number=1,
        )
    )
    assert ledger.get(243) == DriverViolations(
        driver_number=243,
        active_investigations=[(None, "CAUSING A COLLISION")],
    )
    assert ledger.get(246) == DriverViolations(
        driver_number=246,
        active_investigations=[(None, "CAUSING A COLLISION")],
    )


def test_an_incident_after_the_sprint_keeps_only_the_reason() -> None:
    """A note that an incident is dealt with after the sprint keeps the reason."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "FIA STEWARDS: INCIDENT INVOLVING CAR 10 (GAS) WILL BE INVESTIGATED AFTER THE SPRINT"
            " - CAUSING A COLLISION",
            lap_number=6,
        )
    )
    assert ledger.get(10) == DriverViolations(
        driver_number=10,
        active_investigations=[(None, "CAUSING A COLLISION")],
    )


def test_one_resolution_leaves_a_later_incident_open() -> None:
    """Closing one incident does not close another the same car still has open."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "PIT LANE INCIDENT INVOLVING CAR 4 (NOR) NOTED - UNSAFE RELEASE",
            lap_number=2,
        )
    )
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:10:00+00:00",
            "FIA STEWARDS: PIT LANE INCIDENT INVOLVING CAR 4 (NOR) NO FURTHER ACTION"
            " - UNSAFE RELEASE",
            lap_number=4,
        )
    )
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:20:00+00:00",
            "TURN 10 INCIDENT INVOLVING CAR 4 (NOR) NOTED - DRIVING UNNECESSARILY SLOWLY",
            lap_number=10,
        )
    )
    assert ledger.get(4) == DriverViolations(
        driver_number=4,
        active_investigations=[(None, "DRIVING UNNECESSARILY SLOWLY")],
    )


def test_a_resolution_replayed_from_history_closes_the_investigation() -> None:
    """A noted incident and its later decision replay into no open investigation."""
    ledger = PenaltyLedger.from_history(
        [
            _race_control(
                "2026-03-29T05:50:00+00:00",
                "TURN 3 INCIDENT INVOLVING CARS 22 (TSU) AND 18 (STR) NOTED - CAUSING A COLLISION",
                lap_number=2,
            ),
            _race_control(
                "2026-03-29T05:58:00+00:00",
                "FIA STEWARDS: TURN 3 INCIDENT INVOLVING CARS 22 (TSU) AND 18 (STR)"
                " NO FURTHER ACTION - CAUSING A COLLISION",
                lap_number=5,
            ),
        ],
        START,
    )
    assert ledger.get(22) == DriverViolations(driver_number=22)
    assert ledger.get(18) == DriverViolations(driver_number=18)


def test_an_investigation_still_open_at_start_is_kept() -> None:
    """An incident with no decision yet is still active after the history replay."""
    ledger = PenaltyLedger.from_history(
        [
            _race_control(
                "2026-03-29T05:50:00+00:00",
                "TURN 3 INCIDENT INVOLVING CAR 10 (GAS) NOTED - CAUSING A COLLISION",
                lap_number=8,
            ),
        ],
        START,
    )
    assert ledger.get(10) == DriverViolations(
        driver_number=10,
        active_investigations=[(None, "CAUSING A COLLISION")],
    )


def test_a_time_penalty_is_handed_to_that_driver() -> None:
    """A five-second time penalty is recorded as a pending penalty on its lap."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "FIA STEWARDS: LAP 5 - 5 SECOND TIME PENALTY FOR CAR 44 (HAM) - CAUSING A COLLISION",
            lap_number=9,
        )
    )
    assert ledger.get(44) == DriverViolations(
        driver_number=44,
        penalties=[
            PenaltyRecord(driver_number=44, lap=5, kind=PenaltyKind.TIME, seconds=5),
        ],
    )


def test_a_ten_second_time_penalty_records_its_seconds() -> None:
    """The number of seconds is read from the penalty message."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "FIA STEWARDS: 10 SECOND TIME PENALTY FOR CAR 22 (TSU) - 7 TRACK LIMITS",
            lap_number=7,
        )
    )
    assert ledger.get(22).penalties == [
        PenaltyRecord(driver_number=22, lap=None, kind=PenaltyKind.TIME, seconds=10),
    ]


def test_a_stop_and_go_penalty_is_handed_to_that_driver() -> None:
    """A stop-and-go penalty is recorded with its seconds."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "FIA STEWARDS: 10 SECOND STOP/GO PENALTY FOR CAR 23 (ALB) - UNSAFE CONDITION",
            lap_number=4,
        )
    )
    assert ledger.get(23).penalties == [
        PenaltyRecord(driver_number=23, lap=None, kind=PenaltyKind.STOP_AND_GO, seconds=10),
    ]


def test_a_stop_and_go_penalty_without_seconds_is_handed_to_that_driver() -> None:
    """A stop-and-go penalty written without a time still counts."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "FIA STEWARDS: STOP-AND-GO PENALTY FOR CAR 43 (COL) - STARTING PROCEDURE INFRINGEMENT",
            lap_number=2,
        )
    )
    assert ledger.get(43).penalties == [
        PenaltyRecord(driver_number=43, lap=None, kind=PenaltyKind.STOP_AND_GO),
    ]


def test_a_drive_through_penalty_is_handed_to_that_driver() -> None:
    """A drive-through penalty is recorded with no seconds."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "FIA STEWARDS: DRIVE THROUGH PENALTY FOR CAR 44 (HAM) - SPEEDING IN THE PIT LANE",
            lap_number=9,
        )
    )
    assert ledger.get(44).penalties == [
        PenaltyRecord(driver_number=44, lap=None, kind=PenaltyKind.DRIVE_THROUGH),
    ]


def test_a_grid_position_penalty_records_its_places() -> None:
    """A grid penalty records the number of places lost."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "FIA STEWARDS: 3 PLACE GRID POSITION PENALTY FOR CAR 10 (GAS) - PIT LANE INFRINGEMENT",
            lap_number=3,
        )
    )
    assert ledger.get(10).penalties == [
        PenaltyRecord(driver_number=10, lap=None, kind=PenaltyKind.GRID_POSITION, places=3),
    ]


def test_a_served_penalty_is_marked_as_served() -> None:
    """A penalty served message settles the penalty without changing its violation lap."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "FIA STEWARDS: LAP 5 - 5 SECOND TIME PENALTY FOR CAR 44 (HAM) - CAUSING A COLLISION",
            lap_number=9,
        )
    )
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:20:00+00:00",
            "FIA STEWARDS: PENALTY SERVED - 5 SECOND TIME PENALTY FOR CAR 44 (HAM)"
            " - CAUSING A COLLISION",
            lap_number=18,
        )
    )
    assert ledger.get(44).penalties == [
        PenaltyRecord(driver_number=44, lap=5, kind=PenaltyKind.TIME, seconds=5, is_served=True),
    ]


def test_a_served_penalty_leaves_other_penalties_pending() -> None:
    """Serving one penalty leaves the driver's other penalties pending."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "FIA STEWARDS: 5 SECOND TIME PENALTY FOR CAR 44 (HAM) - CAUSING A COLLISION",
            lap_number=5,
        )
    )
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:06:00+00:00",
            "FIA STEWARDS: 10 SECOND TIME PENALTY FOR CAR 44 (HAM) - TRACK LIMITS",
            lap_number=6,
        )
    )
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:20:00+00:00",
            "FIA STEWARDS: PENALTY SERVED - 5 SECOND TIME PENALTY FOR CAR 44 (HAM)"
            " - CAUSING A COLLISION",
            lap_number=18,
        )
    )
    assert ledger.get(44).penalties == [
        PenaltyRecord(driver_number=44, lap=None, kind=PenaltyKind.TIME, seconds=5, is_served=True),
        PenaltyRecord(
            driver_number=44, lap=None, kind=PenaltyKind.TIME, seconds=10, is_served=False
        ),
    ]


def test_a_served_penalty_settles_only_its_own_driver() -> None:
    """One driver's served penalty leaves another driver's pending."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "FIA STEWARDS: 5 SECOND TIME PENALTY FOR CAR 44 (HAM) - CAUSING A COLLISION",
            lap_number=5,
        )
    )
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "FIA STEWARDS: 5 SECOND TIME PENALTY FOR CAR 55 (SAI) - SPEEDING IN THE PIT LANE",
            lap_number=5,
        )
    )
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:20:00+00:00",
            "FIA STEWARDS: PENALTY SERVED - 5 SECOND TIME PENALTY FOR CAR 44 (HAM)"
            " - CAUSING A COLLISION",
            lap_number=18,
        )
    )
    assert ledger.get(44).penalties[0].is_served is True
    assert ledger.get(55).penalties[0].is_served is False


def test_a_served_penalty_without_a_matching_penalty_is_ignored() -> None:
    """A served message with no penalty to settle leaves the ledger unchanged."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:20:00+00:00",
            "FIA STEWARDS: PENALTY SERVED - 5 SECOND TIME PENALTY FOR CAR 44 (HAM)"
            " - CAUSING A COLLISION",
            lap_number=18,
        )
    )
    assert ledger.get(44) is None


def test_a_penalty_message_is_not_an_investigation() -> None:
    """A penalty message does not open an investigation."""
    ledger = PenaltyLedger()
    ledger.apply_race_control(
        _race_control(
            "2026-03-29T06:05:00+00:00",
            "FIA STEWARDS: 5 SECOND TIME PENALTY FOR CAR 44 (HAM) - TRACK LIMITS",
            lap_number=5,
        )
    )
    assert ledger.get(44).active_investigations == []


def test_a_penalty_replayed_from_history_is_recorded_as_served() -> None:
    """A penalty issued before the start replays into the ledger."""
    ledger = PenaltyLedger.from_history(
        [
            _race_control(
                "2026-03-29T05:50:00+00:00",
                "FIA STEWARDS: 5 SECOND TIME PENALTY FOR CAR 44 (HAM) - CAUSING A COLLISION",
                lap_number=12,
            ),
            _race_control(
                "2026-03-29T05:58:00+00:00",
                "FIA STEWARDS: PENALTY SERVED - 5 SECOND TIME PENALTY FOR CAR 44 (HAM)"
                " - CAUSING A COLLISION",
                lap_number=14,
            ),
        ],
        START,
    )
    assert ledger.get(44).penalties == [
        PenaltyRecord(driver_number=44, lap=None, kind=PenaltyKind.TIME, seconds=5, is_served=True),
    ]
