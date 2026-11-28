from __future__ import annotations

import hmac
import re
import secrets
from importlib import import_module
from typing import Protocol

from src.core.ids import ProfileId

_KEYRING_SERVICE = "agent-harness.local"
_TOKEN = re.compile(r"[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]")


class AuthenticationError(ValueError):
    def __init__(self, *, origin_rejected: bool = False) -> None:
        self.origin_rejected = origin_rejected
        super().__init__("Local request authorization failed")


class TokenStore(Protocol):
    def load_or_create(self, profile_id: str) -> str: ...


def _validate_token(token: object) -> str:
    if not isinstance(token, str) or _TOKEN.fullmatch(token) is None:
        raise AuthenticationError
    return token


class MemoryTokenStore:
    def __init__(self) -> None:
        self._tokens: dict[str, str] = {}

    def load_or_create(self, profile_id: str) -> str:
        key = ProfileId(profile_id).value
        if key not in self._tokens:
            self._tokens[key] = secrets.token_urlsafe(32)
        return self._tokens[key]


class KeyringTokenStore:
    def load_or_create(self, profile_id: str) -> str:
        key = ProfileId(profile_id).value
        try:
            keyring = import_module("keyring.backends.Windows").WinVaultKeyring()
            keyring.persist = "local machine"
            token = keyring.get_password(_KEYRING_SERVICE, key)
            if token is None:
                token = secrets.token_urlsafe(32)
                keyring.set_password(_KEYRING_SERVICE, key, token)
        except Exception:
            raise AuthenticationError from None
        return _validate_token(token)


def allowed_origin(origin: str | None, port: int) -> bool:
    return origin is None or origin == f"http://127.0.0.1:{port}"


class LocalAuthenticator:
    def __init__(self, token: str, *, port: int) -> None:
        self._token = _validate_token(token)
        self._port = port

    def authorize(self, authorization: str | None, origin: str | None) -> None:
        if not allowed_origin(origin, self._port):
            raise AuthenticationError(origin_rejected=True)
        scheme, _, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or _TOKEN.fullmatch(token) is None:
            raise AuthenticationError
        if not hmac.compare_digest(token, self._token):
            raise AuthenticationError
