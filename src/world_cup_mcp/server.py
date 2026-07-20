"""FastMCP entry point for local stdio and authenticated remote HTTP."""

from __future__ import annotations

import logging
import os
import secrets
from collections.abc import Callable
from typing import Annotated, TypeVar
from urllib.parse import urlparse

from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl, Field
from starlette.requests import Request
from starlette.responses import JSONResponse

from .models import (
    Gender,
    HeadToHeadResult,
    PlayerRecordResult,
    TeamHistoryResult,
    TournamentListResult,
)
from .repository import WorldCupRepository

# Write useful server-side events and errors to the process log.
logger = logging.getLogger(__name__)

# One shared database reader is used by every MCP tool.
repository = WorldCupRepository()

# This type placeholder lets _safe_query return the same type as the query it runs.
ResultT = TypeVar("ResultT")

# Use stdio while Claude runs the server on this computer. Fly switches this
# to Streamable HTTP so clients can reach the same tools through a URL.
TRANSPORT = os.environ.get("MCP_TRANSPORT", "stdio").strip().casefold()
if TRANSPORT not in {"stdio", "streamable-http"}:
    raise RuntimeError("MCP_TRANSPORT must be 'stdio' or 'streamable-http'.")


# This class checks the secret sent by a remote client.
class StaticBearerTokenVerifier(TokenVerifier):
    """Validate a pre-shared token for this private, single-tenant service."""

    def __init__(self, expected_token: str) -> None:
        """Remember the secret that valid requests must send."""
        self.expected_token = expected_token

    async def verify_token(self, token: str) -> AccessToken | None:
        """Accept the request only when its bearer token matches our secret."""
        if not secrets.compare_digest(token, self.expected_token):
            return None
        return AccessToken(
            token=token,
            client_id="world-cup-stats-client",
            scopes=["worldcup:read"],
            subject="world-cup-stats-user",
        )


def _csv_environment(name: str, defaults: list[str]) -> list[str]:
    """Read a comma-separated setting such as the allowed host names."""
    configured = os.environ.get(name)
    if configured is None:
        return defaults
    return [value.strip() for value in configured.split(",") if value.strip()]


def _create_server() -> FastMCP:
    """Create the simple local server or its protected HTTP version."""
    # These instructions tell a connected AI what this server is for.
    common_options = {
        "instructions": (
            "Read-only tools for investigating the local Fjelstul World Cup Database. "
            "Use the tools for exact tournament, team, head-to-head, and player records. "
            "The data covers men's tournaments through 2022 and women's tournaments through 2019."
        ),
    }

    # Local mode: Claude Code starts this program and talks to it over stdio.
    if TRANSPORT == "stdio":
        return FastMCP("World Cup Stats", **common_options)

    # Remote mode: refuse to start unless the server has an authentication token.
    token = os.environ.get("MCP_API_TOKEN")
    if not token:
        raise RuntimeError("MCP_API_TOKEN is required for Streamable HTTP.")

    # The public URL is used in the MCP authorization metadata.
    public_base_url = os.environ.get(
        "MCP_PUBLIC_BASE_URL",
        "http://127.0.0.1:8000",
    ).rstrip("/")
    public_host = urlparse(public_base_url).netloc
    if not public_host:
        raise RuntimeError("MCP_PUBLIC_BASE_URL must be an absolute HTTP or HTTPS URL.")

    # Only requests addressed to the expected host are accepted.
    allowed_hosts = _csv_environment(
        "MCP_ALLOWED_HOSTS",
        [public_host, "127.0.0.1:*", "localhost:*", "[::1]:*"],
    )
    allowed_origins = _csv_environment("MCP_ALLOWED_ORIGINS", [])

    # This is the remote FastMCP server that Fly runs over HTTP.
    return FastMCP(
        "World Cup Stats",
        **common_options,
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "8000")),
        stateless_http=True,
        json_response=True,
        token_verifier=StaticBearerTokenVerifier(token),
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(
                os.environ.get("MCP_ISSUER_URL", f"{public_base_url}/")
            ),
            resource_server_url=AnyHttpUrl(f"{public_base_url}/mcp"),
            required_scopes=["worldcup:read"],
        ),
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=allowed_hosts,
            allowed_origins=allowed_origins,
        ),
    )


