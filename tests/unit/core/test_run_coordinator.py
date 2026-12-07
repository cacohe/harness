import asyncio
import json
from collections import deque
from dataclasses import replace
from datetime import datetime, timezone

import pytest
from src.adapters.artifacts.externalizer import ArtifactPolicy, PolicyArtifactExternalizer
from src.adapters.artifacts.memory import InMemoryArtifactRepository
from src.adapters.context.tokenizers import ExactTokenCounter
from src.adapters.persistence.memory import InMemoryRunJournal
from src.core.artifacts.contracts import ArtifactRef, InlineContent
from src.core.artifacts.lifecycle import ArtifactAttachmentRole
from src.core.context.contracts import (
    ContextBudget,
    ContextBudgetExceeded,
    ContextRequest,
    ContextWindow,
    EstimateQuality,
    TokenEstimate,
)
from src.core.context.model import ModelMessage, ModelResponse, ModelRole, ModelToolCall
from src.core.context.skills import (
    ResolvedSkill,
    SkillBinding,
    SkillCatalogEntry,
    skill_content_sha256,
)
from src.core.execution.commands import (
    AdvanceRun,
    CancelRun,
    CommandContext,
    DecideToolCall,
    ResumeRun,
    RunLimits,
    SubmitRun,
)
from src.core.execution.coordinator import RunCoordinator
from src.core.execution.errors import RunErrorCode, RunFailure
from src.core.execution.projection import LOAD_SKILL_TOOL_NAME, load_skill_tool_spec
from src.core.execution.state import RunState, RunStatus
from src.core.ids import EventId, ProfileId, RunId, SessionId, SubmissionId
from src.core.persistence.journal import ConversationSummaryCheckpoint, JournalError
from src.core.tools.contracts import ToolApproval, ToolResult, ToolResultStatus, ToolSpec
from src.core.tools.policy import PolicyEffect, ToolPolicyDecision, ToolPolicyInput

NOW = datetime(2026, 11, 18, tzinfo=timezone.utc)
RUN = RunId("run")
SESSION = SessionId("session")
SUBMISSION = SubmissionId("submission")
PROFILE = ProfileId("profile")
LIMITS = RunLimits(8, 60, 64)
BUDGET = ContextBudget(100, 10, 5)
SKILL_BUDGET = ContextBudget(1_000, 10, 5)


class Clock:
    def __init__(self):
        self.tick = 0.0

    def now(self):
        return NOW

    def monotonic(self):
        return self.tick


class Ids:
    def __init__(self):
        self.count = 0

    def event(self):
        self.count += 1
        return EventId(f"event-{self.count}")

    def step(self):
        self.count += 1
        return f"step-{self.count}"

    def model_call(self):
        self.count += 1
        return f"model-{self.count}"


class Context:
    def __init__(self, calls, failure=None, checkpoint=None):
        self.calls = calls
        self.failure = failure
        self.checkpoint = checkpoint

    async def build(self, request, budget):
        self.calls.append("context")
        if self.failure:
            raise self.failure
        return ContextWindow(
            (request.system_message, *request.skill_messages, request.current_input),
            request.tools,
            TokenEstimate(2, EstimateQuality.EXACT),
            budget,
            (),
            request.policy_version,
            self.checkpoint,
        )


class Model:
    def __init__(self, calls, responses):
        self.calls = calls
        self.responses = deque(responses)

    async def complete(self, request):
        self.calls.append("model")
        value = self.responses.popleft()
        if isinstance(value, BaseException):
            raise value
        return value


class Skills:
    def __init__(self, *, body="Activated instructions", fail_resolve=False):
        self.calls = []
        self.body = body
        self.fail_resolve = fail_resolve
        message = ModelMessage(ModelRole.SYSTEM, self.body)
        self.binding = SkillBinding("review", "v1", skill_content_sha256((message,)))

    async def catalog(self, profile_id):
        self.calls.append(("catalog", profile_id))
        return (SkillCatalogEntry("review", "Review changes", "v1"),)

    async def activate(self, name, *, profile_id):
        self.calls.append(("activate", name, profile_id))
        if name != "review":
            raise ValueError("missing")
        return ResolvedSkill(
            self.binding,
            (ModelMessage(ModelRole.SYSTEM, self.body),),
        )

    async def resolve(self, binding, *, profile_id):
        self.calls.append(("resolve", binding, profile_id))
        if self.fail_resolve:
            raise ValueError("changed")
        return ResolvedSkill(
            self.binding,
            (ModelMessage(ModelRole.SYSTEM, self.body),),
        )


class Tools:
    def __init__(self, calls, results):
        self.calls = calls
        self.results = deque(results)
        self.requests = []

    async def execute(self, request):
        self.calls.append(f"tool:{request.tool_call_id}")
        self.requests.append(request)
        value = self.results.popleft()
        if isinstance(value, BaseException):
            raise value
        if type(value) is ToolResult and value.execution_key is None:
            return ToolResult(
                value.status,
                inline_content=value.inline_content,
                artifacts=value.artifacts,
                summary=value.summary,
                failure=value.failure,
                execution_key=request.idempotency_key,
            )
        return value


class Policy:
    def __init__(self, *decisions):
        self.decisions = deque(decisions)
        self.inputs = []

    async def decide(self, value):
        self.inputs.append(value)
        return self.decisions.popleft()


class Journal(InMemoryRunJournal):
    def __init__(self, calls):
        super().__init__()
        self.calls = calls
        self.batches = []

    async def commit(self, batch, expected_version):
        self.calls.append("journal")
        self.batches.append((batch, expected_version))
        return await super().commit(batch, expected_version)


def command_context(name="external"):
    return CommandContext(NOW, 0, (EventId(name),))


def submit():
    return SubmitRun(
        RUN,
        SESSION,
        SUBMISSION,
        PROFILE,
        "question",
        context=command_context(),
    )


def request(tools=()):
    return ContextRequest(
        SESSION,
        PROFILE,
        "v1",
        ModelMessage(ModelRole.SYSTEM, "system"),
        ModelMessage(ModelRole.USER, "question"),
        tools,
    )


def initial(limits=LIMITS):
    return RunState.create(submit(), limits)


def coordinator(
    *,
    responses,
    specs=(),
    tool_results=(),
    context_failure=None,
    checkpoint=None,
    journal=None,
    context=None,
    context_request=None,
    context_budget=BUDGET,
    model=None,
    skills=None,
    tool_policy=None,
):
    calls = []
    journal = journal or Journal(calls)
    repository = InMemoryArtifactRepository(1024)
    externalizer = PolicyArtifactExternalizer(
        repository,
        ArtifactPolicy(8, 1024, 64, frozenset({"application/json", "text/plain"})),
    )
    tools = Tools(calls, tool_results)
    result = RunCoordinator(
        context=context or Context(calls, context_failure, checkpoint),
        model=model or Model(calls, responses),
        tools=tools,
        artifacts=externalizer,
        journal=journal,
        clock=Clock(),
        ids=Ids(),
        context_request=context_request
        or request((*specs, load_skill_tool_spec()) if skills is not None else specs),
        context_budget=context_budget,
        context_counter=ExactTokenCounter(),
        skills=skills,
        skill_tool=load_skill_tool_spec() if skills is not None else None,
        tool_policy=tool_policy,
    )
    return result, calls, journal, tools, repository


