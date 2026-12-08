from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import tomllib
import webbrowser
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Any, Iterator, Literal, cast
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import typer
from rich.console import Console
from rich.markup import escape

from src.cli.client import ApiError, LocalApiClient
from src.desktop.launcher import DesktopSettingsRequested, desktop_launcher, run_desktop
from src.service.auth import (
    AuthenticationError,
    KeyringTokenStore,
)
from src.service.config import (
    LocalServiceConfig,
    WorkspaceConfig,
    default_config_path,
    load_service_config,
)
from src.service.server import serve_local

app = typer.Typer(no_args_is_help=True)
sessions = typer.Typer(no_args_is_help=True)
app.add_typer(sessions, name="session")
tasks = typer.Typer(no_args_is_help=True)
app.add_typer(tasks, name="task")
artifacts = typer.Typer(no_args_is_help=True)
app.add_typer(artifacts, name="artifact")
permissions = typer.Typer(no_args_is_help=True)
app.add_typer(permissions, name="permission")
audit = typer.Typer(no_args_is_help=True)
app.add_typer(audit, name="audit")
configuration = typer.Typer(no_args_is_help=True)
app.add_typer(configuration, name="config")
workspaces = typer.Typer(no_args_is_help=True)
app.add_typer(workspaces, name="workspace")
console = Console(highlight=False)
error_console = Console(stderr=True, highlight=False)
_CONFIG = Path("harness.toml")


@app.callback()
def options(
    ctx: typer.Context,
    config: Annotated[Path, typer.Option(help="Local Harness TOML file.")] = _CONFIG,
    json_output: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    source = ctx.get_parameter_source("config")
    default_selected = source is not None and source.name == "DEFAULT"
    if default_selected and not config.exists():
        config = default_config_path()
    ctx.obj = (config, json_output, default_selected)


def _config(ctx: typer.Context) -> LocalServiceConfig:
    return load_service_config(ctx.obj[0])


def _show(ctx: typer.Context, value: object) -> None:
    if ctx.obj[1]:
        typer.echo(json.dumps(value, ensure_ascii=True))
    else:
        console.print(value, markup=False)


@configuration.command("show")
def show_configuration(
    ctx: typer.Context,
    origin: Annotated[bool, typer.Option("--origin", help="Show each value's source.")] = False,
) -> None:
    """Show the effective local configuration without exposing credentials."""
    with _command_errors():
        config = _config(ctx)
        source = str(ctx.obj[0].absolute())
        saved_workspaces = config.workspaces
        data_root = config.paths.run_db.parent
        sources = {
            name: source
            for name in (
                "schema_version",
                "profile_id",
                "model",
                "api_base",
                "credential",
                "host",
                "port",
                "max_request_bytes",
                "max_list_items",
                "event_poll_seconds",
                "system_prompt",
                "skills_root",
                "mcp_servers",
                "docker",
                "data_root",
                "run_db",
                "tool_db",
                "control_db",
                "artifact_root",
                "workspaces",
            )
        }
        if config.schema_version == 1:
            from src.service.migration import _saved_grants

            saved_workspaces = _saved_grants(config)
            with ctx.obj[0].open("rb") as input_file:
                document = tomllib.load(input_file)
            data_root = (
                ctx.obj[0].absolute().parent / Path(document.get("data_root", ".")).expanduser()
            ).resolve()
            model = document.get("model", {})
            server = document.get("server", {})
            agent = document.get("agent", {})
            paths = document.get("paths", {})
            for name, present in (
                ("profile_id", "profile_id" in document),
                ("api_base", "api_base" in model),
                ("credential", "credential" in model),
                ("port", "port" in server),
                ("max_request_bytes", "max_request_bytes" in server),
                ("max_list_items", "max_list_items" in server),
                ("event_poll_seconds", "event_poll_seconds" in server),
                ("system_prompt", "system_prompt" in agent),
                ("skills_root", "skills_root" in agent),
                ("mcp_servers", "mcp_servers" in agent),
                ("docker", "docker" in agent),
                ("data_root", "data_root" in document),
                *(
                    (name, name in paths)
                    for name in ("run_db", "tool_db", "control_db", "artifact_root")
                ),
            ):
                if not present:
                    sources[name] = "built-in default"
            sources["host"] = "built-in default"
            sources["workspaces"] = str(config.paths.control_db)
        values: dict[str, object] = {
            "schema_version": config.schema_version,
            "profile_id": config.profile_id,
            "model": config.model,
            "api_base": config.api_base,
            "credential": config.credential_ref,
            "host": config.host,
            "port": config.port,
            "max_request_bytes": config.max_request_bytes,
            "max_list_items": config.max_list_items,
            "event_poll_seconds": config.event_poll_seconds,
            "system_prompt": config.system_prompt,
            "skills_root": str(config.skill_root) if config.skill_root is not None else None,
            "mcp_servers": [
                {
                    "name": item.name,
                    "transport": item.transport,
                    **({"url": item.url} if item.url is not None else {}),
                }
                for item in config.mcp_servers
            ],
            "docker": (
                {"workspace_id": config.docker.workspace_id, "image": config.docker.image}
                if config.docker is not None
                else None
            ),
            "data_root": str(data_root),
            "run_db": str(config.paths.run_db),
            "tool_db": str(config.paths.tool_db),
            "control_db": str(config.paths.control_db),
            "artifact_root": str(config.paths.artifact_root),
            "workspaces": [
                {"workspace_id": item.workspace_id, "root": str(item.root)}
                for item in saved_workspaces
            ],
        }
        if origin:
            values = {
                name: {"value": value, "origin": sources[name]} for name, value in values.items()
            }
        _show(ctx, values)


@configuration.command("migrate")
def migrate_config_command(
    ctx: typer.Context,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Preview without changing files or databases.")
    ] = False,
) -> None:
    """Import legacy settings into the canonical configuration layout."""
    from src.service.migration import migrate_configuration, preview_migration

    with _command_errors():
        path = ctx.obj[0]
        preview = preview_migration(path) if dry_run else asyncio.run(migrate_configuration(path))
        _show(
            ctx,
            {
                "model": preview.model,
                "api_base": preview.api_base,
                "credential": preview.credential_ref,
                "model_source": preview.model_source,
                "workspaces": [
                    {"workspace_id": item.workspace_id, "root": str(item.root)}
                    for item in preview.workspaces
                ],
                "workspace_source": preview.workspace_source,
                "dry_run": dry_run,
            },
        )


