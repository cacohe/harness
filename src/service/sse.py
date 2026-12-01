from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime

from src.service.control_store import SQLiteControlStore
from src.service.serialization import event_view


def cursor(value: str | None) -> int:
    if value is None:
        return 0
    if len(value) > 19 or not value.isascii() or not value.isdecimal():
        raise ValueError("Invalid event cursor")
    result = int(value)
    if result > (1 << 63) - 1:
        raise ValueError("Invalid event cursor")
    return result


async def event_stream(
    store: SQLiteControlStore,
    run_id: str,
    after_id: int,
    *,
    poll_seconds: float,
    is_settled: Callable[[], Awaitable[bool]],
    expires_at: datetime | None = None,
) -> AsyncIterator[bytes]:
    loop = asyncio.get_running_loop()
    deadline: float | None = None
    remaining: float | None = None
    if expires_at is not None:
        remaining = (expires_at - datetime.now(UTC)).total_seconds()
        if remaining <= 0:
            return
        deadline = loop.time() + remaining
    stream = _unbounded_event_stream(
        store,
        run_id,
        after_id,
        poll_seconds=poll_seconds,
        is_settled=is_settled,
        expires_at_monotonic=deadline,
    )
    if expires_at is None:
        async for chunk in stream:
            yield chunk
        return
    try:
        assert remaining is not None
        async with asyncio.timeout(remaining):
            async for chunk in stream:
                yield chunk
    except TimeoutError:
        return


async def _unbounded_event_stream(
    store: SQLiteControlStore,
    run_id: str,
    after_id: int,
    *,
    poll_seconds: float,
    is_settled: Callable[[], Awaitable[bool]],
    expires_at_monotonic: float | None = None,
) -> AsyncIterator[bytes]:
    loop = asyncio.get_running_loop()
    heartbeat = loop.time() + 15
    while True:
        events = await store.read_events(run_id=run_id, after_id=after_id, limit=128)
        for event in events:
            data = json.dumps(event_view(event), ensure_ascii=True, separators=(",", ":"))
            after_id = event.event_id
            if expires_at_monotonic is not None and loop.time() >= expires_at_monotonic:
                return
            yield f"id: {after_id}\nevent: {event.kind}\ndata: {data}\n\n".encode("ascii")
        if events:
            heartbeat = loop.time() + 15
            continue
        if await is_settled():
            # An observer may have finished between the empty read and the settled check.
            if not await store.read_events(run_id=run_id, after_id=after_id, limit=1):
                return
            continue
        if loop.time() >= heartbeat:
            if expires_at_monotonic is not None and loop.time() >= expires_at_monotonic:
                return
            yield b": heartbeat\n\n"
            heartbeat = loop.time() + 15
        await asyncio.sleep(poll_seconds)