@pytest.mark.parametrize(
    ("effect", "original_approval", "available", "requires_approval"),
    [
        (PolicyEffect.ALLOW, True, True, False),
        (PolicyEffect.ASK, False, True, True),
        (PolicyEffect.DENY, False, False, False),
    ],
)
def test_policy_decision_is_frozen_into_the_durable_tool_request(
    effect, original_approval, available, requires_approval
):
    spec = ToolSpec(
        "write",
        "write",
        "{}",
        requires_approval=original_approval,
        approval_scope="workspace-write",
        workspace_id="workspace",
    )
    arguments = '{"path":"notes/today.md"}'
    policy = Policy(ToolPolicyDecision(effect))
    coordinator_, _, _, tools, _ = coordinator(
        responses=[ModelResponse(tool_calls=(ModelToolCall("call", "write", arguments),))],
        specs=(spec,),
        tool_policy=policy,
    )

    durable = run(coordinator_.advance(initial(), submit())).state

    assert durable.current_step is not None
    assert durable.current_step.model_call is not None
    (tool_request,) = durable.current_step.model_call.tool_requests
    assert tool_request.available is available
    assert tool_request.requires_approval is requires_approval
    assert policy.inputs == [
        ToolPolicyInput(
            PROFILE,
            SESSION,
            RUN,
            "call",
            "write",
            arguments,
            "workspace-write",
            "workspace",
        )
    ]
    assert tools.requests == []


def test_denied_policy_call_never_reaches_the_tool_gateway():
    policy = Policy(ToolPolicyDecision(PolicyEffect.DENY))
    coordinator_, _, _, tools, _ = coordinator(
        responses=[ModelResponse(tool_calls=(ModelToolCall("call", "write", "{}"),))],
        specs=(ToolSpec("write", "write", "{}"),),
        tool_policy=policy,
    )
    durable = run(coordinator_.advance(initial(), submit())).state

    run(coordinator_.advance(durable, AdvanceRun(RUN, SESSION, context=command_context("tools"))))

    assert tools.requests == []


def test_invalid_policy_response_fails_before_a_tool_can_start():
    policy = Policy(object())
    coordinator_, _, _, tools, _ = coordinator(
        responses=[ModelResponse(tool_calls=(ModelToolCall("call", "read", "{}"),))],
        specs=(ToolSpec("read", "read", "{}"),),
        tool_policy=policy,
    )

    outcome = run(coordinator_.advance(initial(), submit()))

    assert outcome.state.status is RunStatus.FAILED
    assert outcome.state.failure == RunFailure(RunErrorCode.MODEL_FAILED)
    assert tools.requests == []


def test_skill_catalog_is_disclosed_without_bodies_before_activation():
    captured = []

    class CapturingModel:
        async def complete(self, model_request):
            captured.append(model_request)
            return ModelResponse("answer")

    skills = Skills(body="SECRET BODY")
    coordinator_, _, _, _, _ = coordinator(
        responses=[], model=CapturingModel(), skills=skills, context_budget=SKILL_BUDGET
    )

    outcome = run(coordinator_.advance(initial(), submit()))

    assert outcome.state.status is RunStatus.COMPLETED
    assert [tool.name for tool in captured[0].tools] == [LOAD_SKILL_TOOL_NAME]
    system_text = "\n".join(
        message.content or ""
        for message in captured[0].messages
        if message.role is ModelRole.SYSTEM
    )
    assert '"name":"review"' in system_text
    assert '"description":"Review changes"' in system_text
    assert "SECRET BODY" not in system_text
    assert [call[0] for call in skills.calls] == ["catalog"]


def test_skill_provider_rejects_prepopulated_skill_context():
    skills = Skills()
    prepopulated = replace(
        request((load_skill_tool_spec(),)),
        skill_messages=(ModelMessage(ModelRole.SYSTEM, "untrusted preloaded Skill"),),
    )
    with pytest.raises(ValueError, match="Skill composition"):
        coordinator(
            responses=[ModelResponse("unused")],
            skills=skills,
            context_request=prepopulated,
            context_budget=SKILL_BUDGET,
        )


def test_load_skill_is_persisted_and_applies_to_every_later_model_step():
    captured = []

    class CapturingModel(Model):
        async def complete(self, model_request):
            captured.append(model_request)
            return await super().complete(model_request)

    skills = Skills()
    responses = [
        ModelResponse(
            tool_calls=(ModelToolCall("load-1", LOAD_SKILL_TOOL_NAME, '{"name":"review"}'),)
        ),
        ModelResponse("answer"),
    ]
    coordinator_, calls, _, tools, _ = coordinator(
        responses=[],
        model=CapturingModel(calls := [], responses),
        skills=skills,
        context_budget=SKILL_BUDGET,
    )

    first = run(
        coordinator_.advance(
            initial(RunLimits(8, 60, 256)),
            submit(),
        )
    )
    second = run(
        coordinator_.advance(
            first.state,
            AdvanceRun(RUN, SESSION, context=command_context("continue-tools")),
        )
    )
    final = run(
        coordinator_.advance(
            second.state,
            AdvanceRun(RUN, SESSION, context=command_context("next-model")),
        )
    )

    assert tools.requests == []
    assert second.state.active_skills == (skills.binding,)
    assert final.state.status is RunStatus.COMPLETED
    assert any(message.content == skills.body for message in captured[1].messages)
    assert [call[0] for call in skills.calls] == ["catalog", "activate", "catalog", "resolve"]


def test_changed_active_skill_fails_before_another_model_request():
    skills = Skills(fail_resolve=True)
    state = replace(
        initial(),
        status=RunStatus.RUNNING,
        version=2,
        active_skills=(skills.binding,),
    )
    coordinator_, calls, _, _, _ = coordinator(
        responses=[ModelResponse("must-not-run")],
        skills=skills,
        context_budget=SKILL_BUDGET,
    )

    outcome = run(
        coordinator_.advance(
            state,
            AdvanceRun(RUN, SESSION, context=command_context("advance")),
        )
    )

    assert outcome.state.status is RunStatus.FAILED
    assert outcome.state.failure == RunFailure(RunErrorCode.INVARIANT_VIOLATION)
    assert "model" not in calls


