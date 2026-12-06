"""Tests for applying live topics onto the driver grid."""

import asyncio
import json
from dataclasses import asdict

from src.driver_lap import LapOvertake, LapPit, LapStint
from src.historical.interval import Interval
from src.historical.lap import Lap
from src.historical.overtake import Overtake
from src.historical.pit import Pit
from src.historical.position import Position
from src.initial_state import LiveGrid
from src.subscriber import Subscriber


def _grid() -> dict[int, LiveGrid]:
    return {
        1: LiveGrid(
            driver_number=1,
            driver_name="Max Verstappen",
            position=2,
            interval=0.4,
            lap=3,
        ),
        44: LiveGrid(
            driver_number=44,
            driver_name="Lewis Hamilton",
            position=1,
            interval=0.0,
            lap=3,
        ),
    }


def _subscriber(grid: dict[int, LiveGrid]) -> Subscriber:
    return Subscriber(
        "127.0.0.1",
        1883,
        ["interval", "lap", "position", "overtake", "pit", "stint"],
        grid,
    )


def _lap(driver_number: int, lap_number: int) -> Lap:
    return Lap(
        date_start="2026-03-29T05:15:00+00:00",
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


def test_each_topic_updates_only_its_field_for_that_driver() -> None:
    """Join interval, lap, and position messages by driver number."""
    grid = _grid()
    subscriber = _subscriber(grid)
    subscriber._update_live_grid(
        "interval",
        json.dumps(
            asdict(
                Interval(
                    date="2026-03-29T05:15:00+00:00",
                    driver_number=1,
                    gap_to_leader=1.2,
                    interval=1.2,
                    meeting_key=1,
                    session_key=2,
                )
            )
        ).encode(),
    )
    subscriber._update_live_grid("lap", json.dumps(asdict(_lap(1, 5))).encode())
    subscriber._update_live_grid(
        "position",
        json.dumps(
            asdict(
                Position(
                    date="2026-03-29T05:15:00+00:00",
                    driver_number=44,
                    meeting_key=1,
                    position=3,
                    session_key=2,
                )
            )
        ).encode(),
    )
    assert grid[1] == LiveGrid(
        driver_number=1,
        driver_name="Max Verstappen",
        position=2,
        interval=1.2,
        lap=5,
    )
    assert grid[44] == LiveGrid(
        driver_number=44,
        driver_name="Lewis Hamilton",
        position=3,
        interval=0.0,
        lap=3,
    )


def test_a_position_change_is_kept_on_the_open_lap() -> None:
    """Put the new place on the lap being run, and on the row queued when it finishes."""
    grid = _grid()
    subscriber = _subscriber(grid)
    subscriber._update_live_grid("lap", json.dumps(asdict(_lap(1, 5))).encode())
    open_lap = subscriber._lap_log.get(1, 5)
    assert open_lap is not None
    assert open_lap.position == 2
    subscriber._update_live_grid(
        "position",
        json.dumps(
            asdict(
                Position(
                    date="2026-03-29T05:15:01+00:00",
                    driver_number=1,
                    meeting_key=1,
                    position=1,
                    session_key=2,
                )
            )
        ).encode(),
    )
    assert open_lap.position == 1
    assert grid[1].position == 1
    finished = _lap(1, 5)
    finished.lap_duration = 100.0
    subscriber._update_live_grid("lap", json.dumps(asdict(finished)).encode())
    queued = subscriber.finished_laps.get_nowait()
    assert queued.position == 1


def test_a_finished_lap_is_queued_and_a_sector_snapshot_is_not() -> None:
    """Record every lap snapshot, and hand only the finished lap to the batch queue."""
    grid = _grid()
    subscriber = _subscriber(grid)
    subscriber._update_live_grid("lap", json.dumps(asdict(_lap(1, 5))).encode())
    assert subscriber.finished_laps.empty()
    open_lap = subscriber._lap_log.get(1, 5)
    assert open_lap is not None
    assert open_lap.lap_time is None

    finished = _lap(1, 5)
    finished.duration_sector_1 = 30.0
    finished.duration_sector_2 = 40.0
    finished.duration_sector_3 = 25.0
    finished.lap_duration = 100.0
    subscriber._update_live_grid("lap", json.dumps(asdict(finished)).encode())
    queued = subscriber.finished_laps.get_nowait()
    assert queued.driver_number == 1
    assert queued.lap_number == 5
    assert queued.sector_1 == 30.0
    assert queued.lap_time == 100.0
    assert subscriber.finished_laps.empty()
    assert grid[1].lap == 5

    subscriber._update_live_grid("lap", json.dumps(asdict(finished)).encode())
    assert subscriber.finished_laps.empty()


def test_an_overtake_stays_on_the_lap_and_leaves_the_grid_unchanged() -> None:
    """Attach a pass to the open lap without writing the timing tower or queueing it."""
    grid = _grid()
    subscriber = _subscriber(grid)
    subscriber._update_live_grid("lap", json.dumps(asdict(_lap(1, 5))).encode())
    before = grid[1]
    subscriber._update_live_grid(
        "overtake",
        json.dumps(
            asdict(
                Overtake(
                    date="2026-03-29T05:15:01+00:00",
                    meeting_key=1,
                    overtaken_driver_number=63,
                    overtaking_driver_number=1,
                    position=2,
                    session_key=2,
                )
            )
        ).encode(),
    )
    assert subscriber.finished_laps.empty()
    assert grid[1] is before
    assert grid[1] == LiveGrid(
        driver_number=1,
        driver_name="Max Verstappen",
        position=2,
        interval=0.4,
        lap=5,
    )
    finished = _lap(1, 5)
    finished.duration_sector_1 = 30.0
    finished.duration_sector_2 = 40.0
    finished.duration_sector_3 = 25.0
    finished.lap_duration = 100.0
    subscriber._update_live_grid("lap", json.dumps(asdict(finished)).encode())
    queued = subscriber.finished_laps.get_nowait()
    assert queued.overtakes == [LapOvertake(overtaken_driver_number=63, position=2)]
    assert grid[1].position == 2
    assert grid[1].interval == 0.4


def test_a_pit_and_stint_stay_on_the_lap_and_leave_the_grid_unchanged() -> None:
    """Attach a stop and tyre to the open lap without writing the tower or queueing it."""
    grid = _grid()
    subscriber = _subscriber(grid)
    subscriber._update_live_grid("lap", json.dumps(asdict(_lap(1, 5))).encode())
    before = grid[1]
    subscriber._update_live_grid(
        "pit",
        json.dumps(
            asdict(
                Pit(
                    date="2026-03-29T05:15:01+00:00",
                    driver_number=1,
                    lane_duration=21.4,
                    lap_number=4,
                    meeting_key=1,
                    pit_duration=24.1,
                    session_key=2,
                    stop_duration=2.3,
                )
            )
        ).encode(),
    )
    stint = {
        "compound": "SOFT",
        "driver_number": 1,
        "lap_end": 5,
        "lap_start": 1,
        "meeting_key": 1,
        "session_key": 2,
        "stint_number": 2,
        "tyre_age_at_start": 6,
        "date": "2026-03-29T05:15:02+00:00",
    }
    subscriber._update_live_grid("stint", json.dumps(stint).encode())
    assert subscriber.finished_laps.empty()
    assert grid[1] is before
    assert grid[1] == LiveGrid(
        driver_number=1,
        driver_name="Max Verstappen",
        position=2,
        interval=0.4,
        lap=5,
    )
    finished = _lap(1, 5)
    finished.duration_sector_1 = 30.0
    finished.duration_sector_2 = 40.0
    finished.duration_sector_3 = 25.0
    finished.lap_duration = 100.0
    subscriber._update_live_grid("lap", json.dumps(asdict(finished)).encode())
    queued = subscriber.finished_laps.get_nowait()
    assert queued.driver_name == "Max Verstappen"
    assert queued.pit == LapPit(lane_duration=21.4, pit_duration=24.1, stop_duration=2.3)
    assert queued.stint == LapStint(compound="SOFT", stint_number=2, tyre_age=10)
    assert grid[1].position == 2
    assert grid[1].interval == 0.4


def test_unknown_driver_leaves_the_grid_unchanged() -> None:
    """A driver who is not already on the grid is not added."""
    grid = _grid()
    subscriber = _subscriber(grid)
    subscriber._update_live_grid(
        "position",
        json.dumps(
            asdict(
                Position(
                    date="2026-03-29T05:15:00+00:00",
                    driver_number=63,
                    meeting_key=1,
                    position=4,
                    session_key=2,
                )
            )
        ).encode(),
    )
    assert list(grid) == [1, 44]


def test_missing_interval_does_not_clear_the_current_gap() -> None:
    """A null gap leaves the driver's last numeric interval in place."""
    grid = _grid()
    subscriber = _subscriber(grid)
    payload = {
        "date": "2026-03-29T05:15:00+00:00",
        "driver_number": 1,
        "gap_to_leader": None,
        "interval": None,
        "meeting_key": 1,
        "session_key": 2,
    }
    subscriber._update_live_grid("interval", json.dumps(payload).encode())
    assert grid[1].interval == 0.4


def test_format_live_grid_shows_the_leaders_lap_and_gaps_behind() -> None:
    """Read like the timing tower: one lap from position 1, gaps for the rest."""
    grid = _grid()
    grid[1].lap = 9
    grid[1].interval = 0.8
    tower = _subscriber(grid)._format_live_grid(grid, "2026-03-29T05:14:04+00:00")
    assert tower == {
        "at": "2026-03-29T05:14:04+00:00",
        "lap": 3,
        "rows": [
            {
                "position": 1,
                "driver_number": 44,
                "driver_name": "Lewis Hamilton",
                "interval": None,
            },
            {
                "position": 2,
                "driver_number": 1,
                "driver_name": "Max Verstappen",
                "interval": 0.8,
            },
        ],
    }


async def _read_snapshot_then_later_publish(
    grid: dict[int, LiveGrid],
    subscriber: Subscriber,
) -> None:
    subscriber.publish_grid_snapshot("2026-03-29T06:00:00+00:00")
    stream = subscriber.events()
    first = await anext(stream)
    grid[1].interval = 1.5
    subscriber._publish_latest_live_grid("2026-03-29T06:12:04+00:00")
    second = await anext(stream)
    await stream.aclose()
    assert subscriber._clients == []
    assert first == {
        "at": "2026-03-29T06:00:00+00:00",
        "lap": 3,
        "rows": [
            {
                "position": 1,
                "driver_number": 44,
                "driver_name": "Lewis Hamilton",
                "interval": None,
            },
            {
                "position": 2,
                "driver_number": 1,
                "driver_name": "Max Verstappen",
                "interval": 0.4,
            },
        ],
    }
    assert second == {
        "at": "2026-03-29T06:12:04+00:00",
        "lap": 3,
        "rows": [
            {
                "position": 1,
                "driver_number": 44,
                "driver_name": "Lewis Hamilton",
                "interval": None,
            },
            {
                "position": 2,
                "driver_number": 1,
                "driver_name": "Max Verstappen",
                "interval": 1.5,
            },
        ],
    }


def test_events_yields_the_snapshot_then_later_publishes() -> None:
    """A connected client gets the current tower, then each later update."""
    grid = _grid()
    asyncio.run(_read_snapshot_then_later_publish(grid, _subscriber(grid)))
