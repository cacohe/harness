from __future__ import annotations

import asyncio
from dataclasses import replace

from src.core.execution.errors import RunErrorCode, RunFailure
from src.core.tools.contracts import (
    ToolApproval,
    ToolGateway,
    ToolRequest,
    ToolResult,
    ToolResultStatus,
    snapshot_tool_result,
)
from src.core.tools.policy import PolicyEffect
from src.service.permissions import PersistentPermissionPolicy, PolicyTarget


class PolicyToolGateway:
    def __init__(self, policy: PersistentPermissionPolicy, delegate: ToolGateway) -> None:
        if type(policy) is not PersistentPermissionPolicy or not callable(
            getattr(delegate, "execute", None)
        ):
            raise ValueError("Policy tool gateway dependencies are invalid")
        self._policy = policy
        self._delegate = delegate

    async def execute(self, request: ToolRequest) -> ToolResult:
        if type(request) is not ToolRequest:
            raise ValueError("Tool request is invalid")
        effect, target = await self._policy.revalidate(request)
        if effect is not PolicyEffect.ALLOW:
            try:
                await self._policy.audit_execution(
                    request, target, PolicyEffect.DENY, "dispatch.denied"
                )
            except Exception:
                pass
            return ToolResult(ToolResultStatus.DENIED, execution_key=request.idempotency_key)
        try:
            await self._policy.audit_execution(request, target, PolicyEffect.ALLOW, "dispatch")
        except Exception:
            return ToolResult(ToolResultStatus.DENIED, execution_key=request.idempotency_key)
        try:
            authorized = (
                replace(request, approval=ToolApproval.APPROVED)
                if request.approval is ToolApproval.NOT_REQUIRED
                else request
            )
            result = snapshot_tool_result(await self._delegate.execute(authorized))
        except asyncio.CancelledError:
            await _audit_cancelled(self._policy, request, target)
            raise
        except Exception:
            try:
                await self._policy.audit_execution(
                    request, target, PolicyEffect.DENY, "outcome.failed"
                )
            except Exception:
                pass
            raise
        try:
            await self._policy.audit_execution(
                request,
                target,
                PolicyEffect.ALLOW,
                f"outcome.{result.status.value}",
            )
        except Exception:
            return ToolResult(
                ToolResultStatus.FAILED,
                failure=RunFailure(RunErrorCode.TOOL_FAILED),
                execution_key=request.idempotency_key,
            )
        return result


async def _audit_cancelled(
    policy: PersistentPermissionPolicy, request: ToolRequest, target: PolicyTarget
) -> None:
    task = asyncio.create_task(
        policy.audit_execution(request, target, PolicyEffect.DENY, "outcome.cancelled")
    )
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            continue
    try:
        await task
    except Exception:
        pass
