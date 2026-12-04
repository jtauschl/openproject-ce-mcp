"""The two context tools list a custom field definition (and the definition of its comment) only when the settings
that hide the field's value would let it be read: one decision for `ProjectAdminContext.fields`,
`ProjectWorkPackageContext.fields` and `ProjectWorkPackageContext.custom_fields`."""

from __future__ import annotations

import dataclasses
from typing import Any

import httpx
import pytest
from _client_test_helpers import _base_settings

from openproject_ce_mcp.client import OpenProjectClient


def _field(name: str | None, *, writable: bool = True) -> dict[str, Any]:
    entry: dict[str, Any] = {"type": "String", "required": False, "writable": writable}
    if name is not None:
        entry["name"] = name
    return entry


SCHEMA: dict[str, Any] = {
    "id": {"name": "Id", "type": "Integer", "required": False, "writable": False},
    "subject": {"name": "Subject", "type": "String", "required": True, "writable": True},
    "customField12": _field("Alpha"),
    "customComment12": _field("Alpha comment"),
    "customField13": _field("Beta"),
    "customComment13": _field("Beta comment"),
    "customField14": _field("Delta", writable=False),
    "customComment14": _field("Delta comment"),
    "customField15": _field(None),
    "customComment15": _field("Epsilon comment"),
    "customComment16": _field("Zeta comment"),
    "customField20": _field("Secret  Budget"),
    "customComment20": _field("Secret  Budget comment"),
    "customField21": _field(" Padded "),
    "customComment21": _field(" Padded  comment "),
    "customField012": _field("Gamma"),
    "CUSTOMFIELD17": _field("Eta"),
    "customfield17": _field("Theta"),
    " customComment17": _field("Iota comment"),
}


def _handler(entity: str):
    async def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path in {"/api/v3/projects/demo", "/api/v3/projects/1"}:
            return httpx.Response(
                200,
                json={"_type": "Project", "id": 1, "name": "Demo", "identifier": "demo", "_links": {}},
                request=request,
            )
        if path == "/api/v3/projects/1/form" and entity == "project":
            return httpx.Response(200, json={"_embedded": {"schema": SCHEMA}}, request=request)
        if path == "/api/v3/projects/1/work_packages/form" and entity == "work_package":
            return httpx.Response(200, json={"_embedded": {"schema": SCHEMA}}, request=request)
        if path == "/api/v3/projects/1/types":
            return httpx.Response(200, json={"_embedded": {"elements": [{"id": 7, "name": "Task"}]}}, request=request)
        if path == "/api/v3/projects/1/versions":
            return httpx.Response(200, json={"total": 0, "_embedded": {"elements": []}}, request=request)
        if path in {"/api/v3/statuses", "/api/v3/priorities", "/api/v3/projects/1/categories"}:
            return httpx.Response(200, json={"_embedded": {"elements": []}}, request=request)
        if path == "/api/v3/projects/available_parent_projects":
            return httpx.Response(200, json={"total": 0, "_embedded": {"elements": []}}, request=request)
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    return handler


async def _listed(tool: str, **settings: Any) -> dict[str, set[str]]:
    entity = "project" if tool == "admin" else "work_package"
    configured = dataclasses.replace(_base_settings(), **settings)
    client = OpenProjectClient(configured, transport=httpx.MockTransport(_handler(entity)))
    try:
        if tool == "admin":
            admin = await client.project_admin.get_admin_context("demo")
            return {"fields": {field.key for field in admin.fields}}
        context = await client.get_project_work_package_context(project="demo", type="Task")
        return {
            "fields": {field.key for field in context.fields},
            "custom_fields": {field.key for field in context.custom_fields},
        }
    finally:
        await client.aclose()


