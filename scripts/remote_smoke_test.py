"""Verify an authenticated Streamable HTTP deployment end to end."""

from __future__ import annotations

import asyncio
import json
import os

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def verify() -> None:
    server_url = os.environ.get("MCP_SERVER_URL")
    token = os.environ.get("MCP_API_TOKEN")
    if not server_url or not token:
        raise SystemExit("Set MCP_SERVER_URL and MCP_API_TOKEN before running this check.")

    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(headers=headers) as http_client:
        async with streamable_http_client(
            server_url,
            http_client=http_client,
        ) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                player = await session.call_tool(
                    "get_player_record",
                    {"player": "Kylian Mbappe"},
                )
                if player.isError or player.structuredContent is None:
                    raise RuntimeError("The remote player tool returned an error.")

    summary = {
        "server": server_url,
        "tools": sorted(tool.name for tool in tools.tools),
        "verified_player": player.structuredContent["player"],
        "appearances": player.structuredContent["totals"]["appearances"],
        "goals": player.structuredContent["totals"]["goals"],
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(verify())
