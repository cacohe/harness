from __future__ import annotations

import asyncio
import stat
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, nullcontext
from hashlib import sha256
from pathlib import Path

from src.application.agent import Agent, AgentSession
from src.application.runtime import RuntimeBusyError
from src.core.artifacts.contracts import ArtifactRef, ArtifactRepository
from src.core.artifacts.lifecycle import ArtifactOwnershipStore
from src.core.context.contracts import ConversationPage, ConversationReader
from src.core.execution.errors import RunErrorCode
from src.core.execution.state import RunState, RunStatus
from src.core.ids import Clock, IdGenerator, ProfileId, RunId, SessionId, SubmissionId
from src.core.persistence.journal import JournalError, RunJournal
from src.core.tools.policy import PolicyEffect
from src.service.config import WorkspaceConfig
from src.service.control_store import ControlStoreError, SessionRecord, SQLiteControlStore
from src.service.model_settings import DesktopModelSettings
from src.service.permissions import (
    PermissionAudit,
    PermissionLifetime,
    PermissionRule,
    PersistentPermissionPolicy,
)
from src.service.project_changes import project_changes, project_diff
from src.service.project_registry import ProjectRegistry, ProjectSnapshot


class UnknownSessionError(LookupError):
    """The requested session does not belong to the local profile."""


