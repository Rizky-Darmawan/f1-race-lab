"""Tests for the chat service wrapping the assistant for web callers."""

import threading

import pytest
from langchain.messages import AIMessage, HumanMessage

from src.chat_service import ChatService, ChatServiceError
from src.chatbot.llm_interface import LlmInterface
from src.race_state.driver_registry import DriverRegistry, DriverRow
from src.race_state.lap_pace import LapPace
from src.race_state.penalty_ledger import PenaltyLedger
from src.race_state.pit_state import PitState
from src.race_state.race_control_state import RaceControlState
from src.race_state.race_state import RaceState
from src.race_state.session_clock import SessionClock
from src.race_state.tyre_state import TyreState


def _race_state(current_lap: int = 12) -> RaceState:
    rows = {44: DriverRow(44, "HAM", "Lewis Hamilton", "Ferrari", 1, 0.0, 0.0)}
    return RaceState(
        DriverRegistry(rows),
        SessionClock(total_laps=57, current_lap=current_lap),
        LapPace(),
        TyreState(),
        PitState(),
        PenaltyLedger(),
        RaceControlState(),
    )


class _FakeAgent:
    """Record invoke payloads and echo the last user message as the answer."""

    def __init__(self) -> None:
        self.calls: list[list[object]] = []

    def invoke(self, payload: dict[str, object]) -> dict[str, object]:
        messages = list(payload["messages"])  # type: ignore[arg-type]
        self.calls.append(messages)
        last = messages[-1]
        content = last.content if isinstance(last, HumanMessage) else ""
        return {"messages": [*messages, AIMessage(content=f"Answer for {content}")]}


class _GatedAgent:
    """Hold the first invoke until released so a second caller must queue."""

    def __init__(self) -> None:
        self._count_lock = threading.Lock()
        self._calls = 0
        self.entered = threading.Event()
        self.release = threading.Event()

    def invoke(self, payload: dict[str, object]) -> dict[str, object]:
        with self._count_lock:
            first = self._calls == 0
            self._calls += 1
        if first:
            self.entered.set()
            self.release.wait(timeout=5)
        last = payload["messages"][-1]  # type: ignore[index]
        content = last.content if isinstance(last, HumanMessage) else ""
        return {"messages": [AIMessage(content=f"Answer for {content}")]}


class _FailingAgent:
    """Fail on invoke so the service must translate into its own error."""

    def invoke(self, payload: dict[str, object]) -> dict[str, object]:
        raise RuntimeError("agent exploded")


def test_answer_returns_the_assistant_reply(monkeypatch) -> None:
    """The service returns the assistant's reply text and nothing else."""
    fake = _FakeAgent()
    monkeypatch.setattr(LlmInterface, "_create_agent", lambda self: fake)
    service = ChatService(_race_state())

    assert service.answer("Who is leading?") == "Answer for [Lap 12] Who is leading?"


def test_answer_keeps_one_conversation_across_requests(monkeypatch) -> None:
    """Every answer sees the earlier turns, so one service holds one chat memory."""
    fake = _FakeAgent()
    monkeypatch.setattr(LlmInterface, "_create_agent", lambda self: fake)
    service = ChatService(_race_state(current_lap=8))

    service.answer("How are Hamilton's tyres?")
    service.answer("And Verstappen?")

    second_call = fake.calls[1]
    assert [message.content for message in second_call] == [
        "[Lap 8] How are Hamilton's tyres?",
        "[Lap 8] Answer for [Lap 8] How are Hamilton's tyres?",
        "[Lap 8] And Verstappen?",
    ]


def test_a_second_answer_waits_while_the_first_runs(monkeypatch) -> None:
    """While one answer runs, a second waits on the service lock instead of interleaving."""
    agent = _GatedAgent()
    monkeypatch.setattr(LlmInterface, "_create_agent", lambda self: agent)
    service = ChatService(_race_state())

    first = threading.Thread(target=service.answer, args=("First question",))
    second = threading.Thread(target=service.answer, args=("Second question",))
    first.start()
    assert agent.entered.wait(timeout=5)
    second.start()
    second.join(timeout=0.5)
    # The first answer still holds the service lock, so the second cannot finish.
    assert second.is_alive()
    agent.release.set()
    first.join(timeout=5)
    second.join(timeout=5)
    assert not first.is_alive()
    assert not second.is_alive()


def test_answer_translates_assistant_failures(monkeypatch) -> None:
    """A failing assistant surfaces as one service error instead of a framework one."""
    monkeypatch.setattr(LlmInterface, "_create_agent", lambda self: _FailingAgent())
    service = ChatService(_race_state())

    with pytest.raises(ChatServiceError):
        service.answer("Who is leading?")
