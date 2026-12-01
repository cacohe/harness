import asyncio
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta


def test_event_stream_does_not_emit_an_event_serialized_after_deadline(monkeypatch):
    from src.service.sse import event_stream

    @dataclass
    class Event:
        event_id: int = 1
        kind: str = "run.advanced"

    class Store:
        async def read_events(self, *, run_id, after_id, limit):
            return [Event()] if after_id == 0 else []

    def slow_view(event):
        time.sleep(0.08)
        return {"event_id": event.event_id}

    monkeypatch.setattr("src.service.sse.event_view", slow_view)

    async def scenario():
        async def unsettled():
            return False

        stream = event_stream(
            Store(),
            "run",
            0,
            poll_seconds=0.01,
            is_settled=unsettled,
            expires_at=datetime.now(UTC) + timedelta(milliseconds=30),
        )
        assert [chunk async for chunk in stream] == []

    asyncio.run(scenario())
