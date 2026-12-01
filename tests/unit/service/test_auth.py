import base64
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from src.service.auth import (
    AuthenticatedPrincipal,
    AuthenticationError,
    CredentialKind,
    LocalAuthenticator,
    MemoryTokenStore,
)
from src.service.browser_sessions import BrowserSessionManager


@dataclass
class MutableClock:
    current: datetime

    def now(self) -> datetime:
        return self.current

    def monotonic(self) -> float:
        return 0.0


def test_local_token_is_stable_and_has_32_random_bytes():
    store = MemoryTokenStore()
    token = store.load_or_create("default")
    assert len(base64.urlsafe_b64decode(token + "=")) == 32
    assert store.load_or_create("default") == token
    assert store.load_or_create("another") != token


def test_local_auth_checks_bearer_and_origin(monkeypatch):
    token = MemoryTokenStore().load_or_create("default")
    compared = []
    compare = hmac.compare_digest

    def record(a, b):
        compared.append((a, b))
        return compare(a, b)

    monkeypatch.setattr(hmac, "compare_digest", record)
    auth = LocalAuthenticator(token, port=8765)
    first = auth.authorize(f"Bearer {token}", None)
    second = auth.authorize(f"bearer {token}", "http://127.0.0.1:8765")
    assert first == second == AuthenticatedPrincipal("default", CredentialKind.KEYRING, None)
    assert len(compared) == 2
    for header, origin in (
        (None, None),
        ("Bearer invalid", None),
        (f"Bearer {token}", "null"),
        (f"Bearer {token}", "https://example.org"),
        (f"Bearer {token}", "http://127.0.0.1:8766"),
    ):
        with pytest.raises(AuthenticationError):
            auth.authorize(header, origin)


def test_invalid_token_error_does_not_echo_token():
    with pytest.raises(AuthenticationError) as error:
        LocalAuthenticator("private-invalid-value", port=8765)
    assert "private-invalid-value" not in str(error.value)
    assert "agent-harness.local" not in str(error.value)


def test_local_auth_accepts_valid_browser_token_and_exposes_expiry():
    clock = MutableClock(datetime(2026, 12, 1, tzinfo=UTC))
    sessions = BrowserSessionManager("daily", clock)
    keyring_token = MemoryTokenStore().load_or_create("daily")
    auth = LocalAuthenticator(
        keyring_token, port=8765, profile_id="daily", browser_sessions=sessions
    )
    grant = sessions.issue_bootstrap()
    browser_token, expires_at = sessions.exchange(
        grant, origin="http://127.0.0.1:8765", port=8765
    )

    principal = auth.authorize(
        f"Bearer {browser_token}", "http://127.0.0.1:8765"
    )

    assert principal == AuthenticatedPrincipal(
        "daily", CredentialKind.BROWSER, expires_at
    )
    with pytest.raises(AuthenticationError):
        auth.authorize(f"Bearer {browser_token}", None)


def test_local_auth_rejects_expired_browser_token():
    clock = MutableClock(datetime(2026, 12, 1, tzinfo=UTC))
    sessions = BrowserSessionManager("default", clock)
    keyring_token = MemoryTokenStore().load_or_create("default")
    auth = LocalAuthenticator(keyring_token, port=8765, browser_sessions=sessions)
    grant = sessions.issue_bootstrap()
    browser_token, expires_at = sessions.exchange(
        grant, origin="http://127.0.0.1:8765", port=8765
    )
    clock.current = expires_at

    with pytest.raises(AuthenticationError):
        auth.authorize(f"Bearer {browser_token}", "http://127.0.0.1:8765")
