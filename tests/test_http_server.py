"""HTTP transport: bearer-token authentication and per-caller OpenProject clients."""

from __future__ import annotations

import base64
import json
from typing import Any

import httpx
import pytest

from openproject_ce_mcp.app.errors import AuthenticationError, TransportError
from openproject_ce_mcp.client import OpenProjectClient, fetch_token_owner
from openproject_ce_mcp.config import ConfigError, Settings
from openproject_ce_mcp.http_server import (
    BearerAuthMiddleware,
    HttpSettings,
    TokenClientPool,
    bearer_token,
    selected_transport,
    token_key,
)
from openproject_ce_mcp.server import create_app

BASE_ENV = {"OPENPROJECT_BASE_URL": "https://op.example.com"}


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "base_url": "https://op.example.com",
        "api_token": "",
        "timeout": 5,
        "verify_ssl": True,
        "default_page_size": 20,
        "max_page_size": 50,
        "max_results": 100,
        "log_level": "WARNING",
        "read_projects": ("*",),
        "write_projects": ("*",),
        "max_retries": 0,
    }
    values.update(overrides)
    return Settings(**values)


def _token_of(request: httpx.Request) -> str:
    scheme, _, encoded = request.headers["authorization"].partition(" ")
    assert scheme == "Basic"
    user, _, token = base64.b64decode(encoded).decode().partition(":")
    assert user == "apikey"
    return token


# ── configuration ──────────────────────────────────────────────────────────────


def test_transport_defaults_to_stdio() -> None:
    assert selected_transport({}) == "stdio"
    assert selected_transport({"OPENPROJECT_MCP_TRANSPORT": "HTTP"}) == "http"
    assert selected_transport({"OPENPROJECT_MCP_TRANSPORT": "streamable-http"}) == "http"
    with pytest.raises(ConfigError):
        selected_transport({"OPENPROJECT_MCP_TRANSPORT": "sse"})


def test_http_mode_does_not_require_a_shared_token() -> None:
    with pytest.raises(ConfigError):
        Settings.from_env(BASE_ENV)
    assert Settings.from_env(BASE_ENV, require_api_token=False).api_token == ""


def test_http_settings_parse_and_validate() -> None:
    http = HttpSettings.from_env(
        {
            "OPENPROJECT_MCP_HOST": "0.0.0.0",
            "OPENPROJECT_MCP_PORT": "9000",
            "OPENPROJECT_MCP_ALLOWED_HOSTS": "a.example, b.example",
        }
    )
    assert (http.host, http.port, http.path, http.allowed_hosts) == (
        "0.0.0.0",
        9000,
        "/mcp",
        ("a.example", "b.example"),
    )
    with pytest.raises(ConfigError):
        HttpSettings.from_env({"OPENPROJECT_MCP_PORT": "0"})
    with pytest.raises(ConfigError):
        HttpSettings.from_env({"OPENPROJECT_MCP_PATH": "mcp"})


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("Bearer abc123", "abc123"),
        ("bearer   abc123  ", "abc123"),
        (None, None),
        ("", None),
        ("Bearer", None),
        ("Bearer ", None),
        ("Basic abc123", None),
        ("Bearer two words", None),
        ("Bearer " + "x" * 2000, None),
    ],
)
def test_bearer_token_parsing(header: str | None, expected: str | None) -> None:
    assert bearer_token(header) == expected


# ── token owner lookup ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "payload",
    [
        {"_type": "User", "id": 3, "login": ""},  # anonymous user
        {"_type": "User", "login": "x"},
        {"_type": "Error"},
    ],
)
async def test_token_owner_lookup_rejects_non_users(payload: dict[str, Any]) -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json=payload, request=r))
    with pytest.raises(AuthenticationError):
        await fetch_token_owner(_settings(api_token="t"), transport=transport)


async def test_token_owner_lookup_maps_401_and_sends_the_token() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_token_of(request))
        return httpx.Response(401, json={"_type": "Error", "message": "nope"}, request=request)

    with pytest.raises(AuthenticationError):
        await fetch_token_owner(_settings(api_token="secret-1"), transport=httpx.MockTransport(handler))
    assert seen == ["secret-1"]


# ── pool ───────────────────────────────────────────────────────────────────────


class _FakeClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _pool(owners: dict[str, int], clock: _Clock | None = None, **kwargs: Any) -> tuple[TokenClientPool, list[str]]:
    lookups: list[str] = []

    async def lookup(settings: Settings) -> dict[str, Any]:
        lookups.append(settings.api_token)
        if settings.api_token not in owners:
            raise AuthenticationError("bad")
        return {"_type": "User", "id": owners[settings.api_token], "login": "u"}

    async def probe(settings: Settings) -> Settings:
        return settings

    async def open_client(settings: Settings) -> Any:
        return _FakeClient(settings)

    pool = TokenClientPool(
        _settings(),
        clock=clock or _Clock(),
        lookup_owner=lookup,
        probe_page_limit=probe,
        open_client=open_client,
        **kwargs,
    )
    pool._close_grace_seconds = 0
    return pool, lookups


