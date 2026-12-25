"""A hidden field cannot be used to filter a list or to look up a record either.

The field is left out of every result, but a filter that selects by its value would still show it, one
query at a time (`list_users(search="@rival.com")` with the email hidden), and so would a lookup that the server
resolves by the field (`get_user(user="jdoe")` with the login hidden). Projects and work packages have
their own policies for this (`project_query_policy`, `work_package_query_policy`); this table covers every
other list and the lookup of a user by login. A parameter is a filter when it is optional on a list that also exists unfiltered; a
parameter the caller must give (a container, a path, a record id) is not in the table unless the server decides
the membership of the container through another record: what the argument names is then not all it selects
(the versions and types of a project are such a container read, see `first_hidden_owner_of`), or it is the one
that must be given when another is not (the `project` of `list_capabilities` without `capability_id`), or the server
resolves the typed value by a field (the login behind `users/{ref}`). Pure, no I/O.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from ...config import HIDE_FIELD_ENV_BY_ENTITY, Settings
from ...work_package_columns import PROJECT_HIERARCHY_OWNERS
from ..errors import InvalidInputError
from . import hidden_fields


def _carries_a_value(value: Any) -> bool:
    return value is not None and value is not False and value != "" and value != []


# The server resolves `users/{ref}` by the exact text `me`, else by `where(id: ref).or(where(login: ref))`; anything
# that is not exactly `me` or a plain number can only be a login. A value Rails might cast to an id (`007`, `7abc`)
# counts as a login too: the refusal does not depend on that cast.
_CANONICAL_ID = re.compile(r"[1-9][0-9]*")


def _is_a_login(value: Any) -> bool:
    return _carries_a_value(value) and value != "me" and _CANONICAL_ID.fullmatch(value) is None


@dataclass(frozen=True)
class FilterRow:
    """The result fields that show the fact a filter parameter selects by. `always`: the call selects by them
    whether or not the caller passed the parameter, because its default selects (the current year, `upcoming`, the
    server's default relation type). `also`: the further (entity, field) pairs the call selects by, hidden through
    their own setting: another owner of the same value in the result, or a field of a second entity that the
    server's predicate reads (the occurrence filters read the state of the materialized meeting and the schedule
    of its series, and a `working_days` series the working days and the non-working dates of the instance).
    `selects`: whether a passed value makes the call select by the fields at all; a lookup selects by the login
    only when the typed text can be one."""

    entity: str
    fields: tuple[str, ...]
    always: bool = False
    also: tuple[tuple[str, str], ...] = ()
    selects: Callable[[Any], bool] = _carries_a_value

    @property
    def owners(self) -> tuple[tuple[str, str], ...]:
        return tuple((self.entity, field) for field in self.fields) + self.also


_PROJECT_OF = ("project_id", "project")
_WORKSPACE_OF = ("defining_workspace_id", "defining_workspace")
# The server selects the records of a project through the project tree and gates a shared branch on the activity of
# its project; no field of the selected records shows either.
_PROJECT_FACTS = (*PROJECT_HIERARCHY_OWNERS, ("project", "active"))

FILTER_FIELDS: Mapping[tuple[str, str], FilterRow] = {
    ("list_users", "search"): FilterRow("user", ("name", "login", "email")),
    **{
        (tool, parameter): FilterRow("user", ("login",), selects=_is_a_login)
        for tool, parameter in (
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
    },
    ("list_principals", "search"): FilterRow("principal", ("name",)),
    ("list_groups", "search"): FilterRow("group", ("name",)),
    ("list_boards", "project"): FilterRow("board", _PROJECT_OF),
    ("list_boards", "search"): FilterRow("board", ("name",)),
    ("list_documents", "project"): FilterRow("document", _PROJECT_OF),
    ("list_documents", "search"): FilterRow("document", ("title",)),
    ("list_news", "project"): FilterRow("news", _PROJECT_OF),
    ("list_news", "search"): FilterRow("news", ("title", "summary")),
    ("list_views", "project"): FilterRow("view", _PROJECT_OF, also=(("board", "project_id"), ("board", "project"))),
    ("list_views", "type"): FilterRow("view", ("type",)),
    ("list_views", "search"): FilterRow("view", ("name", "query"), also=(("board", "name"),)),
    ("list_versions", "project"): FilterRow(
        "version",
        ("defining_project", "sharing"),
        also=(*_PROJECT_FACTS, ("project_work_package_context", "available_versions")),
    ),
    ("list_versions", "search"): FilterRow("version", ("name",)),
    ("list_sprints", "project"): FilterRow(
        "sprint",
        _WORKSPACE_OF,
        also=(*_PROJECT_FACTS, ("work_package", "sprint"), ("work_package", "project")),
    ),
    ("list_types", "project"): FilterRow("project_work_package_context", ("available_types",)),
    # The union of the owners of every schema whose availability reads the project: the enabled types, the hierarchy
    # and activity of the project, and its work packages.
    ("list_query_filter_instance_schemas", "project"): FilterRow(
        "project_work_package_context",
        ("available_types",),
        also=(*_PROJECT_FACTS, ("work_package", "project")),
    ),
    ("list_sprints", "search"): FilterRow("sprint", ("name",)),
    ("list_backlog_buckets", "project"): FilterRow("backlog_bucket", _WORKSPACE_OF),
    ("list_backlog_buckets", "search"): FilterRow("backlog_bucket", ("name",)),
    ("get_category", "project"): FilterRow("category", _PROJECT_OF),
    ("list_grids", "scope"): FilterRow("grid", ("scope",)),
    ("list_work_package_attachments", "include_images"): FilterRow("attachment", ("content_type", "file_size_bytes")),
    ("list_project_storages", "project"): FilterRow("project_storage", _PROJECT_OF),
    ("list_time_entries", "project"): FilterRow("time_entry", ("project",)),
    ("list_time_entries", "work_package_id"): FilterRow("time_entry", ("entity_type", "entity_id")),
    ("list_time_entries", "user"): FilterRow("time_entry", ("user", "user_id")),
    ("list_time_entries", "spent_on_from"): FilterRow("time_entry", ("spent_on",)),
    ("list_time_entries", "spent_on_to"): FilterRow("time_entry", ("spent_on",)),
    ("list_meetings", "project"): FilterRow("meeting", _PROJECT_OF),
    ("list_meetings", "title"): FilterRow("meeting", ("title",), also=(("recurring_meeting", "title"),)),
    ("list_recurring_meetings", "project"): FilterRow("recurring_meeting", _PROJECT_OF),
    ("list_recurring_meeting_occurrences", "filter"): FilterRow(
        "recurring_meeting",
        ("start_time", "state"),
        always=True,
        also=(
            ("meeting", "start_time"),
            ("meeting", "state"),
            ("meeting", "duration"),
            ("meeting", "end_time"),
            ("meeting", "template"),
            ("recurring_meeting", "duration"),
            *(
                ("recurring_meeting", field)
                for field in (
                    "frequency",
                    "monthly_day",
                    "monthly_ordinal",
                    "monthly_weekday",
                    "interval",
                    "end_after",
                    "end_date",
                    "iterations",
                    "time_zone",
                )
            ),
            # `working_days` series drop the days the instance does not work and its non-working dates.
            ("working_day", "working"),
            ("working_day", "day_of_week"),
            ("non_working_day", "date"),
        ),
    ),
    ("list_notifications", "unread_only"): FilterRow("notification", ("read",)),
    ("list_relations", "relation_type"): FilterRow("relation", ("type",)),
    # Required without `capability_id`, so structural by the rule above; it stays bound to `context` in both
    # of its branches so that the refusal does not depend on the combination of parameters.
    ("list_capabilities", "project"): FilterRow("capability", ("context",)),
    ("list_non_working_days", "year"): FilterRow("non_working_day", ("date",), always=True),
    ("list_user_non_working_times", "year"): FilterRow(
        "user_non_working_time", ("start_date", "end_date"), always=True
    ),
    # The typeahead filter of the server: the owners of the stored filter of that name (`stored_query_policy`).
    ("list_work_package_available_relation_candidates", "query"): FilterRow(
        "work_package",
        ("subject", "id", "display_id", "project", "type", "status"),
        also=(("status", "is_closed"),),
    ),
    # Without a type the server filters by `relatable` of type `relates`: the candidates leave out the work packages
    # that already have a relation or a hierarchy link to the anchor, so the list shows them; with cross-project
    # relations off it also keeps only the project of the anchor.
    ("list_work_package_available_relation_candidates", "relation_type"): FilterRow(
        "relation",
        ("type", "from_id", "to_id"),
        always=True,
        also=(
            ("work_package", "parent_id"),
            ("work_package", "ancestors"),
            ("work_package", "children"),
            ("work_package", "project"),
        ),
    ),
}


def first_hidden_owner_of(tool: str, parameter: str, *, settings: Settings) -> tuple[str, str] | None:
    """The first hidden owner of the row of a parameter, whether or not a value is passed: the shared rule of a filter
    and of a container read that returns the same set (`get_project_work_package_context` and its versions and types)."""
    return hidden_fields.first_hidden_owner(FILTER_FIELDS[(tool, parameter)].owners, settings=settings)


def ensure_filter_allowed(tool: str, *, settings: Settings, **parameters: Any) -> None:
    """Raises when a parameter the caller supplied, or one whose default selects, filters or looks up by a hidden field.
    The first hidden field of a row that stands for several fields (`project_id` and `project`) refuses it."""
    for (row_tool, parameter), row in FILTER_FIELDS.items():
        if row_tool != tool or not (row.always or row.selects(parameters.get(parameter))):
            continue
        owner = first_hidden_owner_of(row_tool, parameter, settings=settings)
        if owner is not None:
            entity, field = owner
            raise InvalidInputError(
                f"OpenProject {entity.replace('_', ' ')} field '{field}' is hidden by "
                f"{HIDE_FIELD_ENV_BY_ENTITY[entity]} and cannot be used to filter ('{parameter}')."
            )
