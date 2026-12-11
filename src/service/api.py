from __future__ import annotations

import asyncio
import hmac
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, ValidationError

from src.adapters.model.litellm import ModelProviderError
from src.application.runtime import (
    ApplicationClosedError,
    RuntimeBusyError,
    SessionCapacityError,
    SessionOwnershipError,
)
from src.core.context.model import ModelMessage, ModelRequest, ModelRole
from src.core.execution.errors import ModelAccessError, RunErrorCode
from src.core.execution.state import RunStatus
from src.core.persistence.journal import JournalError
from src.core.tools.policy import PolicyEffect
from src.desktop.sessions import DesktopSessionError, DesktopSessionManager
from src.desktop.ui import mount_desktop_ui
from src.service.auth import (
    AuthenticatedPrincipal,
    AuthenticationError,
    CredentialKind,
    LocalAuthenticator,
)
from src.service.control_store import ControlStoreError
from src.service.facade import LocalAgentService, UnknownSessionError
from src.service.model_settings import DesktopModelSettings, Endpoint, SettingsError
from src.service.permissions import PermissionLifetime
from src.service.serialization import (
    artifact_view,
    audit_view,
    permission_view,
    run_view,
    session_view,
)
from src.service.sse import cursor, event_stream
from src.service.timeline import timeline_page_view


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _NewSession(_Body):
    title: str | None = None
    workspace_id: str | None = None


class _SessionUpdate(_Body):
    title: str | None = None
    pinned: bool | None = None
    workspace_id: str | None = None


class _Submission(_Body):
    submission_id: str
    message: str


class _Approval(_Body):
    session_id: str
    submission_id: str
    approved: bool
    remember: Literal["session", "always"] | None = None


class _PermissionCreate(_Body):
    session_id: str
    run_id: str
    submission_id: str
    tool_call_id: str
    effect: Literal["allow", "deny"]
    lifetime: Literal["session", "always"]


class _ModelSettings(_Body):
    model: str
    api_base: str = ""
    api_key: str = ""
    remove_key: bool = False
    revision: str | None = None


class _DesktopExchange(_Body):
    grant: str


class _ProjectAdd(_Body):
    root: str


class _BadRequest(ValueError):
    pass


class _BodyTooLarge(ValueError):
    pass


def _error(status: int, code: str, message: str) -> JSONResponse:
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
    return JSONResponse({"error": {"code": code, "message": message}}, status, headers=headers)


def _project_error(error: ValueError) -> JSONResponse:
    messages = {
        "Live projects are unavailable": "Projects cannot be changed in this configuration.",
        "Project folder must be absolute": "Choose a valid project folder.",
        "Invalid workspace root": (
            "Choose a project folder that exists and does not pass through a symbolic link or "
            "junction."
        ),
        "Project path contains a link": (
            "Choose a folder that does not include a symbolic link or junction."
        ),
        "Project contains service data": (
            "Choose a specific project folder. This folder contains Harness service data and "
            "cannot be added."
        ),
        "Project path is too long": "Choose a project folder with a shorter path.",
    }
    return _error(
        400,
        "invalid_project",
        messages.get(str(error), "The selected folder could not be added."),
    )


async def _body(request: Request, limit: int) -> bytes:
    content_length = request.headers.get("content-length")
    if content_length is not None and content_length.isascii() and content_length.isdecimal():
        if len(content_length) > 12 or int(content_length) > limit:
            raise _BodyTooLarge
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            raise _BodyTooLarge
        data.extend(chunk)
    return bytes(data)


