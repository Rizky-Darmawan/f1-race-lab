"""Tests for session lap, track flag, and safety-car ranges."""

from datetime import UTC, datetime

from src.historical.lap import Lap
from src.historical.position import Position
from src.historical.race_control import RaceControl
from src.race_state.driver_registry import DriverRegistry
from src.race_state.session_clock import CautionInterval, SafetyCarPeriod, SessionClock
from src.reference.driver import Driver

START = datetime(2026, 3, 29, 6, 0, 0, tzinfo=UTC)


def _driver(driver_number: int) -> Driver:
    return Driver(
        broadcast_name="",
        driver_number=driver_number,
        first_name="",
        full_name="",
        headshot_url="",
        last_name="",
        meeting_key=1,
        name_acronym="",
        session_key=2,
        team_colour="",
        team_name="",
    )


def _position(driver_number: int, position: int) -> Position:
    return Position(
        date="2026-03-29T05:10:00+00:00",
        driver_number=driver_number,
        meeting_key=1,
        position=position,
        session_key=2,
    )


def _lap(date_start: str, driver_number: int, lap_number: int) -> Lap:
    return Lap(
        date_start=date_start,
        driver_number=driver_number,
        duration_sector_1=None,
        duration_sector_2=None,
        duration_sector_3=None,
        i1_speed=None,
        i2_speed=None,
        is_pit_out_lap=False,
        lap_duration=None,
        lap_number=lap_number,
        meeting_key=1,
        segments_sector_1=None,
        segments_sector_2=None,
        segments_sector_3=None,
        session_key=2,
        st_speed=None,
    )


def _race_control(
    date: str,
    *,
    flag: str | None = None,
    message: str = "",
    lap_number: int | None = 1,
    scope: str = "Track",
) -> RaceControl:
    return RaceControl(
        category="Flag",
        date=date,
        driver_number=None,
        flag=flag,
        lap_number=lap_number,
        meeting_key=1,
        message=message,
        qualifying_phase=None,
        scope=scope,
        sector=None,
        session_key=2,
    )


def _registry(leader: int = 44) -> DriverRegistry:
    other = 1 if leader == 44 else 44
    return DriverRegistry.from_history(
        [_driver(1), _driver(44)],
        [_position(leader, 1), _position(other, 2)],
        [],
        START,
    )


def test_from_history_uses_full_feed_for_total_laps_and_leader_lap_before_start() -> None:
    """total_laps is the max lap in the whole feed; current lap is the leader at start."""
    clock = SessionClock.from_history(
        [
            _lap("2026-03-29T05:13:00+00:00", 44, 4),
            _lap("2026-03-29T05:14:00+00:00", 1, 5),
            _lap("2026-03-29T06:10:00+00:00", 44, 12),
        ],
        [],
        START,
        _registry(leader=44),
    )
    assert clock.total_laps == 12
    assert clock.current_lap == 4
    assert clock.flag == "GREEN"
    assert clock.safety_car_periods == []


def test_from_history_replays_race_control_up_to_start() -> None:
    """Walk track flags at or before start and leave later messages alone."""
    clock = SessionClock.from_history(
        [],
        [
            _race_control(
                "2026-03-29T05:20:00+00:00",
                message="SAFETY CAR DEPLOYED",
                lap_number=8,
            ),
            _race_control("2026-03-29T05:30:00+00:00", flag="GREEN", lap_number=10),
            _race_control("2026-03-29T06:10:00+00:00", flag="YELLOW", lap_number=14),
        ],
        START,
        _registry(),
    )
    assert clock.flag == "GREEN"
    assert clock.safety_car_periods == [SafetyCarPeriod(kind="SC", start_lap=8, end_lap=10)]


def test_apply_lap_follows_the_driver_in_position_one() -> None:
    """Only the leader's lap number becomes the session lap."""
    registry = _registry(leader=44)
    clock = SessionClock(total_laps=57, current_lap=3)
    clock.apply_lap(_lap("2026-03-29T06:01:00+00:00", 1, 5), registry)
    assert clock.current_lap == 3
    clock.apply_lap(_lap("2026-03-29T06:01:00+00:00", 44, 4), registry)
    assert clock.current_lap == 4


def test_track_yellow_and_double_yellow_set_yellow() -> None:
    """A track yellow or double yellow is the session flag."""
    clock = SessionClock(total_laps=57)
    clock.apply_race_control(_race_control("2026-03-29T06:01:00+00:00", flag="YELLOW"))
    assert clock.flag == "YELLOW"
    clock.apply_race_control(_race_control("2026-03-29T06:02:00+00:00", flag="GREEN"))
    clock.apply_race_control(_race_control("2026-03-29T06:03:00+00:00", flag="DOUBLE YELLOW"))
    assert clock.flag == "YELLOW"


