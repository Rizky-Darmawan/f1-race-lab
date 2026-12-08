"""Serve the live grid as a Server-Sent Events stream."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.sse import EventSourceResponse

from src.lap_embedder import LapEmbedder
from src.subscriber import Subscriber


def create_app(subscriber: Subscriber) -> FastAPI:
    """Stream one shared MQTT listener to every client on `/timing`.

    A second task embeds each batch of finished laps. Its database lasts for
    this process and is removed when the process stops.
    """

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        embedder = LapEmbedder(subscriber.finished_laps)
        listen_task = asyncio.create_task(subscriber.listen())
        embed_task = asyncio.create_task(embedder.run())
        try:
            yield
        finally:
            listen_task.cancel()
            embed_task.cancel()
            for task in (listen_task, embed_task):
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            embedder.cleanup_local_db()

    app = FastAPI(lifespan=lifespan)

    @app.get("/timing", response_class=EventSourceResponse)
    async def timing() -> AsyncIterator[dict[str, object]]:
        async for payload in subscriber.events():
            yield payload

    return app
