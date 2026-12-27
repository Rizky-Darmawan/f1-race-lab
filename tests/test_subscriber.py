"""Tests for applying live topics onto race state and the timing tower."""

import asyncio
import json
from dataclasses import asdict

from src.historical.interval import Interval
from src.historical.lap import Lap
from src.historical.overtake import Overtake
from src.historical.pit import Pit
from src.historical.position import Position
from src.historical.race_control import RaceControl
from src.message_store import TABLES, MessageStore
from src.race_state.driver_registry import DriverRegistry, DriverRow
from src.race_state.lap_pace import LapPace
from src.race_state.penalty_ledger import PenaltyLedger
from src.race_state.pit_state import PitState
from src.race_state.race_control_state import RaceControlState
from src.race_state.race_state import RaceState
from src.race_state.session_clock import SessionClock
from src.race_state.tyre_state import ActiveTyre, TyreState
from src.subscriber import Subscriber


def _race_state() -> RaceState:
    return RaceState(
        DriverRegistry(
            {
                1: DriverRow(1, "VER", "Max Verstappen", "Red Bull Racing", 2, 0.4),
                44: DriverRow(44, "HAM", "Lewis Hamilton", "Ferrari", 1, 0.0),
            }
        ),
        SessionClock(total_laps=57, current_lap=3),
        LapPace(),
        TyreState(),
        PitState(),
        PenaltyLedger(),
        RaceControlState(),
    )


