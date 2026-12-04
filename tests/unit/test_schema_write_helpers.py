"""A title that several allowed values share is ambiguous, not resolved to the first of them."""

from __future__ import annotations

from typing import Any

import pytest

from openproject_ce_mcp.app.errors import InvalidInputError
from openproject_ce_mcp.app.services._schema_write_helpers import (
    resolve_custom_field_key,
    resolve_custom_field_links,
    resolve_schema_option_href,
)


def _none_hidden(name: str, key: str) -> bool:
    return False


def _option(option_id: int, name: str) -> dict[str, Any]:
    return {"name": name, "_links": {"self": {"href": f"/api/v3/things/{option_id}", "title": name}}}


def _field(*options: dict[str, Any]) -> dict[str, Any]:
    return {"_embedded": {"allowedValues": list(options)}}


def test_a_title_shared_by_two_allowed_values_is_ambiguous_and_names_both() -> None:
    schema = {"responsible": _field(_option(3, "Jane Doe"), _option(7, "Jane Doe"), _option(9, "John"))}

    with pytest.raises(InvalidInputError, match=r"ambiguous.*numeric id\. Matches: 3 \(Jane Doe\), 7 \(Jane Doe\)\."):
        resolve_schema_option_href(schema, "responsible", "jane doe")


def test_a_unique_title_still_resolves_and_the_id_still_picks_one_of_two_equal_titles() -> None:
    schema = {"responsible": _field(_option(3, "Jane Doe"), _option(7, "Jane Doe"), _option(9, "John"))}

    assert resolve_schema_option_href(schema, "responsible", "john") == "/api/v3/things/9"
    assert resolve_schema_option_href(schema, "responsible", "7") == "/api/v3/things/7"


def test_the_same_allowed_value_listed_twice_is_not_ambiguous() -> None:
    schema = {"priority": _field(_option(3, "High"), _option(3, "High"))}

    assert resolve_schema_option_href(schema, "priority", "High") == "/api/v3/things/3"


def test_a_custom_field_title_shared_by_two_options_is_ambiguous() -> None:
    field = _field(_option(11, "Blue"), _option(12, "Blue"))

    with pytest.raises(InvalidInputError, match=r"ambiguous.*Matches: 11 \(Blue\), 12 \(Blue\)\."):
        resolve_custom_field_links(field, "blue", "customField4", subject="work package")


def test_a_custom_field_option_list_with_digit_titles_still_resolves_in_option_order() -> None:
    field = _field(_option(1, "3"), _option(2, "5"), _option(3, "8"))

    assert resolve_custom_field_links(field, 5, "customField4", subject="work package") == ["/api/v3/things/2"]


def test_an_id_settles_a_clash_between_digit_titles() -> None:
    field = _field(_option(5, "8"), _option(6, "8"), _option(8, "13"))

    assert resolve_custom_field_links(field, 8, "customField4", subject="work package") == ["/api/v3/things/8"]


def test_digit_titles_that_clash_without_an_id_to_settle_them_are_ambiguous() -> None:
    field = _field(_option(5, "9"), _option(6, "9"))

    with pytest.raises(InvalidInputError, match="ambiguous"):
        resolve_custom_field_links(field, "9", "customField4", subject="work package")


def test_each_value_of_a_multi_value_custom_field_is_checked() -> None:
    field = _field(_option(1, "A"), _option(2, "A"), _option(3, "B"))

    with pytest.raises(InvalidInputError, match="ambiguous"):
        resolve_custom_field_links(field, ["B", "A"], "customField4", subject="work package")


def test_two_custom_fields_with_the_same_name_are_ambiguous_by_name_but_not_by_key() -> None:
    schema = {"customField1": {"name": "Effort"}, "customField2": {"name": "Effort"}, "customField3": {"name": "Risk"}}

    with pytest.raises(InvalidInputError, match=r"ambiguous.*customField1, customField2"):
        resolve_custom_field_key(schema, "effort", subject="work package", is_hidden=_none_hidden)
    assert (
        resolve_custom_field_key(schema, "customField2", subject="work package", is_hidden=_none_hidden)
        == "customField2"
    )
    assert resolve_custom_field_key(schema, "risk", subject="work package", is_hidden=_none_hidden) == "customField3"


