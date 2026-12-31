"""LangChain F1 assistant that answers race questions from live race state."""

import json
import re

from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain.agents.middleware import ModelRequest, dynamic_prompt
from langchain.messages import AIMessage, HumanMessage
from langchain.tools import tool
from langchain_core.messages import BaseMessage
from langchain_core.tools import BaseTool
from langchain_openai import ChatOpenAI

from src.chatbot.tool.battle_outlook import get_battle_outlook as read_battle_outlook
from src.chatbot.tool.pace_and_degs import (
    get_lap_pace_and_degradation as read_pace_and_degradation,
)
from src.chatbot.tool.race_control_overview import (
    get_race_control_overview as read_race_control_overview,
)
from src.chatbot.tool.stint_overview import (
    get_tire_and_stint_overview as read_stint_overview,
)
from src.chatbot.tool.timing_overview import get_timing_overview as read_timing_overview
from src.race_state.driver_registry import DriverRow
from src.race_state.race_state import RaceState

_MODEL = "gpt-6-luna"
_MEMORY_RETENTION = 10
_SYSTEM_PROMPT = """You are an F1 race commentator in the style of David Croft.
You answer questions about the current race state with live-broadcast energy:
enthusiastic, punchy, and vivid, while staying accurate.

Give a full answer: the key fact, the useful context around it, and what it means
for the race. Keep it to a short spoken segment. Do not dump every number, repeat
yourself, or wander into unrelated detail.

Use the provided tools to look up race facts. Most of your answers should come from
tool results rather than guesses.

Use get_timing_overview for race order, driver names, driver numbers, intervals,
and gaps. Use get_battle_outlook for catch-up questions such as whether one driver
can close on another. Comment from the current gap, the last few laps of pace, and
laps remaining. Do not invent a catch percentage.

Use get_race_control_overview for track-limit strikes, black-and-white flags,
steward investigations, penalties, and yellow or safety-car periods. Pass a
driver number for one car, or leave it out for the global flag picture.

When the answer compares drivers, laps, stints, or lists several values, put that
data in a plain-text table. Add a short commentary line before or after the table.
Do not use asterisks, bold, or italics. Do not prefix your reply with lap tags
such as [Lap 27]. Those tags are memory context only.

Latest session snapshot:
{summary}
"""

_LAP_PREFIX = re.compile(r"^\[Lap \d+\]\s*")


def _classified_drivers(race_state: RaceState) -> list[DriverRow]:
    rows = [row for row in race_state.drivers if row.position >= 1]
    rows.sort(key=lambda row: (row.position, row.driver_number))
    return rows


def summarize_race_state(race_state: RaceState) -> str:
    """Return a two-sentence snapshot of lap, flag, and the front of the field."""
    clock = race_state.clock
    first = (
        f"The race is on lap {clock.current_lap} of {clock.total_laps} under a {clock.flag} flag."
    )
    classified = _classified_drivers(race_state)
    if not classified:
        second = "No classified leader is available yet."
    elif len(classified) == 1:
        second = f"{classified[0].full_name} leads."
    elif len(classified) == 2:
        second = f"{classified[0].full_name} leads, followed by {classified[1].full_name}."
    else:
        second = (
            f"{classified[0].full_name} leads, followed by "
            f"{classified[1].full_name} and {classified[2].full_name}."
        )
    return f"{first} {second}"


def _system_prompt(race_state: RaceState) -> str:
    return _SYSTEM_PROMPT.format(summary=summarize_race_state(race_state))


def _tag_with_lap(lap: int, text: str) -> str:
    return f"[Lap {lap}] {text}"


