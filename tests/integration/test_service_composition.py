import asyncio

from src.core.context.model import ModelResponse
from src.service.config import LocalServiceConfig, ServicePaths


def test_service_restart_reopens_existing_session_and_replays_submission(tmp_path):
    from src.service.composition import ServiceDependencies, create_local_service

    class Model:
        calls = 0

        async def complete(self, request):
            self.calls += 1
            assert any(message.content == "hello" for message in request.messages)
            return ModelResponse("answer")

    async def scenario():
        config = LocalServiceConfig(
            ServicePaths(
                tmp_path / "runs.db",
                tmp_path / "tools.db",
                tmp_path / "control.db",
                tmp_path / "artifacts",
            ),
            model="test/model",
        )
        model = Model()
        deps = ServiceDependencies(model=model)
        service = await create_local_service(config, deps)
        try:
            session = await service.create_session(title="first")
            run = await service.submit(session.session_id, "hello", "submission")
            assert run.final_text == "answer"
        finally:
            await service.close()

        service = await create_local_service(config, deps)
        try:
            records = await service.list_sessions(limit=1)
            assert len(records) == 1 and records[0].session_id == session.session_id
            assert await service.current_run(session.session_id) == run
            assert await service.submit(session.session_id, "hello", "submission") == run
            assert model.calls == 1
            events = await service.store.read_events(run_id=run.run_id.value, after_id=0, limit=20)
            assert events[0].kind == "submission.accepted"
            assert events[-1].status == "completed"
        finally:
            await service.close()

    asyncio.run(scenario())
