"""Serve the live grid as a Server-Sent Events stream."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.sse import EventSourceResponse

from src.message_store import MessageStore
from src.subscriber import Subscriber


def create_app(subscriber: Subscriber, store: MessageStore) -> FastAPI:
    """Stream one shared MQTT listener to every client on `/timing`.

    A second task writes the stored messages to the in-memory database in batches.
    It is stopped after the listener, then flushes what is left.
    """

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        listen_task = asyncio.create_task(subscriber.listen())
        store_task = asyncio.create_task(store.run())
        try:
            yield
        finally:
            listen_task.cancel()
            store_task.cancel()
            for task in (listen_task, store_task):
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            await store.close()

    app = FastAPI(lifespan=lifespan)

    @app.get("/timing", response_class=EventSourceResponse)
    async def timing() -> AsyncIterator[dict[str, object]]:
        async for payload in subscriber.events():
            yield payload

    return app