async def test_pool_gives_each_token_its_own_client() -> None:
    pool, _ = _pool({"t1": 1, "t2": 2})
    c1 = await pool.authenticate("t1")
    c2 = await pool.authenticate("t2")
    assert c1 is not c2
    assert (c1.settings.api_token, c2.settings.api_token) == ("t1", "t2")
    assert pool.client_for("t1") is c1
    assert pool.settings.api_token == ""


async def test_pool_caches_validation_then_revalidates() -> None:
    clock = _Clock()
    pool, lookups = _pool({"t1": 1}, clock, token_cache_seconds=60)
    first = await pool.authenticate("t1")
    assert await pool.authenticate("t1") is first
    assert lookups == ["t1"]
    clock.now += 61
    assert await pool.authenticate("t1") is first  # same owner: client kept
    assert lookups == ["t1", "t1"]


async def test_pool_rejects_unknown_tokens_and_caches_the_rejection() -> None:
    pool, lookups = _pool({})
    for _ in range(3):
        with pytest.raises(AuthenticationError):
            await pool.authenticate("bad")
    assert lookups == ["bad"]
    with pytest.raises(AuthenticationError):
        pool.client_for("bad")


async def test_pool_drops_client_of_a_revoked_token() -> None:
    clock = _Clock()
    owners = {"t1": 1}
    pool, _ = _pool(owners, clock, token_cache_seconds=10)
    client = await pool.authenticate("t1")
    del owners["t1"]
    clock.now += 11
    with pytest.raises(AuthenticationError):
        await pool.authenticate("t1")
    with pytest.raises(AuthenticationError):
        pool.client_for("t1")
    await pool.aclose()
    for task in list(pool._closing):
        await task
    assert client.closed


async def test_pool_is_bounded() -> None:
    pool, _ = _pool({f"t{i}": i for i in range(5)}, max_clients=2)
    for i in range(5):
        await pool.authenticate(f"t{i}")
    assert len(pool) == 2
    assert pool.client_for("t4") and pool.client_for("t3")
    with pytest.raises(AuthenticationError):
        pool.client_for("t0")


async def test_pool_keys_are_digests_not_tokens() -> None:
    pool, _ = _pool({"t1": 1})
    await pool.authenticate("t1")
    assert list(pool._entries) == [token_key("t1")]
    assert "t1" not in list(pool._entries)


async def test_pool_propagates_transport_errors_without_caching_rejection() -> None:
    calls = 0

    async def lookup(settings: Settings) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        raise TransportError("down")

    pool = TokenClientPool(_settings(), lookup_owner=lookup)
    for _ in range(2):
        with pytest.raises(TransportError):
            await pool.authenticate("t1")
    assert calls == 2


# ── middleware ─────────────────────────────────────────────────────────────────


async def _inner_app(scope: dict, receive: Any, send: Any) -> None:
    await send({"type": "http.response.start", "status": 204, "headers": []})
    await send({"type": "http.response.body", "body": b""})


async def _call(
    app: Any, path: str = "/mcp", headers: dict[str, str] | None = None, method: str = "POST"
) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as http:
        return await http.request(method, path, headers=headers or {})


async def test_middleware_requires_a_bearer_token() -> None:
    pool, lookups = _pool({"good": 1})
    app = BearerAuthMiddleware(_inner_app, pool)

    missing = await _call(app)
    assert missing.status_code == 401
    assert missing.headers["www-authenticate"].startswith("Bearer ")
    assert lookups == []

    bad = await _call(app, headers={"Authorization": "Bearer nope"})
    assert bad.status_code == 401
    assert "invalid_token" in bad.headers["www-authenticate"]

    basic = await _call(app, headers={"Authorization": "Basic Z29vZA=="})
    assert basic.status_code == 401

    good = await _call(app, headers={"Authorization": "Bearer good"})
    assert good.status_code == 204


async def test_middleware_health_and_discovery_paths_skip_auth() -> None:
    pool, lookups = _pool({})
    app = BearerAuthMiddleware(_inner_app, pool)
    health = await _call(app, "/healthz", method="GET")
    assert health.status_code == 200 and health.json() == {"status": "ok"}
    assert (await _call(app, "/.well-known/oauth-protected-resource", method="GET")).status_code == 204
    assert (await _call(app, "/healthz", method="POST")).status_code == 401
    assert lookups == []


