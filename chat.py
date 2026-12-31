"""Build the replay race state and start a CLI chatbot."""

from config import SESSION_KEY, START
from src.chatbot.llm_interface import LlmInterface, summarize_race_state
from src.race_state.race_state import RaceState

_EXIT_COMMANDS = frozenset({"exit", "quit"})


def main() -> None:
    """Build the race state, then answer race questions until the user quits."""
    print("Building race state...")
    race_state = RaceState.create(SESSION_KEY, START)
    assistant = LlmInterface(race_state)
    print(summarize_race_state(race_state))
    print("Ask a race question. Type quit to exit.")
    while True:
        try:
            user_message = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not user_message:
            continue
        if user_message.lower() in _EXIT_COMMANDS:
            break
        print(assistant.invoke(user_message))
        print()


if __name__ == "__main__":
    main()
