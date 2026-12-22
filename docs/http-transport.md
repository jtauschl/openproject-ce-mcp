# HTTP transport

By default the server speaks MCP over **stdio**: each MCP client starts its own
local process with one `OPENPROJECT_API_TOKEN`. The HTTP transport instead runs
**one shared server** (for example a container next to your OpenProject
installation) that many people reach over the network. **Each person signs in
with their own OpenProject API token**.

## How authentication works

1. Each user creates an API token in OpenProject: *My account → Access tokens →
   API*.
2. Their MCP client sends it on every request:
   `Authorization: Bearer <OpenProject API token>`.
3. The server checks the token with `GET /api/v3/users/me` before the request
   reaches MCP. A missing, malformed or rejected token gets `401` with a
   `WWW-Authenticate: Bearer` challenge. So does a token that resolves to the
   anonymous user.
4. Every tool call then talks to OpenProject **with that same token**, so
   OpenProject applies that user's own permissions. Each token gets its own
   client, with its own caches, so data read by one user is never served to
   another.

There is no shared identity. `OPENPROJECT_API_TOKEN` is ignored in HTTP mode, and
the server warns if it is set. A locked user or revoked token fails at
OpenProject immediately, and is refused by this server's authentication check
within `OPENPROJECT_MCP_TOKEN_CACHE_SECONDS`. Tokens are never logged. The server
keys them by their SHA-256 digest.

`OPENPROJECT_READ_PROJECTS`, `OPENPROJECT_WRITE_PROJECTS` and every
`OPENPROJECT_ENABLE_*` switch still apply, to every user alike. They can only
narrow what OpenProject allows a user, never widen it.

## HTTPS

The server itself speaks plain HTTP. **Terminate TLS at a reverse proxy**
(Caddy, Traefik, nginx) and never expose the server's port directly. A bearer
token sent over plain HTTP can be read by anyone on the path.

## Configuration

Set these alongside the usual `OPENPROJECT_*` variables (see
[Configuration](configuration.md)):

| Variable | Default | Meaning |
| --- | --- | --- |
| `OPENPROJECT_MCP_TRANSPORT` | `stdio` | `http` serves MCP over streamable HTTP |
| `OPENPROJECT_MCP_HOST` | `127.0.0.1` | Address to listen on (`0.0.0.0` in a container) |
| `OPENPROJECT_MCP_PORT` | `8000` | Port to listen on |
| `OPENPROJECT_MCP_PATH` | `/mcp` | Path of the MCP endpoint |
| `OPENPROJECT_MCP_ALLOWED_HOSTS` | *(empty)* | Comma-separated `Host` header values to accept (for example `mcp.example.com`); enables DNS-rebinding protection. On a loopback host the SDK already restricts to loopback names |
| `OPENPROJECT_MCP_TOKEN_CACHE_SECONDS` | `300` | How long a validated token is trusted before it is checked again |
| `OPENPROJECT_MCP_CLIENT_IDLE_SECONDS` | `1800` | A user's client is closed after this long without requests |
| `OPENPROJECT_MCP_MAX_CLIENTS` | `100` | Most users with an open client at once; the least recently used is closed first |
| `OPENPROJECT_MCP_FORWARDED_ALLOW_IPS` | *(empty)* | Proxy IPs whose `X-Forwarded-*` headers are trusted (uvicorn `forwarded_allow_ips`), for client IPs in logs |

`GET /healthz` answers `200` without authentication and without calling
OpenProject, for container health checks.

`OPENPROJECT_ATTACHMENT_ROOT` deserves care over HTTP. Every authenticated user
can then upload files from that directory **on the server's filesystem**. Leave
it unset unless that is intended.

## Docker

[`docker/http/`](../docker/http) contains a Dockerfile and a Compose file that
run the server with Caddy in front for HTTPS:

```bash
cp docker/http/.env.example docker/http/.env   # set MCP_DOMAIN and OPENPROJECT_BASE_URL
docker compose -f docker/http/compose.yml --env-file docker/http/.env up -d --build
```

The MCP container joins the OpenProject Compose network, so
`OPENPROJECT_BASE_URL` can point at the OpenProject container directly. If
OpenProject rejects that internal host name (it checks the `Host` header against
its configured host name), use OpenProject's public `https://` URL instead.

## Connecting clients

**Claude Code:**

```bash
claude mcp add --transport http openproject https://mcp.example.com/mcp \
  --header "Authorization: Bearer <your OpenProject API token>"
```

**Cursor / VS Code** (`mcp.json`):

```json
{
  "servers": {
    "openproject": {
      "type": "http",
      "url": "https://mcp.example.com/mcp",
      "headers": { "Authorization": "Bearer <your OpenProject API token>" }
    }
  }
}
```

Clients that only support OAuth for remote servers (such as claude.ai and
Claude Desktop connectors) cannot send a static bearer token. This transport
does not implement OAuth.

## Local smoke test

```bash
OPENPROJECT_BASE_URL=https://openproject.example.com \
OPENPROJECT_MCP_TRANSPORT=http openproject-ce-mcp

curl -i http://127.0.0.1:8000/healthz                       # 200
curl -i -X POST http://127.0.0.1:8000/mcp                   # 401
curl -i -X POST http://127.0.0.1:8000/mcp \
  -H "Authorization: Bearer $OPENPROJECT_API_TOKEN" \
  -H "Accept: application/json, text/event-stream" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"curl","version":"1"}}}'
```
