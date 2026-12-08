"""MCP SDK transport bridge for configured local and HTTP servers."""

from __future__ import annotations

import os
from contextlib import AsyncExitStack
from datetime import timedelta
from typing import Any

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

from src.service.capability_config import MCPServerConfig

_BASE_ENV = frozenset(
    {
        "APPDATA",
        "HOME",
        "LOCALAPPDATA",
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "TEMP",
        "TMP",
        "TMPDIR",
        "USERPROFILE",
    }
)


def mcp_client_factory(source: object) -> _MCPClient:
    if type(source) is not MCPServerConfig:
        raise ValueError("MCP source is invalid")
    return _MCPClient(source)


class _MCPClient:
    def __init__(self, source: MCPServerConfig) -> None:
        self._source = source
        self._stack: AsyncExitStack | None = None
        self._session: ClientSession | None = None

    async def __aenter__(self) -> _MCPClient:
        if self._stack is not None:
            raise RuntimeError("MCP client is already open")
        stack = AsyncExitStack()
        try:
            if self._source.transport == "stdio":
                assert self._source.command is not None
                environment = {
                    name: value for name, value in os.environ.items() if name.upper() in _BASE_ENV
                }
                for name, reference in self._source.env:
                    value = os.environ.get(reference)
                    if not value:
                        raise ValueError("MCP environment variable is unavailable")
                    environment[name] = value
                read, write = await stack.enter_async_context(
                    stdio_client(
                        StdioServerParameters(
                            command=str(self._source.command),
                            args=list(self._source.args),
                            env=environment,
                        )
                    )
                )
            else:
                assert self._source.url is not None
                headers = {}
                if self._source.authorization_env is not None:
                    token = os.environ.get(self._source.authorization_env)
                    if not token:
                        raise ValueError("MCP authorization environment variable is unavailable")
                    headers["Authorization"] = f"Bearer {token}"
                client = await stack.enter_async_context(
                    httpx.AsyncClient(headers=headers, trust_env=False, follow_redirects=False)
                )
                read, write, _ = await stack.enter_async_context(
                    streamable_http_client(self._source.url, http_client=client)
                )
            session = await stack.enter_async_context(
                ClientSession(read, write, read_timeout_seconds=timedelta(seconds=60))
            )
            await session.initialize()
        except BaseException:
            await stack.aclose()
            raise
        self._stack = stack
        self._session = session
        return self

    async def __aexit__(self, *_error: object) -> None:
        stack, self._stack = self._stack, None
        self._session = None
        if stack is not None:
            await stack.aclose()

    async def list_tools(self) -> list[dict[str, Any]]:
        session = self._require_session()
        tools: list[dict[str, Any]] = []
        cursor: str | None = None
        seen: set[str] = set()
        pages = 0
        while True:
            pages += 1
            if pages > 128:
                raise ValueError("MCP tool catalog has too many pages")
            page = await session.list_tools(cursor=cursor)
            tools.extend(tool.model_dump(by_alias=True, mode="json") for tool in page.tools)
            if len(tools) > 128:
                raise ValueError("MCP tool catalog is too large")
            cursor = page.nextCursor
            if cursor is None:
                return tools
            if cursor in seen:
                raise ValueError("MCP tool catalog repeated a cursor")
            seen.add(cursor)

    async def call_tool(self, name: str, arguments: dict[str, object]) -> dict[str, Any]:
        result = await self._require_session().call_tool(name, arguments)
        return result.model_dump(by_alias=True, mode="json")

    def _require_session(self) -> ClientSession:
        if self._session is None:
            raise RuntimeError("MCP client is closed")
        return self._session
