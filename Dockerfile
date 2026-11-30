# syntax=docker/dockerfile:1

# dspace-mcp-write — DSpace 7+ MCP server (stdio / SSE / streamable-http).
#
# Default: stdio (for `docker run -i` desktop-style MCP clients).
# For a sidecar in an existing compose stack (e.g. LibreChat) set:
#   DSPACE_TRANSPORT=streamable-http (or sse), DSPACE_HOST=0.0.0.0, DSPACE_PORT
# and give the container a name reachable from the stack's network.

FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

# Bytecode compilation trades a slightly slower build for a faster startup —
# worth it for a long-lived server process.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

# Install dependencies first (cached unless the lock file changes), then the
# project itself. `--frozen` guarantees the lock file is authoritative.
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

ENV PATH="/app/.venv/bin:${PATH}"

# Non-root runtime; the token file path (DSPACE_API_TOKEN_FILE), if used, must
# be readable by this user (gid 0 keeps most volume-mount setups happy).
RUN useradd --system --home-dir /app --shell /usr/sbin/nologin dspace \
    && chown -R dspace:0 /app
USER dspace

EXPOSE 8000

# TCP-level liveness check; no curl/wget needed in the image.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["CMD-SHELL", "python -c \"import os, socket; socket.create_connection(('127.0.0.1', int(os.environ.get('DSPACE_PORT', '8000'))), timeout=2).close()\""]

# stdio by default; compose/Kubernetes override via env or explicit args.
CMD ["dspace-mcp-write"]
