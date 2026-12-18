"""Replay historical race messages from a given start at a chosen speed."""

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime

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


@dataclass(frozen=True)
class HistoricalPayload:
    """Interval, lap, position, overtake, pit, stint, and race-control rows for one replay."""

    intervals: list[Interval]
    laps: list[Lap]
    positions: list[Position]
    overtakes: list[Overtake]
    pits: list[Pit]
    stints: list[Stint]
    race_controls: list[RaceControl] = field(default_factory=list)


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
        self._race_control_publisher = RaceControlPublisher(payload.race_controls, mqtt)

    def _use_utc_on_missing_timezone(self, date: datetime) -> datetime:
        return date if date.tzinfo is not None else date.replace(tzinfo=UTC)

    def _collect_timestamps_str_from_payload(self) -> set[str]:
        timestamps = {row.date for row in self._payload.intervals}
        timestamps.update(row.date for row in self._payload.overtakes)
        timestamps.update(row.date for row in self._payload.pits)
        timestamps.update(row.date_start for row in self._payload.laps)
        timestamps.update(row.date for row in self._payload.positions)
        timestamps.update(row.date for row in self._payload.race_controls)
        return timestamps

    def _generate_datetime_for_each_timestamps_str(
        self,
        start: datetime,
        collected_timestamps: set[str],
    ) -> list[tuple[datetime, str]]:
        utc_handled_start = self._use_utc_on_missing_timezone(start)
        datetime_str_pair: list[tuple[datetime, str]] = []
        for stamp_str in collected_timestamps:
            stamp_datetime = datetime.fromisoformat(stamp_str)
            if stamp_datetime.tzinfo is None:
                stamp_datetime = stamp_datetime.replace(tzinfo=UTC)
            if stamp_datetime <= utc_handled_start:
                continue
            datetime_str_pair.append((stamp_datetime, stamp_str))
        datetime_str_pair.sort(key=lambda item: item[0])
        return datetime_str_pair

    def _publish_all_filtered_by_timestamps(self, iso_date: str) -> None:
        self._interval_publisher.publish(iso_date)
        self._overtake_publisher.publish(iso_date)
        self._pit_publisher.publish(iso_date)
        self._stint_publisher.publish(iso_date)
        self._position_publisher.publish(iso_date)
        self._race_control_publisher.publish(iso_date)
        self._lap_publisher.publish(iso_date)

    def _loop_publish_by_timestamps_schedule(
        self,
        start: datetime,
        datetime_str_timestamps_pair: list[tuple[datetime, str]],
        speed: float = 1,
    ) -> None:
        origin = self._use_utc_on_missing_timezone(start)
        wall_origin = time.perf_counter()
        for when, stamp in datetime_str_timestamps_pair:
            race_elapsed = (when - origin).total_seconds() / speed
            remaining = race_elapsed - (time.perf_counter() - wall_origin)
            if remaining > 0:
                time.sleep(remaining)
            self._publish_all_filtered_by_timestamps(stamp)

    def _run_clock(self, start: datetime, speed: float = 1) -> None:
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
