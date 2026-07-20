"""Run an ordinary local database query before introducing MCP in the video."""

from world_cup_mcp import WorldCupRepository

repository = WorldCupRepository()
result = repository.get_player_record("Lionel Messi")

print(result.model_dump_json(indent=2))

