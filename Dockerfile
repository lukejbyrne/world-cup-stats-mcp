# syntax=docker/dockerfile:1

# Pin the package manager used to install the Python dependencies.
FROM ghcr.io/astral-sh/uv:0.10.2 AS uv

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:$PATH" \
    MCP_TRANSPORT="streamable-http" \
    PORT="8000"

WORKDIR /app

COPY --from=uv /uv /usr/local/bin/uv

# Install locked dependencies before copying the code so Docker can cache them.
COPY pyproject.toml uv.lock README.md ./

RUN uv sync --frozen --no-dev --no-editable --no-install-project

# Package the server code and its read-only database snapshot.
COPY src ./src
COPY data ./data

RUN uv sync --frozen --no-dev --no-editable \
    && groupadd --system app \
    && useradd --system --gid app --home-dir /app app \
    && chown -R app:app /app

# The server does not need root access inside the container.
USER app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/health', timeout=3).read()"]

CMD ["world-cup-stats-mcp"]
