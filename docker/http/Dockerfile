# openproject-ce-mcp over streamable HTTP (OPENPROJECT_MCP_TRANSPORT=http).
# Build from the repository root:  docker build -f docker/http/Dockerfile -t openproject-ce-mcp-http .
#
# Dependencies come from uv.lock (`uv sync --frozen`), so the image runs exactly
# the versions the test suite ran against. A plain `pip install .` resolves the
# newest versions pyproject.toml allows instead.

FROM ghcr.io/astral-sh/uv:0.12.17 AS uv

FROM python:3.12-slim AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src
# Dependencies first, in their own layer, so a source change doesn't reinstall them.
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/app/.venv/bin:$PATH
COPY --from=build /app/.venv /app/.venv
RUN useradd --system --uid 10001 --no-create-home mcp

USER mcp
ENV OPENPROJECT_MCP_TRANSPORT=http \
    OPENPROJECT_MCP_HOST=0.0.0.0 \
    OPENPROJECT_MCP_PORT=8000
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz').status == 200 else 1)"
CMD ["openproject-ce-mcp"]
