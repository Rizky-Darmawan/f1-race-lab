"""Replay historical race messages from a given start at a chosen speed."""

import time
from dataclasses import dataclass
from datetime import UTC, datetime

from src.historical.interval import Interval
from src.historical.lap import Lap
from src.historical.overtake import Overtake
from src.historical.pit import Pit
from src.historical.position import Position
from src.historical.stint import Stint
from src.simulation.mqtt_client import MqttClient
from src.simulation.publisher import (
    IntervalPublisher,
    LapPublisher,
    OvertakePublisher,
    PitPublisher,
    PositionPublisher,
    StintPublisher,
)


@dataclass(frozen=True)
class HistoricalPayload:
    """Interval, lap, position, overtake, pit, and stint rows loaded for one replay."""

    intervals: list[Interval]
    laps: list[Lap]
    positions: list[Position]
    overtakes: list[Overtake]
    pits: list[Pit]
    stints: list[Stint]


class LiveSimulation:
    """Publish race messages when their original timestamp comes due."""

    def __init__(self, payload: HistoricalPayload, mqtt: MqttClient) -> None:
        self._payload = payload
        self._mqtt = mqtt
        self._interval_publisher = IntervalPublisher(payload.intervals, mqtt)
        self._overtake_publisher = OvertakePublisher(payload.overtakes, mqtt)
        self._pit_publisher = PitPublisher(payload.pits, mqtt)
        self._stint_publisher = StintPublisher(payload.stints, payload.laps, mqtt)
        self._lap_publisher = LapPublisher(payload.laps, mqtt)
        self._position_publisher = PositionPublisher(payload.positions, mqtt)

    def _schedule(self, start: datetime) -> list[tuple[datetime, str]]:
        """Return timestamps after `start`, earliest first.

        A time shared by several feeds is listed once. Rows at `start` are
        already in the initial grid, so they are left out.
        """
        stamps = {row.date for row in self._payload.intervals}
        stamps.update(row.date for row in self._payload.overtakes)
        stamps.update(row.date for row in self._payload.pits)
        stamps.update(row.date_start for row in self._payload.laps)
        stamps.update(row.date for row in self._payload.positions)
        upcoming: list[tuple[datetime, str]] = []
        for stamp in stamps:
            when = datetime.fromisoformat(stamp)
            if when.tzinfo is None:
                when = when.replace(tzinfo=UTC)
            if when <= start:
                continue
            upcoming.append((when, stamp))
        upcoming.sort(key=lambda item: item[0])
        return upcoming

    def _publish_all(self, iso_date: str) -> None:
        self._interval_publisher.publish(iso_date)
        self._overtake_publisher.publish(iso_date)
        self._pit_publisher.publish(iso_date)
        self._stint_publisher.publish(iso_date)
        self._position_publisher.publish(iso_date)
        self._lap_publisher.publish(iso_date)

    def _session(self, start: datetime, speed: float) -> None:
        """Connect, replay, and disconnect."""
        self._mqtt.connect()
        try:
            self.run_clock(start, speed)
        finally:
            self._mqtt.disconnect()

    def run(self, start: datetime, speed: float = 1) -> None:
        """Replay messages after `start` until interrupted."""
        try:
            self._session(start, speed)
        except KeyboardInterrupt:
            return

    def run_clock(self, start: datetime, speed: float = 1) -> None:
        """Replay messages after `start` at `speed` times race time.

        A speed of 1 keeps the wall clock in step with the race. A speed of 2
        publishes twice as fast.
        """
        if speed <= 0:
            raise ValueError("speed must be greater than 0")
        origin = start if start.tzinfo is not None else start.replace(tzinfo=UTC)
        schedule = self._schedule(origin)
        wall_origin = time.perf_counter()
        print(f"Publisher started at {speed:g}x..")
        for when, stamp in schedule:
            race_elapsed = (when - origin).total_seconds() / speed
            remaining = race_elapsed - (time.perf_counter() - wall_origin)
            if remaining > 0:
                time.sleep(remaining)
            self._publish_all(stamp)
