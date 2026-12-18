"""Umbrella for live session snapshots updated from MQTT messages."""

from datetime import UTC, datetime
from typing import Any

from src.historical.interval import Interval, IntervalData
from src.historical.lap import Lap, LapData
from src.historical.position import Position, PositionData
from src.historical.race_control import RaceControl, RaceControlData
from src.race_state.driver_registry import DriverRegistry
from src.race_state.lap_pace import LapPace
from src.race_state.session_clock import SessionClock
from src.reference.driver import DriverData

_INTERVAL_TOPIC = "interval"
_LAP_TOPIC = "lap"
_POSITION_TOPIC = "position"
_RACE_CONTROL_TOPIC = "race_control"


class RaceState:
    """Hold the driver registry, session clock, and lap pace, and fold in live messages."""

    def __init__(self, drivers: DriverRegistry, clock: SessionClock, pace: LapPace) -> None:
        self.drivers = drivers
        self.clock = clock
        self.pace = pace

    @classmethod
    def create(cls, session_key: int, start: datetime) -> RaceState:
        """Seed the registry, clock, and lap pace from rows at or before ``start``."""
        start = start if start.tzinfo is not None else start.replace(tzinfo=UTC)
        drivers = DriverData(session_key).construct_drivers_from_api()
        positions = PositionData(session_key).construct_positions_from_api()
        intervals = IntervalData(session_key).construct_intervals_from_api()
        laps = LapData(session_key).construct_laps_from_api()
        race_controls = RaceControlData(session_key).construct_race_controls_from_api()
        registry = DriverRegistry.from_history(drivers, positions, intervals, start)
        clock = SessionClock.from_history(laps, race_controls, start, registry)
        pace = LapPace.from_history(laps, positions, clock, start)
        return cls(registry, clock, pace)

    def apply(self, topic: str, message: dict[str, Any]) -> None:
        """Forward a live message to the registry, the session clock, or the lap pace."""
        if topic == _POSITION_TOPIC:
            position = Position(**message)
            self.drivers.apply_position(position)
            self.pace.apply_position(position)
            return
        if topic == _INTERVAL_TOPIC:
            self.drivers.apply_interval(Interval(**message))
            return
        if topic == _LAP_TOPIC:
            lap = Lap(**message)
            self.clock.apply_lap(lap, self.drivers)
            self.pace.apply_lap(lap, self.clock)
            return
        if topic == _RACE_CONTROL_TOPIC:
            self.clock.apply_race_control(RaceControl(**message))
