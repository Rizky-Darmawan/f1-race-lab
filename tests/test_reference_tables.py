"""Tests for the reference tables built at startup."""

import asyncio

import pytest

from src.message_store import MessageStore
from src.reference.driver import Driver, DriverData
from src.reference.meeting import Meeting, MeetingData
from src.reference.session import Session, SessionData
from src.reference.tables import ReferenceTables


def _meeting() -> Meeting:
    return Meeting(
        circuit_key=7,
        circuit_info_url="https://example.com/info",
        circuit_image="https://example.com/image",
        circuit_short_name="Suzuka",
        circuit_type="Permanent",
        country_code="JPN",
        country_flag="https://example.com/flag",
        country_key=4,
        country_name="Japan",
        date_end="2026-03-29T07:00:00+00:00",
        date_start="2026-03-27T02:30:00+00:00",
        gmt_offset="09:00:00",
        is_cancelled=False,
        location="Suzuka",
        meeting_key=10,
        meeting_name="Japanese Grand Prix",
        meeting_official_name="FORMULA 1 JAPANESE GRAND PRIX 2026",
        year=2026,
    )


def _session() -> Session:
    return Session(
        circuit_key=7,
        circuit_short_name="Suzuka",
        country_code="JPN",
        country_key=4,
        country_name="Japan",
        date_end="2026-03-29T07:00:00+00:00",
        date_start="2026-03-29T05:00:00+00:00",
        gmt_offset="09:00:00",
        is_cancelled=True,
        location="Suzuka",
        meeting_key=10,
        session_key=20,
        session_name="Race",
        session_type="Race",
        year=2026,
    )


def _driver(number: int, name: str) -> Driver:
    return Driver(
        broadcast_name=name.upper(),
        driver_number=number,
        first_name=name.split()[0],
        full_name=name,
        headshot_url="https://example.com/head",
        last_name=name.split()[1],
        meeting_key=10,
        name_acronym=name[:3].upper(),
        session_key=20,
        team_colour="3671C6",
        team_name="Red Bull Racing",
    )


@pytest.fixture
def fetched_meeting_keys(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Replace the three OpenF1 fetches and record which meeting was asked for."""
    asked: list[int] = []

    def meetings(self: MeetingData) -> list[Meeting]:
        asked.append(self._meeting_key)
        return [_meeting()]

    monkeypatch.setattr(SessionData, "construct_sessions_from_api", lambda self: [_session()])
    monkeypatch.setattr(MeetingData, "construct_meetings_from_api", meetings)
    monkeypatch.setattr(
        DriverData,
        "construct_drivers_from_api",
        lambda self: [_driver(1, "Max Verstappen"), _driver(44, "Lewis Hamilton")],
    )
    return asked


def test_load_creates_the_three_tables_with_one_column_per_field(
    fetched_meeting_keys: list[int],
) -> None:
    """Each dataclass field becomes a column holding its value."""
    store = MessageStore()
    ReferenceTables(store, 20).load()
    reader = store.connect()
    try:
        meeting = reader.execute(
            "SELECT meeting_name, country_code, is_cancelled, year FROM meeting"
        ).fetchall()
        session = reader.execute(
            "SELECT session_key, session_name, is_cancelled FROM session"
        ).fetchall()
        drivers = reader.execute(
            "SELECT driver_number, full_name, team_name FROM driver ORDER BY driver_number"
        ).fetchall()
        columns = [row[1] for row in reader.execute("PRAGMA table_info(driver)")]
    finally:
        reader.close()
    assert meeting == [("Japanese Grand Prix", "JPN", 0, 2026)]
    assert session == [(20, "Race", 1)]
    assert drivers == [
        (1, "Max Verstappen", "Red Bull Racing"),
        (44, "Lewis Hamilton", "Red Bull Racing"),
    ]
    assert columns == [
        "broadcast_name",
        "driver_number",
        "first_name",
        "full_name",
        "headshot_url",
        "last_name",
        "meeting_key",
        "name_acronym",
        "session_key",
        "team_colour",
        "team_name",
    ]


def test_meeting_is_fetched_with_the_key_of_the_session(
    fetched_meeting_keys: list[int],
) -> None:
    """Look up the meeting that the fetched session belongs to."""
    ReferenceTables(MessageStore(), 20).load()
    assert fetched_meeting_keys == [10]


def test_reference_tables_join_with_live_tables(fetched_meeting_keys: list[int]) -> None:
    """A driver name can be read next to that driver's live lap rows."""

    async def scenario() -> list[tuple[str, int]]:
        store = MessageStore()
        ReferenceTables(store, 20).load()
        store.put(
            "lap",
            {
                "date_start": "2026-03-29T05:15:00+00:00",
                "driver_number": 44,
                "is_pit_out_lap": False,
                "lap_number": 5,
                "meeting_key": 10,
                "session_key": 20,
            },
        )
        await store.flush()
        reader = store.connect()
        try:
            return reader.execute(
                "SELECT driver.full_name, lap.lap_number FROM lap "
                "JOIN driver ON driver.driver_number = lap.driver_number "
                "AND driver.session_key = lap.session_key"
            ).fetchall()
        finally:
            reader.close()
            await store.close()

    assert asyncio.run(scenario()) == [("Lewis Hamilton", 5)]
