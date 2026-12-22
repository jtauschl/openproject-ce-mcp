"""The form echo of a grid write shows no value of a stored widget filter that the hide policy withholds.

A grid form repeats the widgets as stored. A widget that holds a query stores its filters in two shapes: the
frontend's `queryProps.filters`, a JSON string of one-key objects, and the backend's `filters`, the same objects as an
array (the widget options of a board and the grid-level options). Fixtures follow the sources of the server:

- My Page defaults, `modules/my_page/lib/my_page/grid_registration.rb` (the widgets of the first-login grid):
  `status o []` with `assigned_to = me` (up to 17.3, `v16.0.1`) or `assignee = me` (from 17.4, `v17.9.7`), and
  `author = me`.
- A version board, `modules/boards/app/services/boards/version_board_create_service.rb`: `version_id = <id>` as an
  array in the widget options (`filters`) and in the options of the grid.

The judgement is the board's: the key's owners (`filter_values_withheld`) and the ids the values name
(`filter_value_refusal`). A scalar of an id-valued key names no collection, so it is withheld while any setting is
active; a scalar of a scalar-valued key (text, a date, a boolean, a host) stays.
"""

from __future__ import annotations

import dataclasses
import json
import math
from typing import Any

import pytest
from _client_test_helpers import make_settings

from openproject_ce_mcp.app.form_result import ValidationFailure
from openproject_ce_mcp.app.ports.grid_api import GridFormResult, GridRecord
from openproject_ce_mcp.app.services._payload_masking import without_hidden_widget_queries
from openproject_ce_mcp.app.services.grid_service import GridService
from openproject_ce_mcp.models import GridSummary
from openproject_ce_mcp.presentation import _to_payload

UNRELATED = {"meeting": ("location",)}
HIDDEN_ASSIGNEE = {"work_package": ("assignee",)}
HIDDEN_GROUP_MEMBERS = {"group": ("members",)}
SENTINEL = "424242"


class _Lookup:
    async def get(self, project_ref: str, **kwargs: object) -> Any:
        raise AssertionError("a My Page grid needs no project lookup")


class _Api:
    def __init__(self, form_payload: dict[str, Any]) -> None:
        self._form_payload = form_payload
        self.commit_create_calls: list[dict[str, Any]] = []
        self.commit_update_calls: list[tuple[int, dict[str, Any]]] = []

    @staticmethod
    def _summary(grid_id: int) -> GridSummary:
        return GridSummary(
            id=grid_id,
            row_count=1,
            column_count=2,
            scope="/my/page",
            created_at="2026-01-01T00:00:00Z",
            updated_at="2026-01-02T00:00:00Z",
        )

    async def get(self, grid_id: int) -> GridRecord:
        return GridRecord(summary=self._summary(grid_id), scope_link={"href": "/my/page"}, project_link=None)

    async def create_form(self, payload: dict[str, Any]) -> GridFormResult:
        return GridFormResult(payload=self._form_payload, validation_errors={})

    async def update_form(self, grid_id: int, payload: dict[str, Any]) -> GridFormResult:
        return GridFormResult(payload=self._form_payload, validation_errors={})

    async def commit_create(self, payload: dict[str, Any]) -> GridSummary:
        self.commit_create_calls.append(payload)
        return self._summary(42)

    async def commit_update(self, grid_id: int, payload: dict[str, Any]) -> GridSummary:
        self.commit_update_calls.append((grid_id, payload))
        return self._summary(grid_id)


def _service(api: _Api, hide: dict[str, tuple[str, ...]] | None = None) -> GridService:
    settings = dataclasses.replace(make_settings(), hidden_fields=hide or {})
    return GridService(api=api, project_lookup=_Lookup(), settings=settings, project_id_to_identifier={})


def _entry(name: str, operator: str, values: list[Any] | None) -> dict[str, Any]:
    body: dict[str, Any] = {"operator": operator}
    if values is not None:
        body["values"] = values
    return {name: body}


def _without_values(entry: dict[str, Any]) -> dict[str, Any]:
    ((name, body),) = entry.items()
    return {name: {key: value for key, value in body.items() if key != "values"}}