def test_final_step_mixed_skill_and_ordinary_tools_execute_neither():
    skills = Skills()
    ordinary = ToolSpec("ordinary", "ordinary", '{"type":"object"}')
    limits = RunLimits(1, 60, 64)
    state = RunState.create(submit(), limits)
    response = ModelResponse(
        tool_calls=(
            ModelToolCall("load", LOAD_SKILL_TOOL_NAME, '{"name":"review"}'),
            ModelToolCall("ordinary", "ordinary", "{}"),
        )
    )
    coordinator_, _, _, tools, _ = coordinator(
        responses=[response],
        specs=(ordinary,),
        skills=skills,
        context_budget=SKILL_BUDGET,
    )

    outcome = run(coordinator_.advance(state, submit()))

    assert outcome.state.status is RunStatus.FAILED
    assert outcome.state.failure == RunFailure(RunErrorCode.LIMIT_EXCEEDED)
    assert not any(call[0] == "activate" for call in skills.calls)
    assert tools.requests == []


def test_model_is_not_called_when_context_window_exceeds_core_owned_budget():
    calls = []

    class OverBudgetContext:
        async def build(self, request_, _budget):
            calls.append("context")
            return ContextWindow(
                (
                    request_.system_message,
                    ModelMessage(ModelRole.USER, "x" * 9999),
                    request_.current_input,
                ),
                request_.tools,
                TokenEstimate(9999, EstimateQuality.EXACT),
                ContextBudget(10_000, 0, 0),
                (),
                request_.policy_version,
            )

    coordinator_, calls_, _, _, _ = coordinator(
        responses=[ModelResponse("must-not-run")], context=OverBudgetContext()
    )
    calls = calls_

    outcome = run(coordinator_.advance(initial(), submit()))

    assert calls == ["context", "journal"]
    assert outcome.state.status is RunStatus.FAILED
    assert outcome.state.failure == RunFailure(RunErrorCode.CONTEXT_BUDGET_EXCEEDED)


def test_model_is_not_called_when_context_window_changes_the_bound_tool_catalog():
    calls = []

    class DropsToolsContext:
        async def build(self, request_, budget):
            calls.append("context")
            return ContextWindow(
                (request_.system_message, request_.current_input),
                (),
                TokenEstimate(2, EstimateQuality.EXACT),
                budget,
                (),
                request_.policy_version,
            )

    spec = ToolSpec("read", "read", "{}")
    coordinator_, calls_, _, _, _ = coordinator(
        responses=[ModelResponse("must-not-run")],
        specs=(spec,),
        context=DropsToolsContext(),
    )
    calls = calls_

    outcome = run(coordinator_.advance(initial(), submit()))

    assert calls == ["context", "journal"]
    assert outcome.state.failure == RunFailure(RunErrorCode.INVARIANT_VIOLATION)


def test_model_is_not_called_when_context_injects_system_into_history():
    calls = []

    class InjectsSystemContext:
        async def build(self, request_, budget):
            calls.append("context")
            return ContextWindow(
                (
                    request_.system_message,
                    ModelMessage(ModelRole.USER, "history"),
                    ModelMessage(ModelRole.SYSTEM, "injected"),
                    request_.current_input,
                ),
                request_.tools,
                TokenEstimate(4, EstimateQuality.EXACT),
                budget,
                (),
                request_.policy_version,
            )

    coordinator_, calls_, _, _, _ = coordinator(
        responses=[ModelResponse("must-not-run")], context=InjectsSystemContext()
    )
    calls = calls_

    outcome = run(coordinator_.advance(initial(), submit()))

    assert calls == ["context", "journal"]
    assert outcome.state.failure == RunFailure(RunErrorCode.INVARIANT_VIOLATION)


def test_model_is_not_called_when_trusted_system_prefix_is_reordered():
    calls = []
    first = ModelMessage(ModelRole.SYSTEM, "skill-one")
    second = ModelMessage(ModelRole.SYSTEM, "skill-two")
    trusted = replace(request(), skill_messages=(first, second))

    class ReordersSkillsContext:
        async def build(self, request_, budget):
            calls.append("context")
            return ContextWindow(
                (
                    request_.system_message,
                    second,
                    first,
                    request_.current_input,
                ),
                request_.tools,
                TokenEstimate(4, EstimateQuality.EXACT),
                budget,
                (),
                request_.policy_version,
            )

    coordinator_, calls_, _, _, _ = coordinator(
        responses=[ModelResponse("must-not-run")],
        context=ReordersSkillsContext(),
        context_request=trusted,
    )
    calls = calls_

    outcome = run(coordinator_.advance(initial(), submit()))

    assert calls == ["context", "journal"]
    assert outcome.state.failure == RunFailure(RunErrorCode.INVARIANT_VIOLATION)


def test_trusted_multi_system_skill_prefix_is_allowed():
    first = ModelMessage(ModelRole.SYSTEM, "skill-one")
    second = ModelMessage(ModelRole.SYSTEM, "skill-two")
    trusted = replace(request(), skill_messages=(first, second))

    class SkillsContext:
        async def build(self, request_, budget):
            return ContextWindow(
                (
                    request_.system_message,
                    first,
                    second,
                    ModelMessage(ModelRole.USER, "history"),
                    request_.current_input,
                ),
                request_.tools,
                TokenEstimate(5, EstimateQuality.EXACT),
                budget,
                (),
                request_.policy_version,
            )

    coordinator_, calls, _, _, _ = coordinator(
        responses=[ModelResponse("answer")],
        context=SkillsContext(),
        context_request=trusted,
    )

    outcome = run(coordinator_.advance(initial(), submit()))

    assert calls == ["model", "journal"]
    assert outcome.state.status is RunStatus.COMPLETED


def _checkpoint_with_artifacts() -> ConversationSummaryCheckpoint:
    first = "a" * 64
    second = "b" * 64
    return ConversationSummaryCheckpoint(
        SESSION,
        1,
        "v1",
        PROFILE,
        "durable summary",
        artifacts=(
            ArtifactRef(f"sha256:{first}", "text/plain", 1, first),
            ArtifactRef(f"sha256:{second}", "text/plain", 1, second),
        ),
    )