def test_sector_flag_is_ignored() -> None:
    """A sector-scoped flag does not change the session flag."""
    clock = SessionClock(total_laps=57)
    clock.apply_race_control(
        _race_control("2026-03-29T06:01:00+00:00", flag="YELLOW", scope="Sector")
    )
    assert clock.flag == "GREEN"


def test_safety_car_opens_a_range_and_green_closes_it() -> None:
    """Deploy opens an SC range; a later track green closes it and clears the flag."""
    clock = SessionClock(total_laps=57, current_lap=8)
    clock.apply_race_control(
        _race_control(
            "2026-03-29T06:01:00+00:00",
            message="SAFETY CAR DEPLOYED",
            lap_number=8,
        )
    )
    assert clock.flag == "SC"
    assert clock.safety_car_periods == [SafetyCarPeriod(kind="SC", start_lap=8, end_lap=None)]
    clock.apply_race_control(
        _race_control(
            "2026-03-29T06:02:00+00:00",
            message="SAFETY CAR IN THIS LAP",
            lap_number=10,
        )
    )
    assert clock.flag == "SC"
    assert clock.safety_car_periods[0].end_lap is None
    clock.apply_race_control(
        _race_control("2026-03-29T06:03:00+00:00", flag="GREEN", lap_number=11)
    )
    assert clock.flag == "GREEN"
    assert clock.safety_car_periods == [SafetyCarPeriod(kind="SC", start_lap=8, end_lap=11)]


def test_virtual_safety_car_opens_and_ending_closes() -> None:
    """A VSC deploy opens a range; a VSC ending message closes it and goes green."""
    clock = SessionClock(total_laps=57)
    clock.apply_race_control(
        _race_control(
            "2026-03-29T06:01:00+00:00",
            message="VIRTUAL SAFETY CAR DEPLOYED",
            lap_number=4,
        )
    )
    assert clock.flag == "VSC"
    clock.apply_race_control(
        _race_control(
            "2026-03-29T06:02:00+00:00",
            message="VIRTUAL SAFETY CAR ENDING",
            lap_number=6,
        )
    )
    assert clock.flag == "GREEN"
    assert clock.safety_car_periods == [SafetyCarPeriod(kind="VSC", start_lap=4, end_lap=6)]


def test_red_flag_closes_an_open_range() -> None:
    """A track red flag ends an open safety-car range and sets RED."""
    clock = SessionClock(total_laps=57)
    clock.apply_race_control(
        _race_control(
            "2026-03-29T06:01:00+00:00",
            message="SAFETY CAR DEPLOYED",
            lap_number=8,
        )
    )
    clock.apply_race_control(_race_control("2026-03-29T06:02:00+00:00", flag="RED", lap_number=9))
    assert clock.flag == "RED"
    assert clock.safety_car_periods == [SafetyCarPeriod(kind="SC", start_lap=8, end_lap=9)]


def test_yellow_during_safety_car_does_not_replace_sc() -> None:
    """A track yellow while the safety car is out leaves the session flag as SC."""
    clock = SessionClock(total_laps=57)
    clock.apply_race_control(
        _race_control(
            "2026-03-29T06:01:00+00:00",
            message="SAFETY CAR DEPLOYED",
            lap_number=8,
        )
    )
    clock.apply_race_control(
        _race_control("2026-03-29T06:02:00+00:00", flag="YELLOW", lap_number=8)
    )
    assert clock.flag == "SC"
    assert clock.caution_intervals == [
        CautionInterval(
            kind="SC",
            start=datetime(2026, 3, 29, 6, 1, tzinfo=UTC),
            end=None,
        )
    ]


def test_yellow_interval_opens_and_green_closes_it() -> None:
    """A track yellow opens a caution; green closes it so later laps are clear."""
    clock = SessionClock(total_laps=57)
    opened = datetime(2026, 3, 29, 6, 1, tzinfo=UTC)
    closed = datetime(2026, 3, 29, 6, 2, tzinfo=UTC)
    clock.apply_race_control(_race_control("2026-03-29T06:01:00+00:00", flag="YELLOW"))
    assert clock.caution_intervals == [CautionInterval(kind="YELLOW", start=opened, end=None)]
    assert clock.is_caution_during(
        datetime(2026, 3, 29, 6, 0, 30, tzinfo=UTC),
        datetime(2026, 3, 29, 6, 1, 30, tzinfo=UTC),
    )
    clock.apply_race_control(_race_control("2026-03-29T06:02:00+00:00", flag="GREEN"))
    assert clock.caution_intervals == [CautionInterval(kind="YELLOW", start=opened, end=closed)]
    assert not clock.is_caution_during(closed, datetime(2026, 3, 29, 6, 3, tzinfo=UTC))
    assert clock.is_caution_during(datetime(2026, 3, 29, 6, 1, 30, tzinfo=UTC), closed)