async def _workspace_transaction(
    config: LocalServiceConfig, action: str, grant: WorkspaceConfig | str | None = None
) -> list[dict[str, str]]:
    from src.service.control_store import SQLiteControlStore

    if config.schema_version != 1:
        raise ValueError("Migrate the legacy configuration before editing workspace grants")
    config.paths.control_db.parent.mkdir(parents=True, exist_ok=True)
    store = SQLiteControlStore(config.paths.control_db)
    await store.open()
    try:
        existing = await store.list_workspace_grants(config.profile_id)
        if action == "add":
            assert isinstance(grant, WorkspaceConfig)
            if any(
                item.workspace_id == grant.workspace_id or item.root == grant.root
                for item in existing
            ):
                raise ValueError("Workspace grant already exists")
            await store.replace_workspace_grants(config.profile_id, (*existing, grant))
        elif action == "remove":
            assert isinstance(grant, str)
            selected = tuple(item for item in existing if item.workspace_id != grant)
            if len(selected) == len(existing):
                raise ValueError("Workspace grant was not found")
            await store.replace_workspace_grants(config.profile_id, selected)
        result = await store.list_workspace_grants(config.profile_id)
        return [{"workspace_id": item.workspace_id, "root": str(item.root)} for item in result]
    finally:
        await store.close()


@workspaces.command("list")
def list_workspaces(ctx: typer.Context) -> None:
    """List authorized local workspaces."""
    with _command_errors():
        _show(ctx, asyncio.run(_workspace_transaction(_config(ctx), "list")))


@workspaces.command("add")
def add_workspace(ctx: typer.Context, workspace_id: str, root: Path) -> None:
    """Authorize a folder for the selected profile; restart a running service."""
    with _command_errors():
        grant = WorkspaceConfig(workspace_id, root.absolute())
        _show(ctx, asyncio.run(_workspace_transaction(_config(ctx), "add", grant)))


@workspaces.command("remove")
def remove_workspace(ctx: typer.Context, workspace_id: str) -> None:
    """Revoke a folder grant; restart a running service."""
    with _command_errors():
        _show(ctx, asyncio.run(_workspace_transaction(_config(ctx), "remove", workspace_id)))


