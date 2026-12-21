# openproject-ce-mcp over streamable HTTP (OPENPROJECT_MCP_TRANSPORT=http).
# Build from the repository root:  docker build -f docker/http/Dockerfile -t openproject-ce-mcp-http .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install . && useradd --system --uid 10001 --no-create-home mcp

USER mcp
ENV OPENPROJECT_MCP_TRANSPORT=http \
    OPENPROJECT_MCP_HOST=0.0.0.0 \
    OPENPROJECT_MCP_PORT=8000
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz').status == 200 else 1)"
CMD ["openproject-ce-mcp"]
