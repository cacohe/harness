"""Loopback OpenAI-compatible provider for the frozen Windows release smoke test."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


def _response(handler: BaseHTTPRequestHandler, status: int, payload: dict[str, object]) -> None:
    encoded = json.dumps(payload, separators=(",", ":")).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(encoded)))
    handler.end_headers()
    handler.wfile.write(encoded)


def _handler(expected_key: str, state: dict[str, int]):
    class ReleaseSmokeHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            state["handled"] += 1
            try:
                length = int(self.headers.get("Content-Length", ""))
                if not 0 < length <= 1_048_576:
                    raise ValueError
                body = json.loads(self.rfile.read(length))
                valid = (
                    self.path == "/v1/chat/completions"
                    and self.headers.get("Authorization") == f"Bearer {expected_key}"
                    and type(body) is dict
                    and body.get("model") == "deepseek-chat"
                    and body.get("messages") == [{"role": "user", "content": "Reply OK."}]
                    and body.get("stream") is False
                    and body.get("max_tokens") == 32
                )
            except (TypeError, ValueError, json.JSONDecodeError):
                valid = False
            if not valid:
                state["failures"] += 1
                _response(self, 400, {"error": {"message": "invalid release smoke request"}})
                return
            _response(
                self,
                200,
                {
                    "id": "release-smoke",
                    "object": "chat.completion",
                    "created": 1,
                    "model": "deepseek-chat",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "OK."},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                },
            )

        def log_message(self, format: str, *args: object) -> None:
            pass

    return ReleaseSmokeHandler


def _positive(value: str) -> int:
    count = int(value)
    if not 1 <= count <= 10:
        raise argparse.ArgumentTypeError("requests must be between 1 and 10")
    return count


def _publish_port(port_file: Path, port: int) -> None:
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="ascii",
            dir=port_file.parent,
            prefix=f".{port_file.name}.",
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(str(port))
        temporary_path.replace(port_file)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port-file", required=True, type=Path)
    parser.add_argument("--requests", required=True, type=_positive)
    args = parser.parse_args(argv)
    expected_key = os.environ.get("HARNESS_RELEASE_SMOKE_KEY")
    if not expected_key:
        print("release smoke credential is unavailable", file=sys.stderr)
        return 2
    state = {"handled": 0, "failures": 0}
    with HTTPServer(("127.0.0.1", 0), _handler(expected_key, state)) as server:
        # The installer may take up to 10 minutes between the two smoke requests.
        server.timeout = 660
        _publish_port(args.port_file, server.server_port)
        for _ in range(args.requests):
            server.handle_request()
    if state != {"handled": args.requests, "failures": 0}:
        print("release smoke request validation failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
