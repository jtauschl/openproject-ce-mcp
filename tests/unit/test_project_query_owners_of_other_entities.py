"""A project sort whose value another entity shows is closed by that entity's setting too.

The project row shows its own `updated_at`, not the latest `updated_at` of its work packages, time entries and
meetings that `latest_activity_at` orders by; not the attachment sizes that `required_disk_space` adds up; not the active phase of
one definition that `project_phase_<id>` joins. The server orders by those values, so the setting of the entity that
shows each of them has to close the sort.

The expectation is a literal table here, not read from `OTHER_ENTITY_OWNERS_OF_COLUMN`: a removed row fails a test
instead of removing its own case. Stated boundary: the order definitions were read in the server source for 16.0 to
17.9; a value no entity shows (the news, wiki and forum timestamps, the repository bytes, the phase dates) has no
owner and cannot be hidden.
"""

from __future__ import annotations

import dataclasses

import pytest
from _client_test_helpers import make_settings

from openproject_ce_mcp import models
from openproject_ce_mcp.app.errors import InvalidInputError
from openproject_ce_mcp.app.policies.project_query_policy import ensure_query_allowed
from openproject_ce_mcp.config import HIDE_FIELD_ENV_BY_ENTITY
from openproject_ce_mcp.project_columns import OTHER_ENTITY_OWNERS_OF_COLUMN, owner_key

COLUMN_PAIRS = {
    "latest_activity_at": {
        ("project", "updated_at"),
        ("work_package", "updated_at"),
        ("time_entry", "updated_at"),
        ("meeting", "updated_at"),
        ("revision", "created_at"),
    },
    "required_disk_space": {("attachment", "file_size_bytes")},
    "project_phase_<id>": {
        ("project_phase", "active"),
        ("project_phase", "phase_definition_id"),
        ("project_phase", "phase_definition"),
    },
}
# The class that carries the field of each entity here.
SUMMARY_OF = {
    "project": models.ProjectSummary,
    "work_package": models.WorkPackageSummary,
    "time_entry": models.TimeEntrySummary,
    "meeting": models.MeetingSummary,
    "revision": models.RevisionSummary,
    "attachment": models.AttachmentSummary,
    "project_phase": models.ProjectPhase,
}
# The sort key a caller types for each column; a project phase key carries the id of its definition.
TYPED = {"latest_activity_at": "latest_activity_at", "required_disk_space": "required_disk_space"}
TYPED["project_phase_<id>"] = "project_phase_7"


def _hiding(entity: str, *fields: str):
    return dataclasses.replace(make_settings(), hidden_fields={entity: tuple(fields)})


def _refusal(entity: str, field: str, name: str) -> str:
    return (
        f"OpenProject {entity.replace('_', ' ')} field '{field}' is hidden by {HIDE_FIELD_ENV_BY_ENTITY[entity]} "
        f"and cannot be used to sort ('{name}')."
    )


def test_the_pair_table_is_the_one_written_here() -> None:
    assert {column: set(pairs) for column, pairs in OTHER_ENTITY_OWNERS_OF_COLUMN.items()} == COLUMN_PAIRS


@pytest.mark.parametrize(("entity", "field"), sorted({pair for pairs in COLUMN_PAIRS.values() for pair in pairs}))
def test_every_pair_names_an_entity_with_a_setting_and_a_field_of_its_result_class(entity: str, field: str) -> None:
    assert entity in HIDE_FIELD_ENV_BY_ENTITY
    assert field in {f.name for f in dataclasses.fields(SUMMARY_OF[entity])}


@pytest.mark.parametrize(
    ("column", "entity", "field"),
    [(column, entity, field) for column, pairs in sorted(COLUMN_PAIRS.items()) for entity, field in sorted(pairs)],
)
def test_a_sort_whose_value_another_entity_shows_is_closed_by_that_entity(column: str, entity: str, field: str) -> None:
    typed = TYPED[column]
    with pytest.raises(InvalidInputError) as refusal:
        ensure_query_allowed(settings=_hiding(entity, field), filters=[], sort_fields=[typed])

    assert str(refusal.value) == _refusal(entity, field, typed)
    owned = {f for e, f in COLUMN_PAIRS[column] if e == entity}
    unrelated = next(f.name for f in dataclasses.fields(SUMMARY_OF[entity]) if f.name not in owned)
    ensure_query_allowed(settings=_hiding(entity, unrelated), filters=[], sort_fields=[typed])


def test_a_sort_that_no_setting_closes_is_served() -> None:
    for typed in TYPED.values():
        ensure_query_allowed(settings=make_settings(), filters=[], sort_fields=[typed])


@pytest.mark.parametrize(
    ("typed", "key"),
    [
        ("latest_activity_at", "latest_activity_at"),
        ("project_phase_7", "project_phase_<id>"),
        ("project_phase_120", "project_phase_<id>"),
        ("name", "name"),
        ("cf_3", "cf_3"),
    ],
)
def test_the_owner_key_of_a_typed_column(typed: str, key: str) -> None:
    assert owner_key(typed) == key