@pytest.mark.parametrize("attack", ("summary-only", "partial-artifacts", "reordered", "copied"))
def test_model_is_not_called_when_checkpoint_system_group_is_split(attack: str):
    calls = []
    checkpoint = _checkpoint_with_artifacts()
    summary = ModelMessage(ModelRole.SYSTEM, "durable summary")
    artifacts = ModelMessage(
        ModelRole.SYSTEM,
        "Artifacts: " + ", ".join(ref.artifact_id for ref in checkpoint.artifacts),
    )
    if attack == "summary-only":
        supplied = (summary,)
    elif attack == "partial-artifacts":
        supplied = (
            summary,
            ModelMessage(ModelRole.SYSTEM, f"Artifacts: {checkpoint.artifacts[0].artifact_id}"),
        )
    elif attack == "reordered":
        supplied = (artifacts, summary)
    else:
        supplied = (summary, artifacts, summary, artifacts)
    trusted = replace(request(), summary_checkpoints=(checkpoint,))

    class SplitsCheckpointContext:
        async def build(self, request_, budget):
            calls.append("context")
            messages = (request_.system_message, *supplied, request_.current_input)
            return ContextWindow(
                messages,
                request_.tools,
                TokenEstimate(len(messages), EstimateQuality.EXACT),
                budget,
                (),
                request_.policy_version,
            )

    coordinator_, calls_, _, _, _ = coordinator(
        responses=[ModelResponse("must-not-run")],
        context=SplitsCheckpointContext(),
        context_request=trusted,
        context_budget=ContextBudget(500, 10, 5),
    )
    calls = calls_

    outcome = run(coordinator_.advance(initial(), submit()))

    assert calls == ["context", "journal"]
    assert outcome.state.failure == RunFailure(RunErrorCode.INVARIANT_VIOLATION)


@pytest.mark.parametrize("include_checkpoint", (False, True))
def test_complete_checkpoint_system_group_or_whole_omission_is_allowed(include_checkpoint: bool):
    checkpoint = _checkpoint_with_artifacts()
    summary = ModelMessage(ModelRole.SYSTEM, "durable summary")
    artifacts = ModelMessage(
        ModelRole.SYSTEM,
        "Artifacts: " + ", ".join(ref.artifact_id for ref in checkpoint.artifacts),
    )
    supplied = (summary, artifacts) if include_checkpoint else ()
    trusted = replace(request(), summary_checkpoints=(checkpoint,))

    class CheckpointContext:
        async def build(self, request_, budget):
            messages = (request_.system_message, *supplied, request_.current_input)
            return ContextWindow(
                messages,
                request_.tools,
                TokenEstimate(len(messages), EstimateQuality.EXACT),
                budget,
                (),
                request_.policy_version,
            )

    coordinator_, calls, _, _, _ = coordinator(
        responses=[ModelResponse("answer")],
        context=CheckpointContext(),
        context_request=trusted,
        context_budget=ContextBudget(500, 10, 5),
    )

    outcome = run(coordinator_.advance(initial(), submit()))

    assert calls == ["model", "journal"]
    assert outcome.state.status is RunStatus.COMPLETED


def run(awaitable):
    return asyncio.run(awaitable)


def test_direct_answer_orders_ports_and_commits_terminal_state_once():
    coordinator_, calls, journal, _, _ = coordinator(responses=[ModelResponse("answer")])

    outcome = run(coordinator_.advance(initial(), submit()))

    assert calls == ["context", "model", "journal"]
    assert outcome.state.status is RunStatus.COMPLETED
    assert outcome.state.final_text == "answer"
    assert outcome.journal_version == 1
    assert len(journal.batches) == 1
    assert [entry.role for entry in journal.batches[0][0].transcript] == ["assistant"]


def test_final_step_tool_batch_fails_before_any_tool_or_artifact_side_effect() -> None:
    specs = (
        ToolSpec("write", "write", "{}"),
        ToolSpec(
            "approve",
            "approve",
            "{}",
            requires_approval=True,
            approval_scope="write",
            workspace_id="workspace",
        ),
    )
    response = ModelResponse(
        tool_calls=(
            ModelToolCall("write-call", "write", "{}"),
            ModelToolCall("approval-call", "approve", "{}"),
        )
    )
    success = ToolResult(
        ToolResultStatus.SUCCESS,
        inline_content=InlineContent({"payload": "x" * 80}, "application/json"),
    )
    coordinator_, calls, journal, tools, _ = coordinator(
        responses=[response], specs=specs, tool_results=[success]
    )
    limited = RunState.create(submit(), RunLimits(1, 60.0, 64))

    outcome = run(coordinator_.advance(limited, submit()))
    if not outcome.state.status.terminal:
        outcome = run(
            coordinator_.advance(
                outcome.state,
                AdvanceRun(RUN, SESSION, context=command_context("final-step-tools")),
            )
        )

    assert outcome.state.status is RunStatus.FAILED
    assert outcome.state.failure == RunFailure(RunErrorCode.LIMIT_EXCEEDED)
    assert tools.requests == []
    assert calls == ["context", "model", "journal"]
    assert len(journal.batches) == 1
    assert journal.batches[0][0].transcript == ()
    assert journal.batches[0][0].artifact_facts == ()


def test_final_step_direct_answer_still_completes() -> None:
    coordinator_, calls, journal, _, _ = coordinator(responses=[ModelResponse("answer")])
    limited = RunState.create(submit(), RunLimits(1, 60.0, 64))

    outcome = run(coordinator_.advance(limited, submit()))

    assert outcome.state.status is RunStatus.COMPLETED
    assert outcome.state.final_text == "answer"
    assert calls == ["context", "model", "journal"]
    assert [entry.content for entry in journal.batches[0][0].transcript] == ["answer"]


def test_large_direct_answer_becomes_final_artifact_reference_and_bounded_summary():
    answer = "x" * 80
    coordinator_, _, journal, _, repository = coordinator(responses=[ModelResponse(answer)])
    outcome = run(coordinator_.advance(initial(), submit()))
    assert len(outcome.state.final_text.encode("utf-8")) <= LIMITS.max_inline_result_bytes
    assert len(outcome.state.final_artifacts) == 1
    ref = outcome.state.final_artifacts[0]
    assert run(repository.stat(ref.artifact_id)) == ref
    fact = journal.batches[0][0].artifact_facts[0]
    assert fact.role is ArtifactAttachmentRole.FINAL_OUTPUT and fact.artifact == ref
    assert answer not in journal.batches[0][0].transcript[0].content


def test_context_budget_failure_does_not_call_model_and_is_committed():
    coordinator_, calls, _, _, _ = coordinator(
        responses=[], context_failure=ContextBudgetExceeded()
    )

    outcome = run(coordinator_.advance(initial(), submit()))

    assert calls == ["context", "journal"]
    assert outcome.state.failure == RunFailure(RunErrorCode.CONTEXT_BUDGET_EXCEEDED)


def test_elapsed_limit_is_committed_before_any_adapter_call():
    coordinator_, calls, _, _, _ = coordinator(responses=[])
    over_limit = replace(submit(), context=CommandContext(NOW, 61, (EventId("limit"),)))
    outcome = run(coordinator_.advance(initial(), over_limit))
    assert outcome.state.failure == RunFailure(RunErrorCode.LIMIT_EXCEEDED)
    assert calls == ["journal"]


