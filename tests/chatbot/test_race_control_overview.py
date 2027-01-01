"""Tests for the race-control overview LLM tool."""

from dataclasses import asdict
from datetime import UTC, datetime

from src.chatbot.race_control_overview import get_race_control_overview
from src.historical.race_control import RaceControl
from src.race_state.driver_registry import DriverRegistry, DriverRow
from src.race_state.lap_pace import LapPace
from src.race_state.penalty_ledger import PenaltyLedger
from src.race_state.pit_state import PitState
from src.race_state.race_control_state import RaceControlState
from src.race_state.race_state import RaceState
from src.race_state.session_clock import CautionInterval, SafetyCarPeriod, SessionClock
from src.race_state.tyre_state import TyreState


def _race_state() -> RaceState:
    return RaceState(
        DriverRegistry(
            {
                1: DriverRow(1, "VER", "Max Verstappen", "Red Bull Racing", 2, 0.4, 0.4),
                44: DriverRow(44, "HAM", "Lewis Hamilton", "Ferrari", 1, 0.0, 0.0),
                16: DriverRow(16, "LEC", "Charles Leclerc", "Ferrari", 3, 1.1, 1.5),
                63: DriverRow(63, "RUS", "George Russell", "Mercedes", 0, 0.0, 0.0),
            }
        ),
        SessionClock(total_laps=57),
        LapPace(),
        TyreState(),
        PitState(),
        PenaltyLedger(),
        RaceControlState(),
    )


def _race_control(date: str, message: str, *, lap_number: int | None = 1) -> RaceControl:
    return RaceControl(
        category="Other",
        date=date,
        driver_number=None,
        flag=None,
        lap_number=lap_number,
        meeting_key=1,
        message=message,
        qualifying_phase=None,
        scope="Driver",
        sector=None,
        session_key=2,
    )


def _apply(state: RaceState, date: str, message: str, *, lap_number: int | None = 1) -> None:
    state.apply("race_control", asdict(_race_control(date, message, lap_number=lap_number)))


def test_driver_query_reports_identity_and_track_limit_strikes() -> None:
    """A driver with two deleted laps reports two of three strikes with identity."""
    state = _race_state()
    _apply(
        state,
        "2026-03-29T06:05:00+00:00",
        "CAR 44 (HAM) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 1 14:15:19",
        lap_number=1,
    )
    _apply(
        state,
        "2026-03-29T06:06:00+00:00",
        "CAR 44 (HAM) TIME 1:37.790 DELETED - TRACK LIMITS AT TURN 13 LAP 11 14:31:24",
        lap_number=11,
    )
    result = get_race_control_overview(state, 44)
    assert result["error"] is None
    assert result["driver_number"] == 44
    assert result["full_name"] == "Lewis Hamilton"
    assert result["name_acronym"] == "HAM"
    assert result["position"] == 1
    assert result["track_limits_warnings"] == {"laps": [1, 11], "count": 2, "limit": 3}
    assert result["black_and_white_flag"] == []
    assert result["current_flag"] is None
    assert result["grid_steward_summary"] is None


def test_a_black_and_white_flag_is_reported_as_a_flag_entry() -> None:
    """A black-and-white flag for track limits reports the flag, not a strike."""
    state = _race_state()
    _apply(
        state,
        "2026-03-29T06:05:00+00:00",
        "LAP 3 BLACK AND WHITE FLAG FOR CAR 44 (HAM) - TRACK LIMITS",
        lap_number=3,
    )
    result = get_race_control_overview(state, 44)
    assert result["track_limits_warnings"] == {"laps": [], "count": 0, "limit": 3}
    assert result["black_and_white_flag"] == [{"lap": 3, "reason": "TRACK LIMITS"}]


