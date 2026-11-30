"""Publish one historical feed for a replay timestamp."""

import json
from dataclasses import asdict

from src.historical.interval import Interval
from src.historical.lap import Lap
from src.historical.overtake import Overtake
from src.historical.pit import Pit
from src.historical.position import Position
from src.historical.stint import Stint
from src.simulation.mqtt_client import MqttClient

_INTERVAL_TOPIC = "interval"
_LAP_TOPIC = "lap"
_OVERTAKE_TOPIC = "overtake"
_PIT_TOPIC = "pit"
_POSITION_TOPIC = "position"
_STINT_TOPIC = "stint"


class IntervalPublisher:
    """Publish interval rows keyed by their timestamp."""

    def __init__(self, intervals: list[Interval], mqtt: MqttClient) -> None:
        self._mqtt = mqtt
        self._lookup = self._create_lookup(intervals)

    def _create_lookup(self, intervals: list[Interval]) -> dict[str, list[Interval]]:
        lookup: dict[str, list[Interval]] = {}
        for interval in intervals:
            lookup.setdefault(interval.date, []).append(interval)
        return lookup

    def publish(self, iso_date: str) -> None:
        intervals = self._lookup.get(iso_date)
        if intervals is None:
            return
        for interval in intervals:
            self._mqtt.publish(_INTERVAL_TOPIC, json.dumps(asdict(interval)).encode())


class LapPublisher:
    """Publish lap snapshots keyed by when each snapshot should go out."""

    def __init__(self, laps: list[Lap], mqtt: MqttClient) -> None:
        self._mqtt = mqtt
        self._lookup = self._create_lookup(laps)

    def _create_lookup(self, laps: list[Lap]) -> dict[str, list[Lap]]:
        lookup: dict[str, list[Lap]] = {}
        for lap in laps:
            lookup.setdefault(lap.date_start, []).append(lap)
        return lookup

    def publish(self, iso_date: str) -> None:
        laps = self._lookup.get(iso_date)
        if laps is None:
            return
        for lap in laps:
            self._mqtt.publish(_LAP_TOPIC, json.dumps(asdict(lap)).encode())


class OvertakePublisher:
    """Publish overtakes keyed by their timestamp."""

    def __init__(self, overtakes: list[Overtake], mqtt: MqttClient) -> None:
        self._mqtt = mqtt
        self._lookup = self._create_lookup(overtakes)

    def _create_lookup(self, overtakes: list[Overtake]) -> dict[str, list[Overtake]]:
        lookup: dict[str, list[Overtake]] = {}
        for overtake in overtakes:
            lookup.setdefault(overtake.date, []).append(overtake)
        return lookup

    def publish(self, iso_date: str) -> None:
        overtakes = self._lookup.get(iso_date)
        if overtakes is None:
            return
        for overtake in overtakes:
            self._mqtt.publish(_OVERTAKE_TOPIC, json.dumps(asdict(overtake)).encode())


class PitPublisher:
    """Publish pit stops keyed by their timestamp."""

    def __init__(self, pits: list[Pit], mqtt: MqttClient) -> None:
        self._mqtt = mqtt
        self._lookup = self._create_lookup(pits)

    def _create_lookup(self, pits: list[Pit]) -> dict[str, list[Pit]]:
        lookup: dict[str, list[Pit]] = {}
        for pit in pits:
            lookup.setdefault(pit.date, []).append(pit)
        return lookup

    def publish(self, iso_date: str) -> None:
        pits = self._lookup.get(iso_date)
        if pits is None:
            return
        for pit in pits:
            self._mqtt.publish(_PIT_TOPIC, json.dumps(asdict(pit)).encode())


class StintPublisher:
    """Publish each stint snapshot when the lap it describes is completed."""

    def __init__(self, stints: list[Stint], laps: list[Lap], mqtt: MqttClient) -> None:
        self._mqtt = mqtt
        self._lookup = self._create_lookup(stints, laps)

    def _completion_stamps(self, laps: list[Lap]) -> dict[tuple[int, int], str]:
        stamps: dict[tuple[int, int], str] = {}
        for lap in laps:
            if lap.lap_duration is None:
                continue
            stamps[(lap.driver_number, lap.lap_number)] = lap.date_start
        return stamps

    def _create_lookup(self, stints: list[Stint], laps: list[Lap]) -> dict[str, list[Stint]]:
        stamps = self._completion_stamps(laps)
        lookup: dict[str, list[Stint]] = {}
        for stint in stints:
            if stint.lap_end is None:
                continue
            stamp = stamps.get((stint.driver_number, stint.lap_end))
            if stamp is None:
                continue
            lookup.setdefault(stamp, []).append(stint)
        return lookup

    def publish(self, iso_date: str) -> None:
        stints = self._lookup.get(iso_date)
        if stints is None:
            return
        for stint in stints:
            payload = asdict(stint)
            payload["date"] = iso_date
            self._mqtt.publish(_STINT_TOPIC, json.dumps(payload).encode())


class PositionPublisher:
    """Publish position changes keyed by their timestamp."""

    def __init__(self, positions: list[Position], mqtt: MqttClient) -> None:
        self._mqtt = mqtt
        self._lookup = self._create_lookup(positions)

    def _create_lookup(self, positions: list[Position]) -> dict[str, list[Position]]:
        lookup: dict[str, list[Position]] = {}
        for position in positions:
            lookup.setdefault(position.date, []).append(position)
        return lookup

    def publish(self, iso_date: str) -> None:
        positions = self._lookup.get(iso_date)
        if positions is None:
            return
        for position in positions:
            self._mqtt.publish(_POSITION_TOPIC, json.dumps(asdict(position)).encode())
