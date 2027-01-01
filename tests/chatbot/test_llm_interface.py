"""Tests for the LangChain F1 assistant interface."""

import json

from langchain.messages import AIMessage, HumanMessage, ToolMessage

from src.chatbot.llm_interface import LlmInterface, build_race_tools, summarize_race_state
from src.historical.lap import Lap
from src.historical.stint import Stint
from src.race_state.driver_registry import DriverRegistry, DriverRow
from src.race_state.lap_pace import LapPace
from src.race_state.penalty_ledger import PenaltyLedger
from src.race_state.pit_state import PitState
from src.race_state.race_control_state import RaceControlState
from src.race_state.race_state import RaceState
from src.race_state.session_clock import SessionClock
from src.race_state.tyre_state import TyreState


def _clock(current_lap: int = 12, flag: str = "GREEN") -> SessionClock:
    clock = SessionClock(total_laps=57, current_lap=current_lap)
    if flag == "SC":
        clock.flag = "SC"
    elif flag == "YELLOW":
        clock.flag = "YELLOW"
    elif flag == "VSC":
        clock.flag = "VSC"
    elif flag == "RED":
        clock.flag = "RED"
    return clock


def _race_state(
    *,
    current_lap: int = 12,
    flag: str = "GREEN",
    classified: bool = True,
) -> RaceState:
    rows = {
        1: DriverRow(
            1, "VER", "Max Verstappen", "Red Bull Racing", 2 if classified else 0, 0.4, 0.4
        ),
        44: DriverRow(44, "HAM", "Lewis Hamilton", "Ferrari", 1 if classified else 0, 0.0, 0.0),
        16: DriverRow(16, "LEC", "Charles Leclerc", "Ferrari", 3 if classified else 0, 1.1, 1.5),
    }
    return RaceState(
        DriverRegistry(rows),
        _clock(current_lap, flag),
        LapPace(),
        TyreState(),
        PitState(),
        PenaltyLedger(),
        RaceControlState(),
    )


def _lap(driver_number: int, lap_number: int, lap_duration: float) -> Lap:
    sector = lap_duration / 3
    return Lap(
        date_start=f"2026-03-29T06:{lap_number:02d}:00+00:00",
        driver_number=driver_number,
        duration_sector_1=sector,
        duration_sector_2=sector,
        duration_sector_3=sector,
        i1_speed=None,
        i2_speed=None,
        is_pit_out_lap=False,
        lap_duration=lap_duration,
        lap_number=lap_number,
        meeting_key=1,
        segments_sector_1=None,
        segments_sector_2=None,
        segments_sector_3=None,
        session_key=2,
        st_speed=None,
    )


def _stint(driver_number: int, lap_end: int) -> Stint:
    return Stint(
        compound="SOFT",
        driver_number=driver_number,
        lap_end=lap_end,
        lap_start=1,
        meeting_key=1,
        session_key=2,
        stint_number=1,
        tyre_age_at_start=0,
    )


def _apply_clean_laps(state: RaceState, driver_number: int, lap_times: tuple[float, ...]) -> None:
    for lap_number, lap_time in enumerate(lap_times, start=1):
        state.pace.apply_lap(_lap(driver_number, lap_number, lap_time), state.clock)
        state.tyres.apply_stint(_stint(driver_number, lap_number), state.pace)


class _FakeAgent:
    """Record invoke payloads and return a final assistant message."""

    def __init__(self) -> None:
        self.calls: list[list[object]] = []

    def invoke(self, payload: dict[str, object]) -> dict[str, object]:
        messages = list(payload["messages"])  # type: ignore[arg-type]
        self.calls.append(messages)
        last = messages[-1]
        content = last.content if isinstance(last, HumanMessage) else ""
        return {
            "messages": [
                *messages,
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "get_tire_and_stint_overview",
                            "args": {},
                            "id": "call-1",
                        }
                    ],
                ),
                ToolMessage(content='{"drivers": []}', tool_call_id="call-1"),
                AIMessage(content=f"Answer for {content}"),
            ]
        }


def test_summary_includes_lap_flag_and_leader() -> None:
    """The live snapshot stays to a couple of sentences with lap, flag, and leader."""
    summary = summarize_race_state(_race_state(current_lap=23, flag="SC"))
    assert "lap 23 of 57" in summary
    assert "SC flag" in summary
    assert "Lewis Hamilton leads" in summary
    assert "Max Verstappen" in summary
    assert "Charles Leclerc" in summary
    assert summary.count(".") == 2


def test_summary_handles_an_unclassified_grid() -> None:
    """Before anyone is classified, the snapshot says no leader is available."""
    summary = summarize_race_state(_race_state(current_lap=0, classified=False))
    assert "lap 0 of 57" in summary
    assert "No classified leader is available yet." in summary


