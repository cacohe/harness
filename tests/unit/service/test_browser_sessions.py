import base64
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from src.service.browser_sessions import BrowserSessionError, BrowserSessionManager


@dataclass
class MutableClock:
    current: datetime

    def now(self) -> datetime:
        return self.current

    def monotonic(self) -> float:
        return 0.0

    def advance(self, **delta: float) -> None:
        self.current += timedelta(**delta)


def _decoded_bytes(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def _manager(clock: MutableClock, **overrides: int) -> BrowserSessionManager:
    return BrowserSessionManager("default", clock, **overrides)


def test_bootstrap_is_single_use_and_expires_after_60_seconds() -> None:
    clock = MutableClock(datetime(2026, 12, 1, tzinfo=UTC))
    manager = _manager(clock)

    grant = manager.issue_bootstrap()
    assert len(_decoded_bytes(grant)) == 32

    token, expires_at = manager.exchange(
        grant, origin="http://127.0.0.1:8765", port=8765
    )
    assert len(_decoded_bytes(token)) == 32
    assert expires_at == clock.current + timedelta(hours=12)

    with pytest.raises(BrowserSessionError, match="Browser session authentication failed"):
        manager.exchange(grant, origin="http://127.0.0.1:8765", port=8765)

    expiring_grant = manager.issue_bootstrap()
    clock.advance(seconds=60)
    with pytest.raises(BrowserSessionError, match="Browser session authentication failed"):
        manager.exchange(expiring_grant, origin="http://127.0.0.1:8765", port=8765)


def test_browser_token_expires_at_absolute_12_hour_deadline() -> None:
    clock = MutableClock(datetime(2026, 12, 1, tzinfo=UTC))
    manager = _manager(clock)
    grant = manager.issue_bootstrap()
    token, deadline = manager.exchange(
        grant, origin="http://127.0.0.1:8765", port=8765
    )

    clock.current = deadline - timedelta(microseconds=1)
    assert manager.authorize(token) == deadline

    clock.current = deadline
    assert manager.authorize(token) is None


def test_browser_session_storage_evicts_oldest_unused_entries() -> None:
    clock = MutableClock(datetime(2026, 12, 1, tzinfo=UTC))
    manager = _manager(clock, max_grants=2, max_tokens=2)

    first_grant = manager.issue_bootstrap()
    second_grant = manager.issue_bootstrap()
    third_grant = manager.issue_bootstrap()

    with pytest.raises(BrowserSessionError):
        manager.exchange(first_grant, origin="http://127.0.0.1:8765", port=8765)

    first_token, _ = manager.exchange(
        second_grant, origin="http://127.0.0.1:8765", port=8765
    )
    second_token, _ = manager.exchange(
        third_grant, origin="http://127.0.0.1:8765", port=8765
    )
    fourth_grant = manager.issue_bootstrap()
    third_token, _ = manager.exchange(
        fourth_grant, origin="http://127.0.0.1:8765", port=8765
    )

    assert manager.authorize(first_token) is None
    assert manager.authorize(second_token) is not None
    assert manager.authorize(third_token) is not None


def test_exchange_requires_exact_loopback_origin() -> None:
    clock = MutableClock(datetime(2026, 12, 1, tzinfo=UTC))
    manager = _manager(clock)
    grant = manager.issue_bootstrap()

    for origin in (
        None,
        "http://localhost:8765",
        "http://127.0.0.1:8766",
        "https://127.0.0.1:8765",
        "http://127.0.0.1:8765/",
    ):
        with pytest.raises(BrowserSessionError):
            manager.exchange(grant, origin=origin, port=8765)

    token, _ = manager.exchange(grant, origin="http://127.0.0.1:8765", port=8765)
    assert manager.authorize(token) is not None


def test_errors_never_echo_grants_or_tokens() -> None:
    clock = MutableClock(datetime(2026, 12, 1, tzinfo=UTC))
    manager = _manager(clock)
    grant = manager.issue_bootstrap()
    clock.advance(seconds=60)

    with pytest.raises(BrowserSessionError) as expired:
        manager.exchange(grant, origin="http://127.0.0.1:8765", port=8765)
    with pytest.raises(BrowserSessionError) as unknown:
        manager.exchange("unknown-secret", origin="http://127.0.0.1:8765", port=8765)

    assert str(expired.value) == str(unknown.value) == "Browser session authentication failed"
    assert grant not in str(expired.value)
    assert "unknown-secret" not in str(unknown.value)
    assert manager.authorize("browser-token-secret") is None

