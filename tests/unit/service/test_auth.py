import base64
import hmac

import pytest


def test_local_token_is_stable_and_has_32_random_bytes():
    from src.service.auth import MemoryTokenStore

    store = MemoryTokenStore()
    token = store.load_or_create("default")
    assert len(base64.urlsafe_b64decode(token + "=")) == 32
    assert store.load_or_create("default") == token
    assert store.load_or_create("another") != token


def test_local_auth_checks_bearer_and_origin(monkeypatch):
    from src.service.auth import AuthenticationError, LocalAuthenticator, MemoryTokenStore

    token = MemoryTokenStore().load_or_create("default")
    compared = []
    compare = hmac.compare_digest

    def record(a, b):
        compared.append((a, b))
        return compare(a, b)

    monkeypatch.setattr(hmac, "compare_digest", record)
    auth = LocalAuthenticator(token, port=8765)
    auth.authorize(f"Bearer {token}", None)
    auth.authorize(f"bearer {token}", "http://127.0.0.1:8765")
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
    from src.service.auth import AuthenticationError, LocalAuthenticator

    with pytest.raises(AuthenticationError) as error:
        LocalAuthenticator("private-invalid-value", port=8765)
    assert "private-invalid-value" not in str(error.value)
    assert "agent-harness.local" not in str(error.value)
