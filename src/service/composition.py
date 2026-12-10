from __future__ import annotations

import json
import time
from collections.abc import Callable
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
from src.adapters.skills.filesystem import FilesystemSkillProvider
from src.adapters.tools.catalog import ToolCatalog, ToolCatalogEntry
from src.adapters.tools.docker import DockerInvocation, DockerToolGateway
from src.adapters.tools.execution_store import SQLiteToolExecutionStore
from src.adapters.tools.mcp import MCPToolGateway
from src.adapters.tools.mcp_client import mcp_client_factory
from src.adapters.tools.policy import PolicyToolGateway
from src.adapters.tools.router import ProjectScopeGateway, ToolRouter
from src.application.composition import ApplicationConfig, create_production_agent
from src.core.context.contracts import ContextRequest, TokenCounter
from src.core.context.model import ModelGateway, ModelMessage, ModelRole
from src.core.context.skills import SkillProvider
from src.core.execution.commands import RunLimits
from src.core.execution.state import RunState
from src.core.ids import Clock, EventId, IdGenerator, ProfileId, RunId, SessionId, SubmissionId
from src.core.tools.contracts import ToolGateway, ToolSpec
from src.service.config import LocalServiceConfig
from src.service.control_store import SQLiteControlStore
from src.service.facade import LocalAgentService
from src.service.model_settings import DesktopModelGateway, DesktopModelSettings
from src.service.permissions import PersistentPermissionPolicy
from src.service.project_registry import ProjectRegistry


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
    mcp_client_factory: Callable[[object], object] | None = None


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
    mcp_gateway: MCPToolGateway | None = None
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
        policy = PersistentPermissionPolicy(store, profile_id=config.profile_id)
        selected_tools = dependencies.tools
        routes: dict[str, ToolGateway] = {}
        extra_specs: list[ToolSpec] = []
        execution_store: SQLiteToolExecutionStore | None = None
        execution_store = SQLiteToolExecutionStore(paths.tool_db)
        await execution_store.recover_abandoned()
        registry = ProjectRegistry(
            config.workspaces,
            protected=protected_paths,
            execution_store=execution_store,
            externalizer=externalizer,
            policy=policy,
            store=store,
            profile_id=config.profile_id,
            timeout_seconds=min(60.0, app_config.limits.max_elapsed_seconds),
        )
        if config.mcp_servers:
            assert execution_store is not None
            mcp_gateway = MCPToolGateway(
                execution_store,
                externalizer,
                client_factory=dependencies.mcp_client_factory or mcp_client_factory,
                timeout_seconds=min(60.0, app_config.limits.max_elapsed_seconds),
            )
            for server in config.mcp_servers:
                await mcp_gateway.add_server(server.name, server)
            guarded_mcp = PolicyToolGateway(policy, mcp_gateway)
            for spec in mcp_gateway.specs:
                if (
                    spec.name in routes
                    or spec.name in {"read_artifact", "load_skill"}
                    or spec.name in registry.snapshot.names
                    or spec.name in registry.snapshot.gateways
                ):
                    raise ValueError(f"Duplicate tool name: {spec.name}")
                routes[spec.name] = guarded_mcp
                extra_specs.append(spec)
        if config.docker:
            assert execution_store is not None
            docker_config = config.docker
            workspace = next(
                (
                    item
                    for item in config.workspaces
                    if item.workspace_id == docker_config.workspace_id
                ),
                None,
            )
            if workspace is None:
                raise ValueError("Docker workspace is not granted")
            root = workspace.root.resolve(strict=True)
            sensitive = (*protected_paths, config.config_path)
            if any(path is not None and path.resolve().is_relative_to(root) for path in sensitive):
                raise ValueError("Docker workspace contains service data")
            spec = ToolSpec(
                "docker_run",
                "Run a shell command in the configured Docker image and workspace.",
                json.dumps(
                    {
                        "type": "object",
                        "properties": {
                            "command": {"type": "string"},
                            "cwd": {"type": "string"},
                        },
                        "required": ["command"],
                        "additionalProperties": False,
                    },
                    separators=(",", ":"),
                ),
                requires_approval=True,
                approval_scope="docker",
                workspace_id=docker_config.workspace_id,
            )
            if spec.name in routes:
                raise ValueError(f"Duplicate tool name: {spec.name}")

            async def docker_invocation(arguments: dict[str, object]) -> DockerInvocation:
                command = arguments.get("command")
                cwd = arguments.get("cwd", ".")
                if (
                    set(arguments) - {"command", "cwd"}
                    or type(command) is not str
                    or type(cwd) is not str
                ):
                    raise ValueError("Docker invocation is invalid")
                if len(command.encode("utf-8")) > 8192 or len(cwd.encode("utf-8")) > 4096:
                    raise ValueError("Docker invocation is too large")
                return DockerInvocation(command, cwd)

            docker_gateway = DockerToolGateway(
                ToolCatalog((ToolCatalogEntry(spec, docker_invocation, True),)),
                execution_store,
                externalizer,
                docker_executable=docker_config.executable,
                image=docker_config.image,
                workspace_root=root,
                protected_paths=(
                    *(path for path in sensitive if path is not None),
                    *(
                        path.with_name(path.name + suffix)
                        for path in (paths.run_db, paths.tool_db, paths.control_db)
                        for suffix in ("-wal", "-shm", "-journal")
                    ),
                ),
                timeout_seconds=min(60.0, app_config.limits.max_elapsed_seconds),
            )
            routes[spec.name] = PolicyToolGateway(policy, docker_gateway)
            extra_specs.append(spec)
        registry.reserve_names(frozenset(routes))
        if routes:
            selected_tools = ToolRouter(routes, fallback=dependencies.tools)
        scoped_tools: dict[str, str] = {}
        if config.docker:
            scoped_tools["docker_run"] = config.docker.workspace_id
        if selected_tools is not None and scoped_tools:
            selected_tools = ProjectScopeGateway(
                selected_tools,
                store,
                scoped_tools,
                frozenset(workspace.workspace_id for workspace in config.workspaces),
                config.profile_id,
            )
        from src.service.project_registry import ProjectToolGateway

        selected_tools = ProjectToolGateway(registry, selected_tools)
        skills = dependencies.skills or (
            FilesystemSkillProvider(config.skill_root) if config.skill_root else None
        )
        if skills is not None:
            await skills.catalog(ProfileId(config.profile_id))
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

        async def request_factory(state: RunState, message: str) -> ContextRequest:
            session = await store.get_session(state.session_id.value)
            if session is None or session.profile_id != config.profile_id:
                raise ValueError("Session is unavailable")
            project_id = session.workspace_id
            snapshot = registry.snapshot
            granted = frozenset(item.workspace_id for item in snapshot.workspaces)
            if project_id is not None and project_id not in granted:
                raise ValueError("Project is no longer authorized")
            project_specs = tuple(
                spec
                for spec in snapshot.specs
                if project_id is None or spec.workspace_id == project_id
            )
            extras = tuple(
                spec
                for spec in extra_specs
                if spec.name != "docker_run"
                or project_id is None
                or spec.workspace_id == project_id
            )
            return ContextRequest(
                state.session_id,
                state.profile_id,
                "local-v1",
                ModelMessage(ModelRole.SYSTEM, config.system_prompt),
                ModelMessage(ModelRole.USER, message),
                (*project_specs, *extras),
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
            owned_resources=(repository, externalizer, *((mcp_gateway,) if mcp_gateway else ())),
            observer=store,
            skills=skills,
            tool_policy=policy,
        )
    except BaseException:
        try:
            if mcp_gateway is not None:
                await mcp_gateway.aclose()
        finally:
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
        project_registry=registry,
        fixed_project_ids=frozenset({config.docker.workspace_id}) if config.docker else frozenset(),
    )
