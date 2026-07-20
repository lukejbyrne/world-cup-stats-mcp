import asyncio
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def test_all_tools_work_over_mcp() -> None:
    """Start the real server and test it through the same protocol a client uses."""

    async def exercise_server() -> None:
        # Launch the server as a local stdio process.
        parameters = StdioServerParameters(
            command=sys.executable,
            args=["-m", "world_cup_mcp.server"],
        )
        async with stdio_client(parameters) as (read, write):
            async with ClientSession(read, write) as session:
                # Complete the MCP handshake before listing or calling tools.
                await session.initialize()

                # Check that the client can discover exactly the four expected tools.
                tools = await session.list_tools()
                names = {tool.name for tool in tools.tools}
                assert names == {
                    "list_tournaments",
                    "get_team_history",
                    "get_head_to_head",
                    "get_player_record",
                }

                # Call every tool once with a known World Cup example.
                calls = [
                    ("list_tournaments", {"gender": "men"}),
                    (
                        "get_team_history",
                        {
                            "team": "Argentina",
                            "from_year": 2022,
                            "to_year": 2022,
                        },
                    ),
                    (
                        "get_head_to_head",
                        {
                            "team_a": "Argentina",
                            "team_b": "France",
                            "from_year": 2018,
                        },
                    ),
                    ("get_player_record", {"player": "Kylian Mbappe"}),
                ]
                for tool_name, arguments in calls:
                    result = await session.call_tool(tool_name, arguments)
                    assert not result.isError, tool_name
                    assert result.content, tool_name

                # A misspelled team should produce a useful error without a traceback.
                invalid = await session.call_tool(
                    "get_team_history",
                    {"team": "Argentna"},
                )
                assert invalid.isError
                assert "Did you mean: Argentina" in invalid.content[0].text
                assert "Traceback" not in invalid.content[0].text

    asyncio.run(exercise_server())