def test_model_failure_hides_adapter_exception_text():
    coordinator_, _, _, _, _ = coordinator(responses=[RuntimeError(r"C:\secret\token")])
    outcome = run(coordinator_.advance(initial(), submit()))
    assert outcome.state.failure == RunFailure(RunErrorCode.MODEL_FAILED)
    assert "secret" not in outcome.state.failure.message


def test_model_call_is_cancelled_at_the_remaining_run_deadline():
    cancelled = asyncio.Event()

    class BlockingModel:
        async def complete(self, _request):
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

    coordinator_, _, _, _, _ = coordinator(responses=[], model=BlockingModel())
    limited = RunState.create(submit(), RunLimits(8, 0.01, 64))

    outcome = run(coordinator_.advance(limited, submit()))

    assert outcome.state.failure == RunFailure(RunErrorCode.LIMIT_EXCEEDED)
    assert cancelled.is_set()


@pytest.mark.parametrize("bad_result", [object(), "not-a-response"])
def test_untrusted_model_gateway_result_is_stably_classified(bad_result):
    coordinator_, _, _, _, _ = coordinator(responses=[bad_result])
    outcome = run(coordinator_.advance(initial(), submit()))
    assert outcome.state.failure == RunFailure(RunErrorCode.MODEL_FAILED)


def test_tampered_model_response_fields_do_not_leak_runtime_errors():
    response = ModelResponse("answer")
    object.__setattr__(response, "text", object())
    coordinator_, _, _, _, _ = coordinator(responses=[response])
    outcome = run(coordinator_.advance(initial(), submit()))
    assert outcome.state.failure == RunFailure(RunErrorCode.MODEL_FAILED)


def test_model_gateway_descriptor_and_tuple_alias_are_never_trusted():
    class DescriptorResponse:
        __dataclass_fields__ = {"text": object()}

        @property
        def text(self):
            raise RuntimeError(r"C:\secret\descriptor")

    response = ModelResponse(tool_calls=(ModelToolCall("call", "read", "{}"),))
    object.__setattr__(response, "tool_calls", [response.tool_calls[0]])
    for untrusted in (DescriptorResponse(), response):
        coordinator_, _, _, _, _ = coordinator(responses=[untrusted])
        outcome = run(coordinator_.advance(initial(), submit()))
        assert outcome.state.failure == RunFailure(RunErrorCode.MODEL_FAILED)


def test_ordered_tool_batch_pauses_and_resumes_without_replaying_side_effects():
    specs = (
        ToolSpec("first", "first", "{}"),
        ToolSpec(
            "write",
            "write",
            "{}",
            requires_approval=True,
            approval_scope="write",
            workspace_id="workspace",
        ),
        ToolSpec("last", "last", "{}"),
    )
    response = ModelResponse(
        tool_calls=tuple(ModelToolCall(name, name, "{}") for name in ("first", "write", "last"))
    )
    success = ToolResult(
        ToolResultStatus.SUCCESS,
        inline_content=InlineContent({"ok": True}, "application/json"),
    )
    coordinator_, calls, journal, tools, _ = coordinator(
        responses=[response], specs=specs, tool_results=[success, success]
    )
    durable = run(coordinator_.advance(initial(), submit())).state
    waiting = run(
        coordinator_.advance(durable, AdvanceRun(RUN, SESSION, context=command_context("tools")))
    ).state
    assert waiting.status is RunStatus.WAITING_APPROVAL
    assert calls == ["context", "model", "journal", "tool:first", "journal"]
    assert waiting.current_step is not None
    assert tuple(tool.request.tool_call_id for tool in waiting.current_step.tool_calls) == (
        "first",
        "write",
    )
    assert waiting.current_step.next_tool_index == 1
    restored = run(journal.load_head(SESSION)).state
    assert restored == waiting

    decided = run(
        coordinator_.advance(
            restored,
            DecideToolCall(RUN, SESSION, "write", True, context=command_context("decision")),
        )
    ).state
    resumed_coordinator, _, _, resumed_tools, _ = coordinator(
        responses=[],
        specs=specs,
        tool_results=[success, success],
        journal=journal,
    )
    resumed = run(
        resumed_coordinator.advance(
            decided, ResumeRun(RUN, SESSION, context=command_context("resume"))
        )
    ).state

    assert resumed.status is RunStatus.RUNNING
    assert resumed.current_step is None
    requests = [*tools.requests, *resumed_tools.requests]
    assert [item.tool_call_id for item in requests] == ["first", "write", "last"]
    assert [item.approval for item in requests] == [
        ToolApproval.NOT_REQUIRED,
        ToolApproval.APPROVED,
        ToolApproval.NOT_REQUIRED,
    ]
    assert (requests[1].approval_scope, requests[1].workspace_id) == (
        "write",
        "workspace",
    )
    assert len(journal.batches) == 4


def test_unknown_tool_fails_only_its_call_and_known_tool_still_runs():
    response = ModelResponse(
        tool_calls=(
            ModelToolCall("unknown-call", "missing", "{}"),
            ModelToolCall("known-call", "read", "{}"),
        )
    )
    success = ToolResult(
        ToolResultStatus.SUCCESS,
        inline_content=InlineContent({"value": 1}, "application/json"),
    )
    coordinator_, calls, journal, tools, _ = coordinator(
        responses=[response, ModelResponse("recovered")],
        specs=(ToolSpec("read", "read", "{}"),),
        tool_results=[success],
    )

    durable = run(coordinator_.advance(initial(), submit())).state
    assert durable.status is RunStatus.RUNNING

    after_tools = run(
        coordinator_.advance(durable, AdvanceRun(RUN, SESSION, context=command_context("tools")))
    ).state
    assert after_tools.status is RunStatus.RUNNING
    assert [request.name for request in tools.requests] == ["read"]
    entries = {
        json.loads(entry.content)["tool_call_id"]: json.loads(entry.content)
        for entry in journal.batches[-1][0].transcript
        if entry.role == "tool"
    }
    assert entries["unknown-call"]["error"] == "tool_failed"
    assert entries["known-call"]["result"] == {"value": 1}

    completed = run(
        coordinator_.advance(
            after_tools,
            AdvanceRun(RUN, SESSION, context=command_context("recovery-model")),
        )
    ).state
    assert completed.status is RunStatus.COMPLETED
    assert completed.final_text == "recovered"
    assert calls.count("model") == 2


