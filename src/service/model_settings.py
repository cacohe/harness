"""Desktop model preferences. Only the system credential store holds provider keys."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import sqlite3
import sys
from collections.abc import AsyncIterator
from contextlib import ExitStack, asynccontextmanager, closing
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from importlib import import_module
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from urllib.parse import urlsplit
from uuid import uuid4

from src.adapters.model.litellm import LiteLLMModelGateway
from src.core.context.model import ModelRequest, ModelResponse
from src.core.execution.errors import ModelAccessError, RunErrorCode
from src.service.instance_lock import SingleInstanceLock

_DEFAULTS = {
    "openai": ("OPENAI_API_KEY", "https://api.openai.com/v1"),
    "anthropic": ("ANTHROPIC_API_KEY", "https://api.anthropic.com/v1/messages"),
    "deepseek": ("DEEPSEEK_API_KEY", "https://api.deepseek.com"),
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
        if not re.fullmatch(
            r"(openai|anthropic|deepseek)/[A-Za-z0-9][A-Za-z0-9._:/-]{0,230}", model
        ):
            raise SettingsError("Enter an openai/, anthropic/, or deepseek/ model name.")
        base = api_base.strip()
        if base:
            if not model.startswith(("openai/", "deepseek/")):
                raise SettingsError("Custom endpoints require an OpenAI-compatible model.")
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
    credential_ref: str | None = None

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

    def resolve_candidate(
        self, endpoint: Endpoint, key: str = "", remove: bool = False
    ) -> ResolvedModel:
        return self.resolve(endpoint, key, remove)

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

    def save(
        self, endpoint: Endpoint, key: str, remove: bool, expected_revision: str | None = None
    ) -> None:
        del expected_revision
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


class CanonicalModelSettings(DesktopModelSettings):
    """Model settings shared by desktop and standalone service."""

    def __init__(
        self, path: Path, *, binding_db: Path | None = None, service_owner: bool = False
    ) -> None:
        from src.service.config import load_service_config

        config = load_service_config(path)
        if config.schema_version != 1:
            raise ValueError("Canonical model settings require a versioned TOML file")
        super().__init__(path, config.model, project_base=config.api_base)
        self._profile_id = config.profile_id
        self._binding_db = binding_db
        self._service_owner = service_owner
        self._retired_credentials: set[str] = set()
        self._operation_lock = Lock()
        self._operation_count = 0

    @staticmethod
    def _owned_credential(reference: str | None) -> bool:
        return bool(
            reference and re.fullmatch(r"keyring:agent-harness\.model/[0-9a-f]{32}", reference)
        )

    def _retire_credential(self, reference: str) -> None:
        if self._binding_db is None:
            self._retired_credentials.add(reference)
            return
        try:
            with closing(sqlite3.connect(self._binding_db, timeout=5.0)) as db, db:
                owner = (str(self.path.absolute()), self._profile_id)
                existing = db.execute(
                    "SELECT owner_config_path, owner_profile_id "
                    "FROM pending_keyring_deletions WHERE credential_ref=?",
                    (reference,),
                ).fetchone()
                if existing is None:
                    db.execute(
                        "INSERT INTO pending_keyring_deletions "
                        "(credential_ref, owner_config_path, owner_profile_id) VALUES (?, ?, ?)",
                        (reference, *owner),
                    )
                elif existing != owner:
                    # Ambiguous ownership cannot be proven safe to delete.
                    db.execute(
                        "UPDATE pending_keyring_deletions SET owner_config_path=NULL, "
                        "owner_profile_id=NULL WHERE credential_ref=?",
                        (reference,),
                    )
        except sqlite3.Error:
            raise SettingsError("Could not record the old credential for cleanup.") from None

    def cleanup_retired_credentials(self) -> None:
        from src.service.config import load_service_config

        with self._operation_lock:
            if self._operation_count:
                return
            try:
                with ExitStack() as locks:
                    if self._binding_db is not None and not self._service_owner:
                        locks.enter_context(
                            SingleInstanceLock(
                                self._binding_db.with_suffix(
                                    self._binding_db.suffix + ".service.lock"
                                )
                            )
                        )
                    locks.enter_context(
                        SingleInstanceLock(self.path.with_name(f".{self.path.name}.lock"))
                    )
                    current = load_service_config(self.path).credential_ref
                    if self._binding_db is None:
                        for reference in tuple(self._retired_credentials):
                            if reference == current:
                                continue
                            if any(run.credential_ref == reference for run in self._runs.values()):
                                continue
                            service, account = reference.removeprefix("keyring:").split("/", 1)
                            try:
                                vault = _vault()
                                if vault.get_password(service, account) is not None:
                                    vault.delete_password(service, account)
                            except Exception:
                                continue
                            self._retired_credentials.discard(reference)
                        return
                    with closing(sqlite3.connect(self._binding_db, timeout=5.0)) as db, db:
                        db.execute("BEGIN IMMEDIATE")
                        references = db.execute(
                            "SELECT credential_ref, owner_config_path, owner_profile_id "
                            "FROM pending_keyring_deletions"
                        ).fetchall()
                        for reference, owner_path, owner_profile in references:
                            if (
                                reference == current
                                or not self._owned_credential(reference)
                                or owner_path is None
                                or owner_profile is None
                            ):
                                continue
                            try:
                                owner = load_service_config(Path(owner_path))
                            except (OSError, ValueError):
                                continue
                            if (
                                owner.schema_version != 1
                                or owner.profile_id != owner_profile
                                or owner.paths.control_db != self._binding_db
                                or owner.credential_ref == reference
                            ):
                                continue
                            if db.execute(
                                "SELECT 1 FROM run_model_bindings WHERE credential_ref=? LIMIT 1",
                                (reference,),
                            ).fetchone():
                                continue
                            service, account = reference.removeprefix("keyring:").split("/", 1)
                            try:
                                vault = _vault()
                                if vault.get_password(service, account) is not None:
                                    vault.delete_password(service, account)
                            except Exception:
                                continue
                            db.execute(
                                "DELETE FROM pending_keyring_deletions WHERE credential_ref=?",
                                (reference,),
                            )
            except (OSError, ValueError, RuntimeError, sqlite3.Error):
                # The queue is durable; retry after the lock, file, DB, or vault recovers.
                return

    def current(self) -> tuple[Endpoint, str]:
        from src.service.config import load_service_config

        config = load_service_config(self.path)
        return Endpoint(config.model, config.api_base or ""), "Configuration file"

    def _saved_credential(
        self, reference: str | None, endpoint: Endpoint
    ) -> tuple[str | None, str]:
        if reference:
            kind, _, identifier = reference.partition(":")
            if kind == "env":
                value = os.environ.get(identifier)
                return value, "Environment" if value else "Environment variable missing"
            try:
                service, account = identifier.split("/", 1)
                value = _vault().get_password(service, account)
            except Exception:
                raise SettingsError(
                    "Unlock the system credential store to use this model."
                ) from None
            return value, "System credential store" if value else "Saved credential missing"
        defaults = _DEFAULTS.get(endpoint.provider)
        value = os.environ.get(defaults[0]) if defaults and not endpoint.api_base else None
        return value, "Environment" if value else "No saved key"

    def resolve(self, endpoint: Endpoint, key: str = "", remove: bool = False) -> ResolvedModel:
        from src.service.config import load_service_config

        if key:
            return ResolvedModel(endpoint, key, "Entered key")
        config = load_service_config(self.path)
        current = Endpoint(config.model, config.api_base or "")
        reference = config.credential_ref if endpoint == current and not remove else None
        value, source = self._saved_credential(reference, endpoint)
        if reference is None and source == "Environment":
            defaults = _DEFAULTS.get(endpoint.provider)
            reference = f"env:{defaults[0]}" if defaults else None
        return ResolvedModel(
            endpoint,
            value,
            source,
            inherit_endpoint=not bool(endpoint.api_base),
            credential_ref=reference,
        )

    def resolve_candidate(
        self, endpoint: Endpoint, key: str = "", remove: bool = False
    ) -> ResolvedModel:
        resolved = self.resolve(endpoint, key, remove)
        if endpoint.api_base and not resolved.key:
            raise SettingsError(
                "Enter an explicit API key for this custom endpoint. For a keyless local provider, enter 'local'."
            )
        return resolved

    def _bound_model(self, run_id: str) -> ResolvedModel | None:
        if self._binding_db is None:
            return None
        with sqlite3.connect(self._binding_db, timeout=5.0) as db:
            row = db.execute(
                "SELECT model, api_base, credential_ref FROM run_model_bindings WHERE run_id=?",
                (run_id,),
            ).fetchone()
        if row is None:
            return None
        # The canonical TOML accepts LiteLLM routes beyond the legacy desktop form.
        endpoint = Endpoint(row[0], row[1])
        reference = row[2]
        key, source = self._saved_credential(reference, endpoint)
        if reference and not key:
            raise SettingsError(
                "This run's credential is unavailable. Restore it or cancel the run."
            )
        return ResolvedModel(
            endpoint,
            key,
            source,
            inherit_endpoint=not bool(endpoint.api_base),
            credential_ref=reference,
        )

    def pin(self, run_id: str) -> None:
        resolved = self._active.get()
        if resolved is None:
            return
        if self._binding_db is not None:
            if resolved.key and not resolved.credential_ref:
                raise SettingsError("Save a credential reference before starting a run.")
            with sqlite3.connect(self._binding_db, timeout=5.0) as db:
                db.execute(
                    "INSERT OR IGNORE INTO run_model_bindings "
                    "(run_id, model, api_base, credential_ref) VALUES (?, ?, ?, ?)",
                    (
                        run_id,
                        resolved.endpoint.model,
                        resolved.endpoint.api_base,
                        resolved.credential_ref,
                    ),
                )
            pinned = self._bound_model(run_id)
            if pinned is None:
                raise SettingsError("Could not save this run's model settings.")
            self._runs.setdefault(run_id, pinned)
        else:
            super().pin(run_id)

    def release(self, run_id: str) -> None:
        super().release(run_id)
        if self._binding_db is not None:
            with sqlite3.connect(self._binding_db, timeout=5.0) as db:
                db.execute("DELETE FROM run_model_bindings WHERE run_id=?", (run_id,))
        self.cleanup_retired_credentials()

    @asynccontextmanager
    async def operation(self, run_id: str | None = None) -> AsyncIterator[None]:
        with self._operation_lock:
            self._operation_count += 1
        try:
            if run_id is not None and run_id not in self._runs:
                pinned = await asyncio.to_thread(self._bound_model, run_id)
                if pinned is not None:
                    self._runs[run_id] = pinned
            async with super().operation(run_id):
                yield
        finally:
            with self._operation_lock:
                self._operation_count -= 1
            await asyncio.to_thread(self.cleanup_retired_credentials)

    def active_preferences(self) -> tuple[ResolvedModel, str]:
        endpoint, source = self.current()
        return self.resolve(endpoint), source

    def view(self) -> dict[str, object]:
        from src.service.configuration import read_configuration

        snapshot = read_configuration(self.path)
        resolved, source = self.active_preferences()
        return {
            **asdict(resolved.endpoint),
            "source": source,
            "credential": resolved.source,
            "needs_key": bool(
                resolved.endpoint.provider in _DEFAULTS
                and not resolved.endpoint.api_base
                and not resolved.key
            ),
            "revision": snapshot.revision,
        }

    def save(
        self, endpoint: Endpoint, key: str, remove: bool, expected_revision: str | None = None
    ) -> None:
        from src.service.configuration import read_configuration, save_model_config

        if expected_revision is None:
            raise SettingsError("Reload model settings before saving.")
        self.resolve_candidate(endpoint, key, remove)
        snapshot = read_configuration(self.path)
        current = Endpoint(snapshot.config.model, snapshot.config.api_base or "")
        reference = (
            snapshot.config.credential_ref
            if endpoint.provider == current.provider and endpoint.api_base == current.api_base
            else None
        )
        fresh: tuple[str, str] | None = None
        if key:
            fresh = ("agent-harness.model", uuid4().hex)
            try:
                _vault().set_password(*fresh, key)
            except Exception:
                raise SettingsError(
                    "Unlock the system credential store or use an environment key."
                ) from None
            reference = f"keyring:{fresh[0]}/{fresh[1]}"
        elif remove:
            reference = None
        try:
            previous = snapshot.config.credential_ref
            if previous != reference and self._owned_credential(previous):
                assert previous is not None
                self._retire_credential(previous)
            save_model_config(
                self.path,
                model=endpoint.model,
                api_base=endpoint.api_base,
                credential_ref=reference,
                expected_revision=expected_revision,
            )
        except BaseException:
            if fresh:
                try:
                    _vault().delete_password(*fresh)
                except Exception:
                    pass
            raise
        self.cleanup_retired_credentials()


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
