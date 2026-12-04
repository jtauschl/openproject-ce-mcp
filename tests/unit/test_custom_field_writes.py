"""`custom_fields` written into a form payload: key and value resolution, clearing, hide and scope rules."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest
from _client_test_helpers import make_settings

from openproject_ce_mcp.app.errors import InvalidInputError
from openproject_ce_mcp.app.ports.scoped_reference import ScopedReference
from openproject_ce_mcp.app.resource_href import ResourceLinks
from openproject_ce_mcp.app.services._custom_field_writes import (
    apply_custom_fields,
    ensure_custom_fields_input_writable,
)

LINKS = ResourceLinks("https://op.example.com")
SECRET_VERSION = ScopedReference("version", 7)


async def _all_visible(references):
    return dict.fromkeys(references, True)


async def _only_visible(references):
    return {reference: reference != SECRET_VERSION for reference in references}


def _option(option_id: int, name: str, kind: str = "versions") -> dict[str, Any]:
    return {"name": name, "_links": {"self": {"href": f"/api/v3/{kind}/{option_id}"}}}


def _versions_field(*, multi: bool = False) -> dict[str, Any]:
    return {
        "name": "Target",
        "type": "[]Version" if multi else "Version",
        "location": "_links",
        "_embedded": {"allowedValues": [_option(7, "Secret release"), _option(8, "Own release")]},
    }


def _plain_field(name: str = "Effort") -> dict[str, Any]:
    return {"name": name, "type": "String", "location": "customField"}


class _OptionReads:
    """A `field_options` reader that hands the field back and records which ones were asked for."""

    def __init__(self) -> None:
        self.fields: list[dict[str, Any]] = []

    async def __call__(self, field: dict[str, Any]) -> dict[str, Any]:
        self.fields.append(field)
        return field


async def _apply(
    schema: dict[str, Any],
    custom_fields: dict[str, Any],
    *,
    settings=None,
    check=_all_visible,
    reads: _OptionReads | None = None,
):
    payload: dict[str, Any] = {}
    links: dict[str, Any] = {}
    await apply_custom_fields(
        payload,
        links,
        schema,
        custom_fields,
        subject="project",
        settings=settings or make_settings(),
        resource_links=LINKS,
        check=check,
        field_options=reads or _OptionReads(),
    )
    return payload, links


@pytest.mark.asyncio
@pytest.mark.parametrize("hidden_name", ["Secret release", "Invented release"])
async def test_a_version_outside_the_read_scope_can_be_neither_set_nor_probed_for(hidden_name: str) -> None:
    restricted = dataclasses.replace(make_settings(), read_projects=("demo",), write_projects=("demo",))
    schema = {"customField3": _versions_field()}

    with pytest.raises(InvalidInputError, match=f"'{hidden_name}' is not allowed"):
        await _apply(schema, {"Target": hidden_name}, settings=restricted, check=_only_visible)

    _, links = await _apply(schema, {"Target": "Own release"}, settings=restricted, check=_only_visible)
    assert links == {"customField3": {"href": "/api/v3/versions/8"}}


@pytest.mark.asyncio
async def test_a_plain_value_goes_to_the_top_level_and_a_link_value_to_the_links() -> None:
    schema = {"customField1": _plain_field(), "customField3": _versions_field()}

    payload, links = await _apply(schema, {"effort": "3", "customField3": 8})

    assert payload == {"customField1": "3"}
    assert links == {"customField3": {"href": "/api/v3/versions/8"}}


@pytest.mark.asyncio
async def test_a_long_text_field_is_written_as_raw_text_and_cleared_with_null() -> None:
    schema = {"customField4": {"name": "Notes", "type": "Formattable", "location": "customField4"}}

    written, _ = await _apply(schema, {"customField4": "Some **markdown**"})
    cleared, _ = await _apply(schema, {"customField4": None})

    assert written == {"customField4": {"raw": "Some **markdown**"}}
    assert cleared == {"customField4": None}


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [7, 2.5, True, ["a"], {"raw": "x"}])
async def test_a_long_text_field_refuses_a_value_that_openproject_would_drop_or_fail_on(value: Any) -> None:
    schema = {"customField4": {"name": "Notes", "type": "Formattable", "location": "customField4"}}

    with pytest.raises(InvalidInputError, match="customField4' is long text"):
        await _apply(schema, {"customField4": value})


@pytest.mark.asyncio
async def test_a_multi_value_link_field_takes_a_list_even_for_one_value() -> None:
    schema = {"customField3": _versions_field(multi=True)}

    _, one = await _apply(schema, {"Target": "Own release"})
    _, two = await _apply(schema, {"Target": [7, 8]})

    assert one == {"customField3": [{"href": "/api/v3/versions/8"}]}
    assert two == {"customField3": [{"href": "/api/v3/versions/7"}, {"href": "/api/v3/versions/8"}]}


@pytest.mark.asyncio
async def test_a_single_value_link_field_refuses_several_values() -> None:
    with pytest.raises(InvalidInputError, match="takes a single value"):
        await _apply({"customField3": _versions_field()}, {"Target": [7, 8]})


@pytest.mark.asyncio
async def test_clearing_follows_the_location_and_the_arity_of_the_field() -> None:
    schema = {
        "customField1": _plain_field(),
        "customField3": _versions_field(),
        "customField4": {**_versions_field(multi=True), "name": "Many"},
    }

    payload, links = await _apply(schema, {"effort": None, "Target": None, "Many": None})

    assert payload == {"customField1": None}
    assert links == {"customField3": {"href": None}, "customField4": []}


@pytest.mark.asyncio
async def test_an_empty_list_clears_a_multi_value_field_and_is_refused_on_a_single_value_field() -> None:
    _, links = await _apply({"customField4": _versions_field(multi=True)}, {"customField4": []})
    assert links == {"customField4": []}

    with pytest.raises(InvalidInputError, match="at least one value"):
        await _apply({"customField3": _versions_field()}, {"customField3": []})


@pytest.mark.asyncio
async def test_null_inside_a_list_is_refused_instead_of_becoming_the_text_none() -> None:
    with pytest.raises(InvalidInputError, match="null inside a list"):
        await _apply({"customField4": _versions_field(multi=True)}, {"customField4": [8, None]})


@pytest.mark.asyncio
async def test_a_field_hidden_by_name_or_key_is_refused_after_resolution() -> None:
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("customField1",))
    schema = {"customField1": _plain_field()}

    with pytest.raises(InvalidInputError, match="hidden by OPENPROJECT_HIDE_CUSTOM_FIELDS"):
        await _apply(schema, {"Effort": "3"}, settings=settings)


def test_the_hidden_custom_fields_input_is_refused_before_a_schema_is_fetched() -> None:
    by_key = dataclasses.replace(make_settings(), hide_custom_fields=("customField1",))
    by_entity = dataclasses.replace(make_settings(), hidden_fields={"project": ("custom_fields",)})

    with pytest.raises(InvalidInputError, match="OPENPROJECT_HIDE_CUSTOM_FIELDS"):
        ensure_custom_fields_input_writable("project", {"customField1": "x"}, settings=by_key)
    with pytest.raises(InvalidInputError, match="'custom_fields' is hidden"):
        ensure_custom_fields_input_writable("project", {"customField1": "x"}, settings=by_entity)
    ensure_custom_fields_input_writable("work_package", {"customField1": "x"}, settings=by_entity)


@pytest.mark.asyncio
async def test_the_messages_name_the_entity_that_was_written() -> None:
    with pytest.raises(InvalidInputError, match="not available for this project"):
        await _apply({"customField1": _plain_field()}, {"Missing": "x"})


@pytest.mark.asyncio
async def test_an_unknown_custom_field_does_not_offer_a_field_the_settings_hide() -> None:
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("Salary band",))
    schema = {"customField1": _plain_field("Effort"), "customField2": _plain_field("Salary band")}

    with pytest.raises(InvalidInputError) as raised:
        await _apply(schema, {"Ghost": "x"}, settings=settings)

    assert str(raised.value).endswith("Allowed custom fields: Effort.")


@pytest.mark.asyncio
async def test_only_a_link_field_that_is_matched_against_its_options_reads_them() -> None:
    schema = {
        "customField1": _plain_field(),
        "customField3": _versions_field(),
        "customField4": {**_versions_field(multi=True), "name": "Many"},
    }
    reads = _OptionReads()

    await _apply(schema, {"Effort": "3", "Target": "Own release"}, reads=reads)

    assert [field["name"] for field in reads.fields] == ["Target"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("custom_fields", "message"),
    [
        ({"Target": None}, None),
        ({"Many": []}, None),
        ({"Many": [8, None]}, "null inside a list"),
    ],
)
async def test_a_clear_and_a_refused_list_read_no_options(custom_fields: dict[str, Any], message: str | None) -> None:
    schema = {"customField3": _versions_field(), "customField4": {**_versions_field(multi=True), "name": "Many"}}
    reads = _OptionReads()

    if message:
        with pytest.raises(InvalidInputError, match=message):
            await _apply(schema, custom_fields, reads=reads)
    else:
        await _apply(schema, custom_fields, reads=reads)

    assert reads.fields == []


@pytest.mark.asyncio
async def test_a_hidden_link_field_is_refused_before_its_options_are_read() -> None:
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("customField3",))
    reads = _OptionReads()

    with pytest.raises(InvalidInputError, match="hidden by OPENPROJECT_HIDE_CUSTOM_FIELDS"):
        await _apply({"customField3": _versions_field()}, {"Target": "Own release"}, settings=settings, reads=reads)

    assert reads.fields == []


@pytest.mark.asyncio
async def test_the_matching_uses_the_field_the_reader_returns() -> None:
    bare = {"name": "Target", "type": "Version", "location": "_links"}

    async def read(field: dict[str, Any]) -> dict[str, Any]:
        assert field == bare
        return _versions_field()

    payload: dict[str, Any] = {}
    links: dict[str, Any] = {}
    await apply_custom_fields(
        payload,
        links,
        {"customField3": bare},
        {"Target": "Own release"},
        subject="project",
        settings=make_settings(),
        resource_links=LINKS,
        check=_all_visible,
        field_options=read,
    )

    assert links == {"customField3": {"href": "/api/v3/versions/8"}}


def _comment_schema(**extra: Any) -> dict[str, Any]:
    return {
        "customField12": _plain_field("Alpha"),
        "customComment12": {"name": "Alpha comment", "type": "String", "location": "customComment12"},
        **extra,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("hidden", ["Alpha", "alpha", "Alp*", "Alpha comment", "customComment12"])
async def test_a_comment_is_refused_after_resolution_by_its_own_name_its_key_or_the_name_of_its_field(
    hidden: str,
) -> None:
    settings = dataclasses.replace(make_settings(), hide_custom_fields=(hidden,))

    with pytest.raises(InvalidInputError, match="'customComment12' is hidden by OPENPROJECT_HIDE_CUSTOM_FIELDS"):
        await _apply(_comment_schema(), {"customComment12": "note"}, settings=settings)


@pytest.mark.asyncio
async def test_a_comment_is_written_when_neither_it_nor_its_field_is_hidden() -> None:
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("Beta", "customField13"))

    payload, _ = await _apply(
        _comment_schema(), {"customComment12": "note", "customComment12 ": None}, settings=settings
    )

    assert payload == {"customComment12": None}


@pytest.mark.asyncio
async def test_the_owner_of_a_comment_is_read_from_the_whole_schema_even_when_it_is_not_writable() -> None:
    schema = _comment_schema()
    schema["customField12"] = {**schema["customField12"], "writable": False}
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("Alpha",))

    with pytest.raises(InvalidInputError, match="hidden by OPENPROJECT_HIDE_CUSTOM_FIELDS"):
        await _apply(schema, {"customComment12": "note"}, settings=settings)


@pytest.mark.asyncio
async def test_a_nameless_owner_is_judged_by_its_key_and_a_name_pattern_does_not_take_its_comment() -> None:
    schema = _comment_schema()
    del schema["customField12"]["name"]

    by_name = dataclasses.replace(make_settings(), hide_custom_fields=("Alpha",))
    by_key = dataclasses.replace(make_settings(), hide_custom_fields=("customField12",))

    payload, _ = await _apply(schema, {"customComment12": "note"}, settings=by_name)
    assert payload == {"customComment12": "note"}
    with pytest.raises(InvalidInputError, match="hidden by OPENPROJECT_HIDE_CUSTOM_FIELDS"):
        await _apply(schema, {"customComment12": "note"}, settings=by_key)


@pytest.mark.asyncio
async def test_a_comment_without_its_field_in_the_schema_is_hidden_by_a_name_pattern_only() -> None:
    schema = {"customComment12": {"name": "Alpha comment", "type": "String", "location": "customComment12"}}
    by_name = dataclasses.replace(make_settings(), hide_custom_fields=("Zeta",))
    by_key = dataclasses.replace(make_settings(), hide_custom_fields=("customField13",))

    with pytest.raises(InvalidInputError, match="hidden by OPENPROJECT_HIDE_CUSTOM_FIELDS"):
        await _apply(schema, {"customComment12": "note"}, settings=by_name)
    payload, _ = await _apply(schema, {"customComment12": "note"}, settings=by_key)
    assert payload == {"customComment12": "note"}


@pytest.mark.parametrize("hidden", ["customField12", "customfield12"])
@pytest.mark.parametrize(
    "raw_key",
    ["customField12", " customField12 ", "customfield12", "CUSTOMFIELD12", "customComment12", " customComment12"],
)
def test_every_spelling_of_a_hidden_field_key_is_refused_before_a_schema_is_fetched(raw_key: str, hidden: str) -> None:
    settings = dataclasses.replace(make_settings(), hide_custom_fields=(hidden,))

    with pytest.raises(InvalidInputError, match="hidden by OPENPROJECT_HIDE_CUSTOM_FIELDS"):
        ensure_custom_fields_input_writable("project", {raw_key: "x"}, settings=settings)


def test_a_pattern_written_with_a_separator_still_matches_the_key_as_typed() -> None:
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("_customfield12",))

    with pytest.raises(InvalidInputError, match="hidden by OPENPROJECT_HIDE_CUSTOM_FIELDS"):
        ensure_custom_fields_input_writable("project", {" customField12": "x"}, settings=settings)


def test_a_comment_is_refused_by_the_entity_setting_for_comments_and_a_field_is_not() -> None:
    settings = dataclasses.replace(make_settings(), hidden_fields={"project": ("custom_comments",)})

    with pytest.raises(InvalidInputError, match="'custom_comments' is hidden"):
        ensure_custom_fields_input_writable("project", {" customComment12 ": "x"}, settings=settings)
    ensure_custom_fields_input_writable("project", {"customField12": "x"}, settings=settings)
    ensure_custom_fields_input_writable("work_package", {"customComment12": "x"}, settings=settings)


def test_a_padded_field_name_is_refused_before_a_schema_is_fetched() -> None:
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("Alpha",))

    with pytest.raises(InvalidInputError, match="hidden by OPENPROJECT_HIDE_CUSTOM_FIELDS"):
        ensure_custom_fields_input_writable("project", {" Alpha ": "x"}, settings=settings)


@pytest.mark.asyncio
@pytest.mark.parametrize("pattern", ["Alpha__Beta", "Alpha_Beta"])
async def test_a_label_with_a_run_of_spaces_is_hidden_by_a_pattern_in_either_spelling(pattern: str) -> None:
    schema = {"customField12": _plain_field("Alpha  Beta")}
    settings = dataclasses.replace(make_settings(), hide_custom_fields=(pattern,))

    with pytest.raises(InvalidInputError, match="hidden by OPENPROJECT_HIDE_CUSTOM_FIELDS"):
        await _apply(schema, {"customField12": "x"}, settings=settings)
