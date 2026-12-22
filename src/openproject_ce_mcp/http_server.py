"""Streamable HTTP transport, authenticated by each caller's own OpenProject API token.

stdio stays the default transport. ``OPENPROJECT_MCP_TRANSPORT=http`` serves MCP over streamable
HTTP instead, for a deployment that several people reach over the network (for example a container
next to the OpenProject installation, behind a TLS-terminating reverse proxy).

Authentication: every HTTP request must carry ``Authorization: Bearer <token>``, where ``<token>`` is
the caller's own OpenProject API token (My account -> Access tokens). No shared
``OPENPROJECT_API_TOKEN`` is used. The token is checked against ``GET /api/v3/users/me`` before the
request reaches the MCP layer, and every tool call then talks to OpenProject with that same token,
so OpenProject applies that user's own permissions. A locked user or a revoked token stops working
at OpenProject at once, and here within ``OPENPROJECT_MCP_TOKEN_CACHE_SECONDS``.

Each token gets its own OpenProjectClient (its own caches, its own connection pool), so nothing one
user reads is ever served to another. Tokens are keyed by their SHA-256 digest; they are never logged.

TLS is deliberately not handled here: terminate HTTPS at a reverse proxy (Caddy, Traefik, nginx).
Bearer tokens must never travel over plain HTTP outside a trusted network.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import json
import logging
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from .app.errors import AuthenticationError, OpenProjectError
from .client import OpenProjectClient, fetch_token_owner, with_instance_page_limit
from .config import ConfigError, Settings

LOGGER = logging.getLogger(__name__)

TRANSPORT_ENV = "OPENPROJECT_MCP_TRANSPORT"
HEALTH_PATH = "/healthz"
_MAX_TOKEN_LENGTH = 1024
# Paths a client probes for OAuth discovery after a 401. They are let through unauthenticated so the
# client gets a plain 404 ("this server does not do OAuth") instead of another 401.
_UNAUTHENTICATED_PREFIXES = ("/.well-known/",)


@dataclass(frozen=True, slots=True)
class HttpSettings:
    host: str = "127.0.0.1"
    port: int = 8000
    path: str = "/mcp"
    allowed_hosts: tuple[str, ...] = ()
    max_clients: int = 100
    token_cache_seconds: int = 300
    client_idle_seconds: int = 1800
    forwarded_allow_ips: str = ""

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> HttpSettings:
        path = env.get("OPENPROJECT_MCP_PATH", "/mcp").strip() or "/mcp"
        if not path.startswith("/"):
            raise ConfigError("OPENPROJECT_MCP_PATH must start with '/'.")
        return cls(
            host=env.get("OPENPROJECT_MCP_HOST", "127.0.0.1").strip() or "127.0.0.1",
            port=_int(env, "OPENPROJECT_MCP_PORT", 8000, minimum=1, maximum=65535),
            path=path,
            allowed_hosts=tuple(
                h.strip() for h in env.get("OPENPROJECT_MCP_ALLOWED_HOSTS", "").split(",") if h.strip()
            ),
            max_clients=_int(env, "OPENPROJECT_MCP_MAX_CLIENTS", 100, minimum=1, maximum=100_000),
            token_cache_seconds=_int(env, "OPENPROJECT_MCP_TOKEN_CACHE_SECONDS", 300, minimum=0, maximum=86_400),
            client_idle_seconds=_int(env, "OPENPROJECT_MCP_CLIENT_IDLE_SECONDS", 1800, minimum=60, maximum=604_800),
            forwarded_allow_ips=env.get("OPENPROJECT_MCP_FORWARDED_ALLOW_IPS", "").strip(),
        )


def _int(env: Mapping[str, str], name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be an integer.") from None
    if not minimum <= value <= maximum:
        raise ConfigError(f"{name} must be between {minimum} and {maximum}.")
    return value


def selected_transport(env: Mapping[str, str]) -> str:
    """'stdio' (the default) or 'http'."""
    value = env.get(TRANSPORT_ENV, "").strip().lower()
    if value in ("", "stdio"):
        return "stdio"
    if value in ("http", "streamable-http"):
        return "http"
    raise ConfigError(f"{TRANSPORT_ENV} must be 'stdio' or 'http'.")


def bearer_token(authorization: str | None) -> str | None:
    """The token of an ``Authorization: Bearer <token>`` header value, or None if it carries none."""
    if not authorization:
        return None
    scheme, _, token = authorization.strip().partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token or len(token) > _MAX_TOKEN_LENGTH:
        return None
    if any(ch.isspace() or not ch.isprintable() for ch in token):
        return None
    return token


def token_key(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass(slots=True)
class _Entry:
    client: OpenProjectClient
    user_id: int
    validated_at: float
    last_used: float


TokenOwnerLookup = Callable[[Settings], Awaitable[dict[str, Any]]]
PageLimitProbe = Callable[[Settings], Awaitable[Settings]]
ClientFactory = Callable[[Settings], Awaitable[OpenProjectClient]]


async def _open_client(settings: Settings) -> OpenProjectClient:
    client = OpenProjectClient(settings)
    await client.initialize()
    return client


class TokenClientPool:
    """One authenticated OpenProjectClient per caller token, bounded and expiring.

    ``authenticate`` (awaited by the HTTP middleware before a request reaches MCP) validates a token
    and makes sure its client exists; ``client_for`` (called synchronously at the tool boundary) then
    only looks it up."""

    _NEGATIVE_CACHE_SECONDS = 30.0
    _NEGATIVE_CACHE_SIZE = 1024

    def __init__(
        self,
        settings: Settings,
        *,
        max_clients: int = 100,
        token_cache_seconds: float = 300.0,
        client_idle_seconds: float = 1800.0,
        clock: Callable[[], float] = time.monotonic,
        lookup_owner: TokenOwnerLookup = fetch_token_owner,
        probe_page_limit: PageLimitProbe = with_instance_page_limit,
        open_client: ClientFactory = _open_client,
    ) -> None:
        self._template = replace(settings, api_token="")
        self._page_limit_probed = False
        self._max_clients = max_clients
        self._token_cache_seconds = token_cache_seconds
        self._client_idle_seconds = client_idle_seconds
        self._clock = clock
        self._lookup_owner = lookup_owner
        self._probe_page_limit = probe_page_limit
        self._open_client = open_client
        self._entries: OrderedDict[str, _Entry] = OrderedDict()
        self._rejected: OrderedDict[str, float] = OrderedDict()
        self._pending: dict[str, asyncio.Task[OpenProjectClient]] = {}
        self._closing: set[asyncio.Task[None]] = set()
        # A request still in flight on an evicted client keeps it open this long.
        self._close_grace_seconds = settings.timeout * (settings.max_retries + 1) + 5.0

    @property
    def settings(self) -> Settings:
        """The token-less settings template (page sizes already capped once probed)."""
        return self._template

    def __len__(self) -> int:
        return len(self._entries)

    async def authenticate(self, token: str) -> OpenProjectClient:
        key = token_key(token)
        now = self._clock()
        rejected_at = self._rejected.get(key)
        if rejected_at is not None and now - rejected_at < self._NEGATIVE_CACHE_SECONDS:
            raise AuthenticationError("The API token was rejected by OpenProject.")
        entry = self._entries.get(key)
        if entry is not None and now - entry.validated_at < self._token_cache_seconds:
            entry.last_used = now
            self._entries.move_to_end(key)
            return entry.client
        # One validation per token at a time: concurrent first requests share it.
        task = self._pending.get(key)
        if task is None:
            task = asyncio.ensure_future(self._validate(key, token))
            self._pending[key] = task
            task.add_done_callback(functools.partial(self._forget_pending, key))
        return await asyncio.shield(task)

    def _forget_pending(self, key: str, _task: asyncio.Future[OpenProjectClient]) -> None:
        self._pending.pop(key, None)

    def client_for(self, token: str) -> OpenProjectClient:
        entry = self._entries.get(token_key(token))
        if entry is None:
            raise AuthenticationError("The API token is not authenticated for this server; send the request again.")
        entry.last_used = self._clock()
        return entry.client

    async def _validate(self, key: str, token: str) -> OpenProjectClient:
        try:
            payload = await self._lookup_owner(replace(self._template, api_token=token))
        except AuthenticationError:
            self._reject(key)
            raise
        user_id = int(payload["id"])
        now = self._clock()
        entry = self._entries.get(key)
        if entry is not None and entry.user_id == user_id:
            entry.validated_at = now
            entry.last_used = now
            self._entries.move_to_end(key)
            return entry.client
        if entry is not None:  # Same token, different owner: never reuse the old client's caches.
            self._drop(key)
        if not self._page_limit_probed:
            probed = await self._probe_page_limit(replace(self._template, api_token=token))
            self._template = replace(probed, api_token="")
            self._page_limit_probed = True
        client = await self._open_client(replace(self._template, api_token=token))
        self._entries[key] = _Entry(client=client, user_id=user_id, validated_at=now, last_used=now)
        LOGGER.info("Authenticated OpenProject user id %d for the HTTP transport.", user_id)
        self._evict(now, keep=key)
        return client

    def _reject(self, key: str) -> None:
        self._drop(key)
        self._rejected[key] = self._clock()
        self._rejected.move_to_end(key)
        while len(self._rejected) > self._NEGATIVE_CACHE_SIZE:
            self._rejected.popitem(last=False)

    def _evict(self, now: float, *, keep: str) -> None:
        for key in [k for k, e in self._entries.items() if k != keep and now - e.last_used > self._client_idle_seconds]:
            self._drop(key)
        while len(self._entries) > self._max_clients:
            oldest = next(k for k in self._entries if k != keep)
            self._drop(oldest)

    def _drop(self, key: str) -> None:
        entry = self._entries.pop(key, None)
        if entry is None:
            return
        task = asyncio.ensure_future(self._close_later(entry.client))
        self._closing.add(task)
        task.add_done_callback(self._closing.discard)

    async def _close_later(self, client: OpenProjectClient) -> None:
        await asyncio.sleep(self._close_grace_seconds)
        await client.aclose()

    async def aclose(self) -> None:
        for task in list(self._closing):
            task.cancel()
        entries, self._entries = list(self._entries.values()), OrderedDict()
        for entry in entries:
            await entry.client.aclose()


Scope = dict[str, Any]
Receive = Callable[[], Awaitable[dict[str, Any]]]
Send = Callable[[dict[str, Any]], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


class BearerAuthMiddleware:
    """Rejects every HTTP request without a valid OpenProject API token as its bearer token.

    Exceptions: ``GET /healthz`` (liveness, no OpenProject call) and ``/.well-known/*`` (OAuth
    discovery probes, answered by the app with 404). Non-HTTP scopes (lifespan) pass through."""

    def __init__(self, app: ASGIApp, pool: TokenClientPool) -> None:
        self._app = app
        self._pool = pool

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        path = scope.get("path", "")
        if path == HEALTH_PATH and scope.get("method") in ("GET", "HEAD"):
            await _send_json(send, 200, {"status": "ok"})
            return
        if path.startswith(_UNAUTHENTICATED_PREFIXES):
            await self._app(scope, receive, send)
            return
        token = bearer_token(_header(scope, b"authorization"))
        if token is None:
            await _send_unauthorized(
                send, "invalid_request", "Send your OpenProject API token as 'Authorization: Bearer <token>'."
            )
            return
        try:
            await self._pool.authenticate(token)
        except AuthenticationError:
            await _send_unauthorized(send, "invalid_token", "OpenProject rejected the API token.")
            return
        except OpenProjectError as exc:
            # Only the OpenProjectError text is logged, never the caller's credentials.
            LOGGER.warning("OpenProject could not be reached to authenticate a request: %s", exc)
            await _send_json(
                send,
                502,
                {
                    "error": "upstream_error",
                    "error_description": "OpenProject could not be reached to validate the token.",
                },
            )
            return
        await self._app(scope, receive, send)


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope.get("headers", ()):
        if key.lower() == name:
            return value.decode("latin-1")
    return None


async def _send_unauthorized(send: Send, error: str, description: str) -> None:
    challenge = f'Bearer realm="openproject-ce-mcp", error="{error}"'
    await _send_json(
        send,
        401,
        {"error": error, "error_description": description},
        extra_headers=[(b"www-authenticate", challenge.encode())],
    )


async def _send_json(
    send: Send, status: int, body: dict[str, Any], *, extra_headers: list[tuple[bytes, bytes]] | None = None
) -> None:
    data = json.dumps(body).encode()
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(data)).encode()),
        (b"cache-control", b"no-store"),
    ]
    await send({"type": "http.response.start", "status": status, "headers": headers + (extra_headers or [])})
    await send({"type": "http.response.body", "body": data})


async def serve_http(mcp: Any, pool: TokenClientPool, http: HttpSettings, *, log_level: str) -> None:
    """Serve `mcp` (a StrictMCPServer) over streamable HTTP until the process is stopped."""
    import uvicorn
    from mcp.server.transport_security import TransportSecuritySettings

    security = (
        TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=list(http.allowed_hosts),
            allowed_origins=[f"{scheme}://{h}" for h in http.allowed_hosts for scheme in ("https", "http")],
        )
        if http.allowed_hosts
        else None
    )
    app = BearerAuthMiddleware(
        mcp.streamable_http_app(streamable_http_path=http.path, transport_security=security, host=http.host), pool
    )
    config_kwargs: dict[str, Any] = {"host": http.host, "port": http.port, "log_level": log_level.lower()}
    if http.forwarded_allow_ips:
        config_kwargs |= {"proxy_headers": True, "forwarded_allow_ips": http.forwarded_allow_ips}
    else:
        config_kwargs["proxy_headers"] = False
    server = uvicorn.Server(uvicorn.Config(app, **config_kwargs))
    LOGGER.info("Serving MCP over HTTP at http://%s:%d%s", http.host, http.port, http.path)
    try:
        await server.serve()
    finally:
        await pool.aclose()