def _form(widget_options: dict[str, Any] | None = None, grid_options: dict[str, Any] | None = None) -> dict[str, Any]:
    form: dict[str, Any] = {
        "name": "My page",
        "rowCount": 1,
        "columnCount": 2,
        "_links": {"scope": {"href": "/my/page"}},
        "widgets": [
            {
                "identifier": "work_packages_assigned",
                "startRow": 1,
                "endRow": 2,
                "startColumn": 1,
                "endColumn": 2,
                "options": widget_options if widget_options is not None else {"name": "Assigned"},
            }
        ],
    }
    if grid_options is not None:
        form["options"] = grid_options
    return form


def _string_shape(entries: list[dict[str, Any]], spacing: tuple[str, str] = (", ", ": ")) -> dict[str, Any]:
    return _form(
        {
            "name": "Assigned",
            "queryProps": {
                "columns[]": ["id", "project", "type", "subject"],
                "filters": json.dumps(entries, separators=spacing),
            },
        }
    )


def _widget_array_shape(entries: list[dict[str, Any]]) -> dict[str, Any]:
    return _form({"queryId": 7, "filters": entries})


def _grid_array_shape(entries: list[dict[str, Any]]) -> dict[str, Any]:
    return _form(grid_options={"filters": entries})


SHAPES = [_string_shape, _widget_array_shape, _grid_array_shape]
SHAPE_IDS = ["queryProps-string", "widget-array", "grid-array"]


def _filters_of(payload: dict[str, Any], shape: Any) -> list[dict[str, Any]]:
    if shape is _string_shape:
        return json.loads(payload["widgets"][0]["options"]["queryProps"]["filters"])
    if shape is _widget_array_shape:
        return payload["widgets"][0]["options"]["filters"]
    return payload["options"]["filters"]


def _has_filters(payload: dict[str, Any], shape: Any) -> bool:
    if shape is _string_shape:
        return "filters" in payload["widgets"][0]["options"]["queryProps"]
    if shape is _widget_array_shape:
        return "filters" in payload["widgets"][0]["options"]
    return "filters" in payload["options"]


# (entry, shown under an unrelated hide, shown under a hidden assignee)
CASES = [
    pytest.param(_entry("assigned_to", "=", ["me"]), True, False, id="legacy-assigned_to-me"),
    pytest.param(_entry("assignee", "=", ["me"]), True, False, id="assignee-me"),
    pytest.param(_entry("author", "=", ["me"]), True, True, id="author-me"),
    pytest.param(_entry("status", "o", []), True, True, id="status-open-empty"),
    pytest.param(_entry("status", "=", ["me"]), False, False, id="status-me"),
    pytest.param(_entry("status", "=", ["5"]), False, False, id="status-5"),
    pytest.param(_entry("assignee", "=", ["me", "5"]), False, False, id="assignee-me-and-5"),
    pytest.param(_entry("assignee", "=", [SENTINEL]), False, False, id="assignee-id"),
    pytest.param(_entry("version_id", "=", ["12"]), False, False, id="backend-version_id"),
    pytest.param(_entry("status_id", "=", ["3"]), False, False, id="backend-status_id"),
    pytest.param(_entry("customField5", "=", ["me"]), True, True, id="custom-field-me"),
    pytest.param(_entry("customField5", "=", ["7"]), False, False, id="custom-field-id"),
    pytest.param(_entry("subject", "~", ["me"]), True, True, id="text-me"),
    pytest.param(_entry("dueDate", "=d", ["2026-12-01"]), True, True, id="date"),
    pytest.param(_entry("percentageDone", "=", [50]), True, True, id="number"),
    pytest.param(_entry("storageUrl", "=", ["files.example.com"]), True, True, id="storage-url-host"),
    pytest.param(_entry("isMilestone", "=", [True]), True, True, id="boolean-mixin"),
    pytest.param(_entry("bcfIssueAssociated", "=", [True]), True, True, id="boolean-strategy"),
    pytest.param(_entry("frobnicate", "=", ["x"]), False, False, id="unknown-name"),
]


