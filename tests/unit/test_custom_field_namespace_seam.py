"""`custom_fields` reaches the custom namespace only: the client over the real adapters on a mock transport, with the
whole request log, for every write that takes the key map (work package create, update, bulk update; project create,
update, copy)."""

from __future__ import annotations

import dataclasses
import json
from typing import Any

import httpx
import pytest
from _client_test_helpers import _base_settings

from openproject_ce_mcp.app.errors import InvalidInputError
from openproject_ce_mcp.client import OpenProjectClient

INJECTED = {"subject": "INJECTED", "_links": {"parent": {"href": "/api/v3/work_packages/99"}}}

WORK_PACKAGE_SCHEMA: dict[str, Any] = {
    "subject": {"name": "Subject", "type": "String", "writable": True},
    "lockVersion": {"name": "Lock version", "type": "Integer", "writable": True},
    "_links": {"name": "Links", "type": "Collection"},
    "parent": {"name": "Parent", "type": "WorkPackage", "location": "_links", "writable": True},
    "customField12": {"name": "Alpha", "type": "String", "writable": True},
    "customComment12": {"name": "Alpha comment", "type": "String", "writable": True},
}
PROJECT_SCHEMA: dict[str, Any] = {
    "name": {"name": "Name", "type": "String", "writable": True},
    "_links": {"name": "Links", "type": "Collection"},
    "parent": {"name": "Parent", "type": "Project", "location": "_links", "writable": True},
    "customField12": {"name": "Alpha", "type": "String", "writable": True},
    "customComment12": {"name": "Alpha comment", "type": "String", "writable": True},
}


class _Instance:
    """The server side: answers the reads of a write and echoes a form POST with the schema of its entity."""

    def __init__(self) -> None:
        self.log: list[str] = []
        self.bodies: list[str] = []
        self.copy_echo: dict[str, Any] = {}
        self.schema_extra: dict[str, Any] = {}
        self.validation_errors: dict[str, Any] = {}

    async def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.log.append(f"{request.method} {path}")
        if request.method == "POST":
            body = json.loads(request.content or b"{}")
            self.bodies.append(json.dumps(body, sort_keys=True))
            schema = {**(WORK_PACKAGE_SCHEMA if "work_packages" in path else PROJECT_SCHEMA), **self.schema_extra}
            payload = {**body, **self.copy_echo} if path.endswith("/copy/form") else body
            return httpx.Response(
                200,
                json={"_embedded": {"payload": payload, "validationErrors": self.validation_errors, "schema": schema}},
                request=request,
            )
        if path.startswith("/api/v3/work_packages/"):
            record = {
                "_type": "WorkPackage",
                "id": 6,
                "subject": "Demo WP",
                "lockVersion": 1,
                "_links": {"project": {"href": "/api/v3/projects/1"}, "type": {"href": "/api/v3/types/3"}},
            }
            return httpx.Response(200, json=record, request=request)
        if path.endswith("/types"):
            elements = [{"_type": "Type", "id": 3, "name": "Task", "_links": {"self": {"href": "/api/v3/types/3"}}}]
            return httpx.Response(200, json={"total": 1, "_embedded": {"elements": elements}}, request=request)
        if path.startswith("/api/v3/projects/"):
            project = {"_type": "Project", "id": 1, "identifier": "demo", "name": "Demo", "_links": {}}
            return httpx.Response(200, json=project, request=request)
        return httpx.Response(404, json={"message": "not stubbed"}, request=request)


def _client(instance: _Instance, **overrides: Any) -> OpenProjectClient:
    settings = _base_settings(enable_project_write=True, enable_work_package_write=True)
    return OpenProjectClient(dataclasses.replace(settings, **overrides), transport=httpx.MockTransport(instance.handle))


async def _write(client: OpenProjectClient, operation: str, custom_fields: dict[str, Any]) -> Any:
    if operation == "update_work_package":
        return await client.work_package.update(work_package_id=6, custom_fields=custom_fields, confirm=False)
    if operation == "create_work_package":
        return await client.work_package.create(
            project="demo", type="Task", subject="New", custom_fields=custom_fields, confirm=False
        )
    if operation == "update_project":
        return await client.update_project(project_ref="demo", custom_fields=custom_fields, confirm=False)
    if operation == "create_project":
        return await client.create_project(name="New", identifier="new", custom_fields=custom_fields, confirm=False)
    raise AssertionError(operation)