def test_a_value_the_schema_does_not_allow_names_the_allowed_values_in_the_order_offered() -> None:
    schema = {"priority": _field(_option(3, "Urgent"), _option(1, "Low"), _option(2, "High"))}

    with pytest.raises(InvalidInputError) as raised:
        resolve_schema_option_href(schema, "priority", "Ghost")

    assert str(raised.value) == (
        "OpenProject value 'Ghost' is not allowed for field 'priority'. Allowed values: Urgent, Low, High."
    )


def test_a_custom_field_option_that_is_not_allowed_names_the_allowed_values() -> None:
    field = _field(_option(1, "Blue"), _option(2, "Red"))

    with pytest.raises(InvalidInputError) as raised:
        resolve_custom_field_links(field, "Green", "customField4", subject="work package")

    assert str(raised.value) == (
        "OpenProject value 'Green' is not allowed for field 'customField4'. Allowed values: Blue, Red."
    )


def test_a_custom_field_that_is_not_available_names_the_available_custom_fields() -> None:
    schema = {
        "subject": {"name": "Subject"},
        "customField2": {"name": "Team"},
        "customField1": {"name": "Release"},
        "customField3": "not a field",
    }

    with pytest.raises(InvalidInputError) as raised:
        resolve_custom_field_key(schema, "Ghost", subject="work package", is_hidden=_none_hidden)

    assert str(raised.value) == (
        "OpenProject custom field 'Ghost' is not available for this work package. Allowed custom fields: Release, Team."
    )


def test_a_hidden_custom_field_is_not_among_the_names_a_refusal_offers() -> None:
    schema = {
        "customField1": {"name": "Release"},
        "customField2": {"name": "Salary band"},
        "customField3": {"name": "Team"},
    }

    def hidden(name: str, key: str) -> bool:
        return key == "customField2" or name == "Salary band"

    with pytest.raises(InvalidInputError) as raised:
        resolve_custom_field_key(schema, "Ghost", subject="work package", is_hidden=hidden)

    assert str(raised.value) == (
        "OpenProject custom field 'Ghost' is not available for this work package. Allowed custom fields: Release, Team."
    )


def _custom_schema() -> dict[str, Any]:
    return {
        "subject": {"name": "Subject", "type": "String"},
        "description": {"name": "Description", "type": "Formattable"},
        "assignee": {"name": "Assignee", "location": "_links"},
        "parent": {"name": "Parent", "location": "_links"},
        "project": {"name": "Project", "location": "_links"},
        "type": {"name": "Type", "location": "_links"},
        "status": {"name": "Status", "location": "_links"},
        "startDate": {"name": "Start date", "type": "Date"},
        "lockVersion": {"name": "Lock version", "type": "Integer"},
        "_links": {"name": "Links"},
        "_dependencies": [],
        "customField12": {"name": "Alpha", "type": "String"},
        "customComment12": {"name": "Alpha comment", "type": "String"},
    }


@pytest.mark.parametrize(
    "key",
    [
        "subject",
        "description",
        "assignee",
        "parent",
        "project",
        "type",
        "status",
        "startDate",
        "lockVersion",
        "_links",
        "_dependencies",
    ],
)
def test_a_built_in_schema_key_is_not_a_custom_field_key(key: str) -> None:
    with pytest.raises(InvalidInputError, match=f"custom field '{key}' is not available for this work package"):
        resolve_custom_field_key(_custom_schema(), key, subject="work package", is_hidden=_none_hidden)


def test_a_built_in_key_is_not_resolved_by_the_display_name_of_a_built_in_field() -> None:
    with pytest.raises(InvalidInputError, match="is not available"):
        resolve_custom_field_key(_custom_schema(), "Subject", subject="work package", is_hidden=_none_hidden)


