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

    def _use_utc_on_missing_timezone(self, date: datetime) -> datetime:
        return date if date.tzinfo is not None else date.replace(tzinfo=UTC)

    def _collect_timestamps_str_from_payload(self) -> set[str]:
        """Gather one ISO stamp per distinct publish time across the payload.

        Intervals, overtakes, pits, and positions contribute `date`. Laps
        contribute `date_start`. A time shared by several feeds is listed once.
        Stints publish on the lap that completes them, so they add no stamp.
        """
        timestamps = {row.date for row in self._payload.intervals}
        timestamps.update(row.date for row in self._payload.overtakes)
        timestamps.update(row.date for row in self._payload.pits)
        timestamps.update(row.date_start for row in self._payload.laps)
        timestamps.update(row.date for row in self._payload.positions)
        return timestamps

    def _generate_datetime_for_each_timestamps_str(
        self,
        start: datetime,
        collected_timestamps: set[str],
    ) -> list[tuple[datetime, str]]:
        """Pair each collected stamp with a UTC datetime after `start`.

        Naive stamps are read as UTC, and the original string is kept so
        publishers can look the row up. Rows at `start` are already in the
        initial grid, so they are left out. The list is earliest first.
        """
        utc_handled_start = self._use_utc_on_missing_timezone(start)
        datetime_str_pair: list[tuple[datetime, str]] = []
        for timestamp in collected_timestamps:
            when = datetime.fromisoformat(timestamp)
            if when.tzinfo is None:
                when = when.replace(tzinfo=UTC)
            if when <= utc_handled_start:
                continue
            datetime_str_pair.append((when, timestamp))
        datetime_str_pair.sort(key=lambda item: item[0])
        return datetime_str_pair

    def _publish_all_filtered_by_timestamps(self, iso_date: str) -> None:
        self._interval_publisher.publish(iso_date)
        self._overtake_publisher.publish(iso_date)
        self._pit_publisher.publish(iso_date)
        self._stint_publisher.publish(iso_date)
        self._position_publisher.publish(iso_date)
        self._lap_publisher.publish(iso_date)

    def _loop_publish_by_timestamps_schedule(
        self,
        start: datetime,
        datetime_str_timestamps_pair: list[tuple[datetime, str]],
        speed: float = 1,
    ) -> None:
        """Wait out each stamp on the race clock, then publish every feed for it.

        The wait is the race gap from `start` divided by `speed`. A stamp
        that is already due is published without sleeping.
        """
        origin = self._use_utc_on_missing_timezone(start)
        wall_origin = time.perf_counter()
        for when, stamp in datetime_str_timestamps_pair:
            race_elapsed = (when - origin).total_seconds() / speed
            remaining = race_elapsed - (time.perf_counter() - wall_origin)
            if remaining > 0:
                time.sleep(remaining)
            self._publish_all_filtered_by_timestamps(stamp)

    def _run_clock(self, start: datetime, speed: float = 1) -> None:
        """Replay messages after `start` at `speed` times race time.

        A speed of 1 keeps the wall clock in step with the race. A speed of 2
        publishes twice as fast.
        """
        if speed <= 0:
            raise ValueError("speed must be greater than 0")
        collected_timestamps = self._collect_timestamps_str_from_payload()
        datetime_str_timestamps_pair = self._generate_datetime_for_each_timestamps_str(
            start,
            collected_timestamps,
        )
        print(f"Publisher started at {speed:g}x..")
        self._loop_publish_by_timestamps_schedule(start, datetime_str_timestamps_pair, speed)

    def _connect_to_mqtt_broker(self, start: datetime, speed: float) -> None:
        """Connect, replay, and disconnect."""
        self._mqtt.connect()
        try:
            self._run_clock(start, speed)
        finally:
            self._mqtt.disconnect()

    def run(self, start: datetime, speed: float = 1) -> None:
        """Replay messages after `start` until interrupted."""
        try:
            self._connect_to_mqtt_broker(start, speed)
        except KeyboardInterrupt:
            return
