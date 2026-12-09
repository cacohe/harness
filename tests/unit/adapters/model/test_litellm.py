import asyncio
from types import SimpleNamespace

import litellm
import pytest
from src.adapters.model.litellm import (
    LiteLLMModelGateway,
    ModelProtocolError,
    ModelProviderError,
    ModelTimeoutError,
    ModelTransportError,
    ModelTruncatedError,
)
from src.core.context.model import ModelMessage, ModelRequest, ModelRole, ModelToolCall
from src.core.tools.contracts import ToolSpec


def test_complete_preserves_wire_and_returns_core_types() -> None:
    captured = {}

    async def completion(**kwargs):
        captured.update(kwargs)
        message = SimpleNamespace(content="ok", tool_calls=[])
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message)],
            usage=SimpleNamespace(prompt_tokens=2, completion_tokens=1),
        )

    gateway = LiteLLMModelGateway("provider/model", max_output_tokens=128, completion=completion)
    response = asyncio.run(gateway.complete(ModelRequest((ModelMessage(ModelRole.USER, "hello"),))))
    assert response.text == "ok"
    assert response.usage is not None and response.usage.input_tokens == 2
    assert captured["messages"] == [{"role": "user", "content": "hello"}]
    assert captured["max_tokens"] == 128


@pytest.mark.parametrize("stream", [False, True])
def test_real_litellm_response_accepts_none_tool_calls(stream: bool) -> None:
    gateway = LiteLLMModelGateway(
        "openai/gpt-4o-mini",
        api_key="sk-test",
        max_output_tokens=64,
        stream=stream,
        options={"mock_response": "hi there"},
    )

    response = asyncio.run(gateway.complete(ModelRequest((ModelMessage(ModelRole.USER, "hello"),))))

    assert response.text == "hi there"
    assert response.tool_calls == ()


def test_plain_provider_tools_skip_litellm_mcp_handler() -> None:
    captured = {}

    async def completion(**kwargs):
        captured.update(kwargs)
        return {"choices": [{"message": {"content": "ok", "tool_calls": None}}]}

    request = ModelRequest(
        (ModelMessage(ModelRole.USER, "hello"),),
        (ToolSpec("lookup", "lookup", '{"type":"object"}'),),
    )
    response = asyncio.run(
        LiteLLMModelGateway("p/m", max_output_tokens=64, completion=completion).complete(request)
    )

    assert response.text == "ok"
    assert captured["_skip_mcp_handler"] is True


def test_litellm_options_cannot_override_mcp_handler_ownership() -> None:
    with pytest.raises(ValueError, match="adapter-owned"):
        LiteLLMModelGateway(
            "p/m",
            max_output_tokens=64,
            options={"_skip_mcp_handler": False},
        )


def test_provider_error_is_sanitized_and_secret_not_in_repr() -> None:
    async def completion(**_kwargs):
        raise RuntimeError("secret provider detail")

    gateway = LiteLLMModelGateway(
        "provider/model", max_output_tokens=128, api_key="top-secret", completion=completion
    )
    assert "top-secret" not in repr(gateway)
    try:
        asyncio.run(gateway.complete(ModelRequest((ModelMessage(ModelRole.USER, "x"),))))
    except ModelProviderError as error:
        assert str(error) == "Model request failed"
        assert error.__cause__ is None
    else:
        raise AssertionError("provider failure was not mapped")


def test_all_roles_tool_batch_and_schema_preserve_wire() -> None:
    captured = {}

    async def completion(**kwargs):
        captured.update(kwargs)
        call = {"id": "next", "function": {"name": "lookup", "arguments": '{"q":1}'}}
        return {
            "choices": [{"message": {"content": None, "tool_calls": [call]}}],
            "usage": {"prompt_tokens": 4, "completion_tokens": 2},
        }

    request = ModelRequest(
        (
            ModelMessage(ModelRole.SYSTEM, "system"),
            ModelMessage(ModelRole.USER, "question"),
            ModelMessage(ModelRole.ASSISTANT, tool_calls=(ModelToolCall("old", "lookup", "{}"),)),
            ModelMessage(ModelRole.TOOL, "result", tool_call_id="old"),
        ),
        (ToolSpec("lookup", "lookup", '{"type":"object"}'),),
    )
    response = asyncio.run(
        LiteLLMModelGateway("p/m", max_output_tokens=128, completion=completion).complete(request)
    )
    assert captured["messages"][2]["tool_calls"][0]["id"] == "old"
    assert captured["messages"][3]["tool_call_id"] == "old"
    assert captured["tools"][0]["function"]["parameters"] == {"type": "object"}
    assert response.tool_calls[0].arguments_json == '{"q":1}'


class _Stream:
    def __init__(self, chunks):
        self._chunks = chunks

    def __aiter__(self):
        self._iterator = iter(self._chunks)
        return self

    async def __anext__(self):
        try:
            return next(self._iterator)
        except StopIteration:
            raise StopAsyncIteration