def test_a_custom_field_named_like_a_built_in_key_resolves_to_its_own_key() -> None:
    schema = _custom_schema() | {"customField13": {"name": "Subject", "type": "String"}}

    assert (
        resolve_custom_field_key(schema, "subject", subject="work package", is_hidden=_none_hidden) == "customField13"
    )
    assert (
        resolve_custom_field_key(schema, "Subject", subject="work package", is_hidden=_none_hidden) == "customField13"
    )


def test_a_custom_field_key_keeps_its_case_insensitive_prefix_and_its_padding() -> None:
    schema = _custom_schema()

    for typed in ("customField12", "customfield12", "CUSTOMFIELD12", " CUSTOMFIELD12 "):
        assert (
            resolve_custom_field_key(schema, typed, subject="work package", is_hidden=_none_hidden) == "customField12"
        )


def test_a_comment_key_resolves_in_its_canonical_spelling_only() -> None:
    schema = _custom_schema()

    assert (
        resolve_custom_field_key(schema, "customComment12", subject="project", is_hidden=_none_hidden)
        == "customComment12"
    )
    for typed in ("customcomment12", "CUSTOMCOMMENT12"):
        with pytest.raises(InvalidInputError, match="is not available"):
            resolve_custom_field_key(schema, typed, subject="project", is_hidden=_none_hidden)


def test_a_comment_key_the_schema_does_not_hold_is_refused() -> None:
    with pytest.raises(InvalidInputError, match="custom field 'customComment13' is not available"):
        resolve_custom_field_key(_custom_schema(), "customComment13", subject="project", is_hidden=_none_hidden)


def test_a_regular_field_named_like_a_comment_key_resolves_by_its_name() -> None:
    schema = _custom_schema() | {"customField13": {"name": "CUSTOMCOMMENT99", "type": "String"}}

    assert (
        resolve_custom_field_key(schema, "customcomment99", subject="project", is_hidden=_none_hidden)
        == "customField13"
    )


@pytest.mark.parametrize("key", ["customField", "customField0", "customField012", "customField1x"])
def test_a_malformed_custom_key_is_neither_resolved_nor_taken_for_a_name(key: str) -> None:
    schema = _custom_schema() | {key: {"name": "Gamma", "type": "String"}}

    with pytest.raises(InvalidInputError, match="is not available"):
        resolve_custom_field_key(schema, key, subject="work package", is_hidden=_none_hidden)
    with pytest.raises(InvalidInputError, match="is not available"):
        resolve_custom_field_key(schema, "Gamma", subject="work package", is_hidden=_none_hidden)


def test_a_name_never_resolves_to_a_comment_entry() -> None:
    with pytest.raises(InvalidInputError, match="is not available"):
        resolve_custom_field_key(_custom_schema(), "Alpha comment", subject="project", is_hidden=_none_hidden)


def test_an_absent_canonical_key_is_not_looked_up_as_the_name_of_another_field() -> None:
    schema = _custom_schema() | {"customField13": {"name": "customField99", "type": "String"}}

    with pytest.raises(InvalidInputError, match="custom field 'customField99' is not available"):
        resolve_custom_field_key(schema, "customField99", subject="work package", is_hidden=_none_hidden)


def test_a_refusal_offers_regular_custom_fields_only_whether_the_key_or_the_name_missed() -> None:
    schema = {
        "subject": {"name": "Subject"},
        "customField12": {"name": "Alpha"},
        "customComment12": {"name": "Alpha comment"},
        "customField012": {"name": "Padded"},
    }
    expected = "OpenProject custom field '{}' is not available for this work package. Allowed custom fields: Alpha."

    for typed in ("customField99", "Ghost"):
        with pytest.raises(InvalidInputError) as raised:
            resolve_custom_field_key(schema, typed, subject="work package", is_hidden=_none_hidden)
        assert str(raised.value) == expected.format(typed)