class LocalAgentService:
    def __init__(
        self,
        agent: Agent,
        store: SQLiteControlStore,
        journal: RunJournal,
        reader: ConversationReader,
        ids: IdGenerator,
        clock: Clock,
        repository: ArtifactRepository,
        ownership: ArtifactOwnershipStore,
        permissions: PersistentPermissionPolicy,
        model: str,
        workspaces: tuple[WorkspaceConfig, ...],
        model_settings: DesktopModelSettings | None = None,
        *,
        project_registry: ProjectRegistry | None = None,
        fixed_project_ids: frozenset[str] = frozenset(),
    ) -> None:
        self._model_settings = model_settings
        self.model = model
        self._workspaces = workspaces
        self._project_registry = project_registry
        self._fixed_project_ids = fixed_project_ids
        self._agent = agent
        self.store = store
        self._journal = journal
        self._reader = reader
        self._ids = ids
        self._clock = clock
        self._repository = repository
        self._ownership = ownership
        self._permissions = permissions
        self._sessions: dict[str, tuple[AgentSession, int]] = {}
        self._lock = asyncio.Lock()
        self._scope_lock = project_registry.scope_lock if project_registry else asyncio.Lock()
        self._scope_reservations: dict[str, str | None] = {}
        self._jobs: dict[
            tuple[str, str], tuple[str, asyncio.Future[RunState], asyncio.Task[None]]
        ] = {}
        self._closing = False

    @property
    def workspaces(self) -> tuple[WorkspaceConfig, ...]:
        return (
            self._project_registry.snapshot.workspaces
            if self._project_registry
            else self._workspaces
        )

    async def _project_change_available(self, workspace_id: str | None) -> None:
        before = None
        while True:
            sessions = await self.store.list_sessions(
                limit=128, before=before, profile_id=self._agent.profile_id.value
            )
            for session in sessions:
                if session.workspace_id is not None and session.workspace_id != workspace_id:
                    continue
                if session.session_id in self._scope_reservations or any(
                    key[0] == session.session_id for key in self._jobs
                ):
                    raise RuntimeBusyError
                head = await self._journal.load_head(SessionId(session.session_id))
                if head.state is not None and not head.state.status.terminal:
                    raise RuntimeBusyError
            if len(sessions) < 128:
                return
            before = sessions[-1].session_id

    async def add_project(self, root: Path) -> WorkspaceConfig:
        registry = self._project_registry
        if registry is None:
            raise ValueError("Live projects are unavailable")
        if not root.is_absolute():
            raise ValueError("Project folder must be absolute")
        WorkspaceConfig("project-validation", root)
        for component in (root, *root.parents):
            metadata = component.lstat()
            if stat.S_ISLNK(metadata.st_mode) or (
                getattr(metadata, "st_file_attributes", 0)
                & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
            ):
                raise ValueError("Project path contains a link")
        canonical = root.resolve(strict=True)
        for path in registry.protected:
            protected = path.resolve(strict=False)
            if protected.is_relative_to(canonical) or canonical.is_relative_to(protected):
                raise ValueError("Project contains service data")
        async with self._scope_lock:
            for existing in self.workspaces:
                if existing.root.resolve(strict=True) == canonical:
                    return existing
            await self._project_change_available(None)
            identifier = await self.store.workspace_id_for_root(
                self._agent.profile_id.value, canonical
            )
            if identifier is None:
                identifier = "folder-" + sha256(str(canonical).encode()).hexdigest()[:24]
            workspace = WorkspaceConfig(identifier, canonical)
            grants = (*self.workspaces, workspace)
            snapshot = registry.prepare(grants)
            await self._commit_project_snapshot(grants, snapshot)
            return workspace

    async def remove_project(self, workspace_id: str) -> None:
        registry = self._project_registry
        if registry is None:
            raise ValueError("Live projects are unavailable")
        async with self._scope_lock:
            if workspace_id not in {item.workspace_id for item in self.workspaces}:
                raise ValueError("Project is unavailable")
            if workspace_id in self._fixed_project_ids:
                raise ValueError("Project is required by Docker tools")
            if registry.has_active_execution(workspace_id):
                raise RuntimeBusyError
            await self._project_change_available(workspace_id)
            await self._project_change_available(None)
            grants = tuple(item for item in self.workspaces if item.workspace_id != workspace_id)
            snapshot = registry.prepare(grants)
            retired = next(item for item in self.workspaces if item.workspace_id == workspace_id)
            await self._commit_project_snapshot(
                grants, snapshot, revoke_ids=(workspace_id,), retired=retired
            )

    async def _commit_project_snapshot(
        self,
        grants: tuple[WorkspaceConfig, ...],
        snapshot: ProjectSnapshot,
        *,
        revoke_ids: tuple[str, ...] = (),
        retired: WorkspaceConfig | None = None,
    ) -> None:
        assert self._project_registry is not None
        operation = asyncio.create_task(
            self.store.replace_workspace_grants(
                self._agent.profile_id.value, grants, revoke_ids=revoke_ids, retired=retired
            )
        )
        cancelled = False
        while not operation.done():
            try:
                await asyncio.shield(operation)
            except asyncio.CancelledError:
                cancelled = True
        await operation
        self._project_registry.publish(snapshot)
        if cancelled:
            raise asyncio.CancelledError

    def _now(self) -> str:
        return self._clock.now().isoformat(timespec="seconds").replace("+00:00", "Z")

    async def _owned(self, session_id: str) -> SessionRecord:
        session = await self.store.get_session(session_id)
        if session is None or session.profile_id != self._agent.profile_id.value:
            raise UnknownSessionError
        return session

    async def _readable(self, session_id: str) -> SessionRecord:
        session = await self.store.get_session(session_id, include_archived=True)
        if session is None or session.profile_id != self._agent.profile_id.value:
            raise UnknownSessionError
        return session

    @asynccontextmanager
    async def _handle(self, record: SessionRecord) -> AsyncIterator[AgentSession]:
        key = record.session_id
        async with self._lock:
            await self._owned(key)
            active = self._sessions.get(key)
            if active is None:
                handle = await self._agent.open_session(
                    SessionId(key), profile_id=ProfileId(record.profile_id)
                )
                count = 0
            else:
                handle, count = active
            self._sessions[key] = (handle, count + 1)
        try:
            yield handle
        finally:
            async with self._lock:
                _, count = self._sessions[key]
                if count == 1:
                    try:
                        await handle.close()
                    finally:
                        self._sessions.pop(key)
                else:
                    self._sessions[key] = (handle, count - 1)

    async def create_session(
        self, *, title: str | None = None, workspace_id: str | None = None
    ) -> SessionRecord:
        async with self._scope_lock:
            if workspace_id is not None and not any(
                w.workspace_id == workspace_id for w in self.workspaces
            ):
                raise ValueError("Project is not authorized")
            identifier = self._ids.session()
            at = self._now()
            record = SessionRecord(
                identifier.value, self._agent.profile_id.value, title, at, at, workspace_id
            )
            handle = await self._agent.open_session(identifier)
            try:
                return await self.store.upsert_session(record)
            finally:
                await handle.close()

    async def list_sessions(
        self,
        *,
        limit: int,
        before: str | None = None,
        archived: bool = False,
        q: str | None = None,
        workspace_id: str | None = None,
        sort: str = "recent",
    ) -> tuple[SessionRecord, ...]:
        matching_workspace_ids = (
            tuple(
                workspace.workspace_id
                for workspace in self.workspaces
                if q.casefold() in workspace.root.name.casefold()
                or q.casefold() in workspace.workspace_id.casefold()
            )
            if q
            else ()
        )
        records = await self.store.list_sessions(
            limit=limit,
            before=before,
            profile_id=self._agent.profile_id.value,
            archived=archived,
            q=q,
            workspace_id=workspace_id,
            matching_workspace_ids=matching_workspace_ids,
            sort=sort,
        )
        result = []
        for record in records:
            if not record.title:
                state = (await self._journal.load_head(SessionId(record.session_id))).state
                if state is not None and state.profile_id == self._agent.profile_id:
                    entry = await self._journal.find_run_input(
                        state.session_id, state.run_id, state.submission_id
                    )
                    if entry is not None:
                        record = await self._record_title(record, entry.content, record.updated_at)
            result.append(record)
        return tuple(result)

    async def get_session(self, session_id: str) -> SessionRecord:
        return await self._owned(session_id)

    async def update_session(
        self,
        session_id: str,
        *,
        title: str | None = None,
        pinned: bool | None = None,
        workspace_id: str | None = None,
    ) -> SessionRecord:
        async with self._scope_lock:
            return await self._update_session_locked(
                session_id, title=title, pinned=pinned, workspace_id=workspace_id
            )

    async def _update_session_locked(
        self,
        session_id: str,
        *,
        title: str | None,
        pinned: bool | None,
        workspace_id: str | None,
    ) -> SessionRecord:
        record = await self._owned(session_id)
        if workspace_id is not None:
            if not any(w.workspace_id == workspace_id for w in self.workspaces):
                raise ValueError("Project is not authorized")
            if record.workspace_id is not None:
                raise ValueError("Project is already assigned")
            if session_id in self._sessions or any(key[0] == session_id for key in self._jobs):
                raise JournalError(RunErrorCode.JOURNAL_CONFLICT)
            head = await self._journal.load_head(SessionId(session_id))
            if head.state is not None and not head.state.status.terminal:
                raise JournalError(RunErrorCode.JOURNAL_CONFLICT)
        updated = await self.store.update_session(
            session_id,
            self._agent.profile_id.value,
            title=title,
            pinned=pinned,
            workspace_id=workspace_id,
        )
        if updated is None:
            raise UnknownSessionError
        return updated

    async def _record_title(self, record: SessionRecord, message: str, at: str) -> SessionRecord:
        try:
            return await self.store.record_submission(record, message, at)
        except ControlStoreError:
            # Titles are derived metadata. A later listing can recover from the durable input.
            return record

    async def read_timeline(
        self, session_id: str, *, before_sequence: int | None, limit: int
    ) -> ConversationPage:
        await self._readable(session_id)
        return await self._reader.read_page(SessionId(session_id), before_sequence, limit)

    def _project_root(self, record: SessionRecord):
        workspace = next(
            (item for item in self.workspaces if item.workspace_id == record.workspace_id), None
        )
        if workspace is None:
            raise ValueError("Session project is unavailable")
        return workspace.root

    async def read_project_changes(self, session_id: str) -> dict[str, object]:
        return await project_changes(self._project_root(await self._owned(session_id)))

    async def read_project_diff(self, session_id: str, path: str) -> dict[str, object]:
        return await project_diff(self._project_root(await self._owned(session_id)), path)

    async def set_session_archived(self, session_id: str, *, archived: bool) -> None:
        async with self._lock:
            if archived:
                await self._owned(session_id)
                if session_id in self._sessions or any(key[0] == session_id for key in self._jobs):
                    raise JournalError(RunErrorCode.JOURNAL_CONFLICT)
                head = await self._journal.load_head(SessionId(session_id))
                if head.state is not None and (
                    head.state.profile_id != self._agent.profile_id
                    or not head.state.status.terminal
                ):
                    raise JournalError(RunErrorCode.JOURNAL_CONFLICT)
            if not await self.store.set_archived(
                session_id, self._agent.profile_id.value, archived=archived
            ):
                raise UnknownSessionError

    async def list_tasks(
        self, *, limit: int, before: str | None = None
    ) -> tuple[tuple[RunState, ...], str | None]:
        profile_id = self._agent.profile_id.value
        sessions = await self.store.list_sessions(limit=limit, before=before, profile_id=profile_id)
        current: list[RunState] = []
        for session in sessions:
            head = await self._journal.load_head(SessionId(session.session_id))
            if head.state is not None and head.state.profile_id.value == session.profile_id:
                current.append(head.state)
        cursor = None
        if len(sessions) == limit and await self.store.list_sessions(
            limit=1, before=sessions[-1].session_id, profile_id=profile_id
        ):
            cursor = sessions[-1].session_id
        return tuple(current), cursor

    async def submit(
        self,
        session_id: str,
        message: str,
        submission_id: str,
        *,
        on_accept: Callable[[RunState], None] | None = None,
    ) -> RunState:
        record = await self._owned(session_id)
        if await self.store.is_archived(session_id, record.profile_id):
            raise JournalError(RunErrorCode.JOURNAL_CONFLICT)
        async with self._scope_lock:
            if record.workspace_id is not None and not any(
                workspace.workspace_id == record.workspace_id for workspace in self.workspaces
            ):
                raise ValueError("Session project is no longer authorized")
            await self._check_checkout_available(record)
            self._scope_reservations[session_id] = record.workspace_id
        try:
            return await self._submit_reserved(record, message, submission_id, on_accept=on_accept)
        finally:
            async with self._scope_lock:
                self._scope_reservations.pop(session_id, None)

    async def _check_checkout_available(self, record: SessionRecord) -> None:
        before = None
        while True:
            sessions = await self.store.list_sessions(
                limit=128, before=before, profile_id=self._agent.profile_id.value
            )
            for other in sessions:
                if other.session_id == record.session_id:
                    continue
                if (
                    record.workspace_id is not None
                    and other.workspace_id is not None
                    and record.workspace_id != other.workspace_id
                ):
                    continue
                if other.session_id in self._scope_reservations:
                    raise RuntimeBusyError
                head = await self._journal.load_head(SessionId(other.session_id))
                if head.state is not None and not head.state.status.terminal:
                    raise RuntimeBusyError
            if len(sessions) < 128:
                break
            before = sessions[-1].session_id

    async def _submit_reserved(
        self,
        record: SessionRecord,
        message: str,
        submission_id: str,
        *,
        on_accept: Callable[[RunState], None] | None = None,
    ) -> RunState:
        session_id = record.session_id
        async with self._handle(record) as handle:

            def accepted(state: RunState) -> None:
                if self._model_settings and state.status in (RunStatus.CREATED, RunStatus.RUNNING):
                    self._model_settings.pin(state.run_id.value)
                if on_accept:
                    on_accept(state)

            async with self._model_settings.operation() if self._model_settings else nullcontext():
                try:
                    state = await handle.submit(
                        message, SubmissionId(submission_id), on_accept=accepted
                    )
                finally:
                    if self._model_settings:
                        head = await self._journal.load_head(SessionId(session_id))
                        if head.state is not None and head.state.status.terminal:
                            self._model_settings.release(head.state.run_id.value)
            await self._record_title(record, message, self._now())
        return state

    async def start_submission(self, session_id: str, message: str, submission_id: str) -> RunState:
        key = (session_id, submission_id)
        if self._closing:
            raise RuntimeBusyError
        existing = self._jobs.get(key)
        if existing is not None:
            original, accepted, _ = existing
            if original != message:
                raise JournalError(RunErrorCode.JOURNAL_CONFLICT)
            return await asyncio.shield(accepted)
        if len(self._jobs) >= 128:
            raise RuntimeBusyError
        accepted = asyncio.get_running_loop().create_future()

        async def drive() -> None:
            try:
                await self.submit(session_id, message, submission_id, on_accept=accepted.set_result)
            except asyncio.CancelledError:
                if not accepted.done():
                    accepted.cancel()
                raise
            except Exception as error:
                if not accepted.done():
                    accepted.set_exception(error)
                    accepted.exception()
            finally:
                self._jobs.pop(key, None)

        task = asyncio.create_task(drive())
        self._jobs[key] = (message, accepted, task)
        return await asyncio.shield(accepted)

    async def find_run(self, session_id: str, run_id: str, submission_id: str) -> RunState:
        record = await self._owned(session_id)
        async with self._handle(record):
            state = await self._journal.find_run_state(
                SessionId(session_id), RunId(run_id), SubmissionId(submission_id)
            )
        if state is None:
            raise UnknownSessionError
        return state

    async def find_readable_run(self, session_id: str, run_id: str, submission_id: str) -> RunState:
        await self._readable(session_id)
        state = await self._journal.find_run_state(
            SessionId(session_id), RunId(run_id), SubmissionId(submission_id)
        )
        if state is None or state.profile_id != self._agent.profile_id:
            raise UnknownSessionError
        return state

    def submitting(self, session_id: str, submission_id: str) -> bool:
        return (session_id, submission_id) in self._jobs

    async def artifact_ref(
        self, session_id: str, run_id: str, submission_id: str, artifact_id: str
    ) -> ArtifactRef:
        state = await self.find_readable_run(session_id, run_id, submission_id)
        facts = await self._ownership.load_artifact_attachments(state.session_id, state.run_id)
        for fact in facts:
            if fact.artifact.artifact_id == artifact_id:
                return fact.artifact
        raise UnknownSessionError

    async def read_artifact(self, ref: ArtifactRef, offset: int, limit: int) -> bytes:
        if not 0 <= offset <= ref.size_bytes or not 1 <= limit <= 65_536:
            raise ValueError("Invalid Artifact byte range")
        result = bytearray()
        position = 0
        end = min(offset + limit, ref.size_bytes)
        async for chunk in await self.open_artifact(ref):
            next_position = position + len(chunk)
            if next_position > offset and position < end:
                result.extend(chunk[max(0, offset - position) : end - position])
            position = next_position
        return bytes(result)

    async def open_artifact(self, ref: ArtifactRef) -> AsyncIterator[bytes]:
        if await self._repository.stat(ref.artifact_id) != ref:
            raise UnknownSessionError
        return self._repository.open(ref.artifact_id)

    async def current_run(self, session_id: str) -> RunState | None:
        record = await self._readable(session_id)
        if await self.store.is_archived(session_id, record.profile_id):
            state = (await self._journal.load_head(SessionId(session_id))).state
            if state is not None and state.profile_id != self._agent.profile_id:
                raise UnknownSessionError
            return state
        async with self._handle(record):
            return (await self._journal.load_head(SessionId(session_id))).state

    async def decide(
        self, session_id: str, run_id: str, tool_call_id: str, approved: bool
    ) -> RunState:
        async with self._handle(await self._owned(session_id)) as handle:
            async with (
                self._model_settings.operation(run_id) if self._model_settings else nullcontext()
            ):
                try:
                    return await handle.decide_tool_call(RunId(run_id), tool_call_id, approved)
                finally:
                    if self._model_settings:
                        head = await self._journal.load_head(SessionId(session_id))
                        if head.state is not None and head.state.status.terminal:
                            self._model_settings.release(run_id)

    async def remember_permission(
        self,
        session_id: str,
        run_id: str,
        submission_id: str,
        tool_call_id: str,
        effect: PolicyEffect,
        lifetime: PermissionLifetime,
    ) -> PermissionRule:
        rule = await self._prepare_permission(
            session_id,
            run_id,
            submission_id,
            tool_call_id,
            effect,
            lifetime,
        )
        saved = await self._persist_remembered_if_granted(rule)
        if saved is None:
            raise ValueError("Project is no longer authorized")
        return saved

    async def decide_and_remember(
        self,
        session_id: str,
        run_id: str,
        submission_id: str,
        tool_call_id: str,
        approved: bool,
        lifetime: PermissionLifetime,
    ) -> RunState:
        rule = await self._prepare_permission(
            session_id,
            run_id,
            submission_id,
            tool_call_id,
            PolicyEffect.ALLOW if approved else PolicyEffect.DENY,
            lifetime,
        )
        state = await self.decide(session_id, run_id, tool_call_id, approved)
        await self._persist_remembered_if_granted(rule)
        return state

    async def _persist_remembered_if_granted(self, rule: PermissionRule) -> PermissionRule | None:
        async with self._scope_lock:
            registry = self._project_registry
            if (
                registry is not None
                and registry.is_local_name(rule.target.tool_name)
                and rule.target.workspace_id not in {item.workspace_id for item in self.workspaces}
            ):
                return None
            return await self._permissions.persist_remembered(rule)

    async def _prepare_permission(
        self,
        session_id: str,
        run_id: str,
        submission_id: str,
        tool_call_id: str,
        effect: PolicyEffect,
        lifetime: PermissionLifetime,
    ) -> PermissionRule:
        state = await self.find_run(session_id, run_id, submission_id)
        step = state.current_step
        pending = None if step is None else step.tool_call
        if (
            state.status is not RunStatus.WAITING_APPROVAL
            or pending is None
            or pending.tool_call_id != tool_call_id
            or pending.approval is None
            or pending.approval.approved is not None
        ):
            raise JournalError(RunErrorCode.JOURNAL_CONFLICT)
        return self._permissions.prepare_remembered(
            pending.request,
            state.session_id,
            state.run_id,
            effect,
            lifetime,
        )

    async def list_permissions(
        self, *, limit: int, before: str | None = None
    ) -> tuple[tuple[PermissionRule, ...], str | None]:
        requested = min(limit + 1, 1_024)
        rules = await self.store.list_rules(
            self._agent.profile_id.value, limit=requested, before=before
        )
        has_more = len(rules) > limit or (limit == 1_024 and len(rules) == limit)
        selected = rules[:limit]
        return selected, selected[-1].rule_id if has_more and selected else None

    async def revoke_permission(self, rule_id: str) -> None:
        await self.store.revoke_rule(rule_id, self._agent.profile_id.value)

    async def list_audit(
        self, *, limit: int, before: str | None = None
    ) -> tuple[tuple[PermissionAudit, ...], str | None]:
        requested = min(limit + 1, 1_024)
        audit = await self.store.list_audit(
            self._agent.profile_id.value, limit=requested, before=before
        )
        has_more = len(audit) > limit or (limit == 1_024 and len(audit) == limit)
        selected = audit[:limit]
        return selected, selected[-1].audit_id if has_more and selected else None

    async def cancel(self, session_id: str, run_id: str) -> RunState:
        async with self._handle(await self._owned(session_id)) as handle:
            state = await handle.cancel(RunId(run_id))
            if self._model_settings and state.status.terminal:
                self._model_settings.release(run_id)
            return state

    async def close(self) -> None:
        self._closing = True
        jobs = tuple(job[2] for job in self._jobs.values())
        try:
            await self._agent.close()
        finally:
            await asyncio.gather(*jobs, return_exceptions=True)
            if self._model_settings:
                self._model_settings.clear_runs()
            await self.store.close()