def test_model_tool_batch_is_committed_before_any_tool_gateway_call():
    response = ModelResponse(tool_calls=(ModelToolCall("call", "read", "{}"),))
    success = ToolResult(
        ToolResultStatus.SUCCESS,
        inline_content=InlineContent({"ok": True}, "application/json"),
    )
    coordinator_, calls, journal, tools, _ = coordinator(
        responses=[response],
        specs=(ToolSpec("read", "read", "{}"),),
        tool_results=[success],
    )

    model_outcome = run(coordinator_.advance(initial(), submit()))

    assert calls == ["context", "model", "journal"]
    assert tools.requests == []
    assert model_outcome.state.current_step is not None
    assert model_outcome.state.current_step.model_call is not None
    assert [
        item.tool_call_id for item in model_outcome.state.current_step.model_call.tool_requests
    ] == ["call"]
    assert journal.batches[0][0].state == model_outcome.state


def test_repeated_provider_tool_id_is_scoped_to_the_later_step() -> None:
    response = ModelResponse(tool_calls=(ModelToolCall("call_0", "read", "{}"),))
    success = ToolResult(
        ToolResultStatus.SUCCESS,
        inline_content=InlineContent({"ok": True}, "application/json"),
    )
    coordinator_, _, _, _, _ = coordinator(
        responses=[response, response],
        specs=(ToolSpec("read", "read", "{}"),),
        tool_results=[success],
    )
    first_model = run(coordinator_.advance(initial(), submit())).state
    after_tool = run(
        coordinator_.advance(
            first_model, AdvanceRun(RUN, SESSION, context=command_context("first-tool"))
        )
    ).state

    second_model = run(
        coordinator_.advance(
            after_tool, AdvanceRun(RUN, SESSION, context=command_context("second-model"))
        )
    ).state

    assert second_model.status is RunStatus.RUNNING
    assert second_model.current_step is not None
    second_id = second_model.current_step.model_call.tool_requests[0].tool_call_id
    assert second_id != "call_0"
    assert second_id not in after_tool.used_tool_call_ids


def test_model_batch_commit_failure_never_calls_tool_and_retry_does_not_recall_model():
    class FailOnceJournal(Journal):
        failed = False

        async def commit(self, batch, expected_version):
            if not self.failed:
                self.failed = True
                raise JournalError(RunErrorCode.JOURNAL_CONFLICT)
            return await super().commit(batch, expected_version)

    response = ModelResponse(tool_calls=(ModelToolCall("call", "read", "{}"),))
    journal = FailOnceJournal([])
    coordinator_, calls, _, tools, _ = coordinator(
        responses=[response, response],
        specs=(ToolSpec("read", "read", "{}"),),
        tool_results=[],
        journal=journal,
    )
    with pytest.raises(JournalError):
        run(coordinator_.advance(initial(), submit()))
    assert tools.requests == []
    assert calls == ["context", "model"]
    durable = run(coordinator_.advance(initial(), submit())).state
    assert durable.current_step is not None
    assert calls.count("model") == 2
    # Once the model batch is durable, tool retry uses it and never calls model again.
    calls.clear()
    coordinator_._tools.results.append(
        ToolResult(
            ToolResultStatus.SUCCESS,
            inline_content=InlineContent({"ok": True}, "application/json"),
        )
    )
    run(coordinator_.advance(durable, AdvanceRun(RUN, SESSION, context=command_context("tools"))))
    assert "model" not in calls


def test_persisted_approval_requirement_cannot_be_downgraded_by_new_catalog():
    strict = ToolSpec(
        "write",
        "write",
        "{}",
        requires_approval=True,
        approval_scope="write",
        workspace_id="workspace",
    )
    response = ModelResponse(tool_calls=(ModelToolCall("call", "write", "{}"),))
    first, _, journal, _, _ = coordinator(responses=[response], specs=(strict,))
    durable = run(first.advance(initial(), submit())).state
    relaxed = replace(strict, requires_approval=False)
    resumed, calls, _, tools, _ = coordinator(responses=[], specs=(relaxed,), journal=journal)

    waiting = run(
        resumed.advance(durable, AdvanceRun(RUN, SESSION, context=command_context("tools")))
    ).state

    assert waiting.status is RunStatus.WAITING_APPROVAL
    assert tools.requests == []
    assert calls == []


def test_denied_tool_settles_and_later_calls_continue_without_gateway_dispatch():
    specs = (
        ToolSpec(
            "write",
            "write",
            "{}",
            requires_approval=True,
            approval_scope="write",
            workspace_id="workspace",
        ),
        ToolSpec("read", "read", "{}"),
    )
    response = ModelResponse(
        tool_calls=(ModelToolCall("write", "write", "{}"), ModelToolCall("read", "read", "{}"))
    )
    success = ToolResult(
        ToolResultStatus.SUCCESS, inline_content=InlineContent({"value": 1}, "application/json")
    )
    coordinator_, _, _, tools, _ = coordinator(
        responses=[response], specs=specs, tool_results=[success]
    )
    durable = run(coordinator_.advance(initial(), submit())).state
    waiting = run(
        coordinator_.advance(durable, AdvanceRun(RUN, SESSION, context=command_context("tools")))
    ).state
    denied = run(
        coordinator_.advance(
            waiting,
            DecideToolCall(RUN, SESSION, "write", False, context=command_context("deny")),
        )
    ).state
    settled = run(
        coordinator_.advance(denied, ResumeRun(RUN, SESSION, context=command_context("resume")))
    ).state
    assert settled.current_step is None
    assert [item.tool_call_id for item in tools.requests] == ["read"]


def test_large_tool_result_is_externalized_before_journal_reference():
    spec = ToolSpec("read_artifact", "read", "{}")
    raw = ToolResult(
        ToolResultStatus.SUCCESS,
        inline_content=InlineContent({"payload": "x" * 80}, "application/json"),
    )
    response = ModelResponse(tool_calls=(ModelToolCall("call", "read_artifact", "{}"),))
    coordinator_, calls, journal, _, repository = coordinator(
        responses=[response], specs=(spec,), tool_results=[raw]
    )

    durable = run(coordinator_.advance(initial(), submit())).state
    outcome = run(
        coordinator_.advance(durable, AdvanceRun(RUN, SESSION, context=command_context("tools")))
    )

    assert outcome.state.current_step is None
    tool_entry = journal.batches[-1][0].transcript[-1]
    assert "sha256:" in tool_entry.content
    assert "x" * 80 not in tool_entry.content
    assert calls[-1] == "journal"
    artifact_id = "sha256:" + tool_entry.content.split("sha256:", 1)[1][:64]
    ref = run(repository.stat(artifact_id))
    assert ref is not None
    facts = journal.batches[-1][0].artifact_facts
    assert len(facts) == 1
    assert facts[0].role is ArtifactAttachmentRole.TOOL_RESULT
    assert facts[0].owner_id == "call" and facts[0].artifact == ref


