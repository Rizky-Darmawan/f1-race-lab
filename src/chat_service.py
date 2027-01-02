"""Answer user messages from the live race state for the web app."""

import threading

from src.chatbot.llm_interface import LlmInterface
from src.race_state.race_state import RaceState


class ChatServiceError(RuntimeError):
    """The assistant failed to produce an answer."""


class ChatService:
    """Answer race questions from a live race state with one shared chat memory.

    One ``LlmInterface`` is bound for the service's lifetime, so conversation
    memory spans requests. Answers are serialized with a lock because the
    interface and its memory are not thread-safe, and web requests each run
    on their own worker thread.
    """

    def __init__(self, race_state: RaceState) -> None:
        self._assistant = LlmInterface(race_state)
        self._lock = threading.Lock()

    def answer(self, user_message: str) -> str:
        """Return the assistant's reply to ``user_message``.

        Raises ``ChatServiceError`` when the assistant fails to answer, so
        callers handle one failure type instead of every framework error.
        """
        with self._lock:
            try:
                return self._assistant.invoke(user_message)
            except Exception as error:
                raise ChatServiceError("the assistant failed to answer") from error