def test_tool_wrappers_hide_race_state_and_forward_arguments() -> None:
    """Bound tools keep the public arguments and read the closed-over race state."""
    state = _race_state()
    _apply_clean_laps(state, 44, (90.0, 91.0, 92.0))
    tools = {item.name: item for item in build_race_tools(state)}

    overview = tools["get_tire_and_stint_overview"]
    pace = tools["get_lap_pace_and_degradation"]
    timing = tools["get_timing_overview"]
    battle = tools["get_battle_outlook"]
    control = tools["get_race_control_overview"]
    assert "race_state" not in overview.args
    assert "race_state" not in pace.args
    assert "race_state" not in timing.args
    assert "race_state" not in battle.args
    assert "race_state" not in control.args
    assert set(overview.args) == {"driver_numbers", "compound_filter"}
    assert set(pace.args) == {
        "driver_numbers",
        "last_n_laps",
        "stint_number",
        "include_invalid_laps",
    }
    assert set(timing.args) == {"driver_numbers"}
    assert set(battle.args) == {"driver_numbers", "last_n_laps"}
    assert set(control.args) == {"driver_number", "category", "last_n_events"}

    overview_payload = json.loads(overview.invoke({"driver_numbers": [44]}))
    assert overview_payload["drivers"][0]["driver_number"] == 44
    assert overview_payload["drivers"][0]["compound"] == "SOFT"

    pace_payload = json.loads(
        pace.invoke({"driver_numbers": [44], "last_n_laps": 2, "include_invalid_laps": False})
    )
    assert pace_payload["drivers"][0]["driver_number"] == 44
    assert [lap["lap_number"] for lap in pace_payload["drivers"][0]["laps"]] == [2, 3]

    timing_payload = json.loads(timing.invoke({}))
    assert [row["driver_number"] for row in timing_payload["drivers"]] == [44, 1, 16]
    assert timing_payload["drivers"][0]["interval"] is None
    assert timing_payload["drivers"][1]["full_name"] == "Max Verstappen"

    battle_payload = json.loads(battle.invoke({"driver_numbers": [1, 44], "last_n_laps": 2}))
    assert battle_payload["ahead"]["driver_number"] == 44
    assert battle_payload["chaser"]["driver_number"] == 1
    assert battle_payload["gap_seconds"] == 0.4

    control_payload = json.loads(control.invoke({"driver_number": 44}))
    assert control_payload["full_name"] == "Lewis Hamilton"
    assert control_payload["track_limits_warnings"] == {"laps": [], "count": 0, "limit": 3}
    assert control_payload["feed"] == []

    global_payload = json.loads(control.invoke({}))
    assert global_payload["current_flag"] == "GREEN"
    assert global_payload["grid_steward_summary"] == []


def test_memory_keeps_tagged_user_and_assistant_messages(monkeypatch) -> None:
    """Chat memory stores lap-tagged user and assistant turns, not tool traces."""
    fake = _FakeAgent()
    monkeypatch.setattr(LlmInterface, "_create_agent", lambda self: fake)
    state = _race_state(current_lap=8)
    interface = LlmInterface(state)

    first = interface.invoke("How are Hamilton's tyres?")
    assert first == "Answer for [Lap 8] How are Hamilton's tyres?"
    assert [message.content for message in interface._memory] == [
        "[Lap 8] How are Hamilton's tyres?",
        "[Lap 8] Answer for [Lap 8] How are Hamilton's tyres?",
    ]
    assert all(isinstance(message, (HumanMessage, AIMessage)) for message in interface._memory)

    state.clock.current_lap = 9
    interface.invoke("And Verstappen?")
    second_call = fake.calls[1]
    assert [message.content for message in second_call] == [
        "[Lap 8] How are Hamilton's tyres?",
        "[Lap 8] Answer for [Lap 8] How are Hamilton's tyres?",
        "[Lap 9] And Verstappen?",
    ]


def test_memory_retains_only_the_last_ten_messages(monkeypatch) -> None:
    """After more than five turns, only the latest ten user and assistant messages remain."""
    fake = _FakeAgent()
    monkeypatch.setattr(LlmInterface, "_create_agent", lambda self: fake)
    interface = LlmInterface(_race_state(current_lap=4))

    for index in range(6):
        interface.invoke(f"Question {index}")

    assert len(interface._memory) == 10
    assert interface._memory[0].content == "[Lap 4] Question 1"
    assert interface._memory[-1].content == "[Lap 4] Answer for [Lap 4] Question 5"

    interface.invoke("Question 6")
    sent = fake.calls[-1]
    assert sent[0].content == "[Lap 4] Question 1"
    assert sent[-1].content == "[Lap 4] Question 6"
    assert all("Question 0" not in str(message.content) for message in sent)
