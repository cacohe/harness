from __future__ import annotations

import json
from collections.abc import Generator, Iterator
from typing import Any, Literal, Self
from urllib.parse import quote

import httpx

_MAX_RESPONSE = 16 * 1024 * 1024
_MAX_EVENT_LINE = 8_192


class ApiError(RuntimeError):
    def __init__(self, code: str, message: str, status: int) -> None:
        self.code = code
        self.status = status
        super().__init__(message)


def _segment(value: str) -> str:
    if not value or value in {".", ".."} or "/" in value or "\\" in value:
        raise ValueError("Invalid API identifier")
    return quote(value, safe="")


def _object(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ApiError("protocol_error", "The local service returned invalid data.", 0)
    return value


class LocalApiClient:
    def __init__(
        self, port: int, token: str | None, *, transport: httpx.BaseTransport | None = None
    ) -> None:
        headers = {"Accept-Encoding": "identity"}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        self._client = httpx.Client(
            base_url=f"http://127.0.0.1:{port}",
            headers=headers,
            timeout=httpx.Timeout(30, connect=3),
            trust_env=False,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def _read(self, response: httpx.Response) -> object:
        if response.status_code == 204:
            return None
        body = bytearray()
        for chunk in response.iter_bytes():
            if len(body) + len(chunk) > _MAX_RESPONSE:
                raise ApiError("response_limit", "The local service response is too large.", 0)
            body.extend(chunk)
        try:
            payload = json.loads(body)
        except (ValueError, RecursionError):
            raise ApiError(
                "protocol_error", "The local service returned invalid JSON.", 0
            ) from None
        if response.is_error:
            error = _object(_object(payload).get("error"))
            code, message = error.get("code"), error.get("message")
            if not isinstance(code, str) or not isinstance(message, str):
                raise ApiError("protocol_error", "The local service returned invalid data.", 0)
            raise ApiError(code, message, response.status_code)
        return payload

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        if not path.startswith("/v1/"):
            raise ValueError("Only local API paths are supported")
        try:
            with self._client.stream(method, path, **kwargs) as response:
                return self._read(response)
        except httpx.HTTPError:
            raise ApiError(
                "connection_error", "Could not reach the local Harness service.", 0
            ) from None

    def create_session(self, title: str | None = None) -> dict[str, Any]:
        return _object(self.request("POST", "/v1/sessions", json={"title": title}))

    def create_browser_session(self) -> dict[str, Any]:
        return _object(self.request("POST", "/v1/browser-sessions"))

    def list_sessions(self, *, archived: bool = False) -> dict[str, Any]:
        return _object(self.request("GET", "/v1/sessions", params={"archived": archived}))

    def set_session_archived(self, session_id: str, *, archived: bool) -> None:
        operation = "archive" if archived else "restore"
        self.request("POST", f"/v1/sessions/{_segment(session_id)}/{operation}")

    def list_tasks(self, *, before: str | None = None, limit: int | None = None) -> dict[str, Any]:
        params: dict[str, str | int] = {}
        if before is not None:
            params["before"] = before
        if limit is not None:
            params["limit"] = limit
        return _object(self.request("GET", "/v1/tasks", params=params))

    def current(self, session_id: str) -> dict[str, Any] | None:
        value = self.request("GET", f"/v1/sessions/{_segment(session_id)}/run")
        return None if value is None else _object(value)

    def submit(self, session_id: str, message: str, submission_id: str) -> dict[str, Any]:
        return _object(
            self.request(
                "POST",
                f"/v1/sessions/{_segment(session_id)}/messages",
                json={"message": message, "submission_id": submission_id},
            )
        )

    def run(self, session_id: str, run_id: str, submission_id: str) -> dict[str, Any]:
        return _object(
            self.request(
                "GET",
                f"/v1/runs/{_segment(run_id)}",
                params={"session_id": session_id, "submission_id": submission_id},
            )
        )

    def decide(
        self,
        session_id: str,
        run_id: str,
        submission_id: str,
        call: str,
        approved: bool,
        *,
        remember: Literal["session", "always"] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, object] = {
            "session_id": session_id,
            "submission_id": submission_id,
            "approved": approved,
        }
        if remember is not None:
            body["remember"] = remember
        return _object(
            self.request(
                "POST",
                f"/v1/runs/{_segment(run_id)}/approvals/{_segment(call)}",
                json=body,
                timeout=httpx.Timeout(320, connect=3),
            )
        )

    def list_permissions(
        self, *, before: str | None = None, limit: int | None = None
    ) -> dict[str, Any]:
        params: dict[str, str | int] = {}
        if before is not None:
            params["before"] = before
        if limit is not None:
            params["limit"] = limit
        return _object(self.request("GET", "/v1/permissions", params=params))

    def revoke_permission(self, rule_id: str) -> None:
        self.request("DELETE", f"/v1/permissions/{_segment(rule_id)}")

    def list_audit(self, *, before: str | None = None, limit: int | None = None) -> dict[str, Any]:
        params: dict[str, str | int] = {}
        if before is not None:
            params["before"] = before
        if limit is not None:
            params["limit"] = limit
        return _object(self.request("GET", "/v1/audit", params=params))

    def cancel(self, session_id: str, run_id: str, submission_id: str) -> dict[str, Any]:
        return _object(
            self.request(
                "POST",
                f"/v1/runs/{_segment(run_id)}/cancel",
                params={"session_id": session_id, "submission_id": submission_id},
            )
        )

    def artifact(self, artifact_id: str, params: dict[str, str]) -> dict[str, Any]:
        return _object(self.request("GET", f"/v1/artifacts/{_segment(artifact_id)}", params=params))

    def artifact_content(
        self,
        artifact_id: str,
        params: dict[str, str],
        offset: int,
        limit: int,
    ) -> bytes:
        try:
            with self._client.stream(
                "GET",
                f"/v1/artifacts/{_segment(artifact_id)}/content",
                params={**params, "offset": offset, "limit": limit},
            ) as response:
                if response.is_error:
                    self._read(response)
                data = bytearray()
                for chunk in response.iter_bytes():
                    if len(data) + len(chunk) > limit:
                        raise ApiError("protocol_error", "The Artifact range is too large.", 0)
                    data.extend(chunk)
                return bytes(data)
        except httpx.HTTPError:
            raise ApiError("connection_error", "Could not read the local Artifact.", 0) from None

    def download(self, artifact_id: str, params: dict[str, str]) -> Generator[bytes, None, None]:
        try:
            with self._client.stream(
                "GET", f"/v1/artifacts/{_segment(artifact_id)}/download", params=params
            ) as response:
                if response.is_error:
                    self._read(response)
                yield from response.iter_bytes(chunk_size=65_536)
        except httpx.HTTPError:
            raise ApiError(
                "connection_error", "Could not download the local Artifact.", 0
            ) from None

    def events(self, session_id: str, run_id: str, submission_id: str) -> Iterator[dict[str, Any]]:
        last_id = 0
        retries = 0
        while True:
            try:
                with self._client.stream(
                    "GET",
                    f"/v1/runs/{_segment(run_id)}/events",
                    params={"session_id": session_id, "submission_id": submission_id},
                    headers={"Last-Event-ID": str(last_id)},
                ) as response:
                    if response.is_error:
                        self._read(response)
                    for event in _events(response):
                        event_id = event.get("event_id")
                        if type(event_id) is not int or event_id <= last_id:
                            raise ApiError("protocol_error", "Invalid run event cursor.", 0)
                        last_id = event_id
                        yield event
                return
            except httpx.TransportError:
                retries += 1
                if retries > 2:
                    raise ApiError(
                        "connection_error", "The local event stream disconnected.", 0
                    ) from None


def _events(response: httpx.Response) -> Iterator[dict[str, Any]]:
    pending = bytearray()
    for chunk in response.iter_bytes(chunk_size=1):
        if chunk != b"\n":
            pending.extend(chunk)
            if len(pending) > _MAX_EVENT_LINE:
                raise ApiError("protocol_error", "The local event is too large.", 0)
            continue
        line = bytes(pending).rstrip(b"\r")
        pending.clear()
        if line.startswith(b"data: "):
            try:
                yield _object(json.loads(line[6:]))
            except (ValueError, RecursionError):
                raise ApiError("protocol_error", "The local event is invalid.", 0) from None
