from __future__ import annotations

import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from src.adapters.artifacts.externalizer import ArtifactPolicy, PolicyArtifactExternalizer
from src.adapters.artifacts.filesystem import FilesystemArtifactRepository
from src.adapters.context.bounded import BoundedContextProvider
from src.adapters.context.tokenizers import ConservativeTokenCounter
from src.adapters.model.litellm import LiteLLMModelGateway
from src.adapters.persistence.sqlite import SQLiteRunJournal
from src.adapters.tools.catalog import ToolCatalog
from src.adapters.tools.execution_store import SQLiteToolExecutionStore
from src.adapters.tools.local import LocalToolGateway
from src.adapters.tools.policy import PolicyToolGateway
from src.adapters.tools.router import ToolRouter
from src.adapters.tools.workspace import workspace_entries
from src.adapters.tools.workspace_paths import WorkspacePaths
from src.application.composition import ApplicationConfig, create_production_agent
from src.core.context.contracts import ContextRequest, TokenCounter
from src.core.context.model import ModelGateway, ModelMessage, ModelRole
from src.core.context.skills import SkillProvider
from src.core.execution.commands import RunLimits
from src.core.execution.state import RunState
from src.core.ids import Clock, EventId, IdGenerator, ProfileId, RunId, SessionId, SubmissionId
from src.core.tools.contracts import ToolGateway
from src.service.config import LocalServiceConfig
from src.service.control_store import SQLiteControlStore
from src.service.facade import LocalAgentService
from src.service.model_settings import DesktopModelGateway, DesktopModelSettings
from src.service.permissions import PersistentPermissionPolicy


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)

    def monotonic(self) -> float:
        return time.monotonic()


class UuidIds:
    def run(self) -> RunId:
        return RunId(uuid4().hex)

    def session(self) -> SessionId:
        return SessionId(uuid4().hex)

    def submission(self) -> SubmissionId:
        return SubmissionId(uuid4().hex)

    def profile(self) -> ProfileId:
        return ProfileId(uuid4().hex)

    def event(self) -> EventId:
        return EventId(uuid4().hex)

    def step(self) -> str:
        return uuid4().hex

    def model_call(self) -> str:
        return uuid4().hex


@dataclass(frozen=True, slots=True)
class ServiceDependencies:
    model: ModelGateway | None = None
    tools: ToolGateway | None = None
    token_counter: TokenCounter | None = None
    ids: IdGenerator | None = None
    clock: Clock | None = None
    skills: SkillProvider | None = None


async def create_local_service(
    config: LocalServiceConfig,
    dependencies: ServiceDependencies = ServiceDependencies(),
    *,
    model_settings: DesktopModelSettings | None = None,
) -> LocalAgentService:
    paths = config.paths
    for directory in (
        paths.run_db.parent,
        paths.tool_db.parent,
        paths.control_db.parent,
        paths.artifact_root,
    ):
        directory.mkdir(parents=True, exist_ok=True)
    store = SQLiteControlStore(paths.control_db)
    await store.open()
    try:
        if config.schema_version == 1:
            config = replace(
                config, workspaces=await store.list_workspace_grants(config.profile_id)
            )
        journal = SQLiteRunJournal(paths.run_db)
        app_config = ApplicationConfig(
            sqlite_path=paths.run_db,
            tool_execution_path=paths.tool_db,
            artifact_root=paths.artifact_root,
            artifact_workspace_id="artifact-"
            + sha256(str(paths.artifact_root).encode()).hexdigest(),
            limits=RunLimits(32, 300.0, 65_536),
            max_user_message_bytes=config.max_request_bytes,
        )
        repository = FilesystemArtifactRepository(
            paths.artifact_root, app_config.max_artifact_bytes
        )
        externalizer = PolicyArtifactExternalizer(
            repository,
            ArtifactPolicy(
                app_config.max_inline_artifact_bytes,
                app_config.max_artifact_bytes,
                app_config.max_artifact_summary_bytes,
                frozenset({"application/json", "text/plain", "application/octet-stream"}),
            ),
        )
        protected_paths: tuple[Path, ...] = (
            paths.run_db,
            paths.tool_db,
            paths.control_db,
            paths.artifact_root,
        )
        if model_settings:
            protected_paths += (model_settings.path.parent,)
        workspace_paths = tuple(
            WorkspacePaths(workspace, protected=protected_paths) for workspace in config.workspaces
        )
        entries = workspace_entries(workspace_paths)
        policy = PersistentPermissionPolicy(store, profile_id=config.profile_id)
        selected_tools = dependencies.tools
        if entries:
            execution_store = SQLiteToolExecutionStore(paths.tool_db)
            await execution_store.recover_abandoned()
            local_gateway = LocalToolGateway(
                ToolCatalog(entries),
                execution_store,
                externalizer,
                timeout_seconds=min(60.0, app_config.limits.max_elapsed_seconds),
            )
            guarded_gateway = PolicyToolGateway(policy, local_gateway)
            selected_tools = ToolRouter(
                {entry.spec.name: guarded_gateway for entry in entries},
                fallback=dependencies.tools,
            )
        counter = dependencies.token_counter or ConservativeTokenCounter()
        ids = dependencies.ids or UuidIds()
        clock = dependencies.clock or SystemClock()
        output_limit = app_config.context_budget.reserved_output_tokens
        model = dependencies.model or (
            DesktopModelGateway(model_settings, output_limit)
            if model_settings
            else LiteLLMModelGateway(
                config.model,
                max_output_tokens=output_limit,
                api_key=config.api_key,
                api_base=config.api_base,
            )
        )

        def request_factory(state: RunState, message: str) -> ContextRequest:
            return ContextRequest(
                state.session_id,
                state.profile_id,
                "local-v1",
                ModelMessage(ModelRole.SYSTEM, config.system_prompt),
                ModelMessage(ModelRole.USER, message),
                tuple(entry.spec for entry in entries),
            )

        agent = await create_production_agent(
            app_config,
            model=model,
            tools=selected_tools,
            context=BoundedContextProvider(journal, counter),
            context_counter=counter,
            context_request_factory=request_factory,
            ids=ids,
            clock=clock,
            profile_id=ProfileId(config.profile_id),
            journal=journal,
            artifacts=externalizer,
            artifact_repository=repository,
            owned_resources=(repository, externalizer),
            observer=store,
            skills=dependencies.skills,
            tool_policy=policy,
        )
    except BaseException:
        await store.close()
        raise
    return LocalAgentService(
        agent,
        store,
        journal,
        journal,
        ids,
        clock,
        repository,
        journal,
        policy,
        config.model,
        config.workspaces,
        model_settings,
    )