def test_active_investigations_are_reported_for_the_driver() -> None:
    """A noted incident shows up as that driver's active investigation."""
    state = _race_state()
    _apply(
        state,
        "2026-03-29T06:05:00+00:00",
        "LAP 4 TURN 3 INCIDENT INVOLVING CARS 44 (HAM) AND 16 (LEC) NOTED - CAUSING A COLLISION",
    )
    result = get_race_control_overview(state, 44)
    assert result["active_investigations"] == [{"lap": 4, "reason": "CAUSING A COLLISION"}]


def test_penalties_are_split_into_served_and_pending() -> None:
    """A settled penalty and an open one land in the matching bucket."""
    state = _race_state()
    _apply(
        state,
        "2026-03-29T06:05:00+00:00",
        "FIA STEWARDS: LAP 5 - 5 SECOND TIME PENALTY FOR CAR 44 (HAM) - CAUSING A COLLISION",
    )
    _apply(
        state,
        "2026-03-29T06:06:00+00:00",
        "FIA STEWARDS: LAP 9 - DRIVE THROUGH PENALTY FOR CAR 44 (HAM) - SPEEDING IN THE PIT LANE",
    )
    _apply(
        state,
        "2026-03-29T06:20:00+00:00",
        "FIA STEWARDS: PENALTY SERVED - 5 SECOND TIME PENALTY FOR CAR 44 (HAM)"
        " - CAUSING A COLLISION",
    )
    result = get_race_control_overview(state, 44)
    assert result["served_and_pending_penalties"] == {
        "served": [{"lap": 5, "kind": "TIME", "seconds": 5, "places": None}],
        "pending": [{"lap": 9, "kind": "DRIVE_THROUGH", "seconds": None, "places": None}],
    }


def test_a_driver_without_violations_reports_empty_sections() -> None:
    """A clean driver still gets an identity and zeroed violation sections."""
    result = get_race_control_overview(_race_state(), 63)
    assert result["full_name"] == "George Russell"
    assert result["track_limits_warnings"] == {"laps": [], "count": 0, "limit": 3}
    assert result["black_and_white_flag"] == []
    assert result["active_investigations"] == []
    assert result["served_and_pending_penalties"] == {"served": [], "pending": []}


def test_an_unknown_driver_reports_null_identity() -> None:
    """A driver outside the registry keeps the number but has no identity."""
    result = get_race_control_overview(_race_state(), 81)
    assert result["driver_number"] == 81
    assert result["full_name"] is None
    assert result["name_acronym"] is None
    assert result["position"] is None
    assert result["track_limits_warnings"] == {"laps": [], "count": 0, "limit": 3}


def test_an_invalid_category_returns_an_error() -> None:
    """A category outside the four known values fails without raising."""
    result = get_race_control_overview(_race_state(), 44, "Collision")
    assert "category" in str(result["error"])
    assert result["track_limits_warnings"] is None


def test_a_non_positive_last_n_events_returns_an_error() -> None:
    """A zero event window fails without raising."""
    result = get_race_control_overview(_race_state(), 44, None, 0)
    assert "last_n_events" in str(result["error"])


def test_a_missing_driver_number_returns_the_global_flag_picture() -> None:
    """No driver number returns the flag, safety-car ranges, and cautions."""
    state = _race_state()
    state.clock.flag = "SC"
    state.clock.safety_car_periods.append(SafetyCarPeriod(kind="SC", start_lap=12, end_lap=None))
    state.clock.caution_intervals.append(
        CautionInterval(
            kind="YELLOW",
            start=datetime(2026, 3, 29, 5, 50, tzinfo=UTC),
            end=datetime(2026, 3, 29, 5, 55, tzinfo=UTC),
        )
    )
    state.clock.caution_intervals.append(
        CautionInterval(kind="SC", start=datetime(2026, 3, 29, 6, 10, tzinfo=UTC), end=None)
    )
    result = get_race_control_overview(state)
    assert result["error"] is None
    assert result["driver_number"] is None
    assert result["full_name"] is None
    assert result["track_limits_warnings"] is None
    assert result["current_flag"] == "SC"
    assert result["safety_car_periods"] == [{"kind": "SC", "start_lap": 12, "end_lap": None}]
    assert result["caution_intervals"] == [
        {
            "kind": "YELLOW",
            "start": "2026-03-29T05:50:00+00:00",
            "end": "2026-03-29T05:55:00+00:00",
        },
        {"kind": "SC", "start": "2026-03-29T06:10:00+00:00", "end": None},
    ]
    assert result["grid_steward_summary"] == []