READS_AND_PROBE = {
    "update_work_package": ["GET /api/v3/work_packages/6", "POST /api/v3/work_packages/6/form"],
    "create_work_package": [
        "GET /api/v3/projects/demo",
        "GET /api/v3/projects/1/types",
        "POST /api/v3/projects/1/work_packages/form",
    ],
    "update_project": ["GET /api/v3/projects/demo", "POST /api/v3/projects/1/form"],
    "create_project": ["POST /api/v3/projects/form"],
}
OPERATIONS = list(READS_AND_PROBE)


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", OPERATIONS)
@pytest.mark.parametrize(
    "custom_fields",
    [{"subject": "INJECTED"}, {"parent": "INJECTED"}, {"_links": INJECTED["_links"]}, INJECTED],
    ids=["subject", "parent", "_links", "subject-and-_links"],
)
async def test_a_built_in_key_is_refused_and_no_request_carries_it(
    operation: str, custom_fields: dict[str, Any]
) -> None:
    instance = _Instance()
    hidden_work_package = ("parent",) if operation == "create_work_package" else ("subject", "parent")
    client = _client(instance, hidden_fields={"work_package": hidden_work_package, "project": ("parent",)})

    with pytest.raises(InvalidInputError, match="is not available for this"):
        await _write(client, operation, custom_fields)

    assert instance.log == READS_AND_PROBE[operation]
    assert not any("INJECTED" in body or "/work_packages/99" in body for body in instance.bodies)
    await client.aclose()


@pytest.mark.asyncio
async def test_a_bulk_update_refuses_the_item_with_a_built_in_key_and_goes_on_with_the_next() -> None:
    instance = _Instance()
    client = _client(instance, hidden_fields={"work_package": ("subject",)})

    result = await client.work_package.bulk_update(
        items=[
            {"work_package_id": 6, "custom_fields": {"subject": "INJECTED"}},
            {"work_package_id": 6, "custom_fields": {"customField12": "fine"}},
        ],
        confirm=False,
    )

    assert [item.success for item in result.items] == [False, True]
    assert "not available" in str(result.items[0].error)
    assert not any("INJECTED" in body for body in instance.bodies)
    assert any('"customField12": "fine"' in body for body in instance.bodies)
    await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", OPERATIONS)
async def test_a_custom_field_is_still_written_by_its_key_and_by_its_name(operation: str) -> None:
    instance = _Instance()
    client = _client(instance)

    by_key = await _write(client, operation, {"customField12": "value"})
    by_name = await _write(client, operation, {"alpha": "value"})

    assert by_key.payload["customField12"] == "value"
    assert by_name.payload["customField12"] == "value"
    await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["update_work_package", "update_project"])
async def test_a_comment_is_written_as_text_and_removed_with_null(operation: str) -> None:
    instance = _Instance()
    client = _client(instance)

    written = await _write(client, operation, {"customComment12": "note"})
    removed = await _write(client, operation, {"customComment12": None})

    assert written.payload["customComment12"] == "note"
    assert removed.payload["customComment12"] is None
    await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["update_work_package", "update_project"])
@pytest.mark.parametrize(
    ("setting", "refused_after_the_probe"),
    [
        ({"hide_custom_fields": ("customField12",)}, False),
        ({"hide_custom_fields": ("customfield12",)}, False),
        ({"hide_custom_fields": ("Alpha",)}, True),
        ({"hide_custom_fields": ("Alpha comment",)}, True),
        ({"hide_custom_fields": ("custom*",)}, False),
        ({"hide_custom_fields": ("*",)}, False),
    ],
)
async def test_a_comment_follows_the_hide_setting_of_its_field(
    operation: str, setting: dict[str, Any], refused_after_the_probe: bool
) -> None:
    instance = _Instance()
    client = _client(instance, **setting)

    with pytest.raises(InvalidInputError, match="hidden by OPENPROJECT_HIDE_CUSTOM_FIELDS"):
        await _write(client, operation, {"customComment12": "note"})

    assert not any("note" in body for body in instance.bodies)
    # A key pattern is judged before any schema is fetched; a name needs the schema probe first.
    reads = READS_AND_PROBE[operation]
    assert instance.log == (reads if refused_after_the_probe else reads[:-1])
    await client.aclose()


