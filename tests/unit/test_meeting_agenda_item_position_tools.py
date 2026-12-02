"""`position` of the agenda item and section tools, over the registered tools and the real HTTP adapters.

A recording transport answers like OpenProject (the item echoes the position it is sent), so the tests read what
reaches the wire and what the caller gets back.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from openproject_ce_mcp.client import OpenProjectClient
from openproject_ce_mcp.config import Settings
from openproject_ce_mcp.server import create_app


@dataclass
class _FakeAppContext:
    client: OpenProjectClient


class _FakeContext:
    def __init__(self, client: OpenProjectClient) -> None:
        self.request_context = SimpleNamespace(lifespan_context=_FakeAppContext(client=client))


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "base_url": "https://op.example.com",
        "api_token": SecretStr("token"),
        "timeout": 12,
        "verify_ssl": True,
        "default_page_size": 20,
        "max_page_size": 50,
        "max_results": 100,
        "log_level": "WARNING",
        "read_projects": ("*",),
        "write_projects": ("*",),
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def _item(position: int, *, item_id: int = 21) -> dict:
    return {
        "id": item_id,
        "title": "Item",
        "notes": None,
        "position": position,
        "durationInMinutes": None,
        "itemType": "simple",
        "lockVersion": 0,
        "_links": {"meeting": {"href": "/api/v3/meetings/12"}, "section": {"href": "/api/v3/meeting_sections/4"}},
        "_embedded": {"outcomes": []},
    }


def _meeting() -> dict:
    return {
        "id": 12,
        "title": "Planning",
        "lockVersion": 0,
        "state": "open",
        "template": False,
        "_links": {"project": {"href": "/api/v3/projects/6", "title": "Demo"}},
        "_embedded": {"participants": []},
    }


def _section(position: int) -> dict:
    return {
        "id": 41,
        "title": "Backlog",
        "position": position,
        "backlog": False,
        "_links": {"meeting": {"href": "/api/v3/meetings/12"}},
    }


class _Server:
    def __init__(self) -> None:
        self.log: list[tuple[str, str, dict | None]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.log.append((request.method, request.url.path, body))
        path = request.url.path
        if (request.method, path) == ("GET", "/api/v3/meetings/12"):
            return httpx.Response(200, json=_meeting(), request=request)
        if (request.method, path) == ("GET", "/api/v3/meeting_agenda_items/21"):
            return httpx.Response(200, json=_item(2), request=request)
        if (request.method, path) == ("POST", "/api/v3/meeting_agenda_items"):
            return httpx.Response(201, json=_item(body.get("position", 7)), request=request)
        if (request.method, path) == ("PATCH", "/api/v3/meeting_agenda_items/21"):
            return httpx.Response(200, json=_item(body.get("position", 2)), request=request)
        if (request.method, path) == ("POST", "/api/v3/meeting_sections"):
            return httpx.Response(201, json=_section(body.get("position", 1)), request=request)
        if (request.method, path) == ("GET", "/api/v3/meeting_sections/41"):
            return httpx.Response(200, json=_section(3), request=request)
        if (request.method, path) == ("PATCH", "/api/v3/meeting_sections/41"):
            return httpx.Response(200, json=_section(body.get("position", 3)), request=request)
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    def writes(self) -> list[tuple[str, str, dict | None]]:
        return [entry for entry in self.log if entry[0] in ("POST", "PATCH")]


async def _call(tool: str, **kwargs):
    settings = _settings()
    server = _Server()
    client = OpenProjectClient(settings, transport=httpx.MockTransport(server))
    fn = {t.name: t for t in create_app(settings)._tool_manager.list_tools()}[tool].fn
    try:
        return json.loads(await fn(_FakeContext(client), **kwargs)), server
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_create_agenda_item_sends_the_position_and_returns_the_stored_one() -> None:
    result, server = await _call(
        "create_meeting_agenda_item", meeting_id=12, title="Item", meeting_section_id=4, position=3, confirm=True
    )

    assert server.writes() == [
        (
            "POST",
            "/api/v3/meeting_agenda_items",
            {
                "title": "Item",
                "position": 3,
                "_links": {
                    "meeting": {"href": "/api/v3/meetings/12"},
                    "section": {"href": "/api/v3/meeting_sections/4"},
                },
            },
        )
    ]
    assert result["position"] == 3


@pytest.mark.asyncio
async def test_create_agenda_item_without_position_sends_none_and_reports_the_server_one() -> None:
    result, server = await _call("create_meeting_agenda_item", meeting_id=12, title="Item", confirm=True)

    assert "position" not in server.writes()[0][2]
    assert result["position"] == 7


@pytest.mark.asyncio
async def test_update_agenda_item_moves_by_position_alone() -> None:
    result, server = await _call("update_meeting_agenda_item", agenda_item_id=21, position=5, confirm=True)

    assert server.writes() == [("PATCH", "/api/v3/meeting_agenda_items/21", {"position": 5})]
    assert result["position"] == 5


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["create_meeting_agenda_item", "update_meeting_agenda_item"])
@pytest.mark.parametrize("position", [0, -1, True, "2"])
async def test_an_agenda_item_position_below_one_or_not_an_integer_is_refused_before_any_request(
    tool, position
) -> None:
    kwargs = {"meeting_id": 12, "title": "Item"} if tool.startswith("create") else {"agenda_item_id": 21}

    with pytest.raises(ValueError, match="position"):
        await _call(tool, position=position, **kwargs)


@pytest.mark.asyncio
async def test_the_refusal_sends_nothing() -> None:
    settings = _settings()
    server = _Server()
    client = OpenProjectClient(settings, transport=httpx.MockTransport(server))
    fn = {t.name: t for t in create_app(settings)._tool_manager.list_tools()}["create_meeting_agenda_item"].fn

    with pytest.raises(ValueError):
        await fn(_FakeContext(client), meeting_id=12, title="Item", position=0, confirm=True)

    assert server.log == []
    await client.aclose()


@pytest.mark.asyncio
async def test_the_section_tools_pass_a_position_of_zero_to_the_server() -> None:
    created, create_server = await _call("create_meeting_section", meeting_id=12, title="S", position=0, confirm=True)
    updated, update_server = await _call("update_meeting_section", section_id=41, position=0, confirm=True)

    assert create_server.writes()[0][2]["position"] == 0
    assert update_server.writes()[0][2] == {"position": 0}
    assert created["state"] == "confirmed" and updated["state"] == "confirmed"