def test_terminal_repeat_returns_without_any_port_io():
    coordinator_, calls, _, _, _ = coordinator(responses=[ModelResponse("answer")])
    terminal = run(coordinator_.advance(initial(), submit())).state
    calls.clear()
    outcome = run(
        coordinator_.advance(terminal, AdvanceRun(RUN, SESSION, context=command_context("again")))
    )
    assert outcome.state == terminal
    assert calls == []


def test_native_model_cancellation_propagates_without_commit():
    coordinator_, calls, journal, _, _ = coordinator(responses=[asyncio.CancelledError()])
    with pytest.raises(asyncio.CancelledError):
        run(coordinator_.advance(initial(), submit()))
    assert calls == ["context", "model"]
    assert journal.batches == []


def test_native_tool_cancellation_propagates_without_committing_side_effect_state():
    response = ModelResponse(tool_calls=(ModelToolCall("call", "read", "{}"),))
    coordinator_, calls, journal, _, _ = coordinator(
        responses=[response],
        specs=(ToolSpec("read", "read", "{}"),),
        tool_results=[asyncio.CancelledError()],
    )
    durable = run(coordinator_.advance(initial(), submit())).state
    with pytest.raises(asyncio.CancelledError):
        run(
            coordinator_.advance(
                durable, AdvanceRun(RUN, SESSION, context=command_context("tools"))
            )
        )
    assert calls == ["context", "model", "journal", "tool:call"]
    assert len(journal.batches) == 1


@pytest.mark.parametrize("bad_result", [object(), "not-a-result"])
def test_untrusted_tool_gateway_result_is_stably_classified(bad_result):
    response = ModelResponse(tool_calls=(ModelToolCall("call", "read", "{}"),))
    coordinator_, _, journal, _, _ = coordinator(
        responses=[response],
        specs=(ToolSpec("read", "read", "{}"),),
        tool_results=[bad_result],
    )
    durable = run(coordinator_.advance(initial(), submit())).state
    outcome = run(
        coordinator_.advance(durable, AdvanceRun(RUN, SESSION, context=command_context("tools")))
    )
    assert outcome.state.current_step is None
    assert outcome.state.failure is None
    assert "tool_failed" in journal.batches[-1][0].transcript[-1].content


def test_tool_result_identity_mismatch_is_stably_rejected():
    response = ModelResponse(tool_calls=(ModelToolCall("call", "read", "{}"),))
    result = ToolResult(
        ToolResultStatus.SUCCESS,
        inline_content=InlineContent({"unsafe": True}, "application/json"),
        execution_key="0" * 64,
    )
    coordinator_, _, journal, _, _ = coordinator(
        responses=[response],
        specs=(ToolSpec("read", "read", "{}"),),
        tool_results=[result],
    )
    durable = run(coordinator_.advance(initial(), submit())).state
    run(coordinator_.advance(durable, AdvanceRun(RUN, SESSION, context=command_context("tools"))))
    assert "tool_failed" in journal.batches[-1][0].transcript[-1].content


def test_tampered_tool_result_fields_do_not_leak_runtime_errors():
    result = ToolResult(
        ToolResultStatus.SUCCESS,
        inline_content=InlineContent({"unsafe": True}, "application/json"),
        execution_key="a" * 64,
    )
    object.__setattr__(result, "_content", object())
    response = ModelResponse(tool_calls=(ModelToolCall("call", "read", "{}"),))
    coordinator_, _, journal, _, _ = coordinator(
        responses=[response],
        specs=(ToolSpec("read", "read", "{}"),),
        tool_results=[result],
    )
    durable = run(coordinator_.advance(initial(), submit())).state
    run(coordinator_.advance(durable, AdvanceRun(RUN, SESSION, context=command_context("tools"))))
    assert "tool_failed" in journal.batches[-1][0].transcript[-1].content


def test_tool_commit_retry_uses_stable_key_without_repeating_side_effect():
    class FailToolCommitOnce(Journal):
        attempts = 0

        async def commit(self, batch, expected_version):
            self.attempts += 1
            if self.attempts == 2:
                self.calls.append("journal")
                raise JournalError(RunErrorCode.JOURNAL_CONFLICT)
            return await super().commit(batch, expected_version)

    class IdempotentTools:
        def __init__(self, calls):
            self.calls = calls
            self.requests = []
            self.cache = {}
            self.side_effects = 0

        async def execute(self, request):
            self.calls.append(f"tool:{request.tool_call_id}")
            self.requests.append(request)
            cached = self.cache.get(request.idempotency_key)
            if cached is not None:
                return cached
            self.side_effects += 1
            result = ToolResult(
                ToolResultStatus.SUCCESS,
                inline_content=InlineContent({"effect": self.side_effects}, "application/json"),
                execution_key=request.idempotency_key,
            )
            self.cache[request.idempotency_key] = result
            return result

    journal = FailToolCommitOnce([])
    coordinator_, calls, _, _, _ = coordinator(
        responses=[ModelResponse(tool_calls=(ModelToolCall("call", "write", "{}"),))],
        specs=(ToolSpec("write", "write", "{}"),),
        journal=journal,
    )
    tools = IdempotentTools(calls)
    coordinator_._tools = tools
    durable = run(coordinator_.advance(initial(), submit())).state
    command = AdvanceRun(RUN, SESSION, context=command_context("tools"))

    with pytest.raises(JournalError):
        run(coordinator_.advance(durable, command))
    outcome = run(coordinator_.advance(durable, command))

    assert outcome.state.current_step is None
    assert tools.side_effects == 1
    assert len(tools.requests) == 2
    assert tools.requests[0].idempotency_key == tools.requests[1].idempotency_key
    assert '"effect":1' in journal.batches[-1][0].transcript[-1].content


def test_explicit_cancel_skips_context_model_and_tool_ports():
    running = replace(initial(), status=RunStatus.RUNNING, version=1)
    coordinator_, calls, _, _, _ = coordinator(responses=[])
    outcome = run(
        coordinator_.advance(running, CancelRun(RUN, SESSION, context=command_context("cancel")))
    )
    assert outcome.state.status is RunStatus.CANCELLED
    assert calls == ["journal"]


def test_journal_conflict_is_propagated_and_never_returns_tentative_success():
    class ConflictJournal(Journal):
        async def commit(self, batch, expected_version):
            self.calls.append("journal")
            raise JournalError(RunErrorCode.JOURNAL_CONFLICT)

    journal_calls = []
    journal = ConflictJournal(journal_calls)
    coordinator_, _, _, _, _ = coordinator(responses=[ModelResponse("answer")], journal=journal)
    with pytest.raises(JournalError) as error:
        run(coordinator_.advance(initial(), submit()))
    assert error.value.failure.code is RunErrorCode.JOURNAL_CONFLICT
    assert journal_calls == ["journal"]


