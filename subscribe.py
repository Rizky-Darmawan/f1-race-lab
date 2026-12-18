import uvicorn

from config import SESSION_KEY, START
from src.fastapi_app import create_app
from src.historical.backfill import Backfill
from src.initial_state import InitialState
from src.message_store import MessageStore
from src.reference.tables import ReferenceTables
from src.subscriber import Subscriber

HOST = "127.0.0.1"
PORT = 1883
API_PORT = 8000
TOPICS = ["interval", "lap", "position", "overtake", "pit", "stint"]

if __name__ == "__main__":
    live_grid = InitialState(SESSION_KEY, START).create()
    store = MessageStore()
    subscriber = Subscriber(HOST, PORT, TOPICS, live_grid, store)
    ReferenceTables(store, SESSION_KEY).load()
    Backfill(store, SESSION_KEY, START).load()
    subscriber.publish_grid_snapshot(START.isoformat())
    uvicorn.run(create_app(subscriber, store), host=HOST, port=API_PORT)
