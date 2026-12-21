"""The work-package columns OpenProject sorts and groups by, and the release each needs.

A pure rule shared by the tool layer and `app/`, neither of which may import the other.
The names are OpenProject's own (its parser also accepts camelCase and the aliases noted
below). The sets are the union over the supported releases: a column an older instance
lacks is rejected by that instance, and `floors_used` names the release in the error.
"""

from __future__ import annotations

from collections.abc import Iterable

from . import column_floors

# assignee, estimated_time, remaining_time and percentage_done are OpenProject's
# aliases of assigned_to, estimated_hours, remaining_hours and done_ratio.
SORTABLE_FIELDS = frozenset(
    {
        "id",
        "project",
        "subject",
        "type",
        "status",
        "priority",
        "author",
        "assigned_to",
        "assignee",
        "responsible",
        "updated_at",
        "category",
        "version",
        "target_versions",
        "observed_in_versions",
        "start_date",
        "due_date",
        "estimated_hours",
        "estimated_time",
        "remaining_hours",
        "remaining_time",
        "done_ratio",
        "percentage_done",
        "created_at",
        "duration",
        "project_phase",
        "story_points",
        "position",
        "sprint",
        "backlog_bucket",
    }
)

# The columns with one database value per group; the id, text, dates, hours, duration,
# story_points and position sort but cannot be grouped by.
GROUPABLE_FIELDS = frozenset(
    {
        "project",
        "type",
        "status",
        "priority",
        "author",
        "assigned_to",
        "assignee",
        "responsible",
        "category",
        "version",
        "target_versions",
        "observed_in_versions",
        "done_ratio",
        "percentage_done",
        "project_phase",
        "sprint",
        "backlog_bucket",
    }
)

# Where a column first exists. sprint is sortable from 17.4 although writing a sprint
# is possible from 17.3: the query column came one release later. target_versions
# is `version` under its newer name (17.8 translates either name to the active one).
COLUMN_FLOORS = {
    "project_phase": "16.1",
    "sprint": "17.4",
    "backlog_bucket": "17.6",
    "target_versions": "17.8",
    "observed_in_versions": "17.9",
}


def floors_used(sort_fields: Iterable[str], group_field: str | None) -> list[tuple[str, str]]:
    """The (column, release) pairs a request uses, oldest release first."""
    return column_floors.floors_used((*sort_fields, group_field), COLUMN_FLOORS)


def describe_floors() -> str:
    return column_floors.describe_floors(COLUMN_FLOORS)


def sort_by_description() -> str:
    fields = ", ".join(sorted(SORTABLE_FIELDS))
    return (
        'Sort criteria as "field:direction" or "field-direction" (e.g. ["status:desc", "priority-asc"]); '
        f"the direction defaults to asc. Fields: {fields}, or a custom field's cf_<id>. "
        f"Newer columns need an OpenProject release: {describe_floors()}; target_versions is version under its newer name. "
        "sprint and backlog_bucket also need the Backlogs module in a project where you may view sprints."
    )


def group_by_description() -> str:
    fields = ", ".join(sorted(GROUPABLE_FIELDS))
    return (
        f"One field to group the results by: {fields}, or a custom field's cf_<id>. "
        f"Newer columns need an OpenProject release: {describe_floors()}; target_versions is version under its newer name. "
        "sprint and backlog_bucket also need the Backlogs module in a project where you may view sprints."
    )


