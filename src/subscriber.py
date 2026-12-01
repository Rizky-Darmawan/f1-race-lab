"""Subscribe to live race topics and apply each message to the driver grid."""

import asyncio
import json
from collections.abc import AsyncIterator

from amqtt.client import MQTTClient
from amqtt.mqtt.constants import QOS_0

from src.driver_lap import DriverLap, DriverLapLog
from src.historical.interval import Interval
from src.historical.lap import Lap
from src.historical.overtake import Overtake
from src.historical.pit import Pit
from src.historical.position import Position
from src.historical.stint import Stint
from src.initial_state import LiveGrid

_CLIENT_ID = "f1-race-lab-subscriber"
_INTERVAL_TOPIC = "interval"
_LAP_TOPIC = "lap"
_OVERTAKE_TOPIC = "overtake"
_PIT_TOPIC = "pit"
_POSITION_TOPIC = "position"
_STINT_TOPIC = "stint"


class Subscriber:
    """Keep the live grid in step with interval, lap, position, overtake, pit, and stint.

    Each lap snapshot is also folded into a per-driver lap log. Passes, the pit
    stop, and the tyre snapshot are attached to that driver's open lap. The
    snapshot that finishes a lap is placed on ``finished_laps`` for a later batch task.
    """

    def __init__(
        self,
        host: str,
        port: int,
        topics: list[str],
        live_grid: dict[int, LiveGrid],
    ) -> None:
        self._uri = f"mqtt://{host}:{port}"
        self._topics = topics
        self._live_grid = live_grid
        self._lap_log = DriverLapLog({number: row.driver_name for number, row in live_grid.items()})
        for row in live_grid.values():
            self._lap_log.add_position(row.driver_number, row.position)
        self._finished_laps: asyncio.Queue[DriverLap] = asyncio.Queue()
        self._latest_formatted_live_grid: dict[str, object] | None = None
        self._clients: list[asyncio.Queue[dict[str, object]]] = []

    @property
    def finished_laps(self) -> asyncio.Queue[DriverLap]:
        """Completed laps waiting for the batch processor."""
        return self._finished_laps

    def _apply_interval(self, raw: bytes | bytearray) -> str:
        interval = Interval(**json.loads(raw))
        row = self._live_grid.get(interval.driver_number)
        if row is not None and isinstance(interval.interval, (int, float)):
            row.interval = float(interval.interval)
        return interval.date

    def _apply_lap(self, raw: bytes | bytearray) -> str:
        lap = Lap(**json.loads(raw))
        row = self._live_grid.get(lap.driver_number)
        if row is not None:
            row.lap = lap.lap_number
        finished = self._lap_log.apply(lap)
        if finished is not None:
            self._finished_laps.put_nowait(finished)
        return lap.date_start

    def _apply_position(self, raw: bytes | bytearray) -> str:
        position = Position(**json.loads(raw))
        row = self._live_grid.get(position.driver_number)
        if row is not None:
            row.position = position.position
        self._lap_log.add_position(position.driver_number, position.position)
        return position.date

    def _apply_overtake(self, raw: bytes | bytearray) -> str:
        overtake = Overtake(**json.loads(raw))
        self._lap_log.add_overtake(overtake)
        return overtake.date

    def _apply_pit(self, raw: bytes | bytearray) -> str:
        pit = Pit(**json.loads(raw))
        self._lap_log.add_pit(pit)
        return pit.date

    def _apply_stint(self, raw: bytes | bytearray) -> str:
        payload = json.loads(raw)
        at = payload.pop("date", "")
        self._lap_log.add_stint(Stint(**payload))
        return at if isinstance(at, str) else ""

    def _update_live_grid(self, topic: str, raw: bytes | bytearray) -> str:
        if topic == _INTERVAL_TOPIC:
            return self._apply_interval(raw)
        if topic == _LAP_TOPIC:
            return self._apply_lap(raw)
        if topic == _POSITION_TOPIC:
            return self._apply_position(raw)
        if topic == _OVERTAKE_TOPIC:
            return self._apply_overtake(raw)
        if topic == _PIT_TOPIC:
            return self._apply_pit(raw)
        if topic == _STINT_TOPIC:
            return self._apply_stint(raw)
        return ""

    def _format_live_grid(self, live_grid: dict[int, LiveGrid], at: str) -> dict[str, object]:
        ordered = sorted(live_grid.values(), key=lambda row: (row.position, row.driver_number))
        if not ordered:
            return {"at": at, "lap": None, "rows": []}
        leader = next((row for row in ordered if row.position == 1), ordered[0])
        rows = [
            {
                "position": row.position,
                "driver_number": row.driver_number,
                "driver_name": row.driver_name,
                "interval": None if row is leader else row.interval,
            }
            for row in ordered
        ]
        return {"at": at, "lap": leader.lap, "rows": rows}

    def _publish_latest_live_grid(self, at: str) -> None:
        formatted_live_grid = self._format_live_grid(self._live_grid, at)
        self._latest_formatted_live_grid = self._format_live_grid(self._live_grid, at)
        for client in self._clients:
            client.put_nowait(formatted_live_grid)

    def publish_grid_snapshot(self, at: str) -> None:
        """Record the current grid so a client connecting now receives it."""
        self._publish_latest_live_grid(at)

    async def events(self) -> AsyncIterator[dict[str, object]]:
        """Yield the latest tower, then each later update, until the client leaves."""
        client: asyncio.Queue[dict[str, object]] = asyncio.Queue()
        self._clients.append(client)
        latest = self._latest_formatted_live_grid
        try:
            if latest is not None:
                yield latest
            while True:
                yield await client.get()
        finally:
            self._clients.remove(client)

    async def listen(self) -> None:
        """Subscribe to the race topics and publish each update to connected clients."""
        client = MQTTClient(_CLIENT_ID)
        await client.connect(self._uri)
        try:
            await client.subscribe([(topic, QOS_0) for topic in self._topics])
            while True:
                message = await client.deliver_message()
                if message is None or message.publish_packet is None:
                    continue
                header = message.publish_packet.variable_header
                payload = message.publish_packet.payload
                if (
                    header is None
                    or header.topic_name is None
                    or payload is None
                    or payload.data is None
                ):
                    continue
                at = self._update_live_grid(header.topic_name, payload.data)
                self._publish_latest_live_grid(at)
        finally:
            await client.disconnect()
