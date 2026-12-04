from __future__ import annotations

import dataclasses
from dataclasses import dataclass

import pytest
from _client_test_helpers import make_settings

from openproject_ce_mcp.app.errors import InvalidInputError
from openproject_ce_mcp.app.policies import hidden_fields


@dataclass
class _FakeSummary:
    id: int
    name: str
    updated_at: str | None


def test_normalize_hide_token_folds_case_and_separators() -> None:
    assert hidden_fields.normalize_hide_token("Updated-At") == "updated_at"
    assert hidden_fields.normalize_hide_token("updated at") == "updated_at"


def test_field_hidden_matches_configured_pattern() -> None:
    settings = dataclasses.replace(make_settings(), hidden_fields={"version": ("updated_at",)})
    assert hidden_fields.field_hidden("version", "updated_at", settings=settings) is True
    assert hidden_fields.field_hidden("version", "name", settings=settings) is False


def test_field_hidden_false_when_no_patterns_configured() -> None:
    settings = make_settings()
    assert hidden_fields.field_hidden("version", "updated_at", settings=settings) is False


def test_ensure_field_writable_raises_with_env_var_hint_for_hidden_field() -> None:
    settings = dataclasses.replace(make_settings(), hidden_fields={"version": ("name",)})
    with pytest.raises(InvalidInputError, match="OPENPROJECT_HIDE_VERSION_FIELDS"):
        hidden_fields.ensure_field_writable("version", "name", settings=settings)


def test_ensure_field_writable_message_is_exact() -> None:
    settings = dataclasses.replace(make_settings(), hidden_fields={"version": ("name",)})
    with pytest.raises(InvalidInputError) as raised:
        hidden_fields.ensure_field_writable("version", "name", settings=settings)
    assert (
        str(raised.value)
        == "OpenProject field 'name' is hidden by OPENPROJECT_HIDE_VERSION_FIELDS and cannot be written."
    )


def test_ensure_field_options_readable_names_the_setting_and_the_consequence() -> None:
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": ("status",)})
    with pytest.raises(InvalidInputError) as raised:
        hidden_fields.ensure_field_options_readable("work_package", "status", settings=settings)
    assert str(raised.value) == (
        "OpenProject field 'status' is hidden by OPENPROJECT_HIDE_WORK_PACKAGE_FIELDS "
        "and its allowed values are not available."
    )


def test_ensure_field_options_readable_noop_for_visible_field() -> None:
    hidden_fields.ensure_field_options_readable("work_package", "status", settings=make_settings())


def test_ensure_field_writable_noop_for_visible_field() -> None:
    settings = make_settings()
    hidden_fields.ensure_field_writable("version", "name", settings=settings)  # must not raise


def test_apply_hidden_fields_stamps_hidden_keys_without_changing_values() -> None:
    settings = dataclasses.replace(make_settings(), hidden_fields={"version": ("updated_at",)})
    summary = _FakeSummary(id=1, name="v1.0", updated_at="2026-01-01")
    stamped = hidden_fields.apply_hidden_fields("version", summary, settings=settings)
    assert stamped.updated_at == "2026-01-01"  # masking never changes field values
    assert stamped._hidden_keys == frozenset({"updated_at"})


def test_apply_hidden_fields_no_stamp_when_nothing_hidden() -> None:
    settings = make_settings()
    summary = _FakeSummary(id=1, name="v1.0", updated_at="2026-01-01")
    stamped = hidden_fields.apply_hidden_fields("version", summary, settings=settings)
    assert not hasattr(stamped, "_hidden_keys")


def test_apply_hidden_fields_passthrough_for_non_dataclass() -> None:
    settings = make_settings()
    assert hidden_fields.apply_hidden_fields("version", "not a dataclass", settings=settings) == "not a dataclass"


def test_custom_field_hidden_matches_raw_key_or_resolved_name() -> None:
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("Story points",))
    assert hidden_fields.custom_field_hidden("Story points", "customField10", settings=settings) is True
    assert hidden_fields.custom_field_hidden("Platform", "customField11", settings=settings) is False


def test_custom_field_hidden_false_when_no_patterns_configured() -> None:
    settings = make_settings()
    assert hidden_fields.custom_field_hidden("Story points", "customField10", settings=settings) is False


def test_ensure_custom_field_input_writable_raises_when_raw_key_matches() -> None:
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("Story points",))
    with pytest.raises(InvalidInputError, match="OPENPROJECT_HIDE_CUSTOM_FIELDS"):
        hidden_fields.ensure_custom_field_input_writable("Story points", entity="work_package", settings=settings)


def test_ensure_custom_field_input_writable_noop_when_raw_key_does_not_match() -> None:
    # The raw schema key "customField10" does not itself match a pattern
    # configured against the human-readable name -- only the SECOND gate,
    # ensure_custom_field_writable (post schema-resolution), can catch this.
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("Story points",))
    hidden_fields.ensure_custom_field_input_writable(
        "customField10", entity="work_package", settings=settings
    )  # must not raise


def test_ensure_custom_field_writable_raises_when_resolved_name_matches() -> None:
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("Story points",))
    with pytest.raises(InvalidInputError, match="OPENPROJECT_HIDE_CUSTOM_FIELDS"):
        hidden_fields.ensure_custom_field_writable(
            "Story points", "customField10", settings=settings, typed="Story points", names={}
        )


def test_ensure_custom_field_writable_noop_for_visible_field() -> None:
    settings = make_settings()
    hidden_fields.ensure_custom_field_writable(
        "Story points", "customField10", settings=settings, typed="Story points", names={}
    )  # must not raise


def test_the_refusal_to_write_a_hidden_custom_field_names_what_the_caller_typed_not_the_schema_title() -> None:
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("Secret*",))

    with pytest.raises(InvalidInputError) as refused:
        hidden_fields.ensure_custom_field_writable(
            "Secret salary", "customField7", settings=settings, typed="customField7", names={}
        )

    assert "customField7" in str(refused.value)
    assert "Secret salary" not in str(refused.value)


@pytest.mark.parametrize(
    "key", [" customField12", "customField12 ", "CUSTOMFIELD12", "customfield12", "customcomment12"]
)
def test_custom_field_key_hidden_reads_a_server_key_in_its_exact_spelling_only(key: str) -> None:
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("customField12",))

    assert hidden_fields.custom_field_key_hidden("customField12", entity="project", settings=settings) is True
    assert hidden_fields.custom_field_key_hidden(key, entity="project", settings=settings) is False


@pytest.mark.parametrize("pattern", ["Padded__Name", "Padded_Name", "_Padded__Name_"])
def test_custom_field_hidden_judges_a_name_as_sent_stripped_and_collapsed(pattern: str) -> None:
    settings = dataclasses.replace(make_settings(), hide_custom_fields=(pattern,))

    assert hidden_fields.custom_field_hidden(" Padded  Name ", "customField12", settings=settings) is True
    assert hidden_fields.custom_field_hidden("Other", "customField12", settings=settings) is False