@contextmanager
def _command_errors() -> Iterator[None]:
    try:
        yield
    except KeyboardInterrupt:
        raise typer.Exit(130) from None
    except ApiError as error:
        error_console.print(f"{escape(error.code)}: {escape(str(error))}")
        raise typer.Exit(1) from None
    except (AuthenticationError, OSError, ValueError, RuntimeError):
        error_console.print(
            "Harness could not complete the operation. Check the local configuration."
        )
        raise typer.Exit(1) from None


@contextmanager
def _client(
    ctx: typer.Context, *, generic_connection_error: bool = False
) -> Iterator[LocalApiClient]:
    with _command_errors():
        config = _config(ctx)
        token = KeyringTokenStore().load_or_create(config.profile_id)
        with LocalApiClient(config.port, token) as client:
            try:
                yield client
            except ApiError as error:
                if generic_connection_error and error.code == "connection_error":
                    raise RuntimeError("Local service is unavailable") from None
                raise


@app.command()
def serve(ctx: typer.Context) -> None:
    """Start the loopback service."""
    with _command_errors():
        if not ctx.obj[0].exists() and ctx.obj[2]:
            from src.service.configuration import create_default_configuration

            create_default_configuration(ctx.obj[0])
        if not asyncio.run(serve_local(_config(ctx))):
            raise typer.Exit(1)


@app.command()
def desktop(
    ctx: typer.Context,
    settings: Annotated[
        bool, typer.Option("--settings", help="Edit settings before opening the window.")
    ] = False,
) -> None:
    """Start Harness in a local desktop window."""
    from src.desktop.settings import (
        SettingsRepairNeeded,
        load_settings,
        missing_key_notice,
        save_settings,
    )
    from src.desktop.settings_dialog import edit_settings

    with _command_errors():
        path = ctx.obj[0]
        if not path.exists() and ctx.obj[2]:
            from src.service.configuration import create_default_configuration

            create_default_configuration(path)
        config = _config(ctx)
        try:
            launch = desktop_launcher()
        except RuntimeError:
            error_console.print(
                "Desktop shell missing. Run npm --prefix desktop ci and "
                "npm --prefix desktop exec -- install-electron from the repository."
            )
            raise typer.Exit(1) from None
        try:
            current = load_settings(config)
            notice = missing_key_notice(current)
        except SettingsRepairNeeded as repair:
            current = repair.candidate
            notice = str(repair)
        while True:
            if settings or notice:
                updated = edit_settings(current, config, notice=notice)
                if updated is None and notice:
                    return
                if updated is not None:
                    try:
                        save_settings(config, updated)
                    except RuntimeError as error:
                        notice = str(error)
                        current = updated
                        continue
                    current = load_settings(config)
                notice = None
            try:
                started = asyncio.run(run_desktop(current.apply(config), launch))
            except DesktopSettingsRequested:
                settings = True
                continue
            if not started:
                raise typer.Exit(1)
            return


@app.command()
def web(ctx: typer.Context) -> None:
    """Open the authenticated local Web UI in the default browser."""
    with _client(ctx, generic_connection_error=True) as client:
        config = _config(ctx)
        response = client.create_browser_session()
        launch_url = response.get("launch_url")
        if not isinstance(launch_url, str) or len(launch_url) > 4096:
            raise ValueError("Invalid browser launch URL")
        parsed = urlsplit(launch_url)
        fragment = parse_qs(parsed.fragment, keep_blank_values=True, strict_parsing=True)
        if (
            parsed.scheme != "http"
            or parsed.hostname != "127.0.0.1"
            or parsed.port != config.port
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path != "/"
            or parsed.query
            or set(fragment) != {"bootstrap"}
            or len(fragment["bootstrap"]) != 1
            or not fragment["bootstrap"][0]
            or len(fragment["bootstrap"][0]) > 256
        ):
            raise ValueError("Invalid browser launch URL")
        if not webbrowser.open(launch_url, new=2):
            raise RuntimeError("Browser did not accept the launch URL")
        typer.echo("Opened the local Harness UI.")