def _subscriber(
    store: MessageStore | None = None,
    race_state: RaceState | None = None,
) -> Subscriber:
    return Subscriber(
        "127.0.0.1",
        1883,
        ["interval", "lap", "position", "overtake", "pit", "stint", "race_control"],
        MessageStore() if store is None else store,
        _race_state() if race_state is None else race_state,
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
    """Join interval, lap, and position messages onto race state by driver number."""
    state = _race_state()
    subscriber = _subscriber(race_state=state)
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
    assert state.drivers[1].interval == 1.2
    assert state.drivers[1].position == 2
    assert state.drivers[1].full_name == "Max Verstappen"
    assert state.clock.current_lap == 3
    assert state.drivers[44].position == 3
    assert state.drivers[44].interval == 0.0
    assert state.drivers[44].full_name == "Lewis Hamilton"


def _stored(store: MessageStore) -> list[tuple[str, dict[str, object]]]:
    asyncio.run(store.flush())
    connection = store.connect()
    try:
        stored = []
        for table in TABLES:
            cursor = connection.execute(f"SELECT * FROM {table} ORDER BY id")
            names = [column[0] for column in cursor.description]
            for values in cursor.fetchall():
                columns = dict(zip(names, values, strict=True))
                del columns["id"]
                stored.append((table, columns))
        return stored
    finally:
        connection.close()


def test_each_stored_topic_keeps_the_full_message() -> None:
    """Write the exact payload for lap, position, overtake, pit, and stint."""
    store = MessageStore()
    subscriber = _subscriber(store)
    lap = json.dumps(asdict(_lap(1, 5))).encode()
    position = json.dumps(
        asdict(
            Position(
                date="2026-03-29T05:15:01+00:00",
                driver_number=1,
                meeting_key=1,
                position=1,
                session_key=2,
            )
        )
    ).encode()
    overtake = json.dumps(
        asdict(
            Overtake(
                date="2026-03-29T05:15:02+00:00",
                meeting_key=1,
                overtaken_driver_number=63,
                overtaking_driver_number=1,
                position=2,
                session_key=2,
            )
        )
    ).encode()
    pit = json.dumps(
        asdict(
            Pit(
                date="2026-03-29T05:15:03+00:00",
                driver_number=1,
                lane_duration=21.4,
                lap_number=4,
                meeting_key=1,
                pit_duration=24.1,
                session_key=2,
                stop_duration=2.3,
            )
        )
    ).encode()
    stint = json.dumps(
        {
            "compound": "SOFT",
            "driver_number": 1,
            "lap_end": 5,
            "lap_start": 1,
            "meeting_key": 1,
            "session_key": 2,
            "stint_number": 2,
            "tyre_age_at_start": 6,
            "date": "2026-03-29T05:15:04+00:00",
        }
    ).encode()
    for topic, raw in [
        ("lap", lap),
        ("position", position),
        ("overtake", overtake),
        ("pit", pit),
        ("stint", stint),
    ]:
        subscriber._update_live_grid(topic, raw)
    stored = _stored(store)
    assert [table for table, _ in stored] == ["lap", "position", "overtake", "pit", "stint"]
    expected = [json.loads(raw) for raw in (lap, position, overtake, pit, stint)]
    for (_, columns), message in zip(stored, expected, strict=True):
        assert columns == {
            key: json.dumps(message[key])
            if isinstance(message.get(key), list)
            else message.get(key)
            for key in columns
        }


def test_every_lap_snapshot_is_stored_and_interval_is_not() -> None:
    """Store each lap message as it arrives, and skip interval messages."""
    state = _race_state()
    store = MessageStore()
    subscriber = _subscriber(store, state)
    subscriber._update_live_grid("lap", json.dumps(asdict(_lap(1, 5))).encode())
    finished = _lap(1, 5)
    finished.lap_duration = 100.0
    subscriber._update_live_grid("lap", json.dumps(asdict(finished)).encode())
    interval = {
        "date": "2026-03-29T05:15:00+00:00",
        "driver_number": 1,
        "gap_to_leader": 1.2,
        "interval": 1.2,
        "meeting_key": 1,
        "session_key": 2,
    }
    subscriber._update_live_grid("interval", json.dumps(interval).encode())
    stored = _stored(store)
    assert [table for table, _ in stored] == ["lap", "lap"]
    assert stored[0][1]["lap_duration"] is None
    assert stored[1][1]["lap_duration"] == 100.0
    assert state.drivers[1].interval == 1.2
    assert state.clock.current_lap == 3


def test_a_position_message_updates_race_state_and_is_stored() -> None:
    """Write the tower and the database from the same message."""
    state = _race_state()
    store = MessageStore()
    subscriber = _subscriber(store, state)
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
    assert state.drivers[1].position == 1
    assert [(table, row["position"]) for table, row in _stored(store)] == [("position", 1)]


def test_format_live_grid_shows_the_leaders_lap_and_gaps_behind() -> None:
    """Read like the timing tower: one lap from position 1, gaps for the rest."""
    state = _race_state()
    state.drivers[1].interval = 0.8
    tower = _subscriber(race_state=state)._format_live_grid("2026-03-29T05:14:04+00:00")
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


def test_format_live_grid_is_empty_without_drivers() -> None:
    """An empty registry publishes no lap and no rows."""
    state = RaceState(
        DriverRegistry({}),
        SessionClock(total_laps=57, current_lap=4),
        LapPace(),
        TyreState(),
        PitState(),
        PenaltyLedger(),
        RaceControlState(),
    )
    tower = _subscriber(race_state=state)._format_live_grid("2026-03-29T05:14:04+00:00")
    assert tower == {"at": "2026-03-29T05:14:04+00:00", "lap": None, "rows": []}


async def _read_snapshot_then_later_publish(
    state: RaceState,
    subscriber: Subscriber,
) -> None:
    subscriber.publish_grid_snapshot("2026-03-29T06:00:00+00:00")
    stream = subscriber.events()
    first = await anext(stream)
    state.drivers[1].interval = 1.5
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
    state = _race_state()
    asyncio.run(_read_snapshot_then_later_publish(state, _subscriber(race_state=state)))


def _race_control(flag: str = "YELLOW", message: str = "") -> RaceControl:
    return RaceControl(
        category="Flag",
        date="2026-03-29T05:15:00+00:00",
        driver_number=None,
        flag=flag,
        lap_number=4,
        meeting_key=1,
        message=message,
        qualifying_phase=None,
        scope="Track",
        sector=None,
        session_key=2,
    )


def test_live_topics_are_forwarded_to_race_state() -> None:
    """Position, interval, and lap messages update RaceState."""
    state = _race_state()
    subscriber = _subscriber(race_state=state)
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
    subscriber._update_live_grid("lap", json.dumps(asdict(_lap(44, 5))).encode())
    subscriber._update_live_grid(
        "position",
        json.dumps(
            asdict(
                Position(
                    date="2026-03-29T05:15:00+00:00",
                    driver_number=1,
                    meeting_key=1,
                    position=1,
                    session_key=2,
                )
            )
        ).encode(),
    )
    assert state.drivers[1].interval == 1.2
    assert state.drivers[1].position == 1
    assert state.clock.current_lap == 5


def test_pit_updates_race_state_and_is_stored() -> None:
    """A pit message folds into pit state and is written to SQLite."""
    store = MessageStore()
    state = _race_state()
    subscriber = _subscriber(store, state)
    subscriber._update_live_grid(
        "pit",
        json.dumps(
            asdict(
                Pit(
                    date="2026-03-29T05:15:03+00:00",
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
    assert state.pits.session_pit_loss_baseline == 24.1
    assert [table for table, _ in _stored(store)] == ["pit"]


def test_stint_updates_race_state_and_is_stored() -> None:
    """A stint message folds into tyre state and is written to SQLite."""
    store = MessageStore()
    state = _race_state()
    subscriber = _subscriber(store, state)
    subscriber._update_live_grid(
        "stint",
        json.dumps(
            {
                "compound": "SOFT",
                "driver_number": 1,
                "lap_end": 5,
                "lap_start": 1,
                "meeting_key": 1,
                "session_key": 2,
                "stint_number": 2,
                "tyre_age_at_start": 6,
                "date": "2026-03-29T05:15:04+00:00",
            }
        ).encode(),
    )
    assert state.tyres.active_stint[1] == ActiveTyre(
        driver_number=1,
        compound="SOFT",
        stint_number=2,
        current_tyre_age=11,
    )
    assert [table for table, _ in _stored(store)] == ["stint"]


def test_race_control_updates_race_state_and_is_not_stored() -> None:
    """A flag message folds into the session clock and is not written to SQLite."""
    store = MessageStore()
    state = _race_state()
    subscriber = _subscriber(store, state)
    subscriber._update_live_grid("race_control", json.dumps(asdict(_race_control())).encode())
    assert state.clock.flag == "YELLOW"
    assert _stored(store) == []


def test_race_control_does_not_emit_a_timing_event() -> None:
    """A race-control message does not replace the latest timing-tower snapshot."""
    state = _race_state()
    subscriber = _subscriber(race_state=state)
    subscriber.publish_grid_snapshot("2026-03-29T06:00:00+00:00")
    latest = subscriber._latest_formatted_live_grid
    subscriber._on_message("race_control", json.dumps(asdict(_race_control())).encode())
    assert subscriber._latest_formatted_live_grid is latest
    assert state.clock.flag == "YELLOW"
