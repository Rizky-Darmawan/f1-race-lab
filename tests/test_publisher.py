"""Tests for grouping historical rows by the timestamp they are published at."""

from src.historical.interval import Interval
from src.historical.lap import Lap
from src.historical.overtake import Overtake
from src.historical.pit import Pit
from src.historical.position import Position
from src.historical.race_control import RaceControl
from src.historical.stint import Stint
from src.simulation.mqtt_client import MqttClient
from src.simulation.publisher import (
    IntervalPublisher,
    LapPublisher,
    OvertakePublisher,
    PitPublisher,
    PositionPublisher,
    RaceControlPublisher,
    StintPublisher,
)

T0 = "2026-03-29T06:00:10+00:00"
T1 = "2026-03-29T06:00:20+00:00"


def _interval(date: str, driver_number: int) -> Interval:
    return Interval(
        date=date,
        driver_number=driver_number,
        gap_to_leader=1.2,
        interval=0.4,
        meeting_key=1,
        session_key=2,
    )


def _lap(date_start: str, driver_number: int) -> Lap:
    return Lap(
        date_start=date_start,
        driver_number=driver_number,
        duration_sector_1=30.0,
        duration_sector_2=40.0,
        duration_sector_3=25.0,
        i1_speed=280,
        i2_speed=290,
        is_pit_out_lap=False,
        lap_duration=95.0,
        lap_number=3,
        meeting_key=1,
        segments_sector_1=[1],
        segments_sector_2=[2],
        segments_sector_3=[3],
        session_key=2,
        st_speed=300,
    )


def _position(date: str, driver_number: int, position: int) -> Position:
    return Position(
        date=date,
        driver_number=driver_number,
        meeting_key=1,
        position=position,
        session_key=2,
    )


def _overtake(date: str, driver_number: int, position: int) -> Overtake:
    return Overtake(
        date=date,
        meeting_key=1,
        overtaken_driver_number=63,
        overtaking_driver_number=driver_number,
        position=position,
        session_key=2,
    )


def test_interval_lookup_groups_rows_by_date() -> None:
    """Group interval rows under their date and keep input order."""
    first = _interval(T0, driver_number=1)
    later = _interval(T1, driver_number=81)
    second = _interval(T0, driver_number=44)
    publisher = IntervalPublisher([first, later, second], MqttClient())
    assert publisher._lookup == {
        T0: [first, second],
        T1: [later],
    }


def test_interval_lookup_is_empty_without_rows() -> None:
    """Return no timestamps when there are no interval rows."""
    publisher = IntervalPublisher([], MqttClient())
    assert publisher._lookup == {}


def test_lap_lookup_groups_rows_by_date_start() -> None:
    """Group lap snapshots under date_start and keep input order."""
    first = _lap(T0, driver_number=1)
    later = _lap(T1, driver_number=81)
    second = _lap(T0, driver_number=44)
    publisher = LapPublisher([first, later, second], MqttClient())
    assert publisher._lookup == {
        T0: [first, second],
        T1: [later],
    }


def test_lap_lookup_is_empty_without_rows() -> None:
    """Return no timestamps when there are no lap rows."""
    publisher = LapPublisher([], MqttClient())
    assert publisher._lookup == {}


def test_position_lookup_groups_rows_by_date() -> None:
    """Group position changes under their date and keep input order."""
    first = _position(T0, driver_number=1, position=1)
    later = _position(T1, driver_number=81, position=3)
    second = _position(T0, driver_number=44, position=2)
    publisher = PositionPublisher([first, later, second], MqttClient())
    assert publisher._lookup == {
        T0: [first, second],
        T1: [later],
    }


def test_position_lookup_is_empty_without_rows() -> None:
    """Return no timestamps when there are no position rows."""
    publisher = PositionPublisher([], MqttClient())
    assert publisher._lookup == {}


def _race_control(date: str, flag: str) -> RaceControl:
    return RaceControl(
        category="Flag",
        date=date,
        driver_number=None,
        flag=flag,
        lap_number=3,
        meeting_key=1,
        message="",
        qualifying_phase=None,
        scope="Track",
        sector=None,
        session_key=2,
    )


def test_race_control_lookup_groups_rows_by_date() -> None:
    """Group race-control messages under their date and keep input order."""
    first = _race_control(T0, "YELLOW")
    later = _race_control(T1, "GREEN")
    second = _race_control(T0, "RED")
    publisher = RaceControlPublisher([first, later, second], MqttClient())
    assert publisher._lookup == {
        T0: [first, second],
        T1: [later],
    }


def test_race_control_lookup_is_empty_without_rows() -> None:
    """Return no timestamps when there are no race-control rows."""
    publisher = RaceControlPublisher([], MqttClient())
    assert publisher._lookup == {}


def test_overtake_lookup_groups_rows_by_date() -> None:
    """Group overtakes under their date and keep input order."""
    first = _overtake(T0, driver_number=1, position=1)
    later = _overtake(T1, driver_number=81, position=3)
    second = _overtake(T0, driver_number=44, position=2)
    publisher = OvertakePublisher([first, later, second], MqttClient())
    assert publisher._lookup == {
        T0: [first, second],
        T1: [later],
    }


def test_overtake_lookup_is_empty_without_rows() -> None:
    """Return no timestamps when there are no overtake rows."""
    publisher = OvertakePublisher([], MqttClient())
    assert publisher._lookup == {}


def _pit(date: str, driver_number: int) -> Pit:
    return Pit(
        date=date,
        driver_number=driver_number,
        lane_duration=21.4,
        lap_number=3,
        meeting_key=1,
        pit_duration=24.1,
        session_key=2,
        stop_duration=2.3,
    )


def _stint(driver_number: int, compound: str = "SOFT") -> Stint:
    return Stint(
        compound=compound,
        driver_number=driver_number,
        lap_end=3,
        lap_start=1,
        meeting_key=1,
        session_key=2,
        stint_number=2,
        tyre_age_at_start=6,
    )


def test_pit_lookup_groups_rows_by_date() -> None:
    """Group pit stops under their date and keep input order."""
    first = _pit(T0, driver_number=1)
    later = _pit(T1, driver_number=81)
    second = _pit(T0, driver_number=44)
    publisher = PitPublisher([first, later, second], MqttClient())
    assert publisher._lookup == {
        T0: [first, second],
        T1: [later],
    }


def test_pit_lookup_is_empty_without_rows() -> None:
    """Return no timestamps when there are no pit rows."""
    publisher = PitPublisher([], MqttClient())
    assert publisher._lookup == {}


def test_stint_lookup_groups_rows_by_the_matching_lap_completion() -> None:
    """Key each snapshot by the completion time of that driver and lap."""
    first_lap = _lap(T0, driver_number=1)
    second_lap = _lap(T0, driver_number=44)
    later_lap = _lap(T1, driver_number=81)
    first = _stint(1)
    later = _stint(81, compound="HARD")
    second = _stint(44, compound="MEDIUM")
    missing = _stint(99)
    publisher = StintPublisher(
        [first, later, second, missing],
        [first_lap, later_lap, second_lap],
        MqttClient(),
    )
    assert publisher._lookup == {
        T0: [first, second],
        T1: [later],
    }


def test_stint_lookup_is_empty_without_rows() -> None:
    """Return no timestamps when there are no stint rows."""
    publisher = StintPublisher([], [], MqttClient())
    assert publisher._lookup == {}
