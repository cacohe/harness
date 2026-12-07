from __future__ import annotations

import hmac
import secrets
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta
from threading import RLock
from typing import TypeVar

from src.core.ids import Clock

_AUTHENTICATION_FAILED = "Browser session authentication failed"
_RecordT = TypeVar("_RecordT")


class BrowserSessionError(ValueError):
    """A deliberately generic browser-session authentication failure."""


@dataclass(frozen=True)
class _BootstrapGrant:
    profile_id: str
    expires_at: datetime


@dataclass(frozen=True)
class _BrowserToken:
    profile_id: str
    expires_at: datetime


class BrowserSessionManager:
    def __init__(
        self,
        profile_id: str,
        clock: Clock,
        *,
        bootstrap_ttl_seconds: int = 60,
        token_ttl_seconds: int = 43_200,
        max_grants: int = 32,
        max_tokens: int = 32,
    ) -> None:
        if bootstrap_ttl_seconds <= 0 or token_ttl_seconds <= 0:
            raise ValueError("Browser session lifetimes must be positive")
        if max_grants <= 0 or max_tokens <= 0:
            raise ValueError("Browser session limits must be positive")
        self._profile_id = profile_id
        self._clock = clock
        self._bootstrap_ttl = timedelta(seconds=bootstrap_ttl_seconds)
        self._token_ttl = timedelta(seconds=token_ttl_seconds)
        self._max_grants = max_grants
        self._max_tokens = max_tokens
        self._grants: OrderedDict[str, _BootstrapGrant] = OrderedDict()
        self._tokens: OrderedDict[str, _BrowserToken] = OrderedDict()
        self._lock = RLock()

    def issue_bootstrap(self) -> str:
        with self._lock:
            now = self._clock.now()
            self._prune_expired(now)
            grant = self._new_secret(self._grants)
            self._grants[grant] = _BootstrapGrant(
                profile_id=self._profile_id,
                expires_at=now + self._bootstrap_ttl,
            )
            self._evict_oldest(self._grants, self._max_grants)
            return grant

    def exchange(self, grant: str, *, origin: str | None, port: int) -> tuple[str, datetime]:
        if origin != f"http://127.0.0.1:{port}" or not isinstance(grant, str):
            raise BrowserSessionError(_AUTHENTICATION_FAILED)
        with self._lock:
            now = self._clock.now()
            self._prune_expired(now)
            record = self._grants.pop(grant, None)
            if record is None or record.profile_id != self._profile_id:
                raise BrowserSessionError(_AUTHENTICATION_FAILED)
            token = self._new_secret(self._tokens)
            expires_at = now + self._token_ttl
            self._tokens[token] = _BrowserToken(
                profile_id=self._profile_id,
                expires_at=expires_at,
            )
            self._evict_oldest(self._tokens, self._max_tokens)
            return token, expires_at

    def authorize(self, token: str) -> datetime | None:
        if not isinstance(token, str):
            return None
        with self._lock:
            self._prune_expired(self._clock.now())
            stored = self._matching_token(token)
            if stored is None or stored.profile_id != self._profile_id:
                return None
            return stored.expires_at

    def revoke_all(self) -> None:
        """Retire the closed desktop window's grants and tokens before reconnecting."""
        with self._lock:
            self._grants.clear()
            self._tokens.clear()

    def revoke(self, token: str) -> None:
        if not isinstance(token, str):
            return
        with self._lock:
            for candidate in tuple(self._tokens):
                if hmac.compare_digest(candidate, token):
                    self._tokens.pop(candidate, None)
                    return

    def _matching_token(self, token: str) -> _BrowserToken | None:
        for candidate, record in self._tokens.items():
            if hmac.compare_digest(candidate, token):
                return record
        return None

    @staticmethod
    def _new_secret(records: OrderedDict[str, _RecordT]) -> str:
        while True:
            value = secrets.token_urlsafe(32)
            if value not in records:
                return value

    @staticmethod
    def _evict_oldest(records: OrderedDict[str, _RecordT], limit: int) -> None:
        while len(records) > limit:
            records.popitem(last=False)

    def _prune_expired(self, now: datetime) -> None:
        for grant, grant_record in tuple(self._grants.items()):
            if grant_record.expires_at <= now:
                self._grants.pop(grant, None)
        for token, token_record in tuple(self._tokens.items()):
            if token_record.expires_at <= now:
                self._tokens.pop(token, None)