async def _preview(shape: Any, entries: list[dict[str, Any]], hide: dict[str, tuple[str, ...]]) -> dict[str, Any]:
    result = await _service(_Api(shape(entries)), hide).create(name="My page", scope="/my/page", confirm=False)
    assert result.state == "preview"
    return result.payload


@pytest.mark.asyncio
@pytest.mark.parametrize("shape", SHAPES, ids=SHAPE_IDS)
@pytest.mark.parametrize(("entry", "shown_unrelated", "shown_assignee_hidden"), CASES)
async def test_a_stored_widget_filter_is_shown_or_withheld_by_the_board_rule(
    shape: Any, entry: dict[str, Any], shown_unrelated: bool, shown_assignee_hidden: bool
) -> None:
    for hide, shown in ((UNRELATED, shown_unrelated), (HIDDEN_ASSIGNEE, shown_assignee_hidden)):
        payload = await _preview(shape, [entry], hide)

        assert _filters_of(payload, shape) == [entry if shown else _without_values(entry)]


@pytest.mark.asyncio
@pytest.mark.parametrize("shape", SHAPES, ids=SHAPE_IDS)
async def test_a_custom_field_me_is_withheld_while_the_group_membership_is_hidden(shape: Any) -> None:
    entry = _entry("customField5", "=", ["me"])

    payload = await _preview(shape, [entry], HIDDEN_GROUP_MEMBERS)

    assert _filters_of(payload, shape) == [_without_values(entry)]


@pytest.mark.asyncio
@pytest.mark.parametrize("shape", SHAPES, ids=SHAPE_IDS)
async def test_each_filter_of_a_widget_is_judged_on_its_own(shape: Any) -> None:
    entries = [_entry("status", "o", []), _entry("assignee", "=", ["me"]), _entry("author", "=", ["me"])]

    payload = await _preview(shape, entries, HIDDEN_ASSIGNEE)

    assert _filters_of(payload, shape) == [entries[0], _without_values(entries[1]), entries[2]]


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["rejected", "invalid"])
async def test_a_rejected_or_invalid_write_masks_the_filters_too(state: str) -> None:
    entry = _entry("assignee", "=", [SENTINEL])
    api = _Api(_string_shape([entry]))

    async def create_form(payload: dict[str, Any]) -> GridFormResult:
        return GridFormResult(
            payload=api._form_payload, validation_errors={"name": ValidationFailure("Name is invalid.")}
        )

    api.create_form = create_form  # type: ignore[method-assign]

    result = await _service(api, HIDDEN_ASSIGNEE).create(name="x", scope="/my/page", confirm=state == "invalid")

    assert result.state == state
    assert SENTINEL not in json.dumps(result.payload)


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["create", "update"])
async def test_a_confirmed_write_masks_the_result_and_sends_the_form_payload(operation: str) -> None:
    entry = _entry("assignee", "=", [SENTINEL])
    form = _string_shape([entry])
    original = json.dumps(form)
    api = _Api(form)
    service = _service(api, HIDDEN_ASSIGNEE)

    if operation == "create":
        result = await service.create(name="My page", scope="/my/page", confirm=True)
        committed = api.commit_create_calls[0]
    else:
        result = await service.update(grid_id=1, name="My page", confirm=True)
        committed = api.commit_update_calls[0][1]

    assert result.state == "confirmed"
    assert _filters_of(result.payload, _string_shape) == [_without_values(entry)]
    assert json.dumps(committed) == original
    assert "payload" not in _to_payload(result, elide_none=True)


@pytest.mark.asyncio
async def test_an_update_preview_masks_the_filters() -> None:
    entry = _entry("assignee", "=", [SENTINEL])

    result = await _service(_Api(_widget_array_shape([entry])), HIDDEN_ASSIGNEE).update(
        grid_id=1, name="My page", confirm=False
    )

    assert _filters_of(result.payload, _widget_array_shape) == [_without_values(entry)]


