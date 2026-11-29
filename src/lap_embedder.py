"""Embed finished laps in batches, off the live timing loop."""

import asyncio
from collections.abc import Callable

from src.driver_lap import DriverLap

_BATCH_SIZE = 8
_BATCH_WINDOW_SECONDS = 2.0


def lap_sentence(lap: DriverLap) -> str:
    """Turn one finished lap into the single line that gets embedded."""

    def sector(value: float | None) -> str:
        if value is None:
            return "-"
        return f"{value:g}"

    text = (
        f"Lap {lap.lap_number}, driver {lap.driver_number}: "
        f"{sector(lap.sector_1)}, {sector(lap.sector_2)}, {sector(lap.sector_3)}, "
        f"total {sector(lap.lap_time)}"
    )
    if lap.is_pit_out_lap:
        text += ", pit out"
    if lap.overtakes:
        passes = ", ".join(
            f"{item.overtaken_driver_number} for P{item.position}" for item in lap.overtakes
        )
        text += f", overtook {passes}"
    return text + "."


def embed_laps(sentences: list[str]) -> None:
    """Stand-in for the embedding model. Print the batch instead of encoding it."""
    print(f"embed batch ({len(sentences)})")
    for sentence in sentences:
        print(f"  {sentence}")


class LapEmbedder:
    """Collect finished laps and embed them together.

    A batch goes out when it reaches ``batch_size`` laps, or when
    ``batch_window`` seconds have passed since the first lap in the batch.
    """

    def __init__(
        self,
        finished_laps: asyncio.Queue[DriverLap],
        embed: Callable[[list[str]], None] = embed_laps,
        batch_size: int = _BATCH_SIZE,
        batch_window: float = _BATCH_WINDOW_SECONDS,
    ) -> None:
        self._finished_laps = finished_laps
        self._embed = embed
        self._batch_size = batch_size
        self._batch_window = batch_window

    async def _collect_batch(self) -> list[DriverLap]:
        first = await self._finished_laps.get()
        batch = [first]
        deadline = asyncio.get_running_loop().time() + self._batch_window
        while len(batch) < self._batch_size:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                break
            try:
                batch.append(await asyncio.wait_for(self._finished_laps.get(), remaining))
            except TimeoutError:
                break
        return batch

    async def run(self) -> None:
        """Embed batches until this task is cancelled."""
        while True:
            batch = await self._collect_batch()
            sentences = [lap_sentence(lap) for lap in batch]
            await asyncio.to_thread(self._embed, sentences)
