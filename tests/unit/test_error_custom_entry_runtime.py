"""Characterisation of the runtime judgement of a custom attribute in a server error: the attribute is what the
server named, so only the exact spelling is a custom key, and a comment is judged by its field's key and name."""

from __future__ import annotations

import dataclasses

import pytest
from _client_test_helpers import make_settings

from openproject_ce_mcp.app.errors import ServerErrorEntry
from openproject_ce_mcp.app.policies.error_fields import error_entry_hidden


def _hidden(attribute: str, *, names: dict[str, str] | None = None, **settings) -> bool:
    configured = dataclasses.replace(make_settings(), **settings)
    entry = ServerErrorEntry(attribute=attribute, code="blank", message="x")
    return error_entry_hidden(entry, entity="work_package", settings=configured, names=names)


@pytest.mark.parametrize("attribute", ["customField12", "customComment12"])
def test_a_canonical_attribute_is_judged_by_the_key_pattern(attribute: str) -> None:
    assert _hidden(attribute, hide_custom_fields=("customField12",))
    assert not _hidden(attribute, hide_custom_fields=("customField13",))


@pytest.mark.parametrize(
    "attribute",
    [" customField12", "customField12 ", "CUSTOMFIELD12", "customfield12", "CUSTOMCOMMENT12", "customField012"],
)
def test_a_padded_or_differently_cased_attribute_is_an_unknown_attribute_hidden_while_any_hide_setting_is_active(
    attribute: str,
) -> None:
    assert _hidden(attribute, hide_custom_fields=("customField13",))
    assert not _hidden(attribute)


def test_a_known_empty_name_is_judged_by_the_key_and_a_missing_name_by_the_presence_of_a_name_pattern() -> None:
    assert not _hidden("customField12", names={"customField12": ""}, hide_custom_fields=("Alpha",))
    assert _hidden("customField12", names={"customField12": ""}, hide_custom_fields=("customField12",))
    assert _hidden("customField12", names={}, hide_custom_fields=("Alpha",))
    assert not _hidden("customField12", names={}, hide_custom_fields=("customField13",))


@pytest.mark.parametrize("attribute", ["customField12", "customComment12"])
def test_a_matching_owner_name_hides_the_field_and_its_comment(attribute: str) -> None:
    assert _hidden(attribute, names={"customField12": "Alpha"}, hide_custom_fields=("Alpha",))
    assert not _hidden(attribute, names={"customField12": "Alpha"}, hide_custom_fields=("Beta",))


@pytest.mark.parametrize("attribute", ["customField13", "customComment13"])
@pytest.mark.parametrize("pattern", ["Padded Name", "_Padded__Name_"])
def test_a_name_with_padding_and_a_run_of_spaces_is_hidden_by_a_pattern_in_any_spelling(
    attribute: str, pattern: str
) -> None:
    assert _hidden(attribute, names={"customField13": " Padded  Name "}, hide_custom_fields=(pattern,))


def test_a_pattern_naming_a_comment_key_hides_its_error_entry_with_no_schema_name_in_hand() -> None:
    assert _hidden("customComment12", names=None, hide_custom_fields=("customComment12",))
    assert not _hidden("customField12", names=None, hide_custom_fields=("customComment12",))