@app.command()
def doctor(ctx: typer.Context) -> None:
    """Check local configuration, storage and service reachability."""
    with _command_errors():
        config = _config(ctx)
        storage: dict[str, str] = {}
        for name, path in (
            ("run_db", config.paths.run_db),
            ("tool_db", config.paths.tool_db),
            ("control_db", config.paths.control_db),
        ):
            if not path.exists():
                storage[name] = "not initialized"
                continue
            try:
                with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                    storage[name] = (
                        "ok"
                        if db.execute("PRAGMA quick_check(1)").fetchone() == ("ok",)
                        else "invalid"
                    )
            except sqlite3.Error:
                storage[name] = "unavailable"
        try:
            with LocalApiClient(config.port, None) as client:
                reachable = client.request("GET", "/v1/health") == {"status": "ok"}
        except ApiError:
            reachable = False
        _show(
            ctx,
            {
                "configuration": "ok",
                "model_configured": bool(config.model),
                "storage": storage,
                "service_reachable": reachable,
                "artifact_directory_writable": os.access(config.paths.artifact_root, os.W_OK),
            },
        )
        if any(status in {"invalid", "unavailable"} for status in storage.values()):
            raise typer.Exit(1)


def _follow(ctx: typer.Context, client: LocalApiClient, state: dict[str, Any]) -> dict[str, Any]:
    if state["terminal"] or state["status"] == "waiting_approval":
        return state
    identity = (state["session_id"], state["run_id"], state["submission_id"])
    last_status = state["status"]
    for event in client.events(*identity):
        status = event.get("status")
        if status != last_status and not ctx.obj[1] and isinstance(status, str):
            error_console.print(f"Run {status}", markup=False)
        last_status = status
    return client.run(*identity)


def _chat(ctx: typer.Context, client: LocalApiClient, session_id: str, message: str | None) -> None:
    if message is None and ctx.obj[1]:
        raise typer.BadParameter("--json requires --message")
    if message is None:
        typer.echo(f"Session {session_id}. Enter /exit to leave.")
    pending = client.current(session_id)
    if pending is not None and not pending["terminal"]:
        _interaction(ctx, client, _follow(ctx, client, pending))
    while True:
        try:
            text = message if message is not None else input("you> ")
        except EOFError:
            return
        if text == "/exit":
            return
        if text.strip():
            state = client.submit(session_id, text, uuid4().hex)
            _interaction(ctx, client, _follow(ctx, client, state))
        if message is not None:
            return


def _interaction(ctx: typer.Context, client: LocalApiClient, state: dict[str, Any]) -> None:
    while state["status"] == "waiting_approval" and not ctx.obj[1]:
        call = state.get("pending_tool_call_id")
        if not call:
            break
        _show(ctx, state)
        answer = typer.prompt("Approve, deny, or leave pending", default="leave")
        if answer not in {"approve", "deny"}:
            return
        state = client.decide(
            state["session_id"],
            state["run_id"],
            state["submission_id"],
            call,
            answer == "approve",
        )
        state = _follow(ctx, client, state)
    if not ctx.obj[1] and state.get("final_text"):
        console.print(state["final_text"], markup=False)
        for artifact in state.get("final_artifacts", []):
            console.print(artifact, markup=False)
    else:
        _show(ctx, state)


@app.command()
def chat(ctx: typer.Context, session: str | None = None, message: str | None = None) -> None:
    """Start or continue a chat."""
    with _client(ctx) as client:
        _chat(ctx, client, session or client.create_session()["session_id"], message)


@sessions.command("list")
def list_sessions(ctx: typer.Context, archived: bool = False) -> None:
    """List stored sessions."""
    with _client(ctx) as client:
        _show(ctx, client.list_sessions(archived=archived))


@sessions.command("archive")
def archive_session(ctx: typer.Context, session_id: str) -> None:
    """Hide an idle session while retaining its history."""
    with _client(ctx) as client:
        client.set_session_archived(session_id, archived=True)
        _show(ctx, {"session_id": session_id, "archived": True})


@sessions.command("restore")
def restore_session(ctx: typer.Context, session_id: str) -> None:
    """Restore a session to the active list."""
    with _client(ctx) as client:
        client.set_session_archived(session_id, archived=False)
        _show(ctx, {"session_id": session_id, "archived": False})


@sessions.command("resume")
def resume(ctx: typer.Context, session_id: str, message: str | None = None) -> None:
    """Continue an existing chat."""
    with _client(ctx) as client:
        _chat(ctx, client, session_id, message)


