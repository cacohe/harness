from __future__ import annotations

import asyncio
from dataclasses import dataclass
from dataclasses import replace as dataclass_replace

from src.core.artifacts.contracts import (
    ArtifactExternalizer,
    ArtifactRef,
    ExternalizedContent,
    InlineContent,
)
from src.core.artifacts.lifecycle import ArtifactAttachmentRole
from src.core.context.contracts import (
    ContextBudget,
    ContextBudgetExceeded,
    ContextProvider,
    ContextRequest,
    TokenCounter,
)
from src.core.context.model import (
    ModelGateway,
    ModelMessage,
    ModelProviderError,
    ModelRequest,
    snapshot_model_response,
)
from src.core.context.skills import ResolvedSkill, SkillProvider, snapshot_skill_catalog
from src.core.context.support import MAX_OPTIONAL_CONTEXT_MESSAGES
from src.core.execution._driver import _CommittedRun, _Driver
from src.core.execution.commands import (
    ActivateSkill,
    AdvanceRun,
    CancelRun,
    CompleteRun,
    CoreCommand,
    DecideToolCall,
    FinishModelCall,
    FinishStep,
    FinishToolCall,
    ResumeRun,
    StartModelCall,
    StartStep,
    StartToolCall,
    SubmitRun,
    ToolCallRequest,
)
from src.core.execution.content import externalize_final_text, externalize_tool_result
from src.core.execution.errors import InvalidTransition, ModelAccessError, RunErrorCode, RunFailure
from src.core.execution.events import DomainEvent
from src.core.execution.projection import (
    LOAD_SKILL_TOOL_NAME,
    load_skill_name,
    load_skill_tool_spec,
    matches_trusted_context_shape,
    model_tool_requests,
    scope_reused_tool_call_ids,
    skill_catalog_message,
    tool_failure,
    tool_transcript,
)
from src.core.execution.state import RunState, RunStatus, ToolCallState
from src.core.ids import Clock, IdGenerator
from src.core.persistence.journal import RunJournal
from src.core.tools.contracts import (
    ToolApproval,
    ToolGateway,
    ToolRequest,
    ToolResultStatus,
    ToolSpec,
    snapshot_tool_result,
)
from src.core.tools.policy import (
    PolicyEffect,
    ToolPolicy,
    ToolPolicyInput,
    snapshot_policy_decision,
)


@dataclass(frozen=True, slots=True)
class RunOutcome:
    """Durable state and journal position produced by one coordinator advance."""

    state: RunState
    journal_version: int
    sequence: int
    events: tuple[DomainEvent, ...] = ()


class _ModelGatewayTimedOut(Exception):
    pass