def create_app(
    service: LocalAgentService,
    authenticator: LocalAuthenticator,
    *,
    max_request_bytes: int,
    max_list_items: int,
    event_poll_seconds: float = 0.25,
    model_settings: DesktopModelSettings | None = None,
    desktop_sessions: DesktopSessionManager | None = None,
    desktop_ui_root: Path | None = None,
    native_control_secret: str | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await service.close()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    sessions = desktop_sessions or authenticator.desktop_sessions
    if sessions is not authenticator.desktop_sessions:
        raise ValueError("Authenticator and API must share desktop sessions")

    async def authorize(request: Request) -> AuthenticatedPrincipal:
        return authenticator.authorize(
            request.headers.get("authorization"), request.headers.get("origin")
        )

    routes = APIRouter(prefix="/v1", dependencies=[Depends(authorize)])

    @app.exception_handler(AuthenticationError)
    async def auth_error(_request: Request, error: AuthenticationError) -> JSONResponse:
        if error.origin_rejected:
            return _error(403, "origin_rejected", "Request origin is not allowed.")
        return _error(401, "unauthorized", "Local credentials are required.")

    @app.exception_handler(_BodyTooLarge)
    async def body_limit(_request: Request, _exc: Exception) -> JSONResponse:
        return _error(413, "request_too_large", "Request body exceeds the configured size.")

    @app.exception_handler(DesktopSessionError)
    async def desktop_auth_error(_request: Request, _exc: Exception) -> JSONResponse:
        return _error(401, "unauthorized", "Local credentials are required.")

    @app.exception_handler(ValueError)
    @app.exception_handler(ValidationError)
    @app.exception_handler(RequestValidationError)
    async def bad_input(_request: Request, _exc: Exception) -> JSONResponse:
        return _error(400, "invalid_request", "Request fields are invalid.")

    @app.exception_handler(UnknownSessionError)
    @app.exception_handler(SessionOwnershipError)
    async def missing(_request: Request, _exc: Exception) -> JSONResponse:
        return _error(404, "not_found", "Session or run was not found.")

    @app.exception_handler(RuntimeBusyError)
    @app.exception_handler(SessionCapacityError)
    @app.exception_handler(ApplicationClosedError)
    async def unavailable(_request: Request, _exc: Exception) -> JSONResponse:
        return _error(503, "unavailable", "The local service is busy or shutting down.")

    @app.exception_handler(JournalError)
    async def journal_error(_request: Request, error: JournalError) -> JSONResponse:
        if error.failure.code is RunErrorCode.JOURNAL_CONFLICT:
            return _error(409, "run_conflict", "The request conflicts with the current run.")
        return _error(500, "journal_error", "The run journal could not complete the operation.")

    @app.exception_handler(ControlStoreError)
    async def store_error(_request: Request, _exc: Exception) -> JSONResponse:
        return _error(500, "store_error", "The control database could not complete the operation.")

    @app.get("/v1/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    if desktop_ui_root is not None:

        @app.post("/v1/desktop-sessions/exchange")
        async def exchange_desktop_session(request: Request) -> JSONResponse:
            if request.headers.get("origin") != authenticator.desktop_origin:
                raise AuthenticationError(origin_rejected=True)
            raw = await _body(request, max_request_bytes)
            try:
                data = _DesktopExchange.model_validate_json(raw)
            except (ValidationError, ValueError):
                raise DesktopSessionError("Desktop session authentication failed") from None
            token, expires_at = sessions.exchange(
                data.grant,
                origin=request.headers.get("origin"),
                port=urlsplit(authenticator.desktop_origin).port or 0,
            )
            return JSONResponse(
                {"token": token, "expires_at": expires_at.isoformat()},
                headers={"Cache-Control": "no-store"},
            )

    @routes.get("/context")
    async def context() -> JSONResponse:
        return JSONResponse(
            {
                "model": model_settings.view()["model"] if model_settings else service.model,
                "workspaces": [
                    {"workspace_id": w.workspace_id, "root": str(w.root)}
                    for w in service.workspaces
                ],
            },
            headers={"Cache-Control": "no-store"},
        )

    if desktop_ui_root is not None and native_control_secret is not None:

        def require_native(request: Request, principal: AuthenticatedPrincipal) -> None:
            supplied = request.headers.get("x-harness-native-control", "")
            if (
                principal.kind is not CredentialKind.DESKTOP
                or principal.profile_id != service._agent.profile_id.value
                or not hmac.compare_digest(supplied, native_control_secret)
            ):
                raise AuthenticationError

        @routes.post("/projects")
        async def add_project(
            request: Request, principal: AuthenticatedPrincipal = Depends(authorize)
        ) -> JSONResponse:
            require_native(request, principal)
            data = _ProjectAdd.model_validate_json(
                await _body(request, min(max_request_bytes, 8192))
            )
            try:
                if len(data.root.encode("utf-8")) > 4096:
                    raise ValueError("Project path is too long")
                workspace = await service.add_project(Path(data.root))
            except ValueError as error:
                return _project_error(error)
            return JSONResponse(
                {"workspace_id": workspace.workspace_id, "root": str(workspace.root)}
            )

        @routes.delete("/projects/{workspace_id}")
        async def remove_project(
            workspace_id: str,
            request: Request,
            principal: AuthenticatedPrincipal = Depends(authorize),
        ) -> Response:
            require_native(request, principal)
            await service.remove_project(workspace_id)
            return Response(status_code=204)

    if model_settings is not None:
        settings = model_settings

        @app.exception_handler(SettingsError)
        async def settings_error(_request: Request, error: SettingsError) -> JSONResponse:
            return _error(400, "model_settings", str(error))

        async def candidate(request: Request) -> tuple[Endpoint, str, bool, str | None]:
            data = _ModelSettings.model_validate_json(
                await _body(request, min(32768, max_request_bytes))
            )
            key = data.api_key.strip()
            if len(key.encode()) > 16384 or (data.remove_key and key):
                raise SettingsError("Enter a new key or select Remove stored key.")
            return Endpoint.parse(data.model, data.api_base), key, data.remove_key, data.revision

        @routes.get("/model-settings")
        async def read_model_settings() -> JSONResponse:
            return JSONResponse(
                await asyncio.to_thread(settings.view), headers={"Cache-Control": "no-store"}
            )

        @routes.put("/model-settings")
        async def save_model_settings(request: Request) -> Response:
            args = await candidate(request)
            try:
                await asyncio.to_thread(settings.save, *args)
            except ValueError as error:
                raise SettingsError(str(error)) from None
            except (OSError, RuntimeError):
                raise SettingsError(
                    "Could not write model preferences. Check file access and retry."
                ) from None
            return Response(status_code=204)

        @routes.post("/model-settings/test")
        async def test_model_settings(request: Request) -> Response:
            args = await candidate(request)
            resolved = await asyncio.to_thread(settings.resolve_candidate, *args[:3])
            try:
                await resolved.gateway(32).complete(
                    ModelRequest((ModelMessage(ModelRole.USER, "Reply OK."),))
                )
            except ModelAccessError as error:
                return _error(422, error.code.value, str(error))
            except TimeoutError:
                return _error(
                    422,
                    "model_unreachable",
                    "Connection timed out. Check the base URL and network.",
                )
            except ModelProviderError as error:
                if error.code in (
                    RunErrorCode.MODEL_CONNECTION_FAILED,
                    RunErrorCode.MODEL_TIMED_OUT,
                ):
                    return _error(
                        422,
                        "model_unreachable",
                        "Could not reach the provider. Check the base URL and network.",
                    )
                if error.code in (
                    RunErrorCode.MODEL_CREDENTIAL_MISSING,
                    RunErrorCode.MODEL_AUTHENTICATION_FAILED,
                ):
                    return _error(
                        422, "model_auth_failed", "Check the provider API key and model access."
                    )
                return _error(
                    422,
                    "model_failed",
                    "The provider could not complete the test. Check the model name and endpoint.",
                )
            return Response(status_code=204)

    @routes.post("/sessions", status_code=201)
    async def create_session(request: Request) -> JSONResponse:
        raw = await _body(request, max_request_bytes)
        data = _NewSession.model_validate_json(raw or b"{}")
        return JSONResponse(
            session_view(
                await service.create_session(title=data.title, workspace_id=data.workspace_id)
            ),
            201,
        )

    @routes.patch("/sessions/{session_id}")
    async def update_session(session_id: str, request: Request) -> JSONResponse:
        data = _SessionUpdate.model_validate_json(await _body(request, max_request_bytes))
        if not data.model_fields_set or ("title" in data.model_fields_set and data.title is None):
            raise _BadRequest
        updated = await service.update_session(
            session_id,
            title=data.title,
            pinned=data.pinned,
            workspace_id=data.workspace_id,
        )
        return JSONResponse(session_view(updated))

    @routes.get("/sessions")
    async def list_sessions(
        limit: int = max_list_items,
        before: str | None = None,
        archived: bool = False,
        q: str | None = None,
        workspace_id: str | None = None,
        sort: str = "recent",
    ) -> JSONResponse:
        if not 1 <= limit <= max_list_items:
            raise _BadRequest
        sessions = await service.list_sessions(
            limit=limit,
            before=before,
            archived=archived,
            q=q,
            workspace_id=workspace_id,
            sort=sort,
        )
        return JSONResponse({"sessions": [session_view(session) for session in sessions]})

    @routes.get("/sessions/{session_id}")
    async def get_session(session_id: str) -> JSONResponse:
        return JSONResponse(session_view(await service.get_session(session_id)))

    @routes.post("/sessions/{session_id}/archive", status_code=204)
    async def archive_session(session_id: str) -> Response:
        await service.set_session_archived(session_id, archived=True)
        return Response(status_code=204)

    @routes.post("/sessions/{session_id}/restore", status_code=204)
    async def restore_session(session_id: str) -> Response:
        await service.set_session_archived(session_id, archived=False)
        return Response(status_code=204)

    @routes.get("/sessions/{session_id}/timeline")
    async def timeline(
        session_id: str,
        limit: int = max_list_items,
        before: int | None = None,
    ) -> JSONResponse:
        if (
            not 1 <= limit <= max_list_items
            or before is not None
            and not 1 <= before <= (1 << 63) - 1
        ):
            raise _BadRequest
        page = await service.read_timeline(session_id, before_sequence=before, limit=limit)
        return JSONResponse(timeline_page_view(page), headers={"Cache-Control": "no-store"})

    @routes.get("/sessions/{session_id}/project-changes")
    async def session_project_changes(session_id: str) -> JSONResponse:
        return JSONResponse(
            await service.read_project_changes(session_id), headers={"Cache-Control": "no-store"}
        )

    @routes.get("/sessions/{session_id}/project-changes/diff")
    async def session_project_diff(session_id: str, path: str) -> JSONResponse:
        return JSONResponse(
            await service.read_project_diff(session_id, path), headers={"Cache-Control": "no-store"}
        )

    @routes.get("/sessions/{session_id}/run")
    async def current_run(session_id: str) -> JSONResponse:
        state = await service.current_run(session_id)
        return JSONResponse(None if state is None else run_view(state, limit=max_list_items))

    @routes.get("/tasks")
    async def list_tasks(limit: int = max_list_items, before: str | None = None) -> JSONResponse:
        if not 1 <= limit <= max_list_items:
            raise _BadRequest
        states, cursor = await service.list_tasks(limit=limit, before=before)
        return JSONResponse(
            {
                "tasks": [
                    {
                        "session_id": state.session_id.value,
                        "run_id": state.run_id.value,
                        "submission_id": state.submission_id.value,
                        "status": state.status.value,
                    }
                    for state in states
                ],
                "next_cursor": cursor,
            }
        )

    @routes.post("/sessions/{session_id}/messages")
    async def submit(session_id: str, request: Request) -> JSONResponse:
        data = _Submission.model_validate_json(await _body(request, max_request_bytes))
        state = await service.start_submission(session_id, data.message, data.submission_id)
        return JSONResponse(
            run_view(state, limit=max_list_items), 200 if state.status.terminal else 202
        )

    @routes.get("/runs/{run_id}")
    async def get_run(run_id: str, session_id: str, submission_id: str) -> JSONResponse:
        state = await service.find_run(session_id, run_id, submission_id)
        return JSONResponse(run_view(state, limit=max_list_items))

    @routes.get("/runs/{run_id}/events")
    async def events(
        request: Request,
        run_id: str,
        session_id: str,
        submission_id: str,
        principal: AuthenticatedPrincipal = Depends(authorize),
        after: str | None = None,
    ) -> StreamingResponse:
        header = request.headers.get("last-event-id")
        after_id = cursor(header if header is not None else after)
        if header is not None and after is not None and cursor(after) != after_id:
            raise _BadRequest
        await service.find_run(session_id, run_id, submission_id)

        async def settled() -> bool:
            if service.submitting(session_id, submission_id):
                return False
            state = await service.find_run(session_id, run_id, submission_id)
            return state.status.terminal or state.status is RunStatus.WAITING_APPROVAL

        return StreamingResponse(
            event_stream(
                service.store,
                run_id,
                after_id,
                poll_seconds=event_poll_seconds,
                is_settled=settled,
                expires_at=principal.expires_at,
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    @routes.post("/runs/{run_id}/approvals/{tool_call_id}")
    async def decide(run_id: str, tool_call_id: str, request: Request) -> JSONResponse:
        data = _Approval.model_validate_json(await _body(request, max_request_bytes))
        selected = await service.find_run(data.session_id, run_id, data.submission_id)
        if selected.status is not RunStatus.WAITING_APPROVAL:
            return _error(409, "run_conflict", "The run is not waiting for approval.")
        if data.remember is not None:
            state = await service.decide_and_remember(
                data.session_id,
                run_id,
                data.submission_id,
                tool_call_id,
                data.approved,
                PermissionLifetime(data.remember),
            )
        else:
            state = await service.decide(data.session_id, run_id, tool_call_id, data.approved)
        return JSONResponse(run_view(state, limit=max_list_items))

    @routes.post("/permissions", status_code=201)
    async def create_permission(request: Request) -> JSONResponse:
        data = _PermissionCreate.model_validate_json(await _body(request, max_request_bytes))
        rule = await service.remember_permission(
            data.session_id,
            data.run_id,
            data.submission_id,
            data.tool_call_id,
            PolicyEffect(data.effect),
            PermissionLifetime(data.lifetime),
        )
        return JSONResponse(permission_view(rule), 201)

    @routes.get("/permissions")
    async def list_permissions(
        limit: int = max_list_items, before: str | None = None
    ) -> JSONResponse:
        if not 1 <= limit <= max_list_items:
            raise _BadRequest
        rules, next_cursor = await service.list_permissions(limit=limit, before=before)
        return JSONResponse(
            {
                "permissions": [permission_view(rule) for rule in rules],
                "next_cursor": next_cursor,
            }
        )

    @routes.delete("/permissions/{rule_id}", status_code=204)
    async def revoke_permission(rule_id: str) -> Response:
        await service.revoke_permission(rule_id)
        return Response(status_code=204)

    @routes.get("/audit")
    async def list_audit(limit: int = max_list_items, before: str | None = None) -> JSONResponse:
        if not 1 <= limit <= max_list_items:
            raise _BadRequest
        audit, next_cursor = await service.list_audit(limit=limit, before=before)
        return JSONResponse(
            {
                "audit": [audit_view(item) for item in audit],
                "next_cursor": next_cursor,
            }
        )

    @routes.post("/runs/{run_id}/cancel")
    async def cancel(run_id: str, session_id: str, submission_id: str) -> JSONResponse:
        state = await service.find_run(session_id, run_id, submission_id)
        if not state.status.terminal:
            state = await service.cancel(session_id, run_id)
        return JSONResponse(run_view(state, limit=max_list_items))

    @routes.get("/artifacts/{artifact_id}")
    async def artifact(
        artifact_id: str, session_id: str, run_id: str, submission_id: str
    ) -> JSONResponse:
        ref = await service.artifact_ref(session_id, run_id, submission_id, artifact_id)
        return JSONResponse(artifact_view(ref))

    @routes.get("/artifacts/{artifact_id}/content")
    async def artifact_content(
        artifact_id: str,
        session_id: str,
        run_id: str,
        submission_id: str,
        offset: int = 0,
        limit: int = 65_536,
    ) -> Response:
        ref = await service.artifact_ref(session_id, run_id, submission_id, artifact_id)
        data = await service.read_artifact(ref, offset, limit)
        return Response(
            data,
            media_type="application/octet-stream",
            headers={
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
                "Content-Disposition": "attachment",
            },
        )

    @routes.get("/artifacts/{artifact_id}/download")
    async def download(
        artifact_id: str, session_id: str, run_id: str, submission_id: str
    ) -> StreamingResponse:
        ref = await service.artifact_ref(session_id, run_id, submission_id, artifact_id)
        return StreamingResponse(
            await service.open_artifact(ref),
            media_type="application/octet-stream",
            headers={
                "Content-Length": str(ref.size_bytes),
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
                "Content-Disposition": "attachment",
            },
        )

    app.include_router(routes)
    if desktop_ui_root is not None:
        mount_desktop_ui(app, root=desktop_ui_root)
    return app
