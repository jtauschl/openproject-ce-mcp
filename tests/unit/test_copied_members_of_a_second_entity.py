"""A result member that copies a value of a second entity is left out when that entity's field is hidden.

Each case fills the copied member, stamps the record the way a service does and serializes it, so the check does
not depend on a tool call that a filter refusal would stop before the stamp.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest
from _client_test_helpers import _base_settings

from openproject_ce_mcp import models
from openproject_ce_mcp.app.services._payload_masking import stamp_result
from openproject_ce_mcp.presentation import _to_payload

# A derived member of a work package takes its value from the field of its descendants: member -> the fields.
DERIVED = {
    "derived_estimated_time": ("estimated_time",),
    "derived_remaining_time": ("remaining_time",),
    "derived_start_date": ("start_date", "due_date"),
    "derived_due_date": ("start_date", "due_date"),
    "derived_percentage_done": ("estimated_time", "remaining_time", "percentage_done"),
}

# (class, member, the entity and field whose hiding must remove the member)
COPIES = [
    *[
        (work_package_class, member, "work_package", field)
        for work_package_class in ("WorkPackageSummary", "WorkPackageDetail")
        for member, fields in DERIVED.items()
        for field in fields
    ],
    ("RecurringMeetingOccurrenceSummary", "state", "meeting", "state"),
    ("WorkPackageSummary", "spent_time", "time_entry", "hours"),
    ("WorkPackageDetail", "spent_time", "time_entry", "hours"),
    ("WorkPackageCostsByTypeElement", "spent_units", "cost_entry", "spent_units"),
    ("RecurringMeetingSummary", "location", "meeting", "location"),
    ("RecurringMeetingSummary", "duration", "meeting", "duration"),
    ("RecurringMeetingSummary", "notify", "meeting", "notify"),
    ("WorkPackageCostsByTypeElement", "cost_type", "cost_entry", "cost_type"),
    ("WorkPackageCostsByTypeElement", "cost_type_id", "cost_entry", "cost_type"),
    ("ProjectPhase", "name", "project_phase_definition", "name"),
    ("ProjectPhase", "phase_definition", "project_phase_definition", "name"),
    *[
        (view_class, member, "board", owner)
        for view_class in ("ViewSummary", "ViewDetail")
        for member, owner in (
            ("name", "name"),
            ("query", "name"),
            ("public", "public"),
            ("starred", "starred"),
            ("project_id", "project_id"),
            ("project", "project"),
        )
    ],
]


def _populated(class_name: str, member: str | None = None) -> Any:
    cls = getattr(models, class_name)
    values: dict[str, Any] = {} if member is None else {member: "x"}
    for field in dataclasses.fields(cls):
        if field.name in values:
            continue
        if field.default is not dataclasses.MISSING or field.default_factory is not dataclasses.MISSING:
            continue
        values[field.name] = "x"
    return cls(**values)


def _hiding(entity: str, field: str):
    return dataclasses.replace(_base_settings(), hidden_fields={entity: (field,)})


@pytest.mark.parametrize(("class_name", "member", "entity", "field"), COPIES)
def test_the_member_is_left_out_when_the_second_entity_hides_the_field(
    class_name: str, member: str, entity: str, field: str
) -> None:
    record = stamp_result(_populated(class_name, member), settings=_hiding(entity, field))

    assert member not in _to_payload(record)


@pytest.mark.parametrize(("class_name", "member", "entity", "field"), COPIES)
def test_the_member_stays_when_nothing_or_something_else_is_hidden(
    class_name: str, member: str, entity: str, field: str
) -> None:
    other = "id" if field != "id" else "name"
    for settings in (_base_settings(), _hiding(entity, other)):
        record = stamp_result(_populated(class_name, member), settings=settings)

        assert _to_payload(record)[member] == "x"


# (write result class, the record class it carries in `result`, the member, the entity and field)
WRITE_RESULTS = [
    ("WorkPackageWriteResult", "WorkPackageDetail", "spent_time", "time_entry", "hours"),
    *[
        ("WorkPackageWriteResult", "WorkPackageDetail", member, "work_package", field)
        for member, fields in DERIVED.items()
        for field in fields
    ],
    ("RecurringMeetingWriteResult", "RecurringMeetingSummary", "location", "meeting", "location"),
    ("RecurringMeetingWriteResult", "RecurringMeetingSummary", "duration", "meeting", "duration"),
    ("RecurringMeetingWriteResult", "RecurringMeetingSummary", "notify", "meeting", "notify"),
]


def _confirmed(write_class: str, record_class: str, member: str) -> Any:
    return dataclasses.replace(_populated(write_class), result=_populated(record_class, member))


@pytest.mark.parametrize(("write_class", "record_class", "member", "entity", "field"), WRITE_RESULTS)
def test_a_confirmed_write_result_leaves_the_copied_member_out_too(
    write_class: str, record_class: str, member: str, entity: str, field: str
) -> None:
    visible = _to_payload(stamp_result(_confirmed(write_class, record_class, member), settings=_base_settings()))
    hidden = _to_payload(stamp_result(_confirmed(write_class, record_class, member), settings=_hiding(entity, field)))

    assert visible["result"][member] == "x"
    assert member not in hidden["result"]


def test_the_docs_name_every_derived_member_and_every_field_it_goes_with() -> None:
    """Stated boundary: the bullet names the member and its fields, not that the sentence pairs them correctly."""
    from pathlib import Path

    text = (Path(__file__).resolve().parents[2] / "docs" / "field-hiding.md").read_text(encoding="utf-8")
    start = text.index("- **A member that copies, sums or derives a field of a second entity or of other records**")
    bullet = text[start : text.index("\n- **", start + 1)]

    flags = {
        "inferred_is_project_admin": ("role_names", "membership"),
        "inferred_can_edit_project": ("role_names", "can_update", "membership"),
        "inferred_can_manage_memberships": ("role_names", "can_update", "can_update_immediately", "membership"),
    }
    named = {**DERIVED, **flags}
    missing = [name for member, fields in named.items() for name in (member, *fields) if f"`{name}`" not in bullet]

    assert missing == []
