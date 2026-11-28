from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from uuid import uuid4

from src.adapters.artifacts.filesystem import FilesystemArtifactRepository
from src.adapters.context.bounded import BoundedContextProvider
from src.adapters.context.tokenizers import ConservativeTokenCounter
from src.adapters.model.litellm import LiteLLMModelGateway
from src.adapters.persistence.sqlite import SQLiteRunJournal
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
    config: LocalServiceConfig, dependencies: ServiceDependencies = ServiceDependencies()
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
        counter = dependencies.token_counter or ConservativeTokenCounter()
        ids = dependencies.ids or UuidIds()
        clock = dependencies.clock or SystemClock()
        model = dependencies.model or LiteLLMModelGateway(
            config.model, max_output_tokens=app_config.context_budget.reserved_output_tokens
        )

        def request_factory(state: RunState, message: str) -> ContextRequest:
            return ContextRequest(
                state.session_id,
                state.profile_id,
                "local-v1",
                ModelMessage(ModelRole.SYSTEM, config.system_prompt),
                ModelMessage(ModelRole.USER, message),
            )

        agent = await create_production_agent(
            app_config,
            model=model,
            tools=dependencies.tools,
            context=BoundedContextProvider(journal, counter),
            context_counter=counter,
            context_request_factory=request_factory,
            ids=ids,
            clock=clock,
            profile_id=ProfileId(config.profile_id),
            journal=journal,
            artifact_repository=repository,
            observer=store,
            skills=dependencies.skills,
        )
    except BaseException:
        await store.close()
        raise
    return LocalAgentService(agent, store, journal, ids, clock, repository, journal)
