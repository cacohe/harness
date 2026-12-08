from __future__ import annotations

import asyncio
import socket
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from src.service.capability_config import MCPServerConfig

_SERVER = """from mcp.server.fastmcp import FastMCP
import sys

server = FastMCP("test", host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 8000,
                 stateless_http=True, json_response=True)

@server.tool()
def echo(value: str) -> str:
    return value

server.run("streamable-http" if len(sys.argv) > 1 else "stdio")
"""


def test_stdio_mcp_client_discovers_and_calls_real_server(tmp_path):
    from src.adapters.tools.mcp_client import mcp_client_factory

    script = tmp_path / "server.py"
    script.write_text(_SERVER)
    source = MCPServerConfig("local", "stdio", command=Path(sys.executable), args=(str(script),))

    async def scenario():
        async with mcp_client_factory(source) as client:
            tools = await client.list_tools()
            assert [tool["name"] for tool in tools] == ["echo"]
            assert tools[0]["inputSchema"]["required"] == ["value"]
            result = await client.call_tool("echo", {"value": "hello"})
            assert result["content"][0]["text"] == "hello"

    asyncio.run(scenario())


def test_http_mcp_client_discovers_and_calls_real_server(tmp_path):
    from src.adapters.tools.mcp_client import mcp_client_factory

    script = tmp_path / "server.py"
    script.write_text(_SERVER)

    async def scenario():
        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            port = reserved.getsockname()[1]
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            str(script),
            str(port),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            for _ in range(100):
                try:
                    _reader, writer = await asyncio.open_connection("127.0.0.1", port)
                except OSError:
                    await asyncio.sleep(0.05)
                else:
                    writer.close()
                    await writer.wait_closed()
                    break
            else:
                raise AssertionError("MCP test server did not start")
            source = MCPServerConfig("remote", "http", url=f"http://127.0.0.1:{port}/mcp")
            async with mcp_client_factory(source) as client:
                tools = await client.list_tools()
                assert [tool["name"] for tool in tools] == ["echo"]
                result = await client.call_tool("echo", {"value": "world"})
                assert result["content"][0]["text"] == "world"
        finally:
            process.terminate()
            await process.wait()

    asyncio.run(scenario())


def test_mcp_client_rejects_missing_secret_reference(tmp_path, monkeypatch):
    from src.adapters.tools.mcp_client import mcp_client_factory

    monkeypatch.delenv("ABSENT_MCP_KEY", raising=False)
    source = MCPServerConfig(
        "local",
        "stdio",
        command=Path(sys.executable),
        env=(("API_KEY", "ABSENT_MCP_KEY"),),
    )

    async def scenario():
        with pytest.raises(ValueError, match="environment"):
            async with mcp_client_factory(source):
                pass

    asyncio.run(scenario())


def test_mcp_client_rejects_unbounded_empty_catalog_pages():
    from src.adapters.tools.mcp_client import mcp_client_factory

    class Session:
        calls = 0

        async def list_tools(self, *, cursor):
            self.calls += 1
            return SimpleNamespace(tools=(), nextCursor=str(self.calls))

    async def scenario():
        client = mcp_client_factory(
            MCPServerConfig("remote", "http", url="https://example.com/mcp")
        )
        session = Session()
        client._session = session
        with pytest.raises(ValueError, match="too many pages"):
            await client.list_tools()
        assert session.calls == 128

    asyncio.run(scenario())
