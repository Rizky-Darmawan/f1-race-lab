"""Serve the live grid as a Server-Sent Events stream and answer chat requests."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.sse import EventSourceResponse
from pydantic import BaseModel, Field, field_validator

from src.chat_service import ChatService, ChatServiceError
from src.message_store import MessageStore
from src.subscriber import Subscriber


class ChatRequest(BaseModel):
    """One user message to answer from the live race state."""

    message: str = Field(min_length=1)

    @field_validator("message")
    @classmethod
    def _strip_and_reject_blank(cls, value: str) -> str:
        """Trim surrounding whitespace and refuse blank messages."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("message must not be blank")
        return stripped


class ChatResponse(BaseModel):
    """Request status plus the assistant's reply text."""

    status: Literal["ok", "error"]
    reply: str


def create_app(subscriber: Subscriber, store: MessageStore, chat_service: ChatService) -> FastAPI:
    """Stream one shared MQTT listener to every client on ``/timing``.

    A second task writes the stored messages to the in-memory database in batches.
    It is stopped after the listener, then flushes what is left.

    ``POST /chat`` answers one user message from the same live race state. The
    assistant runs on a worker thread, so a slow answer never stalls the timing
    stream, and an assistant failure answers with status ``error`` and HTTP 500.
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

    @app.post("/chat", response_model=ChatResponse)
    async def chat(request: ChatRequest) -> ChatResponse | JSONResponse:
        try:
            reply = await asyncio.to_thread(chat_service.answer, request.message)
        except ChatServiceError:
            return JSONResponse(
                status_code=500,
                content=ChatResponse(status="error", reply="").model_dump(),
            )
        return ChatResponse(status="ok", reply=reply)

    return app
