"""Embed finished laps in batches, off the live timing loop."""

import asyncio
import os
import shutil
from pathlib import Path

import lancedb
from dotenv import load_dotenv
from langchain.embeddings import init_embeddings
from langchain_core.embeddings import Embeddings

from src.driver_lap import DriverLap, LapPit, LapStint

load_dotenv()

_BATCH_SIZE = 8
_BATCH_WINDOW_SECONDS = 2.0
_EMBEDDING_MODEL = "openai:text-embedding-3-small"
_DB_PATH = Path(__file__).resolve().parents[1] / "data" / "lancedb"
_TABLE_NAME = "laps"


class _LapSentence:
    """Turn one finished lap into the single line that gets embedded."""

    def __init__(self, lap: DriverLap) -> None:
        self._lap = lap

    def _build_opening_sentence(self) -> str:
        lap = self._lap
        if lap.driver_name:
            driver = f"{lap.driver_name} ({lap.driver_number})"
        else:
            driver = f"driver {lap.driver_number}"
        position = f", P{lap.position}" if lap.position is not None else ""
        return f"Lap {lap.lap_number}, {driver}{position}"

    def _build_lap_timing_sentence(self) -> str:
        lap = self._lap
        sector_1 = "-" if lap.sector_1 is None else f"{lap.sector_1:g}"
        sector_2 = "-" if lap.sector_2 is None else f"{lap.sector_2:g}"
        sector_3 = "-" if lap.sector_3 is None else f"{lap.sector_3:g}"
        total = "-" if lap.lap_time is None else f"{lap.lap_time:g}"
        return f"{sector_1}, {sector_2}, {sector_3}, total {total}"

    def _build_stint_sentence(self, stint: LapStint) -> str:
        return f"{stint.compound} stint {stint.stint_number} age {stint.tyre_age}"

    def _build_overtakes_sentence(self) -> str:
        passed: list[str] = []
        for item in self._lap.overtakes:
            if item.overtaken_driver_name:
                driver = f"{item.overtaken_driver_name} ({item.overtaken_driver_number})"
            else:
                driver = f"driver {item.overtaken_driver_number}"
            passed.append(f"{driver} for P{item.position}")
        return "overtook " + ", ".join(passed)

    def _build_pit_sentence(self, pit: LapPit) -> str:
        text = f"pit lane {pit.lane_duration:g}"
        if pit.stop_duration is not None:
            text += f" stop {pit.stop_duration:g}"
        text += f" pit {pit.pit_duration:g}"
        return text

    def build(self) -> str:
        """Return the line that gets embedded."""
        opening_sentence = self._build_opening_sentence()
        lap_timing_sentence = self._build_lap_timing_sentence()
        lap = self._lap
        lap_details_parts: list[str] = []
        if lap.stint is not None:
            lap_details_parts.append(self._build_stint_sentence(lap.stint))
        if lap.is_pit_out_lap:
            lap_details_parts.append("pit out")
        if lap.overtakes:
            lap_details_parts.append(self._build_overtakes_sentence())
        if lap.pit is not None:
            lap_details_parts.append(self._build_pit_sentence(lap.pit))
        lap_details_sentence = "".join(f", {part}" for part in lap_details_parts)
        return f"{opening_sentence}: {lap_timing_sentence}{lap_details_sentence}."


class LapEmbedder:
    """Collect finished laps and embed them together.

    A batch goes out when it reaches ``batch_size`` laps, or when
    ``batch_window`` seconds have passed since the first lap in the batch.
    """

    def __init__(
        self,
        finished_laps: asyncio.Queue[DriverLap],
        batch_size: int = _BATCH_SIZE,
        batch_window: float = _BATCH_WINDOW_SECONDS,
        db_path: Path = _DB_PATH,
    ) -> None:
        self._finished_laps = finished_laps
        self._batch_size = batch_size
        self._batch_window = batch_window
        self._db_path = db_path
        self._embeddings: Embeddings | None = None

    def _build_embedder(self) -> Embeddings:
        if self._embeddings is not None:
            return self._embeddings
        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            raise RuntimeError("Set OPENAI_API_KEY in .env before embedding laps.")
        self._embeddings = init_embeddings(_EMBEDDING_MODEL, api_key=api_key)
        return self._embeddings

    def _embed_laps(self, sentences: list[str]) -> None:
        print(f"embed batch ({len(sentences)})")
        for sentence in sentences:
            print(f"  {sentence}")
        vectors = self._build_embedder().embed_documents(sentences)
        database = lancedb.connect(self._db_path)
        rows = [
            {"text": sentence, "vector": vector}
            for sentence, vector in zip(sentences, vectors, strict=True)
        ]
        if database.table_exists([_TABLE_NAME]):
            database.open_table(_TABLE_NAME).add(rows)
        else:
            database.create_table(_TABLE_NAME, data=rows)

    async def _collect_batch(self) -> list[str]:
        """Collect one batch and turn each finished lap into a line."""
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
        return [_LapSentence(lap).build() for lap in batch]

    async def run(self) -> None:
        """Embed batches until this task is cancelled."""
        while True:
            sentences = await self._collect_batch()
            await asyncio.to_thread(self._embed_laps, sentences)

    def cleanup_local_db(self) -> None:
        """Delete the session database, and the data folder when it is left empty."""
        if self._db_path.exists():
            shutil.rmtree(self._db_path)
        parent = self._db_path.parent
        if parent.exists() and not any(parent.iterdir()):
            parent.rmdir()