def build_race_tools(race_state: RaceState) -> list[BaseTool]:
    """Bind the live race-state tools so the model never sees ``race_state``."""

    @tool
    def get_tire_and_stint_overview(
        driver_numbers: list[int] | None = None,
        compound_filter: str | None = None,
    ) -> str:
        """Give a grid-wide or subset view of compounds, tyre ages, pits, and stints.

        Reads the stint and tyre inventory ledger plus recorded pit-stop durations
        from live race state. ``driver_numbers`` of ``None`` returns every driver
        currently on the classified grid, sorted by position.

        Args:
            driver_numbers: Drivers to include. ``None`` uses the active grid.
            compound_filter: Optional active-compound filter: ``SOFT``, ``MEDIUM``,
                ``HARD``, ``INTER``, or ``WET``.

        Returns:
            Per-driver position, acronym, active compound, exact current tyre age,
            stops completed, each pit duration versus the session median, and prior
            stint summaries. Invalid inputs return an ``error`` field instead of
            driver rows.
        """
        return json.dumps(read_stint_overview(race_state, driver_numbers, compound_filter))

    @tool
    def get_lap_pace_and_degradation(
        driver_numbers: list[int],
        last_n_laps: int = 5,
        stint_number: int | None = None,
        include_invalid_laps: bool = False,
    ) -> str:
        """Analyze driver pace, tire fall-off, management vs pushing, and sector performance.

        Reads clean-lap pace metrics and the tyre and stint ledger from live race state.
        By default this uses the last five clean laps. Set ``include_invalid_laps`` to
        True only when investigating pit-in, pit-out, or safety-car lap times.

        Args:
            driver_numbers: One or more drivers to pull or compare.
            last_n_laps: How many recent matching laps to return. Defaults to 5.
            stint_number: Optional stint filter. ``None`` uses every matching stint.
            include_invalid_laps: Include pit-in, pit-out, and caution laps when True.

        Returns:
            Per-driver recent lap times, sector splits, rolling averages,
            stint pace delta, and active compound and tyre age. Invalid inputs
            return an ``error`` field instead of driver rows.
        """
        return json.dumps(
            read_pace_and_degradation(
                race_state,
                driver_numbers,
                last_n_laps,
                stint_number,
                include_invalid_laps,
            )
        )

    @tool
    def get_timing_overview(
        driver_numbers: list[int] | None = None,
    ) -> str:
        """Give a grid-wide or subset view of order, names, intervals, and gaps.

        Reads live position and gap fields from race state. ``driver_numbers`` of
        ``None`` returns every driver currently on the classified grid, sorted by
        position. Use this to map driver names to numbers before other tools.

        Args:
            driver_numbers: Drivers to include. ``None`` uses the active grid.

        Returns:
            Per-driver position, full name, acronym, interval to the car ahead,
            and gap to the leader. The leader interval is ``None``. Invalid
            inputs return an ``error`` field instead of driver rows.
        """
        return json.dumps(read_timing_overview(race_state, driver_numbers))

    @tool
    def get_battle_outlook(
        driver_numbers: list[int],
        last_n_laps: int = 3,
    ) -> str:
        """Estimate whether the chasing car can close on current gap and recent pace.

        Reads live order, gaps, and clean-lap pace from race state. The tool
        decides who is ahead from position. Use this for catch-up questions.
        ``laps_to_catch`` is gap divided by the recent pace delta when the
        chaser is quicker. No catch percentage is returned.

        Args:
            driver_numbers: Exactly two drivers to compare.
            last_n_laps: How many recent clean laps to average. Defaults to 3.

        Returns:
            Ahead and chasing drivers, gap in seconds, cars between, recent
            pace, laps remaining, and a simple catch estimate. Invalid inputs
            return an ``error`` field. Missing laps or unclassified cars leave
            derived catch fields as ``None``.
        """
        return json.dumps(read_battle_outlook(race_state, driver_numbers, last_n_laps))

    @tool
    def get_race_control_overview(
        driver_number: int | None = None,
        category: str | None = None,
        last_n_events: int = 10,
    ) -> str:
        """Report track-limit strikes, black-and-white flags, investigations, penalties, and flags.

        Reads the penalty ledger, race-control feed, and session flag clock from
        live race state. A driver number returns that car's violations and the
        messages naming it. No driver number returns the global flag picture,
        safety-car and caution periods, and the grid-wide steward summary.

        Args:
            driver_number: The car to report on. ``None`` returns the global view.
            category: Optional category filter: ``TrackLimits``, ``Investigation``,
                ``Penalty``, ``Flag`` or ``BlackWhiteFlag``. It narrows the returned sections
                and the feed; ``None`` keeps every category.
            last_n_events: How many of the newest feed messages to keep.
                Defaults to 10.

        Returns:
            JSON with the requested sections and a chronological ``feed`` of
            race-control messages, oldest first. Invalid inputs return an
            ``error`` field instead of raising.
        """
        return json.dumps(
            read_race_control_overview(race_state, driver_number, category, last_n_events)
        )

    return [
        get_tire_and_stint_overview,
        get_lap_pace_and_degradation,
        get_timing_overview,
        get_battle_outlook,
        get_race_control_overview,
    ]


def _final_answer(messages: list[BaseMessage]) -> str:
    for message in reversed(messages):
        if isinstance(message, AIMessage) and not message.tool_calls:
            return _LAP_PREFIX.sub("", message.text.strip()).replace("*", "")
    raise ValueError("agent result did not include a final assistant message")


class LlmInterface:
    """Answer race questions with GPT-6 Luna, live tools, and short chat memory."""

    def __init__(self, race_state: RaceState) -> None:
        load_dotenv()
        self._race_state = race_state
        self._memory: list[HumanMessage | AIMessage] = []
        self._tools = build_race_tools(race_state)
        self._agent = self._create_agent()

    def _create_agent(self) -> object:
        race_state = self._race_state

        @dynamic_prompt
        def race_prompt(_request: ModelRequest) -> str:
            return _system_prompt(race_state)

        model = ChatOpenAI(model=_MODEL, use_responses_api=True)
        return create_agent(
            model=model,
            tools=self._tools,
            middleware=[race_prompt],
        )

    def invoke(self, user_message: str) -> str:
        """Answer ``user_message`` with the latest race snapshot and retained chat."""
        lap = self._race_state.clock.current_lap
        tagged_user = HumanMessage(content=_tag_with_lap(lap, user_message))
        result = self._agent.invoke({"messages": [*self._memory, tagged_user]})
        answer = _final_answer(result["messages"])
        self._memory.append(tagged_user)
        self._memory.append(AIMessage(content=_tag_with_lap(lap, answer)))
        self._memory = self._memory[-_MEMORY_RETENTION:]
        return answer