def _custom(listed: dict[str, set[str]]) -> dict[str, set[str]]:
    return {name: {key for key in keys if key.strip().casefold().startswith("custom")} for name, keys in listed.items()}


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["admin", "work_package"])
async def test_without_a_hide_setting_every_valid_definition_is_listed_and_a_malformed_key_never(tool: str) -> None:
    listed = _custom(await _listed(tool))

    assert listed["fields"] == {"customField12", "customComment12", "customField13", "customComment13"} | {
        "customComment14",
        "customField15",
        "customComment15",
        "customComment16",
        "customField20",
        "customComment20",
        "customField21",
        "customComment21",
    }
    assert not {"customField012", "CUSTOMFIELD17", "customfield17", " customComment17"} & listed["fields"]
    if tool == "work_package":
        assert listed["custom_fields"] == {
            "customField12",
            "customField13",
            "customField15",
            "customField20",
            "customField21",
        }


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["admin", "work_package"])
@pytest.mark.parametrize(
    ("settings", "gone"),
    [
        ({"hide_custom_fields": ("customField12",)}, {"customField12", "customComment12"}),
        ({"hide_custom_fields": ("customfield12",)}, {"customField12", "customComment12"}),
        ({"hide_custom_fields": ("Alpha",)}, {"customField12", "customComment12", "customComment16"}),
        ({"hide_custom_fields": ("Alpha comment",)}, {"customComment12", "customComment16"}),
        ({"hide_custom_fields": ("Delta",)}, {"customComment14", "customComment16"}),
        ({"hide_custom_fields": ("customField15",)}, {"customField15", "customComment15"}),
        ({"hide_custom_fields": ("Secret Budget",)}, {"customField20", "customComment20", "customComment16"}),
        ({"hide_custom_fields": ("Secret__Budget",)}, {"customField20", "customComment20", "customComment16"}),
        ({"hide_custom_fields": ("_Padded_",)}, {"customField21", "customComment21", "customComment16"}),
        ({"hide_custom_fields": ("_Padded__comment_",)}, {"customComment21", "customComment16"}),
    ],
)
async def test_a_hidden_field_takes_its_definition_and_the_definition_of_its_comment_with_it(
    tool: str, settings: dict[str, Any], gone: set[str]
) -> None:
    baseline = _custom(await _listed(tool))
    listed = _custom(await _listed(tool, **settings))

    for name, keys in listed.items():
        assert keys == baseline[name] - gone, name


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["admin", "work_package"])
async def test_a_comment_whose_owner_is_not_in_the_schema_is_hidden_by_a_name_pattern_only(tool: str) -> None:
    by_key = _custom(await _listed(tool, hide_custom_fields=("customField12",)))
    by_name = _custom(await _listed(tool, hide_custom_fields=("Alpha",)))

    assert "customComment16" in by_key["fields"]
    assert "customComment16" not in by_name["fields"]


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["admin", "work_package"])
async def test_a_nameless_owner_is_judged_by_its_key_and_a_name_pattern_does_not_take_its_comment(tool: str) -> None:
    listed = _custom(await _listed(tool, hide_custom_fields=("Alpha",)))

    assert {"customField15", "customComment15"} <= listed["fields"]


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["admin", "work_package"])
async def test_the_entity_setting_for_custom_fields_lists_no_custom_definition(tool: str) -> None:
    entity = "project" if tool == "admin" else "work_package"

    listed = _custom(await _listed(tool, hidden_fields={entity: ("custom_fields",)}))

    assert all(keys == set() for keys in listed.values()), listed


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["admin", "work_package"])
async def test_the_entity_setting_for_comments_lists_no_comment_definition_and_keeps_the_fields(tool: str) -> None:
    entity = "project" if tool == "admin" else "work_package"

    listed = _custom(await _listed(tool, hidden_fields={entity: ("custom_comments",)}))

    assert not any(key.startswith("customComment") for keys in listed.values() for key in keys)
    assert {"customField12", "customField13"} <= listed["fields"]


@pytest.mark.asyncio
async def test_the_work_package_custom_fields_list_and_fields_list_agree() -> None:
    listed = await _listed("work_package", hide_custom_fields=("Alpha", "customField13"))

    regular_in_fields = {key for key in listed["fields"] if key.startswith("customField")}
    assert listed["custom_fields"] == regular_in_fields
    assert not {"customField12", "customField13"} & regular_in_fields


CUT_LABEL = "a" * 253 + " " + "b" * 60
LONG_SPACED_LABEL = "Long   " + "w " * 160


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["admin", "work_package"])
@pytest.mark.parametrize("label", [CUT_LABEL, LONG_SPACED_LABEL])
async def test_a_pattern_copied_from_the_listing_or_written_out_in_full_hides_a_long_label(
    tool: str, label: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(SCHEMA, "customField30", _field(label))
    entity = "project" if tool == "admin" else "work_package"
    client = OpenProjectClient(_base_settings(), transport=httpx.MockTransport(_handler(entity)))
    try:
        if tool == "admin":
            fields = (await client.project_admin.get_admin_context("demo")).fields
        else:
            fields = (await client.get_project_work_package_context(project="demo", type="Task")).fields
    finally:
        await client.aclose()
    listed = next(field.name for field in fields if field.key == "customField30")
    collapsed = " ".join(label.split())
    assert len(listed) <= 255 and not listed.removesuffix("…").endswith(" ")

    for pattern in (listed, collapsed):
        assert "customField30" not in _custom(await _listed(tool, hide_custom_fields=(pattern,)))["fields"], pattern
