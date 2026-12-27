"""Umbrella for live session snapshots updated from MQTT messages."""

from datetime import UTC, datetime
from typing import Any

from src.historical.interval import Interval, IntervalData
from src.historical.lap import Lap, LapData
from src.historical.pit import Pit, PitData
from src.historical.position import Position, PositionData
from src.historical.race_control import RaceControl, RaceControlData
from src.historical.stint import Stint, StintData
from src.race_state.driver_registry import DriverRegistry
from src.race_state.lap_pace import LapPace
from src.race_state.penalty_ledger import PenaltyLedger
from src.race_state.pit_state import PitState
from src.race_state.race_control_state import RaceControlState
from src.race_state.session_clock import SessionClock
from src.race_state.tyre_state import TyreState
from src.reference.driver import DriverData

_INTERVAL_TOPIC = "interval"
_LAP_TOPIC = "lap"
_PIT_TOPIC = "pit"
_POSITION_TOPIC = "position"
_RACE_CONTROL_TOPIC = "race_control"
_STINT_TOPIC = "stint"


class RaceState:
    """Hold the live session snapshots and fold in MQTT messages."""

    def __init__(
        self,
        drivers: DriverRegistry,
        clock: SessionClock,
        pace: LapPace,
        tyres: TyreState,
        pits: PitState,
        penalties: PenaltyLedger,
        race_control: RaceControlState,
    ) -> None:
        self.drivers = drivers
        self.clock = clock
        self.pace = pace
        self.tyres = tyres
        self.pits = pits
        self.penalties = penalties
        self.race_control = race_control

    @classmethod
    def create(cls, session_key: int, start: datetime) -> RaceState:
        """Seed every snapshot from rows at or before ``start``."""
        start = start if start.tzinfo is not None else start.replace(tzinfo=UTC)
        drivers = DriverData(session_key).construct_drivers_from_api()
        positions = PositionData(session_key).construct_positions_from_api()
        intervals = IntervalData(session_key).construct_intervals_from_api()
        laps = LapData(session_key).construct_laps_from_api()
        race_controls = RaceControlData(session_key).construct_race_controls_from_api()
        stints = StintData(session_key).construct_stints_from_api()
        pit_rows = PitData(session_key).construct_pits_from_api()
        registry = DriverRegistry.from_history(drivers, positions, intervals, start)
        clock = SessionClock.from_history(laps, race_controls, start, registry)
        pace = LapPace.from_history(laps, positions, clock, start)
        tyres = TyreState.from_history(stints, laps, pace, start)
        pit_state = PitState.from_history(pit_rows, laps, pace, clock, registry, start)
        penalties = PenaltyLedger.from_history(race_controls, start)
        race_control = RaceControlState.from_history(race_controls, start)
        return cls(registry, clock, pace, tyres, pit_state, penalties, race_control)

    def apply(self, topic: str, message: dict[str, Any]) -> None:
        """Forward a live message to the snapshot that owns that field."""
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
            self.pits.apply_lap(lap, self.pace, self.clock, self.drivers)
            return
        if topic == _PIT_TOPIC:
            self.pits.apply_pit(Pit(**message), self.pace, self.clock, self.drivers)
            return
        if topic == _RACE_CONTROL_TOPIC:
            race_control = RaceControl(**message)
            self.clock.apply_race_control(race_control)
            self.penalties.apply_race_control(race_control)
            self.race_control.apply_race_control(race_control)
            return
        if topic == _STINT_TOPIC:
            fields = {key: value for key, value in message.items() if key != "date"}
            self.tyres.apply_stint(Stint(**fields), self.pace)
