"""A key a server names that starts like a custom key but is none (padded, other case, a non-ASCII digit) is
hidden in previews and results as soon as any hide setting is active, as an unknown attribute of an error is."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest
from _client_test_helpers import make_settings

from openproject_ce_mcp.app.services._custom_field_masking import (
    mask_custom_field_values,
    without_hidden_custom_fields,
)
from openproject_ce_mcp.app.services._payload_masking import shown_payload

LOOKALIKES = ["customField1١", "customComment2٣", " customField12", "CUSTOMFIELD12", "customfield12", "customField012"]


@pytest.mark.parametrize("key", LOOKALIKES)
@pytest.mark.parametrize("hidden", [{"hide_custom_fields": ("custom*",)}, {"hide_custom_fields": ("customField13",)}])
def test_a_lookalike_key_is_hidden_from_a_preview_payload_while_a_hide_setting_is_active(
    key: str, hidden: dict
) -> None:
    settings = dataclasses.replace(make_settings(), **hidden)

    shown = shown_payload(
        {key: "SECRET", "name": "n", "_links": {key: {"href": "/x"}}}, entity="project", settings=settings
    )

    assert shown == {"name": "n", "_links": {}}


@pytest.mark.parametrize("key", LOOKALIKES)
@pytest.mark.parametrize("hidden", [{"project": ("description",)}, {"work_package": ("description",)}])
def test_a_lookalike_key_is_hidden_while_any_other_hide_setting_is_active(key: str, hidden: dict) -> None:
    settings = dataclasses.replace(make_settings(), hidden_fields=hidden)

    assert shown_payload({key: "SECRET", "name": "n"}, entity="project", settings=settings) == {"name": "n"}


@pytest.mark.parametrize("key", LOOKALIKES)
def test_a_lookalike_key_is_left_alone_when_nothing_is_hidden(key: str) -> None:
    payload = {key: "v", "name": "n"}

    assert shown_payload(payload, entity="project", settings=make_settings()) == payload


@dataclasses.dataclass
class _Carrier:
    custom_fields: dict[str, Any] | None = None
    custom_fields_truncated: bool = False
    custom_comments: dict[str, str] | None = None
    custom_comments_truncated: bool = False


@pytest.mark.parametrize("key", LOOKALIKES)
def test_the_write_payload_mask_hides_a_lookalike_at_the_top_level_and_under_links(key: str) -> None:
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("customField13",))

    shown = without_hidden_custom_fields(
        {key: "SECRET", "customField14": "ok", "_links": {key: {"href": "/x"}}}, entity="project", settings=settings
    )

    assert shown == {"customField14": "ok", "_links": {}}


@pytest.mark.parametrize("key", LOOKALIKES)
def test_the_result_mask_hides_a_lookalike_value_and_comment(key: str) -> None:
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("customField13",))
    carrier = _Carrier(custom_fields={key: "SECRET", "customField14": "ok"}, custom_comments={key: "SECRET note"})

    masked = mask_custom_field_values(carrier, entity="project", settings=settings)

    assert masked.custom_fields == {"customField14": "ok"}
    assert masked.custom_comments is None


def test_a_canonical_key_is_still_judged_by_its_own_pattern() -> None:
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("customField12",))

    shown = without_hidden_custom_fields(
        {"customField12": "SECRET", "customField13": "visible"}, entity="project", settings=settings
    )

    assert shown == {"customField13": "visible"}
