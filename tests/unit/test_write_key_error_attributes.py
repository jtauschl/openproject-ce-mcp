"""The error release of the nine entities whose server messages are static text keyed by attribute.

Before the declaration every attributed error of these entities was redacted under any hide setting (the entity had
no row in `ERROR_KEYS`). `ERROR_ATTRIBUTES` names, per entity, the attributes whose message is judged by their own
owners; a hidden owner still redacts the entry, `base` and every attribute not in the table stay redacted."""

from __future__ import annotations

import dataclasses

import pytest
from _client_test_helpers import make_settings

from openproject_ce_mcp.app.errors import ServerErrorEntry
from openproject_ce_mcp.app.policies.error_fields import ERROR_ATTRIBUTES, error_entry_hidden

_UNRELATED = "created_at"


def _entry(attribute: str | None) -> ServerErrorEntry:
    return ServerErrorEntry(attribute=attribute, code="Invalid", message="m")


def _settings(entity: str, *patterns: str):
    return dataclasses.replace(make_settings(), hidden_fields={entity: tuple(patterns)})


_ROWS = [
    (entity, attribute, owners)
    for entity, table in sorted(ERROR_ATTRIBUTES.items())
    for attribute, owners in sorted(table.items())
]


# Written out in full so that a dropped or added owner fails here, not only an owner the per-row tests happen to name.
_EXPECTED_TABLE: dict[str, dict[str, tuple[str, ...]]] = {
    "document": {
        "title": ("title",),
    },
    "emoji_reaction": {
        "reactable": (),
        "user": ("users",),
    },
    "meeting_agenda_item": {
        "durationInMinutes": ("duration_in_minutes",),
        "itemType": ("item_type",),
        "meeting": ("meeting_id",),
        "title": ("title", "item_type"),
        "workPackage": ("work_package_id", "item_type"),
    },
    "meeting_outcome": {
        "kind": ("kind",),
        "meetingAgendaItem": ("meeting_agenda_item_id",),
        "notes": ("notes", "kind"),
        "workPackage": ("work_package_id", "kind"),
    },
    "meeting_section": {
        "meeting": ("meeting_id",),
        "title": ("title", "backlog"),
    },
    "news": {
        "project": ("project_id", "project"),
        "summary": ("summary",),
        "title": ("title",),
    },
    "reminder": {
        "creator": ("creator",),
        "note": ("note",),
        "remindAt": ("remind_at",),
        "remindable": ("work_package_id",),
    },
    "user_non_working_time": {
        "endDate": ("end_date", "start_date"),
        "startDate": ("start_date", "end_date"),
    },
    "user_working_hours": {
        "availabilityFactor": ("availability_factor",),
        "days": (
            "monday_hours",
            "tuesday_hours",
            "wednesday_hours",
            "thursday_hours",
            "friday_hours",
            "saturday_hours",
            "sunday_hours",
        ),
        "fridayHours": ("friday_hours",),
        "mondayHours": ("monday_hours",),
        "saturdayHours": ("saturday_hours",),
        "sundayHours": ("sunday_hours",),
        "thursdayHours": ("thursday_hours",),
        "tuesdayHours": ("tuesday_hours",),
        "validFrom": ("valid_from",),
        "wednesdayHours": ("wednesday_hours",),
    },
}


def test_the_table_is_exactly_the_reviewed_one() -> None:
    assert ERROR_ATTRIBUTES == _EXPECTED_TABLE


@pytest.mark.parametrize(("entity", "attribute", "owners"), _ROWS)
def test_an_attribute_error_is_shown_under_the_hide_of_an_unrelated_field(
    entity: str, attribute: str, owners: tuple[str, ...]
) -> None:
    assert error_entry_hidden(_entry(attribute), entity=entity, settings=_settings(entity, _UNRELATED)) is False


@pytest.mark.parametrize(("entity", "attribute", "owners"), [row for row in _ROWS if row[2]])
def test_every_owner_of_an_attribute_redacts_its_error_when_hidden(
    entity: str, attribute: str, owners: tuple[str, ...]
) -> None:
    for owner in owners:
        assert error_entry_hidden(_entry(attribute), entity=entity, settings=_settings(entity, owner)) is True, owner


def test_a_locator_row_is_never_redacted() -> None:
    assert ERROR_ATTRIBUTES["emoji_reaction"]["reactable"] == ()
    settings = _settings("emoji_reaction", "*")
    assert error_entry_hidden(_entry("reactable"), entity="emoji_reaction", settings=settings) is False


@pytest.mark.parametrize("entity", sorted(ERROR_ATTRIBUTES))
def test_base_errors_stay_redacted_under_any_hide(entity: str) -> None:
    assert error_entry_hidden(_entry("base"), entity=entity, settings=_settings(entity, _UNRELATED)) is True
    assert error_entry_hidden(_entry("base"), entity=entity, settings=make_settings()) is False


@pytest.mark.parametrize("entity", sorted(ERROR_ATTRIBUTES))
def test_an_attribute_the_table_does_not_list_and_an_entry_without_attribute_stay_redacted(entity: str) -> None:
    settings = _settings(entity, _UNRELATED)
    assert error_entry_hidden(_entry("somethingNew"), entity=entity, settings=settings) is True
    assert error_entry_hidden(_entry(None), entity=entity, settings=settings) is True


@pytest.mark.parametrize(
    ("entity", "attribute"),
    [
        ("meeting_agenda_item", "meetingSection"),
        ("meeting_agenda_item", "presenter"),
        ("meeting_section", "position"),
        ("meeting_outcome", "base"),
        ("document", "attachments"),
        ("user_non_working_time", "user"),
    ],
)
def test_the_excluded_class_stays_redacted(entity: str, attribute: str) -> None:
    assert error_entry_hidden(_entry(attribute), entity=entity, settings=_settings(entity, _UNRELATED)) is True


def test_nothing_is_redacted_while_no_hide_is_active() -> None:
    for entity, attribute, _ in _ROWS:
        assert error_entry_hidden(_entry(attribute), entity=entity, settings=make_settings()) is False