# The result fields that show what a sort or group column orders or labels by. Ordering or grouping
# by a field shows its values just as the field does, so a hidden field closes the column too. A
# column without an entry names a value no work package field carries; another entity may show it
# (`OTHER_ENTITY_OWNERS_OF_COLUMN`), and a value no entity shows cannot be hidden.
COLUMN_RESULT_FIELDS: dict[str, tuple[str, ...]] = {
    "project": ("project",),
    "subject": ("subject",),
    "type": ("type",),
    "status": ("status",),
    "priority": ("priority",),
    "author": ("author",),
    "assigned_to": ("assignee",),
    "assignee": ("assignee",),
    "responsible": ("responsible",),
    "updated_at": ("updated_at",),
    "category": ("category",),
    "version": ("version", "target_versions"),
    "target_versions": ("version", "target_versions"),
    "start_date": ("start_date",),
    "due_date": ("due_date",),
    "estimated_hours": ("estimated_time",),
    "estimated_time": ("estimated_time",),
    "remaining_hours": ("remaining_time",),
    "remaining_time": ("remaining_time",),
    "done_ratio": ("percentage_done",),
    "percentage_done": ("percentage_done",),
    "created_at": ("created_at",),
    "duration": ("duration",),
    "project_phase": ("project_phase",),
    "sprint": ("sprint",),
}
# The same rule for a value of another entity: a column that orders or labels by a value the work package field
# does not show, and some other entity does, is closed by that entity's setting too. A name or other value that
# the work package field shows (project, category, the version names, the users) is decided by the work package
# setting. The version columns also depend on the version id, which the row does not show: `target_versions` (17.8)
# and `observed_in_versions` (17.9) break a tie by the ids and group by the list of their ids, and the legacy `version`
# column of 17.8 and 17.9 sorts by the name of the lowest id and groups by that id. The older releases sort by the name
# and group by the id, so there the id owner only over-refuses the sort.
OTHER_ENTITY_OWNERS_OF_COLUMN: dict[str, tuple[tuple[str, str], ...]] = {
    "status": (("status", "position"),),
    "type": (("type", "position"),),
    "priority": (("priority", "position"),),
    "version": (("version", "id"),),
    "target_versions": (("version", "id"),),
    "observed_in_versions": (("version", "name"), ("version", "id")),
    # The users sort by lastname, firstname, then id: the work package row shows the names, not the id that breaks a
    # tie between equal names; an assignee or responsible can be a group. The sprint sorts by its name (shown by the
    # work package) and then by its dates; a bucket by its name, which the row does not show.
    "author": (("user", "id"), ("principal", "id")),
    "assigned_to": (("user", "id"), ("group", "id"), ("principal", "id")),
    "assignee": (("user", "id"), ("group", "id"), ("principal", "id")),
    "responsible": (("user", "id"), ("group", "id"), ("principal", "id")),
    "sprint": (("sprint", "start_date"), ("sprint", "finish_date")),
    "backlog_bucket": (("backlog_bucket", "name"),),
}
# The sort and group columns the work package row has no field for, with the reason. A column another table owns says
# so; a column no field shows starts with "no owner:"; a column whose either direction shows only the default
# order starts with "default order:".
COLUMNS_WITHOUT_RESULT_FIELD: dict[str, str] = {
    "id": "default order: the default sort criterion of the work package lists is the id ascending, so an id sort in "
    "either direction reveals no ordering information beyond it, whether the id is the number or, with semantic "
    "identifiers, the project identifier and the sequence number",
    "observed_in_versions": "the observed-in versions are no field of the row; the version owners of "
    "`OTHER_ENTITY_OWNERS_OF_COLUMN` close it",
    "story_points": "no owner: the story points are shown by no field",
    "position": "no owner: the position in the backlog is shown by no field",
    "backlog_bucket": "the bucket is no field of the row; its name closes it through `OTHER_ENTITY_OWNERS_OF_COLUMN`",
}

# The same for the filter parameters of the list and search tools.
FILTER_RESULT_FIELDS: dict[str, tuple[str, ...]] = {
    "project": ("project",),
    "search": ("subject",),
    "custom_field_filters": ("custom_fields",),
    "type": ("type",),
    "version": ("version", "target_versions"),
    "version_status": ("version", "target_versions"),
    "open_only": ("status",),
    "assignee_me": ("assignee",),
    "assignee": ("assignee",),
    "status": ("status",),
    "priority": ("priority",),
    "created_on": ("created_at",),
    "created_between": ("created_at",),
    "updated_on": ("updated_at",),
    "updated_between": ("updated_at",),
    "due_on": ("due_date",),
    "due_between": ("due_date",),
    "overdue_only": ("due_date", "status"),
    "due_within_days": ("due_date",),
}

# The filters that select by a value of another entity that the work package field does not show.
OTHER_ENTITY_OWNERS_OF_FILTER: dict[str, tuple[tuple[str, str], ...]] = {
    "open_only": (("status", "is_closed"),),
    "overdue_only": (("status", "is_closed"),),
    "version_status": (("version", "status"),),
}

# The project fields that show where a project sits in the hierarchy. A selection that expands a project to its
# subprojects shows the hierarchy through the rows it returns, so these fields close it.
PROJECT_HIERARCHY_OWNERS: tuple[tuple[str, str], ...] = (
    ("project", "parent_id"),
    ("project", "parent_name"),
    ("project", "ancestors"),
)