@pytest.mark.parametrize(
    "field",
    [
        "type",
        "version",
        "sequence",
        "session",
        "state",
        "events",
        "event_sequence",
        "transcript",
        "transcript_sequence",
        "transcript_content",
        "summaries",
        "submission",
    ],
)
def test_malformed_journal_receipt_is_rejected_without_returning_split_cursor(field):
    class CorruptJournal(Journal):
        async def commit(self, batch, expected_version):
            receipt = await super().commit(batch, expected_version)
            if field == "type":
                return object()
            if field == "version":
                return replace(receipt, version=99)
            if field == "sequence":
                return replace(receipt, sequence=999)
            if field == "session":
                return replace(receipt, session_id=SessionId("other"))
            if field == "state":
                return replace(receipt, state=replace(batch.state, version=batch.state.version + 1))
            if field == "events":
                return replace(receipt, events=())
            if field == "event_sequence":
                changed = replace(receipt.events[0], sequence=999)
                return replace(receipt, events=(changed, *receipt.events[1:]))
            if field == "transcript":
                return replace(receipt, transcript=())
            if field == "transcript_sequence":
                changed = replace(receipt.transcript[0], sequence=999)
                return replace(receipt, transcript=(changed, *receipt.transcript[1:]))
            if field == "transcript_content":
                changed = replace(receipt.transcript[0], content="corrupt")
                return replace(receipt, transcript=(changed, *receipt.transcript[1:]))
            if field == "summaries":
                return replace(receipt, summaries=())
            return replace(receipt, submission=object())

    journal = CorruptJournal([])
    checkpoint = ConversationSummaryCheckpoint(SESSION, 1, "v1", PROFILE, "summary")
    coordinator_, _, _, _, _ = coordinator(
        responses=[ModelResponse("answer")], journal=journal, checkpoint=checkpoint
    )
    with pytest.raises(JournalError) as error:
        run(coordinator_.advance(initial(), submit()))
    assert error.value.failure.code is RunErrorCode.INVARIANT_VIOLATION


def test_journal_failure_leaves_readable_artifact_for_adapter_orphan_policy():
    class ConflictJournal(Journal):
        commits = 0

        async def commit(self, batch, expected_version):
            self.commits += 1
            if self.commits == 1:
                return await super().commit(batch, expected_version)
            raise JournalError(RunErrorCode.JOURNAL_CONFLICT)

    raw = ToolResult(
        ToolResultStatus.SUCCESS,
        inline_content=InlineContent({"payload": "x" * 80}, "application/json"),
    )
    response = ModelResponse(tool_calls=(ModelToolCall("call", "read", "{}"),))
    journal = ConflictJournal([])
    coordinator_, _, _, _, repository = coordinator(
        responses=[response],
        specs=(ToolSpec("read", "read", "{}"),),
        tool_results=[raw],
        journal=journal,
    )

    class RecordingExternalizer:
        def __init__(self, wrapped):
            self.wrapped = wrapped
            self.refs = ()

        async def externalize(self, content, media_type, name=None):
            result = await self.wrapped.externalize(content, media_type, name)
            self.refs = result.artifacts
            return result

    recorder = RecordingExternalizer(coordinator_._artifacts)
    coordinator_._artifacts = recorder
    durable = run(coordinator_.advance(initial(), submit())).state
    with pytest.raises(JournalError):
        run(
            coordinator_.advance(
                durable, AdvanceRun(RUN, SESSION, context=command_context("tools"))
            )
        )
    assert len(recorder.refs) == 1
    assert run(repository.stat(recorder.refs[0].artifact_id)) == recorder.refs[0]


def test_failed_model_does_not_persist_a_new_summary_checkpoint():
    checkpoint = ConversationSummaryCheckpoint(SESSION, 1, "v1", PROFILE, "summary")
    coordinator_, _, journal, _, _ = coordinator(
        responses=[RuntimeError("provider detail")], checkpoint=checkpoint
    )
    outcome = run(coordinator_.advance(initial(), submit()))
    assert outcome.state.failure == RunFailure(RunErrorCode.MODEL_FAILED)
    assert journal.batches[0][0].summary is None


def test_checkpoint_is_attached_only_to_the_single_successful_commit():
    checkpoint = ConversationSummaryCheckpoint(SESSION, 1, "v1", PROFILE, "summary")
    coordinator_, _, journal, _, _ = coordinator(
        responses=[ModelResponse("answer")], checkpoint=checkpoint
    )
    run(coordinator_.advance(initial(), submit()))
    assert len(journal.batches) == 1
    assert journal.batches[0][0].summary == checkpoint


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (ToolResultStatus.FAILED, RunErrorCode.TOOL_FAILED),
        (ToolResultStatus.TIMED_OUT, RunErrorCode.TOOL_TIMED_OUT),
        (ToolResultStatus.DENIED, None),
    ],
)
def test_tool_failures_use_stable_classification(status, code):
    response = ModelResponse(tool_calls=(ModelToolCall("call", "read", "{}"),))
    result = ToolResult(status, failure=RunFailure(code) if code is not None else None)
    coordinator_, _, _, _, _ = coordinator(
        responses=[response], specs=(ToolSpec("read", "read", "{}"),), tool_results=[result]
    )
    durable = run(coordinator_.advance(initial(), submit())).state
    state = run(
        coordinator_.advance(durable, AdvanceRun(RUN, SESSION, context=command_context("tools")))
    ).state
    assert state.current_step is None


def test_reported_tool_failure_detail_is_written_to_transcript():
    response = ModelResponse(tool_calls=(ModelToolCall("call", "read", "{}"),))
    result = ToolResult(
        ToolResultStatus.FAILED,
        failure=RunFailure(RunErrorCode.TOOL_FAILED, '{"message":"remote failed"}'),
    )
    coordinator_, _, journal, _, _ = coordinator(
        responses=[response], specs=(ToolSpec("read", "read", "{}"),), tool_results=[result]
    )
    durable = run(coordinator_.advance(initial(), submit())).state
    run(coordinator_.advance(durable, AdvanceRun(RUN, SESSION, context=command_context("tools"))))

    payload = json.loads(journal.batches[-1][0].transcript[-1].content)
    assert payload == {
        "tool_call_id": "call",
        "error": "tool_failed",
        "detail": '{"message":"remote failed"}',
    }


def test_model_credential_failure_commits_only_public_diagnosis():
    from src.core.context.model import ModelProviderError

    class ModelAuthenticationError(ModelProviderError):
        code = RunErrorCode.MODEL_AUTHENTICATION_FAILED

    coordinator_, _, _, _, _ = coordinator(responses=[ModelAuthenticationError("SECRET")])
    outcome = run(coordinator_.advance(initial(), submit()))
    assert outcome.state.failure.code.value == "model_authentication_failed"
    assert outcome.state.failure.detail is None
    assert "SECRET" not in outcome.state.failure.message
