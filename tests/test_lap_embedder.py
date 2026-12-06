"""Tests for batching finished laps and handing each batch to the embedder."""

import asyncio
import io
import sys
from collections.abc import Iterator
from contextlib import contextmanager

import pytest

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


class _PrintedBatches(io.TextIOBase):
    """Collect the batches ``_embed_laps`` prints."""

    def __init__(self) -> None:
        super().__init__()
        self.batches: list[list[str]] = []

    def write(self, data: str) -> int:
        for line in data.splitlines():
            if line.startswith("embed batch"):
                self.batches.append([])
            elif self.batches and line.startswith("  "):
                self.batches[-1].append(line[2:])
        return len(data)


@contextmanager
def _printed_batches() -> Iterator[_PrintedBatches]:
    printed = _PrintedBatches()
    previous = sys.stdout
    sys.stdout = printed
    try:
        yield printed
    finally:
        sys.stdout = previous


async def _wait_until(ready: list[list[str]], timeout: float) -> None:
    started = asyncio.get_running_loop().time()
    while not ready:
        if asyncio.get_running_loop().time() - started > timeout:
            raise AssertionError("embedder did not flush a batch in time")
        await asyncio.sleep(0.01)


async def _one_lap_waits_for_the_window() -> None:
    finished: asyncio.Queue[DriverLap] = asyncio.Queue()
    with _printed_batches() as printed:
        embedder = LapEmbedder(finished, batch_window=0.15)
        task = asyncio.create_task(embedder.run())
        finished.put_nowait(_lap(1))
        await asyncio.sleep(0.05)
        assert printed.batches == []
        await _wait_until(printed.batches, timeout=0.5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert printed.batches == [[_LapSentence(_lap(1)).build()]]


async def _eight_laps_flush_before_the_window() -> None:
    finished: asyncio.Queue[DriverLap] = asyncio.Queue()
    with _printed_batches() as printed:
        embedder = LapEmbedder(finished, batch_size=8, batch_window=30)
        task = asyncio.create_task(embedder.run())
        for driver_number in range(1, 9):
            finished.put_nowait(_lap(driver_number))
        started = asyncio.get_running_loop().time()
        await _wait_until(printed.batches, timeout=1)
        elapsed = asyncio.get_running_loop().time() - started
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert elapsed < 2
        expected = [_LapSentence(_lap(driver_number)).build() for driver_number in range(1, 9)]
        assert printed.batches == [expected]


async def _two_laps_in_one_window_share_a_batch() -> None:
    finished: asyncio.Queue[DriverLap] = asyncio.Queue()
    with _printed_batches() as printed:
        embedder = LapEmbedder(finished, batch_size=8, batch_window=0.1)
        task = asyncio.create_task(embedder.run())
        finished.put_nowait(_lap(1))
        finished.put_nowait(_lap(44, pit_out=True))
        await _wait_until(printed.batches, timeout=0.5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert printed.batches == [
            [_LapSentence(_lap(1)).build(), _LapSentence(_lap(44, pit_out=True)).build()]
        ]


def test_a_single_lap_is_embedded_when_the_window_closes() -> None:
    """Hold one finished lap until the batch window passes."""
    asyncio.run(_one_lap_waits_for_the_window())


def test_a_full_batch_is_embedded_without_waiting_out_the_window() -> None:
    """Embed as soon as eight laps are waiting."""
    asyncio.run(_eight_laps_flush_before_the_window())


def test_laps_that_finish_together_share_one_batch() -> None:
    """Two cars finishing inside the window are one embedding call."""
    asyncio.run(_two_laps_in_one_window_share_a_batch())


def test_embed_laps_prints_the_batch(capsys: pytest.CaptureFixture[str]) -> None:
    """The stand-in model prints the batch instead of encoding it."""
    sentence = _LapSentence(_lap(1, pit_out=True)).build()
    LapEmbedder(asyncio.Queue())._embed_laps([sentence])
    printed = capsys.readouterr().out
    assert "embed batch (1)" in printed
    assert sentence in printed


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
