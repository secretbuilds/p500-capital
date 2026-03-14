"""EventBus: pub/sub for SSE streaming to web dashboard clients.

Subscribers receive a dedicated asyncio.Queue. The bus publishes
events to all active queues using non-blocking put (drops on full
to prevent slow clients from back-pressuring the system).
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from starlette.requests import Request
from sse_starlette.sse import EventSourceResponse

logger = logging.getLogger(__name__)

_DEFAULT_MAX_QUEUE_SIZE = 256


class EventBus:
    """Simple in-process pub/sub for SSE event distribution.

    Thread-safe within a single asyncio event loop.
    """

    def __init__(self, max_queue_size: int = _DEFAULT_MAX_QUEUE_SIZE) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._max_queue_size = max_queue_size

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        """Create and return a new subscriber queue."""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(
            maxsize=self._max_queue_size,
        )
        self._subscribers = self._subscribers | {queue}
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        """Remove a subscriber queue."""
        self._subscribers = self._subscribers - {queue}

    def publish(self, event: dict[str, Any]) -> None:
        """Push *event* to every subscriber queue (non-blocking).

        If a subscriber queue is full the event is silently dropped
        for that subscriber — this prevents a slow client from
        blocking the entire event pipeline.
        """
        for queue in self._subscribers:
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                logger.debug(
                    "Dropping event for slow subscriber: %s",
                    event.get("event_type", "unknown"),
                )

    @property
    def subscriber_count(self) -> int:
        """Number of active subscribers."""
        return len(self._subscribers)


async def sse_endpoint(request: Request, bus: EventBus) -> EventSourceResponse:
    """SSE endpoint that streams events from the EventBus.

    Each connected client gets its own queue. The queue is cleaned up
    when the client disconnects.
    """
    queue = bus.subscribe()

    async def generate():  # noqa: ANN202
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=30.0)
                    yield {
                        "event": event.get("event_type", "update"),
                        "data": json.dumps(event, default=str),
                    }
                except asyncio.TimeoutError:
                    # Send keepalive comment to prevent proxy timeouts
                    yield {"comment": "keepalive"}
        finally:
            bus.unsubscribe(queue)

    return EventSourceResponse(generate())
