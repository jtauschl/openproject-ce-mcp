"""A filter parameter that selects by a hidden field is refused, and the table says by which fields.

`filter_policy.FILTER_FIELDS` maps a (tool, parameter) to the entity and the result fields the parameter selects
by. The rows are written out a second time here, independent of the module, so a dropped or wrong field fails.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest
from _entity_fields import entity_fields

from openproject_ce_mcp import models
from openproject_ce_mcp.app.errors import InvalidInputError
from openproject_ce_mcp.app.policies import filter_policy
from openproject_ce_mcp.app.policies.identity_fields import READ_IDENTITY_FIELDS
from openproject_ce_mcp.app.policies.payload_fields import COUPLED_FIELDS
from openproject_ce_mcp.config import HIDE_FIELD_ENV_BY_ENTITY

# The tools that resolve `users/{ref}` by a typed value: the server matches the id or the login, so a login that the
# caller types selects by the login, and a canonical id or `me` does not.
LOGIN_ROWS: tuple[tuple[str, str], ...] = (
    ("get_user", "user"),
    ("get_user_working_hours", "user_ref"),
    ("list_user_working_hours", "user_ref"),
    ("list_user_non_working_times", "user_ref"),
    ("create_user_working_hours", "user_ref"),
    ("update_user_working_hours", "user_ref"),
    ("delete_user_working_hours", "user_ref"),
    ("create_user_non_working_time", "user_ref"),
    ("update_user_non_working_time", "user_ref"),
    ("delete_user_non_working_time", "user_ref"),
)

# (tool, parameter) -> (entity, the fields it selects by, whether the default selects too)
EXPECTED: dict[tuple[str, str], tuple[str, tuple[str, ...], bool]] = {
    ("list_users", "search"): ("user", ("name", "login", "email"), False),
    **dict.fromkeys(LOGIN_ROWS, ("user", ("login",), False)),
    ("list_principals", "search"): ("principal", ("name",), False),
    ("list_groups", "search"): ("group", ("name",), False),
    ("list_boards", "project"): ("board", ("project_id", "project"), False),
    ("list_boards", "search"): ("board", ("name",), False),
    ("list_documents", "project"): ("document", ("project_id", "project"), False),
    ("list_documents", "search"): ("document", ("title",), False),
    ("list_news", "project"): ("news", ("project_id", "project"), False),
    ("list_news", "search"): ("news", ("title", "summary"), False),
    ("list_views", "project"): ("view", ("project_id", "project"), False),
    ("list_views", "type"): ("view", ("type",), False),
    ("list_views", "search"): ("view", ("name", "query"), False),
    ("list_versions", "project"): ("version", ("defining_project", "sharing"), False),
    ("list_versions", "search"): ("version", ("name",), False),
    ("list_sprints", "project"): ("sprint", ("defining_workspace_id", "defining_workspace"), False),
    ("list_sprints", "search"): ("sprint", ("name",), False),
    ("list_types", "project"): ("project_work_package_context", ("available_types",), False),
    ("list_query_filter_instance_schemas", "project"): ("project_work_package_context", ("available_types",), False),
    ("list_backlog_buckets", "project"): ("backlog_bucket", ("defining_workspace_id", "defining_workspace"), False),
    ("list_backlog_buckets", "search"): ("backlog_bucket", ("name",), False),
    ("get_category", "project"): ("category", ("project_id", "project"), False),
    ("list_grids", "scope"): ("grid", ("scope",), False),
    ("list_work_package_attachments", "include_images"): ("attachment", ("content_type", "file_size_bytes"), False),
    ("list_project_storages", "project"): ("project_storage", ("project_id", "project"), False),
    ("list_time_entries", "project"): ("time_entry", ("project",), False),
    ("list_time_entries", "work_package_id"): ("time_entry", ("entity_type", "entity_id"), False),
    ("list_time_entries", "user"): ("time_entry", ("user", "user_id"), False),
    ("list_time_entries", "spent_on_from"): ("time_entry", ("spent_on",), False),
    ("list_time_entries", "spent_on_to"): ("time_entry", ("spent_on",), False),
    ("list_meetings", "project"): ("meeting", ("project_id", "project"), False),
    ("list_meetings", "title"): ("meeting", ("title",), False),
    ("list_recurring_meetings", "project"): ("recurring_meeting", ("project_id", "project"), False),
    ("list_recurring_meeting_occurrences", "filter"): ("recurring_meeting", ("start_time", "state"), True),
    ("list_notifications", "unread_only"): ("notification", ("read",), False),
    ("list_relations", "relation_type"): ("relation", ("type",), False),
    ("list_capabilities", "project"): ("capability", ("context",), False),
    ("list_non_working_days", "year"): ("non_working_day", ("date",), True),
    ("list_user_non_working_times", "year"): ("user_non_working_time", ("start_date", "end_date"), True),
    # The typeahead filter of the server; the same owners as the stored filter `typeahead`.
    ("list_work_package_available_relation_candidates", "query"): (
        "work_package",
        ("subject", "id", "display_id", "project", "type", "status"),
        False,
    ),
    # The server filters by `relatable` of type `relates` when no type is given.
    ("list_work_package_available_relation_candidates", "relation_type"): (
        "relation",
        ("type", "from_id", "to_id"),
        True,
    ),
}

# The other owners of the same value in the result: the start time of an occurrence is also the meeting's. The rest
# are the facts the occurrence selection depends on without any occurrence member showing them: the state and the
# end of a materialized meeting, whether it is a template, the duration of a meeting and of its series template, and
# the schedule fields that generate the planned times, and the working weekdays and non-working dates that a
# `working_days` series skips. The project rows: the facts the server's selection by a project
# reads and that no field of the selected records shows (where the project sits, whether it is active, the work
# packages of the project and their sprints).
HIERARCHY = (("project", "parent_id"), ("project", "parent_name"), ("project", "ancestors"))

ALSO: dict[tuple[str, str], tuple[tuple[str, str], ...]] = {
    ("list_meetings", "title"): (("recurring_meeting", "title"),),
    ("list_views", "project"): (("board", "project_id"), ("board", "project")),
    ("list_views", "search"): (("board", "name"),),
    ("list_versions", "project"): (
        *HIERARCHY,
        ("project", "active"),
        ("project_work_package_context", "available_versions"),
    ),
    ("list_sprints", "project"): (
        *HIERARCHY,
        ("project", "active"),
        ("work_package", "sprint"),
        ("work_package", "project"),
    ),
    ("list_query_filter_instance_schemas", "project"): (
        *HIERARCHY,
        ("project", "active"),
        ("work_package", "project"),
    ),
    ("list_recurring_meeting_occurrences", "filter"): (
        ("meeting", "start_time"),
        ("meeting", "state"),
        ("meeting", "duration"),
        ("meeting", "end_time"),
        ("meeting", "template"),
        ("recurring_meeting", "duration"),
        ("recurring_meeting", "frequency"),
        ("recurring_meeting", "monthly_day"),
        ("recurring_meeting", "monthly_ordinal"),
        ("recurring_meeting", "monthly_weekday"),
        ("recurring_meeting", "interval"),
        ("recurring_meeting", "end_after"),
        ("recurring_meeting", "end_date"),
        ("recurring_meeting", "iterations"),
        ("recurring_meeting", "time_zone"),
        ("working_day", "working"),
        ("working_day", "day_of_week"),
        ("non_working_day", "date"),
    ),
    ("list_work_package_available_relation_candidates", "query"): (("status", "is_closed"),),
    ("list_work_package_available_relation_candidates", "relation_type"): (
        ("work_package", "parent_id"),
        ("work_package", "ancestors"),
        ("work_package", "children"),
        ("work_package", "project"),
    ),
}

# A value that makes the parameter carry a value for the tool, for the cases that call the policy directly.
VALUE = {
    "search": "x",
    "project": "demo",
    "type": "wiki",
    "scope": "/my/page",
    "include_images": True,
    "work_package_id": 5,
    "user": "7",
    "spent_on_from": "2030-01-01",
    "spent_on_to": "2030-12-31",
    "filter": "upcoming",
    "unread_only": True,
    "relation_type": "blocks",
    "year": 2030,
    "title": "x",
    "query": "x",
    "recurring_meeting_id": 7,
}

# A parameter that selects by the value it carries needs a value of that kind: a login is not an id.
VALUE_OF: dict[tuple[str, str], Any] = dict.fromkeys(LOGIN_ROWS, "jdoe")


def value_of(tool: str, parameter: str) -> Any:
    return VALUE_OF[(tool, parameter)] if (tool, parameter) in VALUE_OF else VALUE[parameter]


# The dataclass that carries the fields of each entity here; the occurrences are rows of their own.
RECORD_OF = {
    ("user", "list_users"): "UserSummary",
    ("user", "get_user"): "UserDetail",
    **{("user", tool): "UserSummary" for tool, _ in LOGIN_ROWS if tool != "get_user"},
    ("principal", "list_principals"): "PrincipalSummary",
    ("group", "list_groups"): "GroupSummary",
    ("board", "list_boards"): "BoardSummary",
    ("document", "list_documents"): "DocumentSummary",
    ("news", "list_news"): "NewsSummary",
    ("view", "list_views"): "ViewSummary",
    ("version", "list_versions"): "VersionSummary",
    ("sprint", "list_sprints"): "SprintSummary",
    ("project_work_package_context", "list_types"): "ProjectWorkPackageContext",
    ("project_work_package_context", "list_query_filter_instance_schemas"): "ProjectWorkPackageContext",
    ("backlog_bucket", "list_backlog_buckets"): "BacklogBucketSummary",
    ("category", "get_category"): "CategorySummary",
    ("grid", "list_grids"): "GridSummary",
    ("attachment", "list_work_package_attachments"): "AttachmentSummary",
    ("project_storage", "list_project_storages"): "ProjectStorageSummary",
    ("time_entry", "list_time_entries"): "TimeEntrySummary",
    ("meeting", "list_meetings"): "MeetingSummary",
    ("recurring_meeting", "list_recurring_meetings"): "RecurringMeetingSummary",
    ("recurring_meeting", "list_recurring_meeting_occurrences"): "RecurringMeetingOccurrenceSummary",
    ("notification", "list_notifications"): "NotificationSummary",
    ("relation", "list_relations"): "RelationSummary",
    ("capability", "list_capabilities"): "CapabilitySummary",
    ("non_working_day", "list_non_working_days"): "NonWorkingDay",
    ("user_non_working_time", "list_user_non_working_times"): "UserNonWorkingTimeSummary",
    # The entity record, not the narrow candidate row: the hide setting is the one of the work package.
    ("work_package", "list_work_package_available_relation_candidates"): "WorkPackageSummary",
    ("relation", "list_work_package_available_relation_candidates"): "RelationSummary",
}


def _hiding(entity: str, *fields: str):
    from _client_test_helpers import _base_settings

    return dataclasses.replace(_base_settings(), hidden_fields={entity: tuple(fields)})


def test_the_table_is_the_one_written_here() -> None:
    actual = {key: (row.entity, row.fields, row.always) for key, row in filter_policy.FILTER_FIELDS.items()}

    assert actual == EXPECTED
    assert {key: row.also for key, row in filter_policy.FILTER_FIELDS.items() if row.also} == ALSO


def test_every_row_names_a_hide_entity_and_fields_of_the_record_that_shows_the_filtered_fact() -> None:
    for (tool, parameter), (entity, fields, _) in EXPECTED.items():
        assert entity in HIDE_FIELD_ENV_BY_ENTITY, (tool, parameter)
        record = getattr(models, RECORD_OF[(entity, tool)])
        known = {field.name for field in dataclasses.fields(record)}
        assert set(fields) <= known, (tool, parameter, sorted(set(fields) - known))


@pytest.mark.parametrize(
    ("tool", "parameter", "field"),
    [(tool, parameter, field) for (tool, parameter), (_, fields, _) in EXPECTED.items() for field in fields],
)
def test_a_field_hidden_alone_refuses_the_parameter_with_the_exact_text(tool: str, parameter: str, field: str) -> None:
    entity = EXPECTED[(tool, parameter)][0]
    settings = _hiding(entity, field)

    with pytest.raises(InvalidInputError) as refusal:
        filter_policy.ensure_filter_allowed(tool, settings=settings, **{parameter: value_of(tool, parameter)})

    assert str(refusal.value) == (
        f"OpenProject {entity.replace('_', ' ')} field '{field}' is hidden by {HIDE_FIELD_ENV_BY_ENTITY[entity]} "
        f"and cannot be used to filter ('{parameter}')."
    )


@pytest.mark.parametrize(("tool", "parameter"), sorted(EXPECTED))
def test_another_hidden_field_of_the_entity_or_nothing_hidden_refuses_nothing(tool: str, parameter: str) -> None:
    from _client_test_helpers import _base_settings

    entity, fields, _ = EXPECTED[(tool, parameter)]
    record = getattr(models, RECORD_OF[(entity, tool)])
    others = [f.name for f in dataclasses.fields(record) if f.name not in fields]
    assert others, (tool, parameter)

    filter_policy.ensure_filter_allowed(tool, settings=_base_settings(), **{parameter: value_of(tool, parameter)})
    filter_policy.ensure_filter_allowed(
        tool, settings=_hiding(entity, others[0]), **{parameter: value_of(tool, parameter)}
    )


@pytest.mark.parametrize(("tool", "parameter"), sorted(EXPECTED))
def test_a_parameter_that_carries_no_value_refuses_nothing_unless_its_default_selects(
    tool: str, parameter: str
) -> None:
    entity, fields, always = EXPECTED[(tool, parameter)]
    # Another row of the tool that selects by its default refuses the tool for the owners it shares with this row.
    shared = {
        owner
        for (other_tool, other_parameter), (other_entity, other_fields, other_always) in EXPECTED.items()
        if other_tool == tool and other_always and other_parameter != parameter
        for owner in [(other_entity, f) for f in other_fields] + list(ALSO.get((other_tool, other_parameter), ()))
    }
    hidden = [f for f in fields if always or (entity, f) not in shared]
    assert hidden, (tool, parameter)
    settings = _hiding(entity, *hidden)

    for empty in (None, "", [], False):
        if always:
            with pytest.raises(InvalidInputError):
                filter_policy.ensure_filter_allowed(tool, settings=settings, **{parameter: empty})
        else:
            filter_policy.ensure_filter_allowed(tool, settings=settings, **{parameter: empty})


def test_the_wildcard_refuses_every_row() -> None:
    from _client_test_helpers import _base_settings

    for (tool, parameter), (entity, _, _) in EXPECTED.items():
        settings = dataclasses.replace(_base_settings(), hidden_fields={entity: ("*",)})
        with pytest.raises(InvalidInputError):
            filter_policy.ensure_filter_allowed(tool, settings=settings, **{parameter: value_of(tool, parameter)})


def test_the_key_is_the_tool_and_the_parameter_not_the_entity_or_the_name() -> None:
    category = _hiding("category", "project_id")
    meeting = _hiding("recurring_meeting", "start_time")

    # `list_categories.project` is a required container and not in the table; `get_category.project` is a filter.
    filter_policy.ensure_filter_allowed("list_categories", settings=category, project="demo")
    with pytest.raises(InvalidInputError):
        filter_policy.ensure_filter_allowed("get_category", settings=category, project="demo")
    # The occurrences select by their default; the lists of meetings of the same entity select by nothing here.
    filter_policy.ensure_filter_allowed("list_recurring_meetings", settings=meeting)
    with pytest.raises(InvalidInputError):
        filter_policy.ensure_filter_allowed("list_recurring_meeting_occurrences", settings=meeting)


def test_a_coupled_pair_refuses_when_either_member_is_hidden() -> None:
    for hidden in ("user", "user_id"):
        with pytest.raises(InvalidInputError, match=f"field '{hidden}'"):
            filter_policy.ensure_filter_allowed("list_time_entries", settings=_hiding("time_entry", hidden), user="7")


@pytest.mark.parametrize(
    ("tool", "parameter", "entity", "field"),
    [(tool, parameter, entity, field) for (tool, parameter), owners in ALSO.items() for entity, field in owners],
)
def test_every_further_owner_of_a_filter_refuses_the_parameter_too(
    tool: str, parameter: str, entity: str, field: str
) -> None:
    with pytest.raises(InvalidInputError) as refusal:
        filter_policy.ensure_filter_allowed(
            tool, settings=_hiding(entity, field), **{parameter: value_of(tool, parameter)}
        )

    assert f"OpenProject {entity.replace('_', ' ')} field '{field}' is hidden by" in str(refusal.value)


@pytest.mark.parametrize(
    ("tool", "parameter", "entity", "field"),
    [
        (tool, parameter, entity, field)
        for (tool, parameter), owners in ALSO.items()
        if EXPECTED[(tool, parameter)][2]
        for entity, field in owners
    ],
)
def test_a_default_that_selects_is_refused_by_a_further_owner_too(
    tool: str, parameter: str, entity: str, field: str
) -> None:
    with pytest.raises(InvalidInputError):
        filter_policy.ensure_filter_allowed(tool, settings=_hiding(entity, field))


def test_every_owner_of_a_field_the_result_repeats_refuses_the_parameter() -> None:
    """A field of a row that the result class lists in `READ_IDENTITY_FIELDS` has more owners than its entity: each
    one hides the value from the result, so each one has to close the filter that selects by it."""
    for (tool, parameter), (entity, fields, _) in EXPECTED.items():
        owners = {(entity, field) for field in fields} | set(ALSO.get((tool, parameter), ()))
        for field in fields:
            repeated = READ_IDENTITY_FIELDS.get(RECORD_OF[(entity, tool)], {}).get(field, ())
            assert set(repeated) <= owners, (tool, parameter, field, sorted(set(repeated) - owners))


def test_a_coupled_group_of_the_entity_that_touches_a_row_is_whole_in_the_row() -> None:
    for (tool, parameter), (entity, fields, _) in EXPECTED.items():
        for group in COUPLED_FIELDS.get(entity, ()):
            if set(group) & set(fields):
                assert set(group) <= set(fields), (tool, parameter, group)


def test_the_shared_function_names_the_first_hidden_owner_of_a_row_and_nothing_when_none_is_hidden() -> None:
    from _client_test_helpers import _base_settings

    assert filter_policy.first_hidden_owner_of("list_versions", "project", settings=_base_settings()) is None
    for (tool, parameter), (entity, fields, _) in EXPECTED.items():
        owners = [(entity, field) for field in fields] + list(ALSO.get((tool, parameter), ()))
        for owner_entity, owner_field in owners:
            settings = _hiding(owner_entity, owner_field)
            assert filter_policy.first_hidden_owner_of(tool, parameter, settings=settings) == (
                owner_entity,
                owner_field,
            ), (tool, parameter, owner_field)


def test_the_shared_function_applies_a_row_whether_or_not_a_value_is_passed() -> None:
    settings = _hiding("project_work_package_context", "available_types")

    assert filter_policy.first_hidden_owner_of("list_types", "project", settings=settings) == (
        "project_work_package_context",
        "available_types",
    )
    with pytest.raises(KeyError):
        filter_policy.first_hidden_owner_of("list_types", "search", settings=settings)


# The filter schemas whose `available?` reads the project, and the owner of each: the facts the project decides are the
# enabled types, where the project sits, whether it is active, and whether it holds a visible work package. A schema
# that a module enablement or the caller's own permission or membership decides has no owner: no result field shows it.
NO_OWNER = "no-owner"
SCHEMA_OWNERS: dict[str, object] = {
    "subprojectId": {*HIERARCHY, ("project", "active")},
    "onlySubproject": {*HIERARCHY, ("project", "active")},
    "type": {("project_work_package_context", "available_types"), *HIERARCHY, ("project", "active")},
    "isMilestone": {("project_work_package_context", "available_types"), *HIERARCHY, ("project", "active")},
    **{
        schema_id: {("work_package", "project"), *HIERARCHY, ("project", "active")}
        for schema_id in (
            "id",
            "parent",
            "ancestor",
            "precedes",
            "follows",
            "blocks",
            "blocked",
            "requires",
            "required",
            "includes",
            "partof",
            "duplicates",
            "duplicated",
            "relates",
        )
    },
    "category": NO_OWNER,
    "budget": NO_OWNER,
    "sprint": NO_OWNER,
    "backlogBucket": NO_OWNER,
    "backlogInbox": NO_OWNER,
    "sharedWithUser": NO_OWNER,
    "sharedWithMe": NO_OWNER,
    "projectPhaseDefinition": NO_OWNER,
    "assignee": NO_OWNER,
    "author": NO_OWNER,
    "responsible": NO_OWNER,
    "assigneeOrGroup": NO_OWNER,
    "watcher": NO_OWNER,
}


def test_the_row_of_the_filter_schemas_is_the_union_of_the_owners_of_every_schema() -> None:
    union = set().union(*(owners for owners in SCHEMA_OWNERS.values() if owners != NO_OWNER))
    row = filter_policy.FILTER_FIELDS[("list_query_filter_instance_schemas", "project")]

    assert set(row.owners) == union
    assert len(row.owners) == len(union) == 6


# ---- the rows that select only by a value of a kind ---------------------------------------------------------------

# A typed reference that the server resolves by the login: everything but the exact `me` and a canonical id (no sign,
# no leading zero, no letter, no space), because the server's lookup compares the typed text with the login of every
# user it may see.
SELECTS_BY_LOGIN = ("jdoe", "a.b@c", "Me", "ME", "007", "7abc", "0", "-7", "+7", "7 8", "my", "٣", "7٣")
SELECTS_NOT = ("me", "7", "12345", "", None)


def test_a_row_selects_by_the_default_predicate_unless_this_file_names_its_predicate() -> None:
    selects = {key: row.selects for key, row in filter_policy.FILTER_FIELDS.items()}

    assert selects == {
        key: filter_policy._is_a_login if key in LOGIN_ROWS else filter_policy._carries_a_value for key in selects
    }


@pytest.mark.parametrize("value", SELECTS_BY_LOGIN)
def test_a_value_that_can_name_a_login_selects_by_the_login(value: str) -> None:
    assert filter_policy._is_a_login(value) is True


@pytest.mark.parametrize("value", SELECTS_NOT)
def test_me_a_canonical_id_and_nothing_select_by_no_login(value: str | None) -> None:
    assert filter_policy._is_a_login(value) is False


@pytest.mark.parametrize(("tool", "parameter"), LOGIN_ROWS)
def test_a_login_is_refused_while_the_login_is_hidden_and_me_and_an_id_are_not(tool: str, parameter: str) -> None:
    settings = _hiding("user", "login")

    for value in SELECTS_BY_LOGIN:
        with pytest.raises(InvalidInputError, match="field 'login'"):
            filter_policy.ensure_filter_allowed(tool, settings=settings, **{parameter: value})
    for value in SELECTS_NOT:
        filter_policy.ensure_filter_allowed(tool, settings=settings, **{parameter: value})


@pytest.mark.parametrize(("tool", "parameter"), LOGIN_ROWS)
def test_the_name_of_the_user_is_no_owner_of_a_login_lookup(tool: str, parameter: str) -> None:
    for field in ("name", "email", "firstname", "lastname"):
        filter_policy.ensure_filter_allowed(tool, settings=_hiding("user", field), **{parameter: "jdoe"})


@pytest.mark.parametrize(("entity", "field"), [("working_day", "name"), ("non_working_day", "name")])
@pytest.mark.parametrize("value", ["upcoming", "past", "cancelled", "open"])
def test_the_label_of_a_calendar_day_is_no_owner_of_the_occurrence_list(entity: str, field: str, value: str) -> None:
    filter_policy.ensure_filter_allowed(
        "list_recurring_meeting_occurrences", settings=_hiding(entity, field), filter=value
    )


def test_every_further_owner_of_a_row_is_a_field_of_its_entity() -> None:
    for key, row in filter_policy.FILTER_FIELDS.items():
        for entity, field in row.also:
            assert entity in HIDE_FIELD_ENV_BY_ENTITY, (key, entity)
            assert field in entity_fields(entity), (key, entity, field)