def test_the_grid_summary_lists_active_stewards_in_race_order() -> None:
    """Only drivers with active steward business appear, in race order."""
    state = _race_state()
    _apply(
        state,
        "2026-03-29T06:05:00+00:00",
        "FIA STEWARDS: LAP 6 - 5 SECOND TIME PENALTY FOR CAR 44 (HAM) - CAUSING A COLLISION",
    )
    _apply(
        state,
        "2026-03-29T06:06:00+00:00",
        "LAP 2 TURN 3 INCIDENT INVOLVING CAR 1 (VER) NOTED - CAUSING A COLLISION",
    )
    _apply(
        state,
        "2026-03-29T06:07:00+00:00",
        "CAR 63 (RUS) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 1 14:15:19",
    )
    _apply(
        state,
        "2026-03-29T06:08:00+00:00",
        "FIA STEWARDS: 5 SECOND TIME PENALTY FOR CAR 16 (LEC) - CAUSING A COLLISION",
    )
    _apply(
        state,
        "2026-03-29T06:09:00+00:00",
        "FIA STEWARDS: PENALTY SERVED - 5 SECOND TIME PENALTY FOR CAR 16 (LEC)"
        " - CAUSING A COLLISION",
    )
    summary = get_race_control_overview(state)["grid_steward_summary"]
    assert [row["driver_number"] for row in summary] == [44, 1, 63]
    assert summary[0]["name_acronym"] == "HAM"
    assert summary[0]["position"] == 1
    assert summary[0]["served_and_pending_penalties"] == {
        "served": [],
        "pending": [{"lap": 6, "kind": "TIME", "seconds": 5, "places": None}],
    }
    assert summary[1]["active_investigations"] == [{"lap": 2, "reason": "CAUSING A COLLISION"}]
    assert summary[2]["track_limits_warnings"] == {"laps": [1], "count": 1, "limit": 3}
    assert summary[2]["position"] == 0


def test_the_track_limits_category_shows_grid_strikes_without_flag_fields() -> None:
    """The TrackLimits category keeps strike rows and clears the flag picture."""
    state = _race_state()
    _apply(
        state,
        "2026-03-29T06:05:00+00:00",
        "CAR 63 (RUS) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 1 14:15:19",
    )
    _apply(
        state,
        "2026-03-29T06:06:00+00:00",
        "TURN 3 INCIDENT INVOLVING CAR 1 (VER) NOTED - CAUSING A COLLISION",
    )
    result = get_race_control_overview(state, None, "TrackLimits")
    assert result["current_flag"] is None
    assert result["safety_car_periods"] is None
    assert result["caution_intervals"] is None
    summary = result["grid_steward_summary"]
    assert [row["driver_number"] for row in summary] == [63]
    assert summary[0]["track_limits_warnings"] == {"laps": [1], "count": 1, "limit": 3}
    assert summary[0]["active_investigations"] is None
    assert summary[0]["served_and_pending_penalties"] is None


def test_the_flag_category_shows_only_the_flag_picture_and_flag_messages() -> None:
    """The Flag category keeps the flag picture and drops steward rows."""
    state = _race_state()
    state.clock.flag = "YELLOW"
    _apply(state, "2026-03-29T06:05:00+00:00", "YELLOW FLAG TRACK SECTOR 12")
    _apply(
        state,
        "2026-03-29T06:06:00+00:00",
        "CAR 44 (HAM) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 1 14:15:19",
    )
    result = get_race_control_overview(state, None, "Flag")
    assert result["current_flag"] == "YELLOW"
    assert result["grid_steward_summary"] is None
    assert result["track_limits_warnings"] is None
    assert len(result["feed"]) == 1
    assert "YELLOW FLAG" in str(result["feed"][0]["message"])


