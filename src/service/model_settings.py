"""Desktop model preferences. Only the system credential store holds provider keys."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from importlib import import_module
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from src.adapters.model.litellm import LiteLLMModelGateway
from src.core.context.model import ModelRequest, ModelResponse
from src.core.execution.errors import ModelAccessError, RunErrorCode
from src.service.instance_lock import SingleInstanceLock

_DEFAULTS = {
    "openai": ("OPENAI_API_KEY", "https://api.openai.com/v1"),
    "anthropic": ("ANTHROPIC_API_KEY", "https://api.anthropic.com/v1/messages"),
}


class SettingsError(ValueError):
    """Contains only public, user-actionable text."""


@dataclass(frozen=True)
class Endpoint:
    model: str
    api_base: str = ""

    @property
    def provider(self) -> str:
        return self.model.partition("/")[0]

    @classmethod
    def parse(cls, model: str, api_base: str) -> Endpoint:
        if not isinstance(model, str) or not isinstance(api_base, str):
            raise SettingsError("Invalid model or base URL.")
        model = model.strip()
        if not re.fullmatch(r"(openai|anthropic)/[A-Za-z0-9][A-Za-z0-9._:/-]{0,230}", model):
            raise SettingsError("Enter an openai/ or anthropic/ model name.")
        base = api_base.strip()
        if base:
            if not model.startswith("openai/"):
                raise SettingsError("Custom endpoints require an openai/ compatible model.")
            url = urlsplit(base)
            if (
                not url.hostname
                or url.username is not None
                or url.password is not None
                or url.query
                or url.fragment
                or url.port == 0
                or len(base) > 2048
                or "\\" in base
                or any(ord(c) <= 32 for c in base)
                or not (
                    url.scheme == "https"
                    or url.scheme == "http"
                    and url.hostname in {"localhost", "127.0.0.1", "::1"}
                )
            ):
                raise SettingsError(
                    "Use an HTTPS base URL or an HTTP loopback URL without credentials."
                )
            host = f"[{url.hostname}]" if ":" in url.hostname else url.hostname
            if url.port and url.port != (443 if url.scheme == "https" else 80):
                host += f":{url.port}"
            base = f"{url.scheme}://{host}{url.path.rstrip('/')}"
        return cls(model, base)


def _vault():
    backend = {"win32": ("Windows", "WinVaultKeyring"), "darwin": ("macOS", "Keyring")}.get(
        sys.platform, ("SecretService", "Keyring")
    )
    vault = getattr(import_module(f"keyring.backends.{backend[0]}"), backend[1])()
    if sys.platform == "win32":
        vault.persist = "local machine"
    return vault


def _credential(scope: str, action: str, key: str = "") -> str | None:
    try:
        vault = _vault()
        service = f"agent-harness.model.{scope}"
        if action == "set":
            vault.set_password(service, "api-key", key)
        elif action == "delete":
            vault.delete_password(service, "api-key")
        else:
            return vault.get_password(service, "api-key")
    except Exception:
        raise SettingsError(
            "Unlock the system credential store or use a provider environment variable."
        ) from None
    return None


def settings_file(profile: str) -> Path:
    root = os.environ.get("APPDATA" if sys.platform == "win32" else "XDG_CONFIG_HOME")
    directory = Path(root) if root else Path.home() / ".config"
    return directory / "agent-harness" / (hashlib.sha256(profile.encode()).hexdigest() + ".json")


@dataclass(frozen=True, repr=False)
class ResolvedModel:
    endpoint: Endpoint
    key: str | None
    source: str
    inherit_endpoint: bool = False

    def gateway(self, limit: int) -> LiteLLMModelGateway:
        base = self.endpoint.api_base
        defaults = _DEFAULTS.get(self.endpoint.provider)
        if defaults and not base and not self.key:
            raise ModelAccessError(RunErrorCode.MODEL_CONFIG_MISSING)
        return LiteLLMModelGateway(
            self.endpoint.model,
            max_output_tokens=limit,
            # Explicit placeholder prevents compatible clients inheriting a cloud key.
            api_key=self.key or ("local-no-key" if base else None),
            api_base=None if self.inherit_endpoint else base or (defaults[1] if defaults else None),
        )


class DesktopModelSettings:
    def __init__(
        self,
        path: Path,
        project_model: str,
        project_key: str | None = None,
        project_base: str | None = None,
    ) -> None:
        self.path = path
        self.project = Endpoint(project_model, project_base or "")
        self.project_key = project_key
        self._active: ContextVar[ResolvedModel | None] = ContextVar("desktop_model", default=None)
        self._runs: dict[str, ResolvedModel] = {}

    def current(self) -> tuple[Endpoint, str]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return Endpoint.parse(data["model"], data["api_base"]), "Desktop settings"
        except FileNotFoundError:
            return self.project, "Project configuration"
        except (OSError, ValueError, TypeError, KeyError):
            raise SettingsError(
                "Could not read desktop model preferences. Save settings to replace them."
            ) from None

    def scope(self, endpoint: Endpoint) -> str:
        return hashlib.sha256(
            json.dumps([self.path.stem, endpoint.provider, endpoint.api_base]).encode()
        ).hexdigest()

    def resolve(self, endpoint: Endpoint, key: str = "", remove: bool = False) -> ResolvedModel:
        defaults = _DEFAULTS.get(endpoint.provider)
        if key:
            return ResolvedModel(endpoint, key, "Entered key")
        unavailable = False
        if defaults and not remove:
            try:
                stored = _credential(self.scope(endpoint), "get")
                if stored:
                    return ResolvedModel(endpoint, stored, "System credential store")
            except SettingsError:
                unavailable = True
        if defaults and not endpoint.api_base and (value := os.environ.get(defaults[0])):
            return ResolvedModel(endpoint, value, "Environment")
        return ResolvedModel(
            endpoint, None, "Credential store unavailable" if unavailable else "No saved key"
        )

    def active_preferences(self) -> tuple[ResolvedModel, str]:
        endpoint, source = self.current()
        if source == "Project configuration":
            # Keep LiteLLM's existing project endpoint/environment behavior until the first save.
            defaults = _DEFAULTS.get(endpoint.provider)
            key = self.project_key or (os.environ.get(defaults[0]) if defaults else None)
            credential = (
                "Project credential"
                if self.project_key
                else (
                    ("Environment" if key else "No saved key") if defaults else "Provider defaults"
                )
            )
            return ResolvedModel(
                endpoint, key, credential, inherit_endpoint=not bool(endpoint.api_base)
            ), source
        return self.resolve(endpoint), source

    def view(self) -> dict[str, object]:
        resolved, source = self.active_preferences()
        endpoint = resolved.endpoint
        return {
            **asdict(endpoint),
            "source": source,
            "credential": resolved.source,
            "needs_key": bool(
                endpoint.provider in _DEFAULTS and not endpoint.api_base and not resolved.key
            ),
        }

    def save(self, endpoint: Endpoint, key: str, remove: bool) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        scope = self.scope(endpoint)
        with SingleInstanceLock(self.path.with_suffix(".lock")):
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.path.parent, delete=False
            ) as output:
                temporary = Path(output.name)
            try:
                temporary.write_text(json.dumps(asdict(endpoint)), encoding="utf-8")
                old = _credential(scope, "get") if key or remove else None
                if key:
                    _credential(scope, "set", key)
                elif remove and old:
                    _credential(scope, "delete")
                try:
                    temporary.replace(self.path)
                except OSError:
                    if old:
                        _credential(scope, "set", old)
                    elif key:
                        _credential(scope, "delete")
                    raise
            finally:
                temporary.unlink(missing_ok=True)

    def pin(self, run_id: str) -> None:
        resolved = self._active.get()
        if resolved is not None:
            self._runs.setdefault(run_id, resolved)

    def release(self, run_id: str) -> None:
        self._runs.pop(run_id, None)

    def clear_runs(self) -> None:
        self._runs.clear()

    @asynccontextmanager
    async def operation(self, run_id: str | None = None) -> AsyncIterator[None]:
        if run_id is None:
            fresh, _ = await asyncio.to_thread(self.active_preferences)
            resolved = fresh
        else:
            pinned = self._runs.get(run_id)
            if pinned is None:
                raise SettingsError(
                    "This run's model settings are unavailable. Cancel it and start a new run."
                )
            resolved = pinned
        token = self._active.set(resolved)
        try:
            yield
        finally:
            self._active.reset(token)

    async def active_model(self) -> ResolvedModel:
        current = self._active.get()
        if current is not None:
            return current
        resolved, _ = await asyncio.to_thread(self.active_preferences)
        return resolved


@dataclass(frozen=True)
class DesktopModelGateway:
    settings: DesktopModelSettings
    max_output_tokens: int

    async def complete(self, request: ModelRequest) -> ModelResponse:
        resolved = await self.settings.active_model()
        try:
            return await resolved.gateway(self.max_output_tokens).complete(request)
        except TimeoutError:
            raise ModelAccessError(RunErrorCode.MODEL_UNREACHABLE) from None
