from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from src.core.tools.contracts import ToolGateway, ToolRequest, ToolResult, ToolResultStatus

if TYPE_CHECKING:
    from src.service.control_store import SQLiteControlStore


class ToolRouter:
    """Route reserved tool names without coupling independent gateways."""

    def __init__(
        self,
        routes: Mapping[str, ToolGateway],
        *,
        fallback: ToolGateway | None = None,
    ) -> None:
        if not isinstance(routes, Mapping):
            raise ValueError("Tool routes are invalid")
        snapshot: dict[str, ToolGateway] = {}
        for name, gateway in routes.items():
            if type(name) is not str or not name or not callable(getattr(gateway, "execute", None)):
                raise ValueError("Tool routes are invalid")
            snapshot[name] = gateway
        if fallback is not None and not callable(getattr(fallback, "execute", None)):
            raise ValueError("Tool fallback is invalid")
        self._routes = snapshot
        self._fallback = fallback

    async def execute(self, request: ToolRequest) -> ToolResult:
        if type(request) is not ToolRequest:
            raise ValueError("Tool request is invalid")
        gateway = self._routes.get(request.name)
        if gateway is None:
            gateway = self._fallback
        if gateway is None:
            return ToolResult(ToolResultStatus.DENIED, execution_key=request.idempotency_key)
        return await gateway.execute(request)


class ProjectScopeGateway:
    """Enforce the session's durable project binding at the execution boundary."""

    def __init__(
        self,
        gateway: ToolGateway,
        store: SQLiteControlStore,
        workspace_tools: Mapping[str, str],
        granted: frozenset[str],
        profile_id: str,
    ) -> None:
        self._gateway = gateway
        self._store = store
        self._workspace_tools = dict(workspace_tools)
        self._granted = granted
        self._profile_id = profile_id

    async def execute(self, request: ToolRequest) -> ToolResult:
        workspace_id = self._workspace_tools.get(request.name)
        if workspace_id is not None:
            session = await self._store.get_session(request.session_id.value)
            if (
                session is None
                or session.profile_id != self._profile_id
                or workspace_id != request.workspace_id
                or workspace_id not in self._granted
                or (session.workspace_id is not None and session.workspace_id != workspace_id)
            ):
                return ToolResult(ToolResultStatus.DENIED, execution_key=request.idempotency_key)
        return await self._gateway.execute(request)
