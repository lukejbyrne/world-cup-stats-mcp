import asyncio
import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

TEST_TOKEN = "test-only-world-cup-token"


def _available_port() -> int:
    with socket.socket() as server_socket:
        server_socket.bind(("127.0.0.1", 0))
        return int(server_socket.getsockname()[1])


@contextmanager
def _http_server() -> Iterator[tuple[str, subprocess.Popen[str]]]:
    port = _available_port()
    base_url = f"http://127.0.0.1:{port}"
    environment = {
        **os.environ,
        "MCP_TRANSPORT": "streamable-http",
        "MCP_API_TOKEN": TEST_TOKEN,
        "MCP_PUBLIC_BASE_URL": base_url,
        "MCP_ALLOWED_HOSTS": f"127.0.0.1:{port}",
        "PORT": str(port),
    }
    process = subprocess.Popen(
        [sys.executable, "-m", "world_cup_mcp.server"],
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if process.poll() is not None:
                error_output = process.stderr.read() if process.stderr else ""
                raise RuntimeError(f"HTTP MCP server stopped early:\n{error_output}")
            try:
                response = httpx.get(f"{base_url}/health", timeout=0.5)
                if response.status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.05)
        else:
            raise RuntimeError("HTTP MCP server did not become healthy.")
        yield base_url, process
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def test_authenticated_streamable_http_server() -> None:
    async def exercise_server(base_url: str) -> None:
        health = httpx.get(f"{base_url}/health")
        assert health.json() == {
            "status": "ok",
            "database": "ready",
            "transport": "streamable-http",
        }

        unauthorised = httpx.get(f"{base_url}/mcp")
        assert unauthorised.status_code == 401

        async with httpx.AsyncClient(
            headers={"Authorization": f"Bearer {TEST_TOKEN}"}
        ) as http_client:
            async with streamable_http_client(
                f"{base_url}/mcp",
                http_client=http_client,
            ) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools = await session.list_tools()
                    assert {tool.name for tool in tools.tools} == {
                        "list_tournaments",
                        "get_team_history",
                        "get_head_to_head",
                        "get_player_record",
                    }
                    result = await session.call_tool(
                        "get_player_record",
                        {"player": "Kylian Mbappe"},
                    )
                    assert not result.isError
                    assert result.structuredContent["totals"]["goals"] == 12

    with _http_server() as (base_url, _):
        asyncio.run(exercise_server(base_url))