def test_a_new_race_control_message_changes_the_next_query() -> None:
    """Applying a live message changes what the next call reports."""
    state = _race_state()
    before = get_race_control_overview(state, 44)
    assert before["track_limits_warnings"] == {"laps": [], "count": 0, "limit": 3}
    _apply(
        state,
        "2026-03-29T06:05:00+00:00",
        "CAR 44 (HAM) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 1 14:15:19",
    )
    after = get_race_control_overview(state, 44)
    assert after["track_limits_warnings"] == {"laps": [1], "count": 1, "limit": 3}


def test_the_feed_lists_recent_messages_for_that_car_oldest_first() -> None:
    """The feed keeps messages naming the car in time order and drops others."""
    state = _race_state()
    _apply(
        state,
        "2026-03-29T06:05:00+00:00",
        "CAR 44 (HAM) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 1 14:15:19",
    )
    _apply(
        state,
        "2026-03-29T06:06:00+00:00",
        "FIA STEWARDS: 5 SECOND TIME PENALTY FOR CAR 44 (HAM) - CAUSING A COLLISION",
    )
    _apply(
        state,
        "2026-03-29T06:07:00+00:00",
        "CAR 16 (LEC) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 1 14:15:19",
    )
    feed = get_race_control_overview(state, 44)["feed"]
    assert len(feed) == 2
    assert feed[0]["date"] == "2026-03-29T06:05:00+00:00"
    assert feed[0]["lap_number"] == 1
    assert "TRACK LIMITS" in str(feed[0]["message"])
    assert "PENALTY" in str(feed[1]["message"])


def test_last_n_events_truncates_the_feed_to_the_newest_messages() -> None:
    """A smaller window keeps the newest messages and drops the oldest."""
    state = _race_state()
    for index in range(3):
        _apply(
            state,
            f"2026-03-29T06:0{index + 5}:00+00:00",
            f"CAR 44 (HAM) TRACK LIMITS TURN {index + 10} LAP {index + 1}",
        )
    feed = get_race_control_overview(state, 44, None, 2)["feed"]
    assert [entry["message"] for entry in feed] == [
        "CAR 44 (HAM) TRACK LIMITS TURN 11 LAP 2",
        "CAR 44 (HAM) TRACK LIMITS TURN 12 LAP 3",
    ]


def test_track_limits_category_narrows_sections_and_feed() -> None:
    """The TrackLimits category keeps only strike sections and strike messages."""
    state = _race_state()
    _apply(
        state,
        "2026-03-29T06:05:00+00:00",
        "CAR 44 (HAM) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 1 14:15:19",
    )
    _apply(
        state,
        "2026-03-29T06:06:00+00:00",
        "FIA STEWARDS: 5 SECOND TIME PENALTY FOR CAR 44 (HAM) - CAUSING A COLLISION",
    )
    _apply(
        state,
        "2026-03-29T06:07:00+00:00",
        "TURN 3 INCIDENT INVOLVING CAR 44 (HAM) NOTED - CAUSING A COLLISION",
    )
    result = get_race_control_overview(state, 44, "TrackLimits")
    assert result["track_limits_warnings"] == {"laps": [1], "count": 1, "limit": 3}
    assert result["black_and_white_flag"] is None
    assert result["active_investigations"] is None
    assert result["served_and_pending_penalties"] is None
    assert len(result["feed"]) == 1
    assert "TRACK LIMITS" in str(result["feed"][0]["message"])