@pytest.mark.asyncio
async def test_a_grid_hide_setting_already_drops_the_widgets_and_the_options() -> None:
    form = _string_shape([_entry("assignee", "=", [SENTINEL])])
    form["options"] = {"filters": [_entry("assignee", "=", [SENTINEL])]}

    result = await _service(_Api(form), {"grid": ("row_count",)}).create(name="x", scope="/my/page", confirm=False)

    assert SENTINEL not in json.dumps(result.payload)
    assert "widgets" not in result.payload and "options" not in result.payload


@pytest.mark.asyncio
async def test_every_widget_and_both_filter_members_of_one_options_object_are_judged() -> None:
    entry = _entry("assignee", "=", [SENTINEL])
    queries = {"queryProps": {"filters": json.dumps([entry])}, "filters": [entry]}
    form = _form({"name": "Assigned", **queries})
    form["widgets"].append({**form["widgets"][0], "identifier": "work_packages_created", "options": dict(queries)})
    form["options"] = dict(queries)

    result = await _service(_Api(form), HIDDEN_ASSIGNEE).create(name="x", scope="/my/page", confirm=False)

    assert SENTINEL not in json.dumps(result.payload)
    assert [w["options"]["filters"] for w in result.payload["widgets"]] == [[_without_values(entry)]] * 2
    assert result.payload["options"]["filters"] == [_without_values(entry)]


@pytest.mark.asyncio
async def test_an_entry_without_values_keeps_the_exact_text_of_the_string() -> None:
    raw = '[{"assignee": {"operator": "="}}, {"status": {"operator": "o", "values": []}}]'
    form = _form({"queryProps": {"filters": raw}})

    result = await _service(_Api(form), HIDDEN_ASSIGNEE).create(name="x", scope="/my/page", confirm=False)

    assert result.payload["widgets"][0]["options"]["queryProps"]["filters"] == raw


@pytest.mark.asyncio
async def test_a_changed_string_keeps_non_ascii_text_and_is_compact() -> None:
    entries = [_entry("subject", "~", ["Größe"]), _entry("assignee", "=", [SENTINEL])]

    result = await _service(_Api(_string_shape(entries)), HIDDEN_ASSIGNEE).create(
        name="x", scope="/my/page", confirm=False
    )

    assert result.payload["widgets"][0]["options"]["queryProps"]["filters"] == (
        '[{"subject":{"operator":"~","values":["Größe"]}},{"assignee":{"operator":"="}}]'
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("form", "removed"),
    [
        pytest.param(
            _form({"queryProps": f'{{"filters": "{SENTINEL}"}}'}), ("widgets", 0, "options", "queryProps"), id="props"
        ),
        pytest.param(_form(f'{{"filters": "{SENTINEL}"}}'), ("widgets", 0, "options"), id="widget-options"),
        pytest.param(
            _form(grid_options={"x": 1}) | {"options": f'{{"filters": "{SENTINEL}"}}'}, ("options",), id="grid-options"
        ),
        pytest.param(_form() | {"widgets": f'[{{"x": "{SENTINEL}"}}]'}, ("widgets",), id="widgets"),
    ],
)
async def test_a_container_that_is_no_object_is_removed(form: dict[str, Any], removed: tuple[Any, ...]) -> None:
    result = await _service(_Api(form), UNRELATED).create(name="x", scope="/my/page", confirm=False)

    parent = result.payload
    for step in removed[:-1]:
        parent = parent[step]
    assert removed[-1] not in parent
    assert SENTINEL not in json.dumps(result.payload)


@pytest.mark.asyncio
async def test_a_widget_that_is_no_object_is_removed_and_the_others_stay() -> None:
    form = _form({"name": "Assigned"})
    form["widgets"].insert(0, SENTINEL)

    result = await _service(_Api(form), UNRELATED).create(name="x", scope="/my/page", confirm=False)

    assert result.payload["widgets"] == [form["widgets"][1]]


