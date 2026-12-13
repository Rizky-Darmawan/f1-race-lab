"""Load OpenF1 stints and expand each stint into one snapshot per lap."""

import json
from dataclasses import dataclass, replace
from urllib.request import urlopen

from src.historical.lap import Lap


@dataclass
class Stint:
    """One live snapshot of a tyre run.

    ``lap_end`` is the lap this snapshot has reached. On the first snapshot it
    equals ``lap_start``. Later snapshots advance it once per completed lap.
    """

    compound: str
    driver_number: int
    lap_end: int | None
    lap_start: int
    meeting_key: int
    session_key: int
    stint_number: int
    tyre_age_at_start: int


def stint_publish_dates(stints: list[Stint], laps: list[Lap]) -> dict[str, list[Stint]]:
    """Group stint snapshots by the time the lap they reached was completed.

    A snapshot belongs to the lap at its ``lap_end``. It is dated when that lap
    finished. A snapshot with no ``lap_end``, or whose lap never finished, is left out.
    """
    stamps: dict[tuple[int, int], str] = {}
    for lap in laps:
        if lap.lap_duration is None:
            continue
        stamps[(lap.driver_number, lap.lap_number)] = lap.date_start
    grouped: dict[str, list[Stint]] = {}
    for stint in stints:
        if stint.lap_end is None:
            continue
        stamp = stamps.get((stint.driver_number, stint.lap_end))
        if stamp is None:
            continue
        grouped.setdefault(stamp, []).append(stint)
    return grouped


class StintData:
    """Wrapper for the OpenF1 stints endpoint."""

    _BASE_URL = "https://api.openf1.org/v1/stints?session_key={session_key}"

    def __init__(self, session_key: int) -> None:
        self._session_key = session_key
        self._url = self._BASE_URL.format(session_key=session_key)

    def _explode(self, stint: Stint) -> list[Stint]:
        """Return one snapshot per lap from ``lap_start`` through ``lap_end``.

        The live feed publishes the stint when it appears, with ``lap_end`` equal
        to ``lap_start``, then again each time a later lap is completed. A stint
        from lap 12 through lap 28 therefore yields 17 snapshots, 16 of them added
        to the historical row. A stint with no ``lap_end`` yields only the
        appearance snapshot.
        """
        lap_end = stint.lap_start if stint.lap_end is None else stint.lap_end
        if lap_end < stint.lap_start:
            return [replace(stint)]
        return [replace(stint, lap_end=lap) for lap in range(stint.lap_start, lap_end + 1)]

    def construct_stints_from_api(self) -> list[Stint]:
        """Fetch stints and return a snapshot for each lap the stint covers."""
        response = urlopen(self._url).read().decode("utf-8")
        datas = json.loads(response)
        results = []
        for data in datas:
            result = Stint(
                compound=data["compound"],
                driver_number=data["driver_number"],
                lap_end=data["lap_end"],
                lap_start=data["lap_start"],
                meeting_key=data["meeting_key"],
                session_key=data["session_key"],
                stint_number=data["stint_number"],
                tyre_age_at_start=data["tyre_age_at_start"],
            )
            results.extend(self._explode(result))
        return results