async def test_middleware_reports_upstream_failure_as_502() -> None:
    async def lookup(settings: Settings) -> dict[str, Any]:
        raise TransportError("down")

    app = BearerAuthMiddleware(_inner_app, TokenClientPool(_settings(), lookup_owner=lookup))
    assert (await _call(app, headers={"Authorization": "Bearer t"})).status_code == 502


async def test_upstream_failure_is_logged_without_the_callers_token(caplog: pytest.LogCaptureFixture) -> None:
    secret = "op-token-must-not-be-logged"

    async def lookup(settings: Settings) -> dict[str, Any]:
        raise TransportError("down")

    app = BearerAuthMiddleware(_inner_app, TokenClientPool(_settings(), lookup_owner=lookup))
    with caplog.at_level("WARNING"):
        assert (await _call(app, headers={"Authorization": f"Bearer {secret}"})).status_code == 502
    assert "down" in caplog.text
    assert secret not in caplog.text


# ── end to end: each caller's token reaches OpenProject ────────────────────────


def _openproject(seen: list[tuple[str, str]]) -> httpx.MockTransport:
    users = {"alice-token": (1, "alice"), "bob-token": (2, "bob")}

    def handler(request: httpx.Request) -> httpx.Response:
        token = _token_of(request)
        seen.append((request.url.path, token))
        if token not in users:
            return httpx.Response(401, json={"_type": "Error", "message": "bad"}, request=request)
        user_id, login = users[token]
        if request.url.path == "/api/v3/users/me":
            return httpx.Response(
                200, json={"_type": "User", "id": user_id, "login": login, "name": login.title()}, request=request
            )
        if request.url.path == "/api/v3/projects":
            return httpx.Response(
                200, json={"_embedded": {"elements": []}, "total": 0, "pageSize": 50}, request=request
            )
        return httpx.Response(404, json={"_type": "Error", "message": "nf"}, request=request)

    return httpx.MockTransport(handler)


def _sse_json(response: httpx.Response) -> dict[str, Any]:
    if response.headers.get("content-type", "").startswith("application/json"):
        return response.json()
    data = [line[5:].strip() for line in response.text.splitlines() if line.startswith("data:")]
    return json.loads(data[-1])


async def test_end_to_end_each_caller_acts_as_themselves() -> None:
    seen: list[tuple[str, str]] = []
    transport = _openproject(seen)

    async def lookup(settings: Settings) -> dict[str, Any]:
        return await fetch_token_owner(settings, transport=transport)

    async def probe(settings: Settings) -> Settings:
        return settings

    async def open_client(settings: Settings) -> OpenProjectClient:
        client = OpenProjectClient(settings, transport=transport)
        await client.initialize()
        return client

    settings = _settings(enable_membership_read=True)
    pool = TokenClientPool(settings, lookup_owner=lookup, probe_page_limit=probe, open_client=open_client)
    mcp = create_app(settings, token_pool=pool)
    starlette_app = mcp.streamable_http_app(streamable_http_path="/mcp")
    app = BearerAuthMiddleware(starlette_app, pool)

    accept = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}

    async def who_am_i(http: httpx.AsyncClient, token: str) -> dict[str, Any]:
        auth = {"Authorization": f"Bearer {token}", **accept}
        init = await http.post(
            "/mcp",
            headers=auth,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "t", "version": "1"},
                },
            },
        )
        assert init.status_code == 200, init.text
        session = init.headers.get("mcp-session-id")
        if session:
            auth["mcp-session-id"] = session
        protocol = _sse_json(init)["result"]["protocolVersion"]
        auth["mcp-protocol-version"] = protocol
        await http.post("/mcp", headers=auth, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
        call = await http.post(
            "/mcp",
            headers=auth,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "get_current_user", "arguments": {}},
            },
        )
        assert call.status_code == 200, call.text
        result = _sse_json(call)["result"]
        assert not result.get("isError"), result
        return result.get("structuredContent") or json.loads(result["content"][0]["text"])

    async with starlette_app.router.lifespan_context(starlette_app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000") as http:
            unauthenticated = await http.post(
                "/mcp", headers=accept, json={"jsonrpc": "2.0", "id": 1, "method": "ping"}
            )
            assert unauthenticated.status_code == 401

            alice = await who_am_i(http, "alice-token")
            bob = await who_am_i(http, "bob-token")

    assert alice["login"] == "alice"
    assert bob["login"] == "bob"
    # Every OpenProject request carried exactly the token of the caller it served.
    assert {token for _, token in seen} == {"alice-token", "bob-token"}
    await pool.aclose()
