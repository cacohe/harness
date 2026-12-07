from dataclasses import dataclass, field
from enum import StrEnum

MAX_FAILURE_DETAIL_BYTES = 65_536


class RunErrorCode(StrEnum):
    CONTEXT_BUDGET_EXCEEDED = "context_budget_exceeded"
    MODEL_FAILED = "model_failed"
    MODEL_CREDENTIAL_MISSING = "model_credential_missing"
    MODEL_CONNECTION_FAILED = "model_connection_failed"
    MODEL_TIMED_OUT = "model_timed_out"
    MODEL_AUTHENTICATION_FAILED = "model_authentication_failed"
    MODEL_NOT_FOUND = "model_not_found"
    MODEL_CONFIG_MISSING = "model_config_missing"
    MODEL_AUTH_FAILED = "model_auth_failed"
    MODEL_UNREACHABLE = "model_unreachable"
    TOOL_FAILED = "tool_failed"
    TOOL_TIMED_OUT = "tool_timed_out"
    ARTIFACT_FAILED = "artifact_failed"
    JOURNAL_CONFLICT = "journal_conflict"
    CANCELLED = "cancelled"
    LIMIT_EXCEEDED = "limit_exceeded"
    INVARIANT_VIOLATION = "invariant_violation"


_PUBLIC_MESSAGES = {
    RunErrorCode.CONTEXT_BUDGET_EXCEEDED: "The required context exceeds the input budget.",
    RunErrorCode.MODEL_FAILED: "Model request failed.",
    RunErrorCode.MODEL_CREDENTIAL_MISSING: "The model provider requires a credential.",
    RunErrorCode.MODEL_CONNECTION_FAILED: "Could not connect to the model provider.",
    RunErrorCode.MODEL_TIMED_OUT: "The model provider timed out.",
    RunErrorCode.MODEL_AUTHENTICATION_FAILED: "The model provider rejected the credential.",
    RunErrorCode.MODEL_NOT_FOUND: "The provider could not find the configured model or endpoint.",
    RunErrorCode.MODEL_CONFIG_MISSING: "Open Model settings and enter a provider API key.",
    RunErrorCode.MODEL_AUTH_FAILED: "The provider rejected authentication. Check the API key and model access.",
    RunErrorCode.MODEL_UNREACHABLE: "Could not reach the model provider. Check the base URL and network.",
    RunErrorCode.TOOL_FAILED: "Tool call failed.",
    RunErrorCode.TOOL_TIMED_OUT: "Tool call timed out.",
    RunErrorCode.ARTIFACT_FAILED: "Artifact operation failed.",
    RunErrorCode.JOURNAL_CONFLICT: "The run changed before it could be saved.",
    RunErrorCode.CANCELLED: "The run was cancelled.",
    RunErrorCode.LIMIT_EXCEEDED: "The run exceeded its execution limits.",
    RunErrorCode.INVARIANT_VIOLATION: "The requested run state is invalid.",
}


@dataclass(frozen=True)
class RunFailure:
    code: RunErrorCode
    detail: str | None = None
    message: str = field(init=False)

    def __post_init__(self) -> None:
        if not isinstance(self.code, RunErrorCode):
            raise ValueError("Run failure requires a stable error code")
        if self.detail is not None:
            if type(self.detail) is not str:
                raise ValueError("Run failure detail must be text")
            try:
                size = len(self.detail.encode("utf-8"))
            except UnicodeEncodeError:
                raise ValueError("Run failure detail must be valid UTF-8") from None
            if size > MAX_FAILURE_DETAIL_BYTES:
                raise ValueError("Run failure detail exceeds its limit")
        object.__setattr__(self, "message", _PUBLIC_MESSAGES[self.code])


class InvalidTransition(ValueError):
    def __init__(self, code: RunErrorCode = RunErrorCode.INVARIANT_VIOLATION) -> None:
        self.failure = RunFailure(code)
        super().__init__(self.failure.message)


class ModelAccessError(RuntimeError):
    def __init__(self, code: RunErrorCode):
        self.code = code
        super().__init__(_PUBLIC_MESSAGES[code])