def test_investigation_category_narrows_sections_and_feed() -> None:
    """The Investigation category keeps only investigation sections and messages."""
    state = _race_state()
    _apply(
        state,
        "2026-03-29T06:05:00+00:00",
        "LAP 4 TURN 3 INCIDENT INVOLVING CAR 44 (HAM) NOTED - CAUSING A COLLISION",
    )
    _apply(
        state,
        "2026-03-29T06:06:00+00:00",
        "CAR 44 (HAM) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 1 14:15:19",
    )
    result = get_race_control_overview(state, 44, "Investigation")
    assert result["active_investigations"] == [{"lap": 4, "reason": "CAUSING A COLLISION"}]
    assert result["track_limits_warnings"] is None
    assert result["served_and_pending_penalties"] is None
    assert len(result["feed"]) == 1
    assert "NOTED" in str(result["feed"][0]["message"])


def test_penalty_category_narrows_sections_and_feed() -> None:
    """The Penalty category keeps only penalty sections and penalty messages."""
    state = _race_state()
    _apply(
        state,
        "2026-03-29T06:05:00+00:00",
        "FIA STEWARDS: 5 SECOND TIME PENALTY FOR CAR 44 (HAM) - CAUSING A COLLISION",
    )
    _apply(
        state,
        "2026-03-29T06:06:00+00:00",
        "CAR 44 (HAM) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 1 14:15:19",
    )
    result = get_race_control_overview(state, 44, "Penalty")
    assert result["track_limits_warnings"] is None
    assert result["black_and_white_flag"] is None
    assert result["active_investigations"] is None
    assert result["served_and_pending_penalties"] == {
        "served": [],
        "pending": [{"lap": None, "kind": "TIME", "seconds": 5, "places": None}],
    }
    assert len(result["feed"]) == 1
    assert "PENALTY" in str(result["feed"][0]["message"])


def test_flag_category_excludes_black_and_white_flag_messages() -> None:
    """The Flag category keeps flag messages and leaves black-and-white ones out."""
    state = _race_state()
    _apply(state, "2026-03-29T06:05:00+00:00", "YELLOW FLAG TRACK SECTOR 12")
    _apply(
        state,
        "2026-03-29T06:06:00+00:00",
        "BLACK AND WHITE FLAG FOR CAR 44 (HAM) - TRACK LIMITS",
    )
    result = get_race_control_overview(state, None, "Flag")
    assert result["track_limits_warnings"] is None
    assert result["black_and_white_flag"] is None
    assert result["active_investigations"] is None
    assert result["served_and_pending_penalties"] is None
    assert len(result["feed"]) == 1
    assert "YELLOW FLAG" in str(result["feed"][0]["message"])


def test_black_and_white_flag_category_narrows_sections_and_feed() -> None:
    """The BlackWhiteFlag category keeps the flag entry and its messages."""
    state = _race_state()
    _apply(
        state,
        "2026-03-29T06:05:00+00:00",
        "LAP 3 BLACK AND WHITE FLAG FOR CAR 44 (HAM) - TRACK LIMITS",
        lap_number=3,
    )
    _apply(
        state,
        "2026-03-29T06:06:00+00:00",
        "CAR 44 (HAM) LAP DELETED - TRACK LIMITS AT TURN 13 LAP 1 14:15:19",
    )
    result = get_race_control_overview(state, 44, "BlackWhiteFlag")
    assert result["black_and_white_flag"] == [{"lap": 3, "reason": "TRACK LIMITS"}]
    assert result["track_limits_warnings"] is None
    assert result["active_investigations"] is None
    assert result["served_and_pending_penalties"] is None
    assert len(result["feed"]) == 1
    assert "BLACK AND WHITE FLAG" in str(result["feed"][0]["message"])


def test_the_grid_summary_includes_a_driver_with_only_a_black_and_white_flag() -> None:
    """A driver whose only entry is a flag still shows in the grid summary."""
    state = _race_state()
    _apply(
        state,
        "2026-03-29T06:05:00+00:00",
        "BLACK AND WHITE FLAG FOR CAR 44 (HAM) - TRACK LIMITS",
        lap_number=3,
    )
    summary = get_race_control_overview(state)["grid_steward_summary"]
    assert [row["driver_number"] for row in summary] == [44]
    assert summary[0]["black_and_white_flag"] == [{"lap": None, "reason": "TRACK LIMITS"}]
