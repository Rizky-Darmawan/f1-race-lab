"""Tests for batching finished laps and turning each batch into lines."""

import asyncio
from pathlib import Path

import lancedb

from src.driver_lap import DriverLap, LapOvertake, LapPit, LapStint
from src.lap_embedder import LapEmbedder, _LapSentence


def _lap(driver_number: int, lap_number: int = 5, pit_out: bool = False) -> DriverLap:
    return DriverLap(
        driver_number=driver_number,
        lap_number=lap_number,
        is_pit_out_lap=pit_out,
        sector_1=30.0,
        sector_2=40.0,
        sector_3=25.0,
        lap_time=100.0,
    )


async def _one_lap_waits_for_the_window() -> None:
    finished: asyncio.Queue[DriverLap] = asyncio.Queue()
    embedder = LapEmbedder(finished, batch_window=0.15)
    task = asyncio.create_task(embedder._collect_batch())
    finished.put_nowait(_lap(1))
    await asyncio.sleep(0.05)
    assert not task.done()
    sentences = await asyncio.wait_for(task, timeout=0.5)
    assert sentences == [_LapSentence(_lap(1)).build()]


async def _eight_laps_flush_before_the_window() -> None:
    finished: asyncio.Queue[DriverLap] = asyncio.Queue()
    embedder = LapEmbedder(finished, batch_size=8, batch_window=30)
    for driver_number in range(1, 9):
        finished.put_nowait(_lap(driver_number))
    started = asyncio.get_running_loop().time()
    sentences = await asyncio.wait_for(embedder._collect_batch(), timeout=1)
    elapsed = asyncio.get_running_loop().time() - started
    assert elapsed < 2
    expected = [_LapSentence(_lap(driver_number)).build() for driver_number in range(1, 9)]
    assert sentences == expected


async def _two_laps_in_one_window_share_a_batch() -> None:
    finished: asyncio.Queue[DriverLap] = asyncio.Queue()
    embedder = LapEmbedder(finished, batch_size=8, batch_window=0.1)
    task = asyncio.create_task(embedder._collect_batch())
    finished.put_nowait(_lap(1))
    finished.put_nowait(_lap(44, pit_out=True))
    sentences = await asyncio.wait_for(task, timeout=0.5)
    assert sentences == [
        _LapSentence(_lap(1)).build(),
        _LapSentence(_lap(44, pit_out=True)).build(),
    ]


def test_a_single_lap_is_embedded_when_the_window_closes() -> None:
    """Hold one finished lap until the batch window passes."""
    asyncio.run(_one_lap_waits_for_the_window())


def test_a_full_batch_is_returned_without_waiting_out_the_window() -> None:
    """Return as soon as eight laps are waiting."""
    asyncio.run(_eight_laps_flush_before_the_window())


def test_laps_that_finish_together_share_one_batch() -> None:
    """Two cars finishing inside the window are one batch."""
    asyncio.run(_two_laps_in_one_window_share_a_batch())


def test_lap_sentence_includes_sectors_total_and_a_pit_out() -> None:
    """Build the one line the embedder stores for a finished lap."""
    assert _LapSentence(_lap(1)).build() == "Lap 5, driver 1: 30, 40, 25, total 100."
    assert (
        _LapSentence(_lap(44, pit_out=True)).build()
        == "Lap 5, driver 44: 30, 40, 25, total 100, pit out."
    )


def test_lap_sentence_appends_overtakes_in_arrival_order() -> None:
    """Name each car this driver passed, and the place they moved into."""
    with_passes = _lap(1)
    with_passes.overtakes = [
        LapOvertake(
            overtaken_driver_number=63,
            position=2,
            overtaken_driver_name="George Russell",
        ),
        LapOvertake(
            overtaken_driver_number=55,
            position=1,
            overtaken_driver_name="Carlos Sainz",
        ),
    ]
    pit_out = _lap(44, pit_out=True)
    pit_out.overtakes = [LapOvertake(overtaken_driver_number=63, position=2)]
    assert _LapSentence(with_passes).build() == (
        "Lap 5, driver 1: 30, 40, 25, total 100, "
        "overtook George Russell (63) for P2, Carlos Sainz (55) for P1."
    )
    assert (
        _LapSentence(pit_out).build()
        == "Lap 5, driver 44: 30, 40, 25, total 100, pit out, overtook driver 63 for P2."
    )


def test_lap_sentence_names_the_driver_and_appends_stint_and_pit() -> None:
    """Name the driver, then add the tyre and the stop when the lap has them."""
    named = _lap(1)
    named.driver_name = "Max Verstappen"
    assert _LapSentence(named).build() == "Lap 5, Max Verstappen (1): 30, 40, 25, total 100."
    named.position = 2
    assert _LapSentence(named).build() == "Lap 5, Max Verstappen (1), P2: 30, 40, 25, total 100."

    full = _lap(1, pit_out=True)
    full.driver_name = "Max Verstappen"
    full.stint = LapStint(compound="SOFT", stint_number=2, tyre_age=8)
    full.overtakes = [
        LapOvertake(
            overtaken_driver_number=63,
            position=2,
            overtaken_driver_name="George Russell",
        )
    ]
    full.pit = LapPit(lane_duration=21.4, pit_duration=24.1, stop_duration=2.3)
    assert _LapSentence(full).build() == (
        "Lap 5, Max Verstappen (1): 30, 40, 25, total 100, "
        "SOFT stint 2 age 8, pit out, overtook George Russell (63) for P2, "
        "pit lane 21.4 stop 2.3 pit 24.1."
    )

    no_stop = _lap(1)
    no_stop.pit = LapPit(lane_duration=21.4, pit_duration=24.1, stop_duration=None)
    assert (
        _LapSentence(no_stop).build()
        == "Lap 5, driver 1: 30, 40, 25, total 100, pit lane 21.4 pit 24.1."
    )


class _StubEmbeddings:
    """Return a tiny vector so storage can be tested without a model call."""

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[float(index), 1.0] for index, _text in enumerate(texts)]


def _stored_texts(db_path: Path) -> list[str]:
    table = lancedb.connect(db_path).open_table("laps")
    return table.to_arrow().column("text").to_pylist()


def test_cleanup_removes_the_session_database(tmp_path: Path) -> None:
    """Append batches, then delete the database when the session ends."""
    db_path = tmp_path / "data" / "lancedb"
    embedder = LapEmbedder(asyncio.Queue(), db_path=db_path)
    embedder._embeddings = _StubEmbeddings()
    first = "Lap 5, driver 1: 30, 40, 25, total 100."
    second = "Lap 6, driver 44: 30, 40, 25, total 100, pit out."

    embedder._embed_laps([first])
    embedder._embed_laps([second])
    assert _stored_texts(db_path) == [first, second]

    embedder.cleanup_local_db()
    assert not db_path.exists()
    assert not db_path.parent.exists()
    embedder._embed_laps([second])
    assert _stored_texts(db_path) == [second]
