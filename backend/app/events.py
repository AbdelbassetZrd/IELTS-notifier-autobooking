"""Thread-safe event bus: the scheduler thread publishes, WebSocket clients receive."""
from __future__ import annotations

import asyncio
import json
import logging
import threading
from datetime import date, datetime

log = logging.getLogger("ielts.events")


def _default(o):
    if isinstance(o, (datetime, date)):
        return o.isoformat()
    raise TypeError(type(o))


class EventBus:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._queues: set[asyncio.Queue] = set()
        self._lock = threading.Lock()

    def attach(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=500)
        with self._lock:
            self._queues.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        with self._lock:
            self._queues.discard(q)

    def publish(self, event_type: str, **data) -> None:
        """Callable from any thread."""
        msg = json.dumps({"type": event_type, "at": datetime.now(), **data}, default=_default)
        if self._loop is None or self._loop.is_closed():
            return
        self._loop.call_soon_threadsafe(self._fanout, msg)

    def _fanout(self, msg: str) -> None:
        with self._lock:
            queues = list(self._queues)
        for q in queues:
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                log.warning("WebSocket client too slow, dropping event")


bus = EventBus()