def test_stream_assembles_fragments_and_usage() -> None:
    async def completion(**_kwargs):
        return _Stream(
            [
                {
                    "choices": [
                        {
                            "delta": {
                                "content": "a",
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "c",
                                        "function": {"name": "t", "arguments": "{"},
                                    }
                                ],
                            },
                            "finish_reason": None,
                        }
                    ]
                },
                {
                    "choices": [
                        {
                            "delta": {
                                "content": "b",
                                "tool_calls": [{"index": 0, "function": {"arguments": "}"}}],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 2},
                },
            ]
        )

    response = asyncio.run(
        LiteLLMModelGateway(
            "p/m", max_output_tokens=128, stream=True, completion=completion
        ).complete(ModelRequest((ModelMessage(ModelRole.USER, "x"),)))
    )
    assert response.text == "ab"
    assert response.tool_calls == (ModelToolCall("c", "t", "{}"),)
    assert response.usage is not None and response.usage.output_tokens == 2


def test_stream_rejects_duplicate_index_and_byte_limit() -> None:
    async def out_of_order(**_kwargs):
        return _Stream(
            [
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "a",
                                        "function": {"name": "t", "arguments": "{}"},
                                    },
                                    {"index": 0, "function": {"arguments": " "}},
                                ]
                            }
                        }
                    ]
                },
            ]
        )

    request = ModelRequest((ModelMessage(ModelRole.USER, "x"),))
    with pytest.raises(ModelProviderError):
        asyncio.run(
            LiteLLMModelGateway(
                "p/m", max_output_tokens=128, stream=True, completion=out_of_order
            ).complete(request)
        )

    async def oversized(**_kwargs):
        return _Stream([{"choices": [{"delta": {"content": "12345"}}]}])

    with pytest.raises(ModelProviderError):
        asyncio.run(
            LiteLLMModelGateway(
                "p/m",
                max_output_tokens=128,
                stream=True,
                max_response_bytes=4,
                completion=oversized,
            ).complete(request)
        )


def test_timeout_and_caller_cancellation_are_distinct() -> None:
    async def slow(**_kwargs):
        await asyncio.sleep(10)

    request = ModelRequest((ModelMessage(ModelRole.USER, "x"),))
    with pytest.raises(ModelTimeoutError, match="Model request timed out"):
        asyncio.run(
            LiteLLMModelGateway(
                "p/m", max_output_tokens=128, timeout_seconds=0.01, completion=slow
            ).complete(request)
        )

    async def cancel():
        task = asyncio.create_task(
            LiteLLMModelGateway("p/m", max_output_tokens=128, completion=slow).complete(request)
        )
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel())


@pytest.mark.parametrize("stream", [False, True])
def test_length_finish_reason_is_reported_as_truncated(stream: bool) -> None:
    async def completion(**_kwargs):
        choice = {"finish_reason": "length"}
        if stream:
            choice["delta"] = {"content": "partial"}
            return _Stream([{"choices": [choice]}])
        choice["message"] = {"content": "partial", "tool_calls": []}
        return {"choices": [choice]}

    gateway = LiteLLMModelGateway("p/m", max_output_tokens=8, stream=stream, completion=completion)
    with pytest.raises(ModelTruncatedError):
        asyncio.run(gateway.complete(ModelRequest((ModelMessage(ModelRole.USER, "x"),))))


def test_transport_and_invalid_response_failures_keep_distinct_taxonomy() -> None:
    async def transport(**_kwargs):
        raise OSError("provider unavailable")

    async def invalid(**_kwargs):
        return {"choices": [{"finish_reason": "stop", "message": {"content": 1}}]}

    request = ModelRequest((ModelMessage(ModelRole.USER, "x"),))
    with pytest.raises(ModelTransportError) as transport_error:
        asyncio.run(
            LiteLLMModelGateway("p/m", max_output_tokens=8, completion=transport).complete(request)
        )
    assert transport_error.value.retryable is True
    with pytest.raises(ModelProtocolError) as protocol_error:
        asyncio.run(
            LiteLLMModelGateway("p/m", max_output_tokens=8, completion=invalid).complete(request)
        )
    assert protocol_error.value.retryable is False


def test_parallel_tool_fragments_continue_by_index_across_chunks() -> None:
    async def completion(**_kwargs):
        return _Stream(
            [
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "a",
                                        "function": {"name": "one", "arguments": "{"},
                                    },
                                    {
                                        "index": 1,
                                        "id": "b",
                                        "function": {"name": "two", "arguments": "{"},
                                    },
                                ]
                            },
                            "finish_reason": None,
                        }
                    ]
                },
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {"index": 0, "function": {"arguments": "}"}},
                                    {"index": 1, "function": {"arguments": "}"}},
                                ]
                            },
                            "finish_reason": "tool_calls",
                        }
                    ]
                },
            ]
        )

    request = ModelRequest((ModelMessage(ModelRole.USER, "x"),))
    response = asyncio.run(
        LiteLLMModelGateway(
            "p/m", max_output_tokens=128, stream=True, completion=completion
        ).complete(request)
    )
    assert [call.arguments_json for call in response.tool_calls] == ["{}", "{}"]


