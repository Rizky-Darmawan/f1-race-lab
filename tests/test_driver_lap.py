"""Tests for folding live lap snapshots into one row per driver and lap."""

from dataclasses import replace

from src.driver_lap import DriverLapLog
from src.historical.lap import Lap, _LapExploder

START = "2026-03-29T06:00:00+00:00"


def _finished_lap(driver_number: int = 1, lap_number: int = 3) -> Lap:
    return Lap(
        date_start=START,
        driver_number=driver_number,
        duration_sector_1=30.0,
        duration_sector_2=40.0,
        duration_sector_3=25.0,
        i1_speed=280,
        i2_speed=290,
        is_pit_out_lap=False,
        lap_duration=100.0,
        lap_number=lap_number,
        meeting_key=1,
        segments_sector_1=[1],
        segments_sector_2=[2],
        segments_sector_3=[3],
        session_key=2,
        st_speed=300,
    )


def test_sector_snapshots_fill_one_row_and_the_finish_returns_it() -> None:
    """Create one row and fill each sector as the four live snapshots arrive."""
    log = DriverLapLog()
    lap_start, sector_2, sector_3, lap_end = _LapExploder().explode(_finished_lap())

    assert log.apply(lap_start) is None
    started = log.get(1, 3)
    assert started is not None
    assert started.sector_1 is None
    assert started.sector_2 is None
    assert started.sector_3 is None
    assert started.lap_time is None

    assert log.apply(sector_2) is None
    after_sector_1 = log.get(1, 3)
    assert after_sector_1 is not None
    assert after_sector_1.sector_1 == 30.0
    assert after_sector_1.sector_2 is None

    assert log.apply(sector_3) is None
    after_sector_2 = log.get(1, 3)
    assert after_sector_2 is not None
    assert after_sector_2.sector_1 == 30.0
    assert after_sector_2.sector_2 == 40.0
    assert after_sector_2.lap_time is None

    finished = log.apply(lap_end)
    assert finished is log.get(1, 3)
    assert finished is not None
    assert finished.sector_3 == 25.0
    assert finished.lap_time == 100.0
    assert finished.is_pit_out_lap is False


def test_a_second_driver_keeps_a_separate_row() -> None:
    """Leave the first driver's finished lap unchanged when another car finishes."""
    log = DriverLapLog()
    for snapshot in _LapExploder().explode(_finished_lap()):
        log.apply(snapshot)

    other = log.apply(_LapExploder().explode(_finished_lap(driver_number=44))[-1])
    assert other is not None
    assert other.driver_number == 44
    assert other.lap_time == 100.0
    first = log.get(1, 3)
    assert first is not None
    assert first.lap_time == 100.0
    assert first.sector_1 == 30.0


def test_a_finished_lap_is_not_returned_again() -> None:
    """Return the row once, when the lap-complete snapshot first arrives."""
    log = DriverLapLog()
    snapshots = _LapExploder().explode(replace(_finished_lap(), is_pit_out_lap=True))
    assert log.apply(snapshots[-1]) is not None
    assert log.apply(snapshots[-1]) is None
    stored = log.get(1, 3)
    assert stored is not None
    assert stored.is_pit_out_lap is True
    assert stored.lap_time == 100.0


def test_pit_out_flag_is_kept_from_the_first_snapshot() -> None:
    """Remember an out-lap so a later pace average can skip it."""
    log = DriverLapLog()
    start = replace(
        _finished_lap(),
        duration_sector_1=None,
        duration_sector_2=None,
        duration_sector_3=None,
        lap_duration=None,
        is_pit_out_lap=True,
    )
    assert log.apply(start) is None
    stored = log.get(1, 3)
    assert stored is not None
    assert stored.is_pit_out_lap is True
