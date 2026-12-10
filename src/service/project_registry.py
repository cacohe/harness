from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType

from src.adapters.tools.catalog import ToolCatalog, ToolCatalogEntry
from src.adapters.tools.execution_store import SQLiteToolExecutionStore
from src.adapters.tools.local import LocalToolGateway
from src.adapters.tools.policy import PolicyToolGateway
from src.adapters.tools.workspace import workspace_entries
from src.adapters.tools.workspace_paths import WorkspacePaths
from src.core.artifacts.contracts import ArtifactExternalizer
from src.core.tools.contracts import (
    ToolGateway,
    ToolRequest,
    ToolResult,
    ToolResultStatus,
    ToolSpec,
)
from src.service.config import WorkspaceConfig
from src.service.control_store import SQLiteControlStore
from src.service.permissions import PersistentPermissionPolicy


@dataclass(frozen=True, slots=True)
class ProjectSnapshot:
    workspaces: tuple[WorkspaceConfig, ...]
    specs: tuple[ToolSpec, ...]
    gateways: Mapping[str, ToolGateway]
    owners: Mapping[str, str]
    names: frozenset[str]


class ProjectRegistry:
    """Publish fully constructed project tools as one immutable snapshot."""

    def __init__(
        self,
        workspaces: tuple[WorkspaceConfig, ...],
        *,
        protected: tuple[Path, ...],
        execution_store: SQLiteToolExecutionStore,
        externalizer: ArtifactExternalizer,
        policy: PersistentPermissionPolicy,
        store: SQLiteControlStore,
        profile_id: str,
        timeout_seconds: float,
    ) -> None:
        self.protected = protected
        self._execution_store = execution_store
        self._externalizer = externalizer
        self._policy = policy
        self._store = store
        self._profile_id = profile_id
        self._timeout = timeout_seconds
        self._reserved_names: frozenset[str] = frozenset()
        self.scope_lock = asyncio.Lock()
        self._active_executions: dict[str, int] = {}
        self.snapshot = self.prepare(workspaces)
        self._known_local_names = set(self.snapshot.names) | set(self.snapshot.gateways)

    def publish(self, snapshot: ProjectSnapshot) -> None:
        self._known_local_names.update(snapshot.names)
        self._known_local_names.update(snapshot.gateways)
        self.snapshot = snapshot

    def is_local_name(self, name: str) -> bool:
        return name in self._known_local_names

    def has_active_execution(self, workspace_id: str) -> bool:
        return self._active_executions.get(workspace_id, 0) > 0

    def reserve_names(self, names: frozenset[str]) -> None:
        self._reserved_names = names
        self.snapshot = self.prepare(self.snapshot.workspaces)
        self._known_local_names = set(self.snapshot.names) | set(self.snapshot.gateways)

    def prepare(self, workspaces: tuple[WorkspaceConfig, ...]) -> ProjectSnapshot:
        specs: list[ToolSpec] = []
        gateways: dict[str, ToolGateway] = {}
        owners: dict[str, str] = {}
        names: set[str] = set()
        roots: set[Path] = set()
        for workspace in workspaces:
            paths = WorkspacePaths(workspace, protected=self.protected)
            if paths.root in roots:
                raise ValueError("Duplicate project folder")
            roots.add(paths.root)
            aliases = workspace_entries((paths,))
            prefix = workspace.workspace_id
            if re.fullmatch(r"[A-Za-z0-9_-]{1,40}", prefix) is None or any(
                f"{prefix}__{entry.spec.name}" in self._reserved_names for entry in aliases
            ):
                prefix = "p" + sha256(prefix.encode("ascii")).hexdigest()[:16]
            qualified: tuple[ToolCatalogEntry, ...] = tuple(
                replace(
                    entry,
                    spec=replace(entry.spec, name=f"{prefix}__{entry.spec.name}"),
                )
                for entry in aliases
            )
            legacy = tuple(
                replace(
                    entry,
                    spec=replace(entry.spec, name=f"{workspace.workspace_id}__{entry.spec.name}"),
                )
                for entry in aliases
                if prefix != workspace.workspace_id
                and len(f"{workspace.workspace_id}__{entry.spec.name}".encode("ascii")) <= 256
                and f"{workspace.workspace_id}__{entry.spec.name}" not in self._reserved_names
            )
            gateway = PolicyToolGateway(
                self._policy,
                LocalToolGateway(
                    ToolCatalog((*aliases, *qualified, *legacy)),
                    self._execution_store,
                    self._externalizer,
                    timeout_seconds=self._timeout,
                ),
            )
            specs.extend(entry.spec for entry in qualified)
            names.update(entry.spec.name for entry in aliases)
            for entry in (*qualified, *legacy):
                if entry.spec.name in gateways:
                    raise ValueError("Duplicate project tool name")
                gateways[entry.spec.name] = gateway
                owners[entry.spec.name] = workspace.workspace_id
        if names & self._reserved_names or gateways.keys() & self._reserved_names:
            raise ValueError("Project tool conflicts with another tool")
        return ProjectSnapshot(
            workspaces,
            tuple(specs),
            MappingProxyType(gateways),
            MappingProxyType(owners),
            frozenset(names),
        )

    async def execute(self, request: ToolRequest) -> ToolResult | None:
        async with self.scope_lock:
            snapshot = self.snapshot
            gateway = snapshot.gateways.get(request.name)
            if gateway is None and request.name in snapshot.names:
                gateway = next(
                    (
                        candidate
                        for name, candidate in snapshot.gateways.items()
                        if name.endswith(f"__{request.name}")
                        and snapshot.owners[name] == request.workspace_id
                    ),
                    None,
                )
            if gateway is None:
                return None
            session = await self._store.get_session(request.session_id.value)
            if (
                session is None
                or session.profile_id != self._profile_id
                or request.workspace_id not in {w.workspace_id for w in snapshot.workspaces}
                or (
                    session.workspace_id is not None
                    and session.workspace_id != request.workspace_id
                )
                or (
                    request.name in snapshot.owners
                    and snapshot.owners[request.name] != request.workspace_id
                )
            ):
                return ToolResult(ToolResultStatus.DENIED, execution_key=request.idempotency_key)
            self._active_executions[request.workspace_id] = (
                self._active_executions.get(request.workspace_id, 0) + 1
            )
        try:
            return await gateway.execute(request)
        finally:
            async with self.scope_lock:
                count = self._active_executions[request.workspace_id]
                if count == 1:
                    del self._active_executions[request.workspace_id]
                else:
                    self._active_executions[request.workspace_id] = count - 1


class ProjectToolGateway:
    def __init__(self, registry: ProjectRegistry, fallback: ToolGateway | None) -> None:
        self._registry = registry
        self._fallback = fallback

    async def execute(self, request: ToolRequest) -> ToolResult:
        result = await self._registry.execute(request)
        if result is not None:
            return result
        if self._registry.is_local_name(request.name):
            return ToolResult(ToolResultStatus.DENIED, execution_key=request.idempotency_key)
        if self._fallback is None:
            return ToolResult(ToolResultStatus.DENIED, execution_key=request.idempotency_key)
        return await self._fallback.execute(request)