def test_stream_requires_finish_and_closes_provider_iterator() -> None:
    closed = False

    class Stream(_Stream):
        async def aclose(self):
            nonlocal closed
            closed = True

    async def completion(**_kwargs):
        return Stream([{"choices": [{"delta": {"content": "unfinished"}}]}])

    request = ModelRequest((ModelMessage(ModelRole.USER, "x"),))
    with pytest.raises(ModelProviderError):
        asyncio.run(
            LiteLLMModelGateway(
                "p/m", max_output_tokens=128, stream=True, completion=completion
            ).complete(request)
        )
    assert closed


def test_stream_close_has_a_finite_cleanup_deadline() -> None:
    close_started = asyncio.Event()

    class Stream(_Stream):
        async def aclose(self):
            close_started.set()
            await asyncio.Event().wait()

    async def completion(**_kwargs):
        return Stream([{"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}])

    async def scenario():
        gateway = LiteLLMModelGateway(
            "p/m",
            max_output_tokens=128,
            stream=True,
            timeout_seconds=1,
            cleanup_timeout_seconds=0.01,
            completion=completion,
        )
        request = ModelRequest((ModelMessage(ModelRole.USER, "x"),))
        with pytest.raises(ModelProviderError, match="Model request failed"):
            await asyncio.wait_for(gateway.complete(request), 0.2)
        assert close_started.is_set()

    asyncio.run(scenario())


def test_stream_cancellation_preserves_cancelled_error_after_bounded_close() -> None:
    iteration_started = asyncio.Event()
    close_started = asyncio.Event()

    class Stream:
        def __aiter__(self):
            return self

        async def __anext__(self):
            iteration_started.set()
            await asyncio.Event().wait()

        async def aclose(self):
            close_started.set()
            await asyncio.Event().wait()

    async def completion(**_kwargs):
        return Stream()

    async def scenario():
        gateway = LiteLLMModelGateway(
            "p/m",
            max_output_tokens=128,
            stream=True,
            timeout_seconds=1,
            cleanup_timeout_seconds=0.01,
            completion=completion,
        )
        request = ModelRequest((ModelMessage(ModelRole.USER, "x"),))
        task = asyncio.create_task(gateway.complete(request))
        await iteration_started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 0.2)
        assert close_started.is_set()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("error_type", "code"),
    [
        (litellm.AuthenticationError, "model_authentication_failed"),
        (litellm.NotFoundError, "model_not_found"),
    ],
)
def test_provider_failures_return_safe_recovery_categories(error_type, code):
    async def completion(**_kwargs):
        raise error_type(message="SECRET", model="model", llm_provider="provider")

    gateway = LiteLLMModelGateway("p/m", max_output_tokens=8, completion=completion)
    with pytest.raises(ModelProviderError) as failure:
        asyncio.run(gateway.complete(ModelRequest((ModelMessage(ModelRole.USER, "x"),))))
    assert failure.value.code.value == code
    assert "SECRET" not in str(failure.value)


def test_missing_openai_credentials_use_public_category_without_network(monkeypatch):
    for name in ("OPENAI_API_KEY", "OPENAI_ADMIN_KEY"):
        monkeypatch.delenv(name, raising=False)
    gateway = LiteLLMModelGateway(
        "openai/gpt-4o-mini",
        max_output_tokens=8,
        api_base="http://127.0.0.1:1/v1",
    )
    with pytest.raises(ModelProviderError) as failure:
        asyncio.run(gateway.complete(ModelRequest((ModelMessage(ModelRole.USER, "x"),))))
    assert failure.value.code.value == "model_credential_missing"


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (ConnectionError("secret"), "model_connection_failed"),
        (TimeoutError("secret"), "model_timed_out"),
    ],
)
def test_model_connection_failures_are_classified_without_provider_detail(error, code):
    async def completion(**_kwargs):
        raise error

    gateway = LiteLLMModelGateway("p/m", max_output_tokens=8, completion=completion)
    with pytest.raises(ModelProviderError) as failure:
        asyncio.run(gateway.complete(ModelRequest((ModelMessage(ModelRole.USER, "x"),))))
    assert failure.value.code.value == code
    assert "secret" not in str(failure.value)


def test_missing_packaged_tokenizer_is_not_reported_as_a_network_failure():
    async def completion(**_kwargs):
        raise litellm.APIConnectionError(
            message="Unknown encoding cl100k_base. Plugins found: []",
            model="model",
            llm_provider="provider",
        )

    gateway = LiteLLMModelGateway("p/m", max_output_tokens=8, completion=completion)
    with pytest.raises(ModelProviderError) as failure:
        asyncio.run(gateway.complete(ModelRequest((ModelMessage(ModelRole.USER, "x"),))))

    assert failure.value.code.value == "model_failed"
    assert "cl100k_base" not in str(failure.value)