@pytest.mark.asyncio
async def test_a_project_comment_follows_the_entity_setting_for_comments_with_no_form_request() -> None:
    instance = _Instance()
    client = _client(instance, hidden_fields={"project": ("custom_comments",)})

    with pytest.raises(InvalidInputError, match="'custom_comments' is hidden"):
        await _write(client, "update_project", {"customComment12": "note"})
    assert [line for line in instance.log if line.endswith("/form")] == []

    written = await _write(client, "update_project", {"customField12": "value"})
    assert written.payload["customField12"] == "value"
    await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["update_work_package", "update_project"])
async def test_a_padded_field_key_is_refused_by_its_key_pattern_before_any_form_request(operation: str) -> None:
    instance = _Instance()
    client = _client(instance, hide_custom_fields=("customField12",))

    with pytest.raises(InvalidInputError, match="hidden by OPENPROJECT_HIDE_CUSTOM_FIELDS"):
        await _write(client, operation, {" customField12 ": "value"})

    assert [line for line in instance.log if line.endswith("/form")] == []
    await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["update_work_package", "update_project"])
async def test_a_hidden_other_field_does_not_refuse_a_comment(operation: str) -> None:
    instance = _Instance()
    client = _client(instance, hide_custom_fields=("customField13",))

    written = await _write(client, operation, {"customComment12": "note"})

    assert written.payload["customComment12"] == "note"
    await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["customComment12", " customComment12 "])
async def test_a_copy_never_sends_a_comment_key(key: str) -> None:
    instance = _Instance()
    client = _client(instance)

    with pytest.raises(InvalidInputError, match="cannot set a custom field comment"):
        await client.project.copy(source_project="demo", name="Copy", identifier="copy", custom_fields={key: "x"})

    assert [line for line in instance.log if line.endswith("/form")] == []
    await client.aclose()


@pytest.mark.asyncio
async def test_the_copy_echo_drops_a_comment_key_by_its_exact_server_spelling_only() -> None:
    instance = _Instance()
    instance.copy_echo = {"customComment12": "server", " customComment12": "padded", "CUSTOMCOMMENT12": "upper"}
    client = _client(instance)

    preview = await client.project.copy(source_project="demo", name="Copy", identifier="copy", confirm=False)

    assert "customComment12" not in preview.payload
    assert preview.payload[" customComment12"] == "padded" and preview.payload["CUSTOMCOMMENT12"] == "upper"
    await client.aclose()


@pytest.mark.asyncio
async def test_a_padded_work_package_comment_is_refused_by_the_entity_setting_before_any_form_request() -> None:
    instance = _Instance()
    client = _client(instance, hidden_fields={"work_package": ("custom_comments",)})

    with pytest.raises(InvalidInputError, match="'custom_comments' is hidden"):
        await _write(client, "update_work_package", {" customComment12 ": "note"})
    assert instance.log == ["GET /api/v3/work_packages/6"] or instance.log == []

    written = await _write(client, "update_work_package", {"customField12": "value"})
    assert written.payload["customField12"] == "value"
    await client.aclose()


