"""The context of a project leaves out a set that a list filtered by the same project refuses while a field is hidden.

`list_versions(project)` and `list_types(project)` are refused when an owner of their row is hidden, because the
server selects their records by facts the records do not show. `get_project_work_package_context(project)` reads the
same sets: the versions through the list, and the versions and the enabled types again as the allowed values of
the form schema entries. The context withholds each set under the same owners; everything else stays served.
"""

from __future__ import annotations

import dataclasses

import httpx
import pytest
from _client_test_helpers import make_settings

from openproject_ce_mcp.client import OpenProjectClient

HIERARCHY = (("project", "parent_id"), ("project", "parent_name"), ("project", "ancestors"))
VERSION_OWNERS = (
    ("version", "defining_project"),
    ("version", "sharing"),
    *HIERARCHY,
    ("project", "active"),
    ("project_work_package_context", "available_versions"),
)
VERSION_TYPED_KEYS = {"version", "targetVersions", "observedInVersions", "customField20", "customField21"}
KEPT_KEYS = {"status", "type", "customField10"}


def _entry(name: str, kind: str, allowed: list[dict[str, object]] | None = None) -> dict[str, object]:
    entry: dict[str, object] = {"name": name, "type": kind, "required": False, "writable": True, "hasDefault": False}
    if allowed is not None:
        entry["_embedded"] = {"allowedValues": allowed}
    return entry


_VERSION = {"id": 11, "name": "Q2", "_links": {"self": {"href": "/api/v3/versions/11", "title": "Q2"}}}
_TYPES = [{"id": 7, "name": "Feature"}, {"id": 8, "name": "Task"}]
_SCHEMA = {
    "status": _entry("Status", "Status", [{"id": 1, "name": "New"}]),
    "type": _entry("Type", "Type", _TYPES),
    "version": _entry("Version", "Version", [_VERSION]),
    "targetVersions": _entry("Target versions", "[]Version", [_VERSION]),
    "observedInVersions": _entry("Observed in", "[]Version", [_VERSION]),
    "customField20": _entry("Release", "Version", [_VERSION]),
    "customField21": _entry("Releases", "[]Version", [_VERSION]),
    "customField10": _entry("Story points", "Integer"),
}


def _client(requested: list[str], *, hidden: tuple[str, str] | None = None) -> OpenProjectClient:
    async def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        requested.append(path)
        if path in {"/api/v3/projects/demo", "/api/v3/projects/1"}:
            payload: dict[str, object] = {"_type": "Project", "id": 1, "name": "Demo", "identifier": "demo"}
        elif path == "/api/v3/projects/1/types":
            payload = {"_embedded": {"elements": _TYPES}}
        elif path in {"/api/v3/statuses", "/api/v3/priorities", "/api/v3/projects/1/categories"}:
            payload = {"_embedded": {"elements": []}}
        elif path == "/api/v3/projects/1/versions":
            payload = {"total": 1, "_embedded": {"elements": [_VERSION]}}
        elif path == "/api/v3/projects/1/work_packages/form":
            payload = {"_embedded": {"schema": _SCHEMA}}
        else:
            raise AssertionError(f"Unexpected request: {request.method} {request.url}")
        return httpx.Response(200, json=payload, request=request)

    settings = make_settings()
    if hidden is not None:
        settings = dataclasses.replace(settings, hidden_fields={hidden[0]: (hidden[1],)})
    return OpenProjectClient(settings, transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_nothing_is_withheld_while_no_owner_is_hidden() -> None:
    requested: list[str] = []
    client = _client(requested)

    result = await client.get_project_work_package_context(project="demo", type="Feature")

    assert [version.name for version in result.available_versions or []] == ["Q2"]
    assert result.available_versions_truncated is False
    assert {field.key for field in result.fields} == VERSION_TYPED_KEYS | KEPT_KEYS
    assert {field.key for field in result.custom_fields} == {"customField10", "customField20", "customField21"}
    assert "/api/v3/projects/1/versions" in requested
    await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(("entity", "field"), VERSION_OWNERS)
async def test_an_owner_of_the_versions_hidden_alone_withholds_every_carrier_of_them(entity: str, field: str) -> None:
    requested: list[str] = []
    client = _client(requested, hidden=(entity, field))

    result = await client.get_project_work_package_context(project="demo", type="Feature")

    assert result.available_versions is None
    assert result.available_versions_truncated is None
    assert {field.key for field in result.fields} == KEPT_KEYS
    assert {field.key for field in result.custom_fields} == {"customField10"}
    assert "/api/v3/projects/1/versions" not in requested
    assert result.available_types
    await client.aclose()


@pytest.mark.asyncio
async def test_the_status_of_a_version_hidden_withholds_only_the_form_entries_of_open_versions() -> None:
    requested: list[str] = []
    client = _client(requested, hidden=("version", "status"))

    result = await client.get_project_work_package_context(project="demo", type="Feature")

    assert [version.name for version in result.available_versions or []] == ["Q2"]
    assert {field.key for field in result.fields} == KEPT_KEYS
    assert {field.key for field in result.custom_fields} == {"customField10"}
    await client.aclose()


@pytest.mark.asyncio
async def test_the_versions_are_withheld_without_a_type_too() -> None:
    requested: list[str] = []
    client = _client(requested, hidden=("project", "active"))

    result = await client.get_project_work_package_context(project="demo")

    assert result.available_versions is None
    assert result.available_versions_truncated is None
    assert "/api/v3/projects/1/versions" not in requested
    await client.aclose()


@pytest.mark.asyncio
async def test_a_field_that_no_selection_of_the_versions_reads_withholds_nothing() -> None:
    requested: list[str] = []
    client = _client(requested, hidden=("project_work_package_context", "project_identifier"))

    result = await client.get_project_work_package_context(project="demo", type="Feature")

    assert [version.name for version in result.available_versions or []] == ["Q2"]
    assert {field.key for field in result.fields} == VERSION_TYPED_KEYS | KEPT_KEYS
    await client.aclose()


@pytest.mark.asyncio
async def test_the_enabled_types_hidden_drop_the_type_entry_of_the_form_and_keep_the_versions() -> None:
    requested: list[str] = []
    client = _client(requested, hidden=("project_work_package_context", "available_types"))

    result = await client.get_project_work_package_context(project="demo", type="Feature")

    assert "available_types" in result._hidden_keys  # type: ignore[attr-defined]
    assert {field.key for field in result.fields} == VERSION_TYPED_KEYS | {"status", "customField10"}
    assert [version.name for version in result.available_versions or []] == ["Q2"]
    await client.aclose()