class RunCoordinator:
    """Coordinate one bounded model decision or one recoverable tool batch."""

    def __init__(
        self,
        *,
        context: ContextProvider,
        model: ModelGateway,
        tools: ToolGateway,
        artifacts: ArtifactExternalizer,
        journal: RunJournal,
        clock: Clock,
        ids: IdGenerator,
        context_request: ContextRequest,
        context_budget: ContextBudget,
        context_counter: TokenCounter,
        skills: SkillProvider | None = None,
        skill_tool: ToolSpec | None = None,
        tool_policy: ToolPolicy | None = None,
    ) -> None:
        self._context = context
        self._model = model
        self._tools = tools
        self._artifacts = artifacts
        self._journal = journal
        self._clock = clock
        self._ids = ids
        self._request = context_request
        self._budget = context_budget
        self._counter = context_counter
        if tool_policy is not None and not callable(getattr(tool_policy, "decide", None)):
            raise ValueError("Tool policy is invalid")
        self._tool_policy = tool_policy
        if (skills is None) != (skill_tool is None):
            raise ValueError("Skill provider and reserved tool must be configured together")
        if skill_tool is not None and (
            skill_tool != load_skill_tool_spec()
            or sum(tool.name == LOAD_SKILL_TOOL_NAME for tool in context_request.tools) != 1
            or context_request.skill_messages
        ):
            raise ValueError("Skill composition binding is invalid")
        self._skills = skills
        self._skill_tool = skill_tool

    @staticmethod
    def _outcome(result: _CommittedRun) -> RunOutcome:
        return RunOutcome(result.state, result.journal_version, result.sequence, result.events)

    async def advance(self, state: RunState, command: CoreCommand) -> RunOutcome:
        """Perform at most one model decision or one recoverable tool batch."""

        # Bind every command and context request to the supplied durable projection.
        if type(state) is not RunState or command.run_id != state.run_id:
            raise InvalidTransition
        if command.session_id != state.session_id:
            raise InvalidTransition
        if (
            self._request.session_id != state.session_id
            or self._request.profile_id != state.profile_id
        ):
            raise InvalidTransition
        if state.status.terminal:
            return RunOutcome(state, state.journal_version, state.journal_sequence)

        driver = _Driver(self, state, command.context)
        if isinstance(command, AdvanceRun):
            if state.status is not RunStatus.RUNNING:
                raise InvalidTransition
            if state.current_step is not None:
                # A persisted open step always resumes its pending tools before another model call.
                return await self._continue_tools(driver)
        else:
            driver.apply(command)
            if driver.state.status.terminal:
                return self._outcome(await driver.commit())
        if isinstance(command, (CancelRun, DecideToolCall)):
            return self._outcome(await driver.commit())
        if isinstance(command, ResumeRun):
            return await self._continue_tools(driver)
        if not isinstance(command, (SubmitRun, AdvanceRun)):
            raise InvalidTransition
        return await self._model_step(driver)

    async def _model_step(self, driver: _Driver) -> RunOutcome:
        """Build trusted context, make one model call, and persist its decision."""

        step_id = self._ids.step()
        model_call_id = self._ids.model_call()
        # Establish the in-flight step and model call before crossing adapter boundaries.
        if driver.apply(
            StartStep(driver.run_id, driver.session_id, step_id, context=driver.context())
        ):
            return self._outcome(await driver.commit())
        if driver.apply(
            StartModelCall(
                driver.run_id,
                driver.session_id,
                step_id,
                model_call_id,
                context=driver.context(),
            )
        ):
            return self._outcome(await driver.commit())
        try:
            request = self._request
            if self._skills is not None:
                catalog = snapshot_skill_catalog(
                    await self._skills.catalog(driver.state.profile_id)
                )
                active_messages: list[ModelMessage] = []
                for binding in driver.state.active_skills:
                    raw = await self._skills.resolve(
                        binding,
                        profile_id=driver.state.profile_id,
                    )
                    if type(raw) is not ResolvedSkill:
                        raise ValueError("Skill provider returned an invalid resolution")
                    resolved = ResolvedSkill(raw.binding, raw.messages)
                    if resolved.binding != binding:
                        raise ValueError("Skill provider changed a pinned binding")
                    active_messages.extend(resolved.messages)
                if len(active_messages) >= MAX_OPTIONAL_CONTEXT_MESSAGES:
                    raise ContextBudgetExceeded
                request = dataclass_replace(
                    request,
                    skill_messages=(skill_catalog_message(catalog), *active_messages),
                )
            window = await self._context.build(request, self._budget)
            estimate = self._counter.count(window.messages, window.tools)
            # Treat provider output as untrusted until its request binding and budget are verified.
            if (
                window.policy_version != request.policy_version
                or window.tools != request.tools
                or not matches_trusted_context_shape(window.messages, request)
            ):
                raise ValueError("Context window does not match its request binding")
            if (
                window.budget != self._budget
                or estimate.tokens > self._budget.input_allowance_tokens
            ):
                raise ContextBudgetExceeded
        except ContextBudgetExceeded:
            return self._outcome(await driver.fail(RunErrorCode.CONTEXT_BUDGET_EXCEEDED))
        except Exception:
            return self._outcome(await driver.fail(RunErrorCode.INVARIANT_VIOLATION))
        try:
            remaining = driver.remaining_seconds()
            if remaining <= 0:
                return self._outcome(await driver.fail(RunErrorCode.LIMIT_EXCEEDED))
            async with asyncio.timeout(remaining):
                # The coordinator's remaining run budget bounds the external model call.
                try:
                    raw_response = await self._model.complete(
                        ModelRequest(window.messages, window.tools)
                    )
                except ModelProviderError:
                    raise
                except TimeoutError:
                    raise _ModelGatewayTimedOut from None
                response = snapshot_model_response(raw_response)
        except (ModelProviderError, ModelAccessError) as error:
            return self._outcome(await driver.fail(error.code))
        except _ModelGatewayTimedOut:
            return self._outcome(await driver.fail(RunErrorCode.MODEL_FAILED))
        except TimeoutError:
            return self._outcome(await driver.fail(RunErrorCode.LIMIT_EXCEEDED))
        except Exception:
            return self._outcome(await driver.fail(RunErrorCode.MODEL_FAILED))
        try:
            # Normalize model tool calls and scope any reused IDs before they enter durable state.
            requests = scope_reused_tool_call_ids(
                model_tool_requests(response, window.tools),
                driver.state.used_tool_call_ids,
                driver.run_id.value,
                step_id,
            )
            requests = await self._apply_tool_policy(driver.state, requests)
        except asyncio.CancelledError:
            raise
        except Exception:
            return self._outcome(await driver.fail(RunErrorCode.MODEL_FAILED))
        if requests and driver.state.steps_started >= driver.state.limits.max_steps:
            return self._outcome(await driver.fail(RunErrorCode.LIMIT_EXCEEDED))
        model_text = response.text or ""
        final_artifacts: tuple[ArtifactRef, ...] = ()
        if (
            requests
            and len(model_text.encode("utf-8")) > driver.state.limits.max_inline_result_bytes
        ):
            return self._outcome(await driver.fail(RunErrorCode.MODEL_FAILED))
        if not requests:
            try:
                # Final text may be replaced by an inline pointer before the terminal commit.
                model_text, final_artifacts = await externalize_final_text(
                    model_text, driver.state.limits.max_inline_result_bytes, self._artifacts
                )
                driver.attach_refs(final_artifacts, ArtifactAttachmentRole.FINAL_OUTPUT, "final")
            except Exception:
                return self._outcome(await driver.fail(RunErrorCode.ARTIFACT_FAILED))
        try:
            if driver.apply(
                FinishModelCall(
                    driver.run_id,
                    driver.session_id,
                    step_id,
                    model_call_id,
                    model_text,
                    requests,
                    context=driver.context(),
                )
            ):
                return self._outcome(await driver.commit())
        except (InvalidTransition, ValueError):
            return self._outcome(await driver.fail(RunErrorCode.MODEL_FAILED))
        driver.checkpoint = window.new_checkpoint
        if requests:
            # Persist the model decision; tools run only on a later, retryable advance.
            return self._outcome(await driver.commit())
        if driver.apply(
            FinishStep(driver.run_id, driver.session_id, step_id, context=driver.context())
        ):
            return self._outcome(await driver.commit())
        driver.apply(
            CompleteRun(
                driver.run_id,
                driver.session_id,
                model_text,
                final_artifacts,
                context=driver.context(),
            )
        )
        driver.transcript = (driver.entry("assistant", model_text),)
        return self._outcome(await driver.commit())

    async def _apply_tool_policy(
        self, state: RunState, requests: tuple[ToolCallRequest, ...]
    ) -> tuple[ToolCallRequest, ...]:
        policy = self._tool_policy
        if policy is None:
            return requests
        selected = []
        for request in requests:
            if not request.available:
                selected.append(request)
                continue
            decision = snapshot_policy_decision(
                await policy.decide(
                    ToolPolicyInput(
                        state.profile_id,
                        state.session_id,
                        state.run_id,
                        request.tool_call_id,
                        request.name,
                        request.arguments_json,
                        request.approval_scope,
                        request.workspace_id,
                    )
                )
            )
            if decision.effect is PolicyEffect.DENY:
                selected.append(
                    dataclass_replace(request, requires_approval=False, available=False)
                )
            else:
                selected.append(
                    dataclass_replace(
                        request,
                        requires_approval=decision.effect is PolicyEffect.ASK,
                    )
                )
        return tuple(selected)

    async def _continue_tools(self, driver: _Driver) -> RunOutcome:
        """Execute the persisted tool batch in order and commit its transcript."""

        step = driver.state.current_step
        if step is None or step.model_call is None:
            raise InvalidTransition
        step_id = step.step_id
        model_call_id = step.model_call.model_call_id
        # next_tool_index is the durable cursor, so a retry never skips an unsettled call.
        while step.next_tool_index < len(step.model_call.tool_requests):
            index = step.next_tool_index
            request = step.model_call.tool_requests[index]
            current = step.tool_calls[index] if index < len(step.tool_calls) else None
            if current is None:
                # Approval-required calls commit a paused state before they may execute.
                if driver.apply(
                    StartToolCall(
                        driver.run_id,
                        driver.session_id,
                        step_id,
                        model_call_id,
                        request.tool_call_id,
                        request.requires_approval,
                        context=driver.context(),
                    )
                ):
                    return self._outcome(await driver.commit())
                step = driver.state.current_step
                assert step is not None
                current = step.tool_calls[index]
                if driver.state.status is RunStatus.WAITING_APPROVAL:
                    return self._outcome(await driver.commit())
            result = await self._execute(driver, current)
            if driver.apply(
                FinishToolCall(
                    driver.run_id,
                    driver.session_id,
                    step_id,
                    model_call_id,
                    request.tool_call_id,
                    result,
                    context=driver.context(),
                )
            ):
                return self._outcome(await driver.commit())
            step = driver.state.current_step
            assert step is not None
        driver.transcript = tool_transcript(driver.state)
        # Publish the complete assistant/tool exchange only after the whole batch settles.
        if driver.apply(
            FinishStep(driver.run_id, driver.session_id, step_id, context=driver.context())
        ):
            return self._outcome(await driver.commit())
        return self._outcome(await driver.commit())

    async def _execute(
        self, driver: _Driver, call: ToolCallState
    ) -> ExternalizedContent | RunFailure:
        """Execute one authorized call and convert adapter failures into stable results."""

        if not call.request.available:
            driver.checkpoint = None
            return RunFailure(RunErrorCode.TOOL_FAILED)
        if call.request.name == LOAD_SKILL_TOOL_NAME and self._skills is not None:
            try:
                name = load_skill_name(call.request.arguments_json)
                raw = await self._skills.activate(name, profile_id=driver.state.profile_id)
                if type(raw) is not ResolvedSkill:
                    raise ValueError
                resolved = ResolvedSkill(raw.binding, raw.messages)
                if resolved.binding.name != name:
                    raise ValueError
                confirmation = ExternalizedContent(
                    InlineContent(
                        {
                            "name": resolved.binding.name,
                            "version": resolved.binding.version,
                            "content_sha256": resolved.binding.content_sha256,
                        },
                        "application/json",
                    )
                )
                inline = confirmation.inline_content
                assert inline is not None
                if inline.size_bytes > driver.state.limits.max_inline_result_bytes:
                    return RunFailure(RunErrorCode.TOOL_FAILED)
                driver.apply(
                    ActivateSkill(
                        driver.run_id,
                        driver.session_id,
                        resolved.binding,
                        context=driver.context(),
                    )
                )
                return confirmation
            except asyncio.CancelledError:
                raise
            except Exception:
                driver.checkpoint = None
                return RunFailure(RunErrorCode.TOOL_FAILED)
        approval = ToolApproval.NOT_REQUIRED
        if call.approval is not None:
            if call.approval.approved is False:
                raise InvalidTransition
            approval = ToolApproval.APPROVED
        active_step = driver.state.current_step
        if active_step is None:
            raise InvalidTransition
        request = ToolRequest.from_call(
            call.request,
            run_id=driver.run_id,
            session_id=driver.session_id,
            step_id=active_step.step_id,
            approval=approval,
        )
        try:
            result = snapshot_tool_result(await self._tools.execute(request))
            # The gateway must return the result for this exact idempotency binding.
            if result.execution_key != request.idempotency_key:
                raise ValueError
        except Exception:
            driver.checkpoint = None
            return RunFailure(RunErrorCode.TOOL_FAILED)
        if result.status is not ToolResultStatus.SUCCESS:
            driver.checkpoint = None
            return tool_failure(result)
        try:
            # Externalize oversized payloads before their descriptors become durable facts.
            externalized = await externalize_tool_result(
                result, driver.state.limits.max_inline_result_bytes, self._artifacts
            )
            driver.attach_refs(
                externalized.artifacts,
                ArtifactAttachmentRole.TOOL_RESULT,
                call.request.tool_call_id,
            )
            return externalized
        except Exception:
            driver.checkpoint = None
            return RunFailure(RunErrorCode.ARTIFACT_FAILED)