@pytest.mark.parametrize(
    "form",
    [
        pytest.param({"options": None}, id="options"),
        pytest.param({"widgets": None}, id="widgets"),
        pytest.param({"widgets": [{"options": None}]}, id="widget-options"),
        pytest.param({"options": {"queryProps": None}}, id="queryProps"),
        pytest.param({"options": {"filters": None}}, id="filters"),
        pytest.param({"options": {"queryProps": {"filters": None}}}, id="queryProps-filters"),
    ],
)
def test_an_empty_member_is_left_as_it_is(form: dict[str, Any]) -> None:
    settings = dataclasses.replace(make_settings(), hidden_fields=UNRELATED)

    assert without_hidden_widget_queries(form, settings=settings) is form


@pytest.mark.parametrize("shape", SHAPES, ids=SHAPE_IDS)
def test_a_payload_with_nothing_withheld_comes_back_as_the_same_object_under_an_active_setting(shape: Any) -> None:
    form = shape([_entry("author", "=", ["me"]), _entry("status", "o", [])])
    settings = dataclasses.replace(make_settings(), hidden_fields=UNRELATED)

    assert without_hidden_widget_queries(form, settings=settings) is form


# --- malformed shapes: nothing is shown unparsed ----------------------------------------------------------------------

_ASSIGNEE_ME = '{"assignee":{"operator":"=","values":["me"]}}'
MALFORMED_STRINGS = [
    pytest.param("not json " + SENTINEL, id="invalid-json"),
    pytest.param(
        f'[{{"assignee":{{"operator":"=","values":["{SENTINEL}"]}},"assignee":{{"operator":"=","values":[]}}}}]',
        id="duplicate-name",
    ),
    pytest.param(
        f'[{{"assignee":{{"operator":"=","operator":"!","values":["{SENTINEL}"]}}}}]', id="duplicate-operator"
    ),
    pytest.param(f'[{{"assignee":{{"operator":"=","values":[],"values":["{SENTINEL}"]}}}}]', id="duplicate-values"),
    pytest.param(f'[{{"status":{{"operator":"o","values":[1e9999, "{SENTINEL}"]}}}}]', id="overflow-to-infinity"),
    pytest.param(f'[{{"status":{{"operator":"o","values":[NaN, "{SENTINEL}"]}}}}]', id="nan"),
    pytest.param(f'{{"assignee":{{"operator":"=","values":["{SENTINEL}"]}}}}', id="root-is-no-list"),
    pytest.param(
        f'[{{"a":{{"operator":"="}},"assignee":{{"operator":"=","values":["{SENTINEL}"]}}}}]', id="two-key-entry"
    ),
    pytest.param(f'[{{"assignee":{{"operator":"=","values":["{SENTINEL}"],"extra":1}}}}]', id="extra-member"),
    pytest.param(f'[{{"assignee":{{"operator":"=","values":"{SENTINEL}"}}}}]', id="values-no-list"),
    pytest.param(f'[{{"assignee":{{"operator":"=","values":[{{"id":"{SENTINEL}"}}]}}}}]', id="object-value"),
    pytest.param(f'[{{"assignee":{{"operator":"=","values":[null,"{SENTINEL}"]}}}}]', id="null-value"),
    pytest.param(f'[{{"assignee":"{SENTINEL}"}}]', id="body-no-object"),
    pytest.param(f'[{{"assignee":{{"values":["{SENTINEL}"]}}}}]', id="operator-missing"),
    pytest.param(f'[{{"assignee":{{"operator":5,"values":["{SENTINEL}"]}}}}]', id="operator-no-text"),
    pytest.param(
        f'[{_ASSIGNEE_ME}, 5, {{"author":{{"operator":"=","values":["{SENTINEL}"]}}}}]', id="bad-entry-beside-valid"
    ),
    pytest.param("[" * 100_000 + "]" * 100_000, id="nesting-beyond-the-parser"),
    pytest.param(
        r'[{"subject":{"operator":"~","values":["\ud800"]}},'
        rf'{{"status":{{"operator":"=","values":["{SENTINEL}"]}}}}]',
        id="lone-surrogate-in-a-rebuilt-string",
    ),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("raw", MALFORMED_STRINGS)
async def test_a_filters_string_that_does_not_read_strictly_is_removed(raw: str) -> None:
    form = _form({"queryProps": {"columns[]": ["id"], "filters": raw}})

    result = await _service(_Api(form), UNRELATED).create(name="x", scope="/my/page", confirm=False)

    options = result.payload["widgets"][0]["options"]
    assert options["queryProps"] == {"columns[]": ["id"]}
    assert SENTINEL not in json.dumps(result.payload)


@pytest.mark.parametrize("raw", MALFORMED_STRINGS)
def test_a_filters_string_is_left_untouched_while_nothing_is_hidden(raw: str) -> None:
    form = _form({"queryProps": {"filters": raw}})

    assert without_hidden_widget_queries(form, settings=make_settings()) is form


MALFORMED_ARRAYS = [
    pytest.param([{"assignee": {"operator": "=", "values": [{"id": SENTINEL}]}}], id="object-value"),
    pytest.param([{"assignee": {"operator": "=", "values": [math.inf, SENTINEL]}}], id="infinity"),
    pytest.param([{"assignee": {"operator": "=", "values": [math.nan, SENTINEL]}}], id="nan"),
    pytest.param([{"assignee": {"operator": "=", "values": [SENTINEL], "extra": 1}}], id="extra-member"),
    pytest.param([{"a": {"operator": "="}, "assignee": {"operator": "=", "values": [SENTINEL]}}], id="two-key-entry"),
    pytest.param({"assignee": {"operator": "=", "values": [SENTINEL]}}, id="root-is-no-list"),
    pytest.param([5, _entry("assignee", "=", [SENTINEL])], id="bad-entry-beside-valid"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("filters", MALFORMED_ARRAYS)
async def test_a_filters_array_that_does_not_read_strictly_is_removed(filters: Any) -> None:
    form = _form({"queryId": 7, "filters": filters}, grid_options={"filters": filters})

    result = await _service(_Api(form), UNRELATED).create(name="x", scope="/my/page", confirm=False)

    assert result.payload["widgets"][0]["options"] == {"queryId": 7}
    assert result.payload["options"] == {}
    assert SENTINEL not in json.dumps(result.payload)


@pytest.mark.parametrize("values", [["a", 5, 2.5, True], []])
def test_mixed_text_number_and_boolean_values_are_valid(values: list[Any]) -> None:
    form = _widget_array_shape([_entry("subject", "~", values)])

    assert (
        without_hidden_widget_queries(form, settings=dataclasses.replace(make_settings(), hidden_fields=UNRELATED))
        == form
    )


# --- identity ---------------------------------------------------------------------------------------------------------


def test_with_nothing_hidden_the_input_comes_back_untouched() -> None:
    form = _string_shape([_entry("assignee", "=", [SENTINEL])])

    assert without_hidden_widget_queries(form, settings=make_settings()) is form


def test_an_unchanged_filters_string_keeps_its_exact_text() -> None:
    form = _string_shape([_entry("author", "=", ["me"])], spacing=(" , ", " : "))
    original = form["widgets"][0]["options"]["queryProps"]["filters"]

    shown = without_hidden_widget_queries(form, settings=dataclasses.replace(make_settings(), hidden_fields=UNRELATED))

    assert shown["widgets"][0]["options"]["queryProps"]["filters"] is original


def test_a_changed_filters_string_stays_a_string() -> None:
    form = _string_shape([_entry("assignee", "=", [SENTINEL]), _entry("author", "=", ["me"])])

    shown = without_hidden_widget_queries(form, settings=dataclasses.replace(make_settings(), hidden_fields=UNRELATED))

    assert shown["widgets"][0]["options"]["queryProps"]["filters"] == json.dumps(
        [{"assignee": {"operator": "="}}, _entry("author", "=", ["me"])], separators=(",", ":")
    )


def test_the_input_is_never_edited() -> None:
    form = _string_shape([_entry("assignee", "=", [SENTINEL])])
    before = json.dumps(form)

    without_hidden_widget_queries(form, settings=dataclasses.replace(make_settings(), hidden_fields=UNRELATED))

    assert json.dumps(form) == before