PADDED_SCHEMA: dict[str, Any] = {
    "customField12": {"name": " Padded  Name ", "type": "String", "writable": True},
    "customComment12": {"name": " Padded  Name  comment ", "type": "String", "writable": True},
    "customField13": {"name": "Visible", "type": "String", "writable": True},
}


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["update_work_package", "update_project"])
@pytest.mark.parametrize(
    ("pattern", "written", "refused"),
    [
        ("Padded Name", "customField12", True),
        ("Padded__Name", "customField12", True),
        ("Padded__Name__comment", "customComment12", True),
        ("Padded Name", "customComment12", True),
        ("_Padded__Name_", "customField12", True),
        ("_Padded__Name_", "customComment12", True),
        ("_Padded__Name__comment_", "customComment12", True),
        ("_Padded__Name__comment_", "customField12", False),
        ("_Padded__Name__comment_", "customField13", False),
    ],
)
async def test_a_schema_name_with_padding_is_judged_as_the_server_sent_it_by_both_writes(
    operation: str, pattern: str, written: str, refused: bool
) -> None:
    instance = _Instance()
    instance.schema_extra = PADDED_SCHEMA
    client = _client(instance, hide_custom_fields=(pattern,))

    if refused:
        with pytest.raises(InvalidInputError, match="hidden by OPENPROJECT_HIDE_CUSTOM_FIELDS"):
            await _write(client, operation, {written: "x"})
    else:
        assert (await _write(client, operation, {written: "x"})).payload[written] == "x"
    await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("pattern", ["Padded Name", "_Padded__Name_", "_Padded__Name__comment_"])
async def test_a_validation_error_naming_a_hidden_padded_field_or_its_comment_is_redacted(pattern: str) -> None:
    instance = _Instance()
    instance.schema_extra = PADDED_SCHEMA
    instance.validation_errors = {
        attribute: {
            "_type": "Error",
            "errorIdentifier": "urn:openproject-org:api:v3:errors:PropertyConstraintViolation",
            "message": f"SECRET-{attribute} is invalid",
            "_embedded": {"details": {"attribute": attribute}},
        }
        for attribute in ("customField12", "customComment12", "customField13")
    }
    client = _client(instance, hide_custom_fields=(pattern,))

    result = await client.work_package.update(work_package_id=6, custom_fields={"customField13": "x"}, confirm=False)

    shown = json.dumps(dataclasses.asdict(result))
    assert "SECRET-customField13" in shown
    assert ("SECRET-customField12" in shown) is (pattern == "_Padded__Name__comment_")
    assert "SECRET-customComment12" not in shown
    await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["update_work_package", "update_project"])
@pytest.mark.parametrize("typed", [" Padded  Name ", "Padded  Name "])
@pytest.mark.parametrize("pattern", ["Padded__Name", "Padded_Name"])
async def test_a_padded_name_typed_is_refused_by_a_pattern_with_the_spaces_kept_or_collapsed_before_any_form_request(
    operation: str, typed: str, pattern: str
) -> None:
    instance = _Instance()
    client = _client(instance, hide_custom_fields=(pattern,))

    with pytest.raises(InvalidInputError, match="hidden by OPENPROJECT_HIDE_CUSTOM_FIELDS"):
        await _write(client, operation, {typed: "x"})

    assert [line for line in instance.log if line.endswith("/form")] == []
    await client.aclose()


LONG_LABEL = "Long " + "x" * 300


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["update_work_package", "update_project"])
async def test_a_pattern_copied_from_a_listing_matches_a_label_the_listing_cuts(operation: str) -> None:
    instance = _Instance()
    instance.schema_extra = {"customComment12": {"name": LONG_LABEL, "type": "String", "writable": True}}
    shown_label = LONG_LABEL[:254] + "…"
    client = _client(instance, hide_custom_fields=(shown_label,))

    assert len(shown_label) == 255 and shown_label.endswith("…")
    with pytest.raises(InvalidInputError, match="hidden by OPENPROJECT_HIDE_CUSTOM_FIELDS"):
        await _write(client, operation, {"customComment12": "x"})
    await client.aclose()


@pytest.mark.asyncio
async def test_a_validation_error_naming_a_comment_is_redacted_by_a_pattern_naming_its_key() -> None:
    instance = _Instance()
    instance.validation_errors = {
        "customComment12": {
            "_type": "Error",
            "errorIdentifier": "urn:openproject-org:api:v3:errors:PropertyConstraintViolation",
            "message": "SECRET-comment is invalid",
            "_embedded": {"details": {"attribute": "customComment12"}},
        }
    }
    client = _client(instance, hide_custom_fields=("customComment12",))

    result = await client.update_project(project_ref="demo", custom_fields={"customField12": "x"}, confirm=False)

    assert "SECRET-comment" not in json.dumps(dataclasses.asdict(result))
    await client.aclose()
