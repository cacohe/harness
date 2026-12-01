from unittest.mock import patch

import httpx
import pytest
from click.utils import strip_ansi


def test_anonymous_health_probe_does_not_send_a_bearer_header():
    from src.cli.client import LocalApiClient

    def respond(request):
        assert "authorization" not in request.headers
        return httpx.Response(200, json={"status": "ok"})

    with LocalApiClient(8765, None, transport=httpx.MockTransport(respond)) as client:
        assert client.request("GET", "/v1/health") == {"status": "ok"}


def test_client_preserves_api_error_and_authenticates():
    from src.cli.client import ApiError, LocalApiClient

    def respond(request):
        assert request.url.host == "127.0.0.1"
        assert request.headers["authorization"] == "Bearer test-token"
        return httpx.Response(
            409, json={"error": {"code": "run_conflict", "message": "Current run is busy."}}
        )

    with LocalApiClient(8765, "test-token", transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(ApiError) as error:
            client.submit("session", "hello", "submission")
        assert (error.value.status, error.value.code) == (409, "run_conflict")
        assert "test-token" not in str(error.value)


def test_client_creates_browser_session_with_keyring_bearer():
    from src.cli.client import LocalApiClient

    def respond(request):
        assert request.method == "POST"
        assert request.url.path == "/v1/browser-sessions"
        assert request.headers["authorization"] == "Bearer keyring-token"
        return httpx.Response(
            201,
            json={"launch_url": "http://127.0.0.1:8765/#bootstrap=single-use-grant"},
        )

    with LocalApiClient(8765, "keyring-token", transport=httpx.MockTransport(respond)) as client:
        assert client.create_browser_session() == {
            "launch_url": "http://127.0.0.1:8765/#bootstrap=single-use-grant"
        }


def test_cli_help_exposes_session_and_server_commands():
    from src.cli.main import app
    from typer.testing import CliRunner

    result = CliRunner().invoke(app, ["--help"])
    assert result.exit_code == 0
    for command in (
        "serve",
        "web",
        "chat",
        "session",
        "task",
        "permission",
        "audit",
        "approve",
        "deny",
        "cancel",
        "doctor",
    ):
        assert command in result.output
    approve_help = CliRunner().invoke(
        app,
        ["approve", "--help"],
        color=True,
        env={"COLUMNS": "80", "FORCE_COLOR": "1", "TERM": "xterm-256color"},
    )
    assert "--remember" in strip_ansi(approve_help.output)
    assert "exact argv" in strip_ansi(approve_help.output)
    assert "list" in CliRunner().invoke(app, ["permission", "--help"]).output
    assert "revoke" in CliRunner().invoke(app, ["permission", "--help"]).output
    assert "list" in CliRunner().invoke(app, ["audit", "--help"]).output


def test_web_command_opens_once_without_printing_bootstrap(tmp_path):
    from src.cli.main import app
    from typer.testing import CliRunner

    config = tmp_path / "harness.toml"
    config.write_text('model = "test/model"\nport = 8765\n', encoding="utf-8")
    launch_url = "http://127.0.0.1:8765/#bootstrap=single-use-grant"

    with (
        patch("src.cli.main.KeyringTokenStore.load_or_create", return_value="keyring-token"),
        patch(
            "src.cli.main.LocalApiClient.create_browser_session",
            return_value={"launch_url": launch_url},
        ),
        patch("src.cli.main.webbrowser.open", return_value=True) as opened,
    ):
        result = CliRunner().invoke(app, ["--config", str(config), "web"])

    assert result.exit_code == 0
    opened.assert_called_once_with(launch_url, new=2)
    assert result.output.strip() == "Opened the local Harness UI."
    assert "single-use-grant" not in result.output


def test_web_command_uses_generic_recovery_when_service_is_unreachable(tmp_path):
    from src.cli.client import ApiError
    from src.cli.main import app
    from typer.testing import CliRunner

    config = tmp_path / "harness.toml"
    config.write_text('model = "test/model"\nport = 8765\n', encoding="utf-8")

    with (
        patch("src.cli.main.KeyringTokenStore.load_or_create", return_value="keyring-token"),
        patch(
            "src.cli.main.LocalApiClient.create_browser_session",
            side_effect=ApiError("connection_error", "private endpoint detail", 0),
        ),
        patch("src.cli.main.webbrowser.open") as opened,
    ):
        result = CliRunner().invoke(app, ["--config", str(config), "web"])

    assert result.exit_code == 1
    opened.assert_not_called()
    assert (
        "Harness could not complete the operation. Check the local configuration." in result.output
    )
    assert "private endpoint detail" not in result.output


def test_web_command_rejects_nonlocal_launch_url(tmp_path):
    from src.cli.main import app
    from typer.testing import CliRunner

    config = tmp_path / "harness.toml"
    config.write_text('model = "test/model"\nport = 8765\n', encoding="utf-8")
    remote_url = "https://remote.test/#bootstrap=private-grant"

    with (
        patch("src.cli.main.KeyringTokenStore.load_or_create", return_value="keyring-token"),
        patch(
            "src.cli.main.LocalApiClient.create_browser_session",
            return_value={"launch_url": remote_url},
        ),
        patch("src.cli.main.webbrowser.open") as opened,
    ):
        result = CliRunner().invoke(app, ["--config", str(config), "web"])

    assert result.exit_code == 1
    opened.assert_not_called()
    assert "private-grant" not in result.output


def test_client_sends_bounded_permission_audit_and_remembered_approval_requests():
    from src.cli.client import LocalApiClient

    requests = []

    def respond(request):
        requests.append(request)
        if request.method == "DELETE":
            return httpx.Response(204)
        if request.url.path == "/v1/permissions":
            return httpx.Response(200, json={"permissions": [], "next_cursor": None})
        if request.url.path == "/v1/audit":
            return httpx.Response(200, json={"audit": [], "next_cursor": None})
        return httpx.Response(
            200,
            json={"status": "running", "tool_calls": [], "final_artifacts": []},
        )

    with LocalApiClient(8765, "test-token", transport=httpx.MockTransport(respond)) as client:
        assert client.list_permissions(before="rule-cursor", limit=7) == {
            "permissions": [],
            "next_cursor": None,
        }
        client.revoke_permission("rule-id")
        assert client.list_audit(before="audit-cursor", limit=5) == {
            "audit": [],
            "next_cursor": None,
        }
        client.decide(
            "session",
            "run",
            "submission",
            "call",
            True,
            remember="always",
        )

    assert dict(requests[0].url.params) == {"before": "rule-cursor", "limit": "7"}
    assert requests[1].url.path == "/v1/permissions/rule-id"
    assert dict(requests[2].url.params) == {"before": "audit-cursor", "limit": "5"}
    assert requests[3].read().decode() == (
        '{"session_id":"session","submission_id":"submission","approved":true,"remember":"always"}'
    )


def test_sse_reconnect_uses_last_delivered_cursor():
    from src.cli.client import LocalApiClient

    cursors = []

    class Interrupted(httpx.SyncByteStream):
        def __iter__(self):
            yield b'id: 1\nevent: run.advanced\ndata: {"event_id":1}\n\n'
            raise httpx.ReadError("interrupted")

    def respond(request):
        cursors.append(request.headers["last-event-id"])
        if len(cursors) == 1:
            return httpx.Response(200, stream=Interrupted())
        return httpx.Response(200, content=b'id: 2\nevent: run.advanced\ndata: {"event_id":2}\n\n')

    with LocalApiClient(8765, "test-token", transport=httpx.MockTransport(respond)) as client:
        assert list(client.events("session", "run", "submission")) == [
            {"event_id": 1},
            {"event_id": 2},
        ]
    assert cursors == ["0", "1"]