# Build one server using whichever transport was selected above.
mcp = _create_server()


def _safe_query(operation: Callable[..., ResultT], *args: object) -> ResultT:
    """Return useful data errors without leaking an internal traceback."""
    try:
        return operation(*args)
    except ValueError as error:
        raise ToolError(str(error)) from None
    except Exception:
        logger.exception("World Cup data query failed")
        raise ToolError("The World Cup data query failed.") from None


# Fly calls this normal HTTP route to check the server and database.
@mcp.custom_route("/health", methods=["GET"], include_in_schema=False)
async def health_check(_: Request) -> JSONResponse:
    """Health endpoint used by the container platform."""
    try:
        database_ready = repository.health_check()
    except Exception:
        logger.exception("Database health check failed")
        return JSONResponse(
            {"status": "unhealthy", "database": "unavailable"},
            status_code=503,
        )
    return JSONResponse(
        {
            "status": "ok",
            "database": "ready" if database_ready else "unavailable",
            "transport": TRANSPORT,
        }
    )


# These are the only database operations an MCP client can discover and call.
# Tool 1: show which World Cup tournaments exist in the database.
@mcp.tool()
def list_tournaments(gender: Gender = "men") -> TournamentListResult:
    """List the World Cup tournaments available in the local database."""
    return _safe_query(repository.list_tournaments, gender)


# Tool 2: summarize one country's results across multiple tournaments.
@mcp.tool()
def get_team_history(
    team: Annotated[
        str,
        Field(
            min_length=2,
            max_length=80,
            description="Country name, such as Argentina, France, England, or Japan.",
        ),
    ],
    gender: Gender = "men",
    from_year: Annotated[int, Field(ge=1930, le=2022)] = 1930,
    to_year: Annotated[int, Field(ge=1930, le=2022)] = 2022,
) -> TeamHistoryResult:
    """Get a country's tournament-by-tournament record and aggregate World Cup totals."""
    return _safe_query(repository.get_team_history, team, gender, from_year, to_year)


# Tool 3: find and summarize matches played between two countries.
@mcp.tool()
def get_head_to_head(
    team_a: Annotated[
        str,
        Field(min_length=2, max_length=80, description="First country to compare."),
    ],
    team_b: Annotated[
        str,
        Field(min_length=2, max_length=80, description="Second country to compare."),
    ],
    gender: Gender = "men",
    from_year: Annotated[int, Field(ge=1930, le=2022)] = 1930,
    to_year: Annotated[int, Field(ge=1930, le=2022)] = 2022,
) -> HeadToHeadResult:
    """Find every World Cup meeting between two countries and aggregate the results."""
    return _safe_query(
        repository.get_head_to_head,
        team_a,
        team_b,
        gender,
        from_year,
        to_year,
    )


# Tool 4: summarize one player's appearances and goals.
@mcp.tool()
def get_player_record(
    player: Annotated[
        str,
        Field(
            min_length=2,
            max_length=100,
            description="Player name, such as Lionel Messi or Kylian Mbappé.",
        ),
    ],
    gender: Gender = "men",
    from_year: Annotated[int, Field(ge=1930, le=2022)] = 1930,
    to_year: Annotated[int, Field(ge=1930, le=2022)] = 2022,
) -> PlayerRecordResult:
    """Get a player's appearances, starts, goals, and knockout record by tournament."""
    return _safe_query(repository.get_player_record, player, gender, from_year, to_year)


# This function starts the server when the command-line program runs.
def main() -> None:
    """Run the configured local or remote transport."""
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    logger.info("Starting World Cup Stats MCP using %s", TRANSPORT)
    mcp.run(transport=TRANSPORT)

# Run main only when this file is launched directly.
if __name__ == "__main__":
    main()
