import asyncio

from src.adapters.tools.router import ProjectScopeGateway
from src.core.ids import RunId, SessionId
from src.core.tools.contracts import ToolApproval, ToolRequest, ToolResult, ToolResultStatus
from src.service.control_store import SessionRecord, SQLiteControlStore


def test_project_scope_rejects_forged_and_removed_project_calls(tmp_path):
    async def scenario():
        store = SQLiteControlStore(tmp_path / "control.db")
        await store.open()
        try:
            await store.upsert_session(
                SessionRecord(
                    "session-a",
                    "default",
                    None,
                    "2026-12-09T00:00:00Z",
                    "2026-12-09T00:00:00Z",
                    "first",
                )
            )

            class Delegate:
                calls = 0

                async def execute(self, request):
                    self.calls += 1
                    return ToolResult(
                        ToolResultStatus.DENIED, execution_key=request.idempotency_key
                    )

            delegate = Delegate()
            gateway = ProjectScopeGateway(
                delegate,
                store,
                {"first__file_read": "first", "second__file_read": "second"},
                frozenset({"first", "second"}),
                "default",
            )

            def request(name, workspace):
                return ToolRequest(
                    "call-a",
                    name,
                    "{}",
                    RunId("run-a"),
                    SessionId("session-a"),
                    "step-a",
                    "file-read",
                    workspace,
                    False,
                    ToolApproval.NOT_REQUIRED,
                )

            assert (
                await gateway.execute(request("second__file_read", "second"))
            ).status is ToolResultStatus.DENIED
            assert (
                await gateway.execute(request("first__file_read", "second"))
            ).status is ToolResultStatus.DENIED
            assert delegate.calls == 0
            await gateway.execute(request("first__file_read", "first"))
            assert delegate.calls == 1

            revoked = ProjectScopeGateway(
                delegate, store, {"first__file_read": "first"}, frozenset(), "default"
            )
            assert (
                await revoked.execute(request("first__file_read", "first"))
            ).status is ToolResultStatus.DENIED
            assert delegate.calls == 1
        finally:
            await store.close()

    asyncio.run(scenario())