@app.command()
def approve(
    ctx: typer.Context,
    session_id: str,
    run_id: str,
    submission_id: str,
    call: str,
    remember: Annotated[
        str | None,
        typer.Option(help="Remember this exact argv or file target for session or always."),
    ] = None,
) -> None:
    """Approve a pending tool call."""
    if remember not in (None, "session", "always"):
        raise typer.BadParameter("must be session or always", param_hint="--remember")
    with _client(ctx) as client:
        _show(
            ctx,
            client.decide(
                session_id,
                run_id,
                submission_id,
                call,
                True,
                remember=cast(Literal["session", "always"] | None, remember),
            ),
        )


@app.command()
def deny(ctx: typer.Context, session_id: str, run_id: str, submission_id: str, call: str) -> None:
    """Deny a pending tool call."""
    with _client(ctx) as client:
        _show(ctx, client.decide(session_id, run_id, submission_id, call, False))


@app.command()
@tasks.command()
def cancel(ctx: typer.Context, session_id: str, run_id: str, submission_id: str) -> None:
    """Cancel the specified run."""
    with _client(ctx) as client:
        _show(ctx, client.cancel(session_id, run_id, submission_id))


@tasks.command("list")
def list_tasks(ctx: typer.Context, before: str | None = None, limit: int | None = None) -> None:
    """List the latest saved run of each session on this page."""
    with _client(ctx) as client:
        _show(ctx, client.list_tasks(before=before, limit=limit))


@permissions.command("list")
def list_permissions(
    ctx: typer.Context, before: str | None = None, limit: int | None = None
) -> None:
    """List active permission rules without raw tool arguments."""
    with _client(ctx) as client:
        _show(ctx, client.list_permissions(before=before, limit=limit))


@permissions.command("revoke")
def revoke_permission(ctx: typer.Context, rule_id: str) -> None:
    """Revoke a permission rule for future dispatches."""
    with _client(ctx) as client:
        client.revoke_permission(rule_id)
        _show(ctx, {"rule_id": rule_id, "revoked": True})


@audit.command("list")
def list_audit(ctx: typer.Context, before: str | None = None, limit: int | None = None) -> None:
    """List redacted permission decisions and execution outcomes."""
    with _client(ctx) as client:
        _show(ctx, client.list_audit(before=before, limit=limit))


@tasks.command("show")
def show_task(ctx: typer.Context, session_id: str, run_id: str, submission_id: str) -> None:
    """Inspect a saved run."""
    with _client(ctx) as client:
        _show(ctx, client.run(session_id, run_id, submission_id))


@artifacts.command("show")
def show_artifact(
    ctx: typer.Context, artifact_id: str, session_id: str, run_id: str, submission_id: str
) -> None:
    """Display Artifact metadata and a bounded text preview."""
    params = {"session_id": session_id, "run_id": run_id, "submission_id": submission_id}
    with _client(ctx) as client:
        view = client.artifact(artifact_id, params)
        if view["media_type"] == "text/plain":
            content = client.artifact_content(artifact_id, params, 0, 4096)
            view["preview"] = content.decode("utf-8", errors="replace")
        _show(ctx, view)


@artifacts.command("save")
def save_artifact(
    ctx: typer.Context,
    artifact_id: str,
    session_id: str,
    run_id: str,
    submission_id: str,
    destination: Path,
) -> None:
    """Save a verified Artifact to a new file."""
    params = {"session_id": session_id, "run_id": run_id, "submission_id": submission_id}
    with _client(ctx) as client:
        view = client.artifact(artifact_id, params)
        size = view.get("size_bytes")
        if type(size) is not int or not 0 <= size <= 64 * 1024 * 1024:
            raise ValueError("Invalid Artifact size")
        digest = sha256()
        written = 0
        with TemporaryDirectory(dir=destination.parent) as staging:
            path = Path(staging) / "artifact"
            with path.open("xb") as target, closing(client.download(artifact_id, params)) as chunks:
                for chunk in chunks:
                    written += len(chunk)
                    if written > size:
                        raise ValueError("Artifact content exceeds its declared size")
                    digest.update(chunk)
                    target.write(chunk)
            if written != size or digest.hexdigest() != view["sha256"]:
                raise ValueError("Artifact digest does not match")
            os.link(path, destination)
        _show(ctx, {"saved": str(destination), "size_bytes": size})


def main() -> None:
    app()


if __name__ == "__main__":
    main()
