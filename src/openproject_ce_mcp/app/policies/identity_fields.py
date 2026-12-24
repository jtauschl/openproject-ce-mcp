"""Which model field each member of a result outside its record repeats. Pure data, no I/O.

A write result carries, beside its `payload` and its stamped `result`, members that repeat the value of one field of
one entity: the identity fields (`project`, `meeting_id`, `grid_id` ...) and the work package `target` and
`related_target` that name a work package through an association field (`time_entry.entity_id`,
`relation.from_id`). A read result has the same members: the wrapper of a batch read item (`id`), the echo of the
record a tool is about (`work_package_id` of the costs, `attachment_id` of an attachment's content), the members of
a row of another class (`meeting_id` of an occurrence), a URL built from an id (`download_url`) and the rows of
`children`/`ancestors`, which are plain dicts (`ROW_KEYS`). When the operator hides that field the member leaves the
result as well (`hidden_fields.hidden_identity_keys`). A member names the fields that carry its value, and hiding any
of them hides it; it lists several only where they carry the same value (the id and the display id of a work package, the series id of an occurrence in two entities).
An id that a row carries as its own member (`from_id`, `parent_id`, `container_id`) belongs to the row's own entity;
a member that echoes the record the tool is about belongs to that record's entity. A member of an entity's own record
is listed too when the server fills it from a field of a second entity and the record has no value of its own: the
state of an occurrence is the state of its meeting, the location, duration and notify flag of a recurring meeting are
the template meeting's, `spent_time` of a work package is the sum of the hours of its time entries and its
descendants', `spent_units` of a costs-by-type row the sum of the cost entries' units. The same holds for a member
the server computes from other records of the same entity: the `derived_*` members of a work package total, average
or take the earliest and latest of, fields of its descendants (the derived hours and the derived percentage include
the record's own value), and for a member this code derives from the data of a second entity (the `inferred_*`
flags of the project access follow the role names and the update rights of the caller's membership and, for the edit
flag, the project's update right). An aggregate is owned by the fields it reads; the inputs that only decide which
records are summed are not owners. A link label that repeats another member of the same record (`query` and
`name` of a view) shares every owner of that member, and `COUPLED_FIELDS` ties the two names together so hiding
either hides both.

`IDENTITY_FIELDS[result class][member]` lists the (entity, model field) pairs that own the member; a member that can
hold a work package reference in two spellings (the id or the display id the caller typed) lists both fields and is
hidden when either is. `NOT_AN_IDENTITY[result class]` lists the other members with their reason; a test requires
every member of every write result class to be in one of the two tables or in `STAMPED_BY_THEIR_OWN_ENTITY`.
"""

from __future__ import annotations

_WORK_PACKAGE_REFERENCE = (("work_package", "id"), ("work_package", "display_id"))
# OpenProject stores `precedes` as `follows` with the ends swapped, so which end a member repeats depends on the
# direction the caller typed: hiding either end hides every member that names an end.
_RELATION_ENDS = (("relation", "from_id"), ("relation", "to_id"))
_OCCURRENCE_START = (("recurring_meeting", "start_time"), ("meeting", "start_time"))
_OCCURRENCE_SERIES = (("recurring_meeting", "id"), ("meeting", "recurring_meeting_id"))
_OCCURRENCE_STATE = (("meeting", "state"),)
_RELATION_TARGETS = _RELATION_ENDS + (("relation", "from_subject"), ("relation", "to_subject"))
_PARENT = (("work_package", "parent_id"), ("work_package", "parent_display_id"))
_PROJECT_PARENT = (("project", "parent_id"), ("project", "parent_name"))
# The server builds a project's configuration from the instance settings (`ProjectConfiguration` delegates to `Setting`).
_INSTANCE_SETTINGS = (
    "maximum_attachment_file_size_bytes",
    "maximum_api_v3_page_size",
    "per_page_options",
    "duration_format",
    "hours_per_day",
    "days_per_month",
    "active_feature_flags",
    "available_features",
    "trialling_features",
)
_ATTACHMENT_ID = (("attachment", "id"),)

IDENTITY_FIELDS: dict[str, dict[str, tuple[tuple[str, str], ...]]] = {
    "ActivityWriteResult": {"work_package_id": _WORK_PACKAGE_REFERENCE},
    "AttachmentWriteResult": {
        "attachment_id": (("attachment", "id"),),
        "work_package_id": (("attachment", "container_id"),),
        "target": (("attachment", "container_id"),),
    },
    "BoardWriteResult": {"board_id": (("board", "id"),), "project": (("board", "project"),)},
    "ContainerAttachmentWriteResult": {
        "attachment_id": (("attachment", "id"),),
        "container_type": (("attachment", "container_type"),),
        "container_id": (("attachment", "container_id"),),
    },
    "DocumentWriteResult": {"document_id": (("document", "id"),), "project": (("document", "project"),)},
    "EmojiReactionWriteResult": {
        "activity_id": (("activity", "id"),),
        "reaction": (("emoji_reaction", "reaction"),),
    },
    "FavoriteWriteResult": {"project_id": (("project", "id"),), "project": (("project", "name"),)},
    "FileLinkWriteResult": {
        "file_link_id": (("file_link", "id"),),
        "work_package_id": _WORK_PACKAGE_REFERENCE,
    },
    "GridWriteResult": {"grid_id": (("grid", "id"),), "scope": (("grid", "scope"),)},
    "GroupWriteResult": {"group_id": (("group", "id"),)},
    "MeetingAgendaItemWriteResult": {
        "agenda_item_id": (("meeting_agenda_item", "id"),),
        "meeting_id": (("meeting_agenda_item", "meeting_id"),),
        "target": (("meeting_agenda_item", "work_package_id"),),
        "position": (("meeting_agenda_item", "position"),),
    },
    "MeetingOutcomeWriteResult": {
        "outcome_id": (("meeting_outcome", "id"),),
        "meeting_agenda_item_id": (("meeting_outcome", "meeting_agenda_item_id"),),
        "target": (("meeting_outcome", "work_package_id"),),
    },
    "MeetingSectionWriteResult": {
        "section_id": (("meeting_section", "id"),),
        "meeting_id": (("meeting_section", "meeting_id"),),
    },
    "MeetingWriteResult": {"meeting_id": (("meeting", "id"),), "project": (("meeting", "project"),)},
    "MembershipWriteResult": {
        "membership_id": (("membership", "id"),),
        "project": (("membership", "project_name"),),
    },
    "NotificationMarkResult": {"notification_id": (("notification", "id"),)},
    "NewsWriteResult": {"news_id": (("news", "id"),), "project": (("news", "project"),)},
    "ProjectCopyResult": {
        "source_project_id": (("project", "id"),),
        "source_project": (("project", "name"),),
        "job_status_id": (("job_status", "id"),),
        "parent_target": _PROJECT_PARENT,
    },
    "ProjectWriteResult": {
        "project_id": (("project", "id"),),
        "project": (("project", "name"),),
        "parent_target": _PROJECT_PARENT,
    },
    "RecurringMeetingOccurrenceWriteResult": {
        "recurring_meeting_id": _OCCURRENCE_SERIES,
        "start_time": _OCCURRENCE_START,
    },
    "RecurringMeetingWriteResult": {
        "recurring_meeting_id": (("recurring_meeting", "id"),),
        "project": (("recurring_meeting", "project"),),
    },
    "QueryStarResult": {"query_id": (("view", "id"),)},
    "RelationUpdateResult": {"relation_id": (("relation", "id"),)},
    "RelationWriteResult": {
        "relation_id": (("relation", "id"),),
        "work_package_id": _RELATION_ENDS,
        "target": _RELATION_TARGETS,
        "related_target": _RELATION_TARGETS,
    },
    "ReminderWriteResult": {
        "reminder_id": (("reminder", "id"),),
        "target": (("reminder", "work_package_id"),),
    },
    "StorageWriteResult": {"storage_id": (("storage", "id"),)},
    "TimeEntryWriteResult": {
        "time_entry_id": (("time_entry", "id"),),
        "project": (("time_entry", "project"),),
        "target": (("time_entry", "entity_id"), ("time_entry", "entity_name")),
    },
    "UserNonWorkingTimeWriteResult": {
        "non_working_time_id": (("user_non_working_time", "id"),),
        "user_id": (("user_non_working_time", "user_id"),),
    },
    "UserWorkingHoursWriteResult": {
        "working_hours_id": (("user_working_hours", "id"),),
        "user_id": (("user_working_hours", "user_id"),),
    },
    "UserWriteResult": {"user_id": (("user", "id"),)},
    "VersionWriteResult": {"version_id": (("version", "id"),), "project": (("version", "defining_project"),)},
    "WatcherWriteResult": {
        "work_package_id": _WORK_PACKAGE_REFERENCE,
        "watcher_user_id": (("watcher", "id"),),
    },
    "WikiPageLinkWriteResult": {
        "link_id": (("wiki_page_link", "id"),),
        "work_package_id": (("wiki_page_link", "work_package_id"),),
        "target": (("wiki_page_link", "work_package_id"),),
    },
    "WorkPackageWriteResult": {
        "work_package_id": _WORK_PACKAGE_REFERENCE,
        "project": (("work_package", "project"),),
        "parent_target": _PARENT,
    },
}

# A view has no name, visibility, star or project of its own: the server reads them from its query, which is a board.
_VIEW_QUERY_VALUES: dict[str, tuple[tuple[str, str], ...]] = {
    "name": (("board", "name"),),
    "query": (("board", "name"),),
    "public": (("board", "public"),),
    "starred": (("board", "starred"),),
    "project_id": (("board", "project_id"),),
    "project": (("board", "project"),),
}

# The server reads the project of a notification from the resource the notification is about.
_NOTIFICATION_PROJECT: dict[str, tuple[tuple[str, str], ...]] = {
    "project_id": (("work_package", "project"),),
    "project_name": (("work_package", "project"),),
}

# The caller is a project admin when a role name of the caller's membership says so, and each flag that includes
# that answer also follows the nested membership, which repeats the role names.
_ADMIN_FLAG = (("membership", "role_names"), ("project_access", "membership"))
# The server derives the progress of a parent from the work and remaining work of its descendants or, in the simple
# average mode, from their progress: the mode is an instance setting, so every field of both modes is an owner. The
# sum of the progress column of a list is computed the same way and shares this tuple.
PERCENTAGE_DONE_OWNERS = (
    ("work_package", "estimated_time"),
    ("work_package", "remaining_time"),
    ("work_package", "percentage_done"),
)
# The earliest of the start and due dates of the descendants, and the latest of both: each reads both fields.
_DERIVED_DATES = (("work_package", "start_date"), ("work_package", "due_date"))
_WORK_PACKAGE_VALUES: dict[str, tuple[tuple[str, str], ...]] = {
    "spent_time": (("time_entry", "hours"),),
    "derived_estimated_time": (("work_package", "estimated_time"),),
    "derived_remaining_time": (("work_package", "remaining_time"),),
    "derived_start_date": _DERIVED_DATES,
    "derived_due_date": _DERIVED_DATES,
    "derived_percentage_done": PERCENTAGE_DONE_OWNERS,
}

# The same for the classes a read tool returns. Kept apart: a write result class is found by its shape and every row
# of `IDENTITY_FIELDS` is tested against that set.
READ_IDENTITY_FIELDS: dict[str, dict[str, tuple[tuple[str, str], ...]]] = {
    "ActionSummary": {"url": (("action", "id"),)},
    "AttachmentContentResult": {"attachment_id": _ATTACHMENT_ID},
    "AttachmentSummary": {"download_url": _ATTACHMENT_ID},
    "BatchWorkPackageReadItemResult": {"id": _WORK_PACKAGE_REFERENCE},
    "BudgetSummary": {"project_id": (("project", "id"),), "project": (("project", "name"),)},
    "CapabilitySummary": {"url": (("capability", "id"),)},
    "ProjectAccessSummary": {
        "current_user_id": (("current_user", "id"),),
        "current_user_name": (("current_user", "name"),),
        "project_id": (("project", "id"),),
        "project_name": (("project", "name"),),
        "project_identifier": (("project", "identifier"),),
        "inferred_is_project_admin": _ADMIN_FLAG,
        "inferred_can_edit_project": _ADMIN_FLAG + (("project", "can_update"),),
        "inferred_can_manage_memberships": _ADMIN_FLAG
        + (("membership", "can_update"), ("membership", "can_update_immediately")),
    },
    "NotificationDetail": _NOTIFICATION_PROJECT,
    "NotificationSummary": _NOTIFICATION_PROJECT,
    "ProjectConfiguration": {
        "project_id": (("project", "id"),),
        "project_name": (("project", "name"),),
        **{name: (("instance_configuration", name),) for name in _INSTANCE_SETTINGS},
    },
    "ProjectWorkPackageContext": {
        "project_id": (("project", "id"),),
        "project_name": (("project", "name"),),
        "project_identifier": (("project", "identifier"),),
    },
    "QueryColumnSummary": {"url": (("query_column", "id"),)},
    "QueryFilterInstanceSchemaSummary": {"url": (("query_filter_instance_schema", "id"),)},
    "QueryFilterSummary": {"url": (("query_filter", "id"),)},
    "QueryOperatorSummary": {"url": (("query_operator", "id"),)},
    "QuerySortBySummary": {"url": (("query_sort_by", "id"),)},
    "RecurringMeetingOccurrenceListResult": {"recurring_meeting_id": _OCCURRENCE_SERIES},
    "RecurringMeetingOccurrenceSummary": {
        "meeting_id": (("meeting", "id"),),
        "start_time": _OCCURRENCE_START,
        "state": _OCCURRENCE_STATE,
    },
    "RecurringMeetingSummary": {
        "location": (("meeting", "location"),),
        "duration": (("meeting", "duration"),),
        "notify": (("meeting", "notify"),),
    },
    "ProjectPhase": {
        "name": (("project_phase_definition", "name"),),
        "phase_definition": (("project_phase_definition", "name"),),
    },
    "UserDetail": {"avatar_url": (("user", "id"),)},
    "UserSummary": {"avatar_url": (("user", "id"),)},
    "ViewDetail": _VIEW_QUERY_VALUES,
    "ViewSummary": _VIEW_QUERY_VALUES,
    "WorkPackageCostsByTypeElement": {
        "spent_units": (("cost_entry", "spent_units"),),
        "cost_type": (("cost_entry", "cost_type"),),
        "cost_type_id": (("cost_entry", "cost_type"),),
    },
    "WorkPackageCostsByTypeResult": {"work_package_id": _WORK_PACKAGE_REFERENCE},
    "WorkPackageDetail": {
        **_WORK_PACKAGE_VALUES,
        "allowed_statuses": (("status", "id"), ("status", "name")),
    },
    "WorkPackageSummary": _WORK_PACKAGE_VALUES,
}

# The rows of a list member that are plain dicts (`children`, `ancestors`): `ROW_KEYS[(class, member)][key]` lists the
# fields that own the key of every row. Hiding one of them leaves the key out of every row, and a row that has no value
# left is dropped. The data of the record is never edited: the stamp lists the keys in `_hidden_row_keys`.
_WORK_PACKAGE_ROW: dict[str, tuple[tuple[str, str], ...]] = {
    "href": _WORK_PACKAGE_REFERENCE,
    "title": (("work_package", "subject"),),
    "display_id": (("work_package", "display_id"),),
}
_PROJECT_ROW: dict[str, tuple[tuple[str, str], ...]] = {"href": (("project", "id"),), "title": (("project", "name"),)}
ROW_KEYS: dict[tuple[str, str], dict[str, tuple[tuple[str, str], ...]]] = {
    ("WorkPackageDetail", "children"): _WORK_PACKAGE_ROW,
    ("WorkPackageDetail", "ancestors"): _WORK_PACKAGE_ROW,
    ("ProjectDetail", "ancestors"): _PROJECT_ROW,
}
# The row of `ancestors` that is the record's parent is also the value of the parent fields of the record.
PARENT_ROW_KEYS: dict[tuple[str, str], dict[str, tuple[tuple[str, str], ...]]] = {
    ("WorkPackageDetail", "ancestors"): {
        "href": (("work_package", "parent_id"),),
        "display_id": (("work_package", "parent_display_id"),),
    },
    ("ProjectDetail", "ancestors"): {"href": (("project", "parent_id"),), "title": (("project", "parent_name"),)},
}

# Members whose owner depends on the action: the `target` of a work package create is its parent.
IDENTITY_BY_ACTION: dict[tuple[str, str], dict[str, tuple[tuple[str, str], ...]]] = {
    ("WorkPackageWriteResult", "create"): {"target": _PARENT},
}

# Keys of a hand-built `payload` that copy the value of a field (a key, or `_links.<rel>`), per write result class.
# The payloads that are the server's form echo are judged by `payload_fields.PAYLOAD_KEYS`; these are the ones the
# service builds from what the caller passed or from the record it read.
PAYLOAD_COPIES: dict[str, dict[str, tuple[tuple[str, str], ...]]] = {
    "AttachmentWriteResult": {
        "fileName": (("attachment", "file_name"), ("attachment", "title")),
        "fileSize": (("attachment", "file_size_bytes"),),
        "description": (("attachment", "description"),),
    },
    "ContainerAttachmentWriteResult": {
        "fileName": (("attachment", "file_name"), ("attachment", "title")),
        "fileSize": (("attachment", "file_size_bytes"),),
        "description": (("attachment", "description"),),
    },
    "GroupWriteResult": {"id": (("group", "id"),)},
    "MeetingAgendaItemWriteResult": {
        "_links.meeting": (("meeting_agenda_item", "meeting_id"),),
        "_links.section": (("meeting_agenda_item", "meeting_section_id"),),
        "_links.workPackage": (("meeting_agenda_item", "work_package_id"),),
    },
    "MeetingOutcomeWriteResult": {
        "_links.agendaItem": (("meeting_outcome", "meeting_agenda_item_id"),),
        "_links.workPackage": (("meeting_outcome", "work_package_id"),),
    },
    "NewsWriteResult": {"_links.project": (("news", "project_id"), ("news", "project"))},
    "RecurringMeetingWriteResult": {
        "id": (("recurring_meeting", "id"),),
        "_links.project": (("recurring_meeting", "project_id"), ("recurring_meeting", "project")),
    },
    "MeetingSectionWriteResult": {"_links.meeting": (("meeting_section", "meeting_id"),)},
    "RecurringMeetingOccurrenceWriteResult": {
        "recurring_meeting_id": _OCCURRENCE_SERIES,
        "start_time": _OCCURRENCE_START,
    },
    "StorageWriteResult": {"id": (("storage", "id"),)},
    "UserNonWorkingTimeWriteResult": {"id": (("user_non_working_time", "id"),)},
    "UserWorkingHoursWriteResult": {"id": (("user_working_hours", "id"),)},
    "WikiPageLinkWriteResult": {"id": (("wiki_page_link", "id"),)},
}

# Members that carry no field value of the result's own entity, and the members that are stamped by their own
# entity's settings (`result`, a work package `target` or `parent_target`).
STAMPED_BY_THEIR_OWN_ENTITY = frozenset({"result", "target", "parent_target", "related_target"})
HEADER = frozenset({"action", "state", "ready", "message", "payload", "validation_errors"})

_BATCH_MEMBERS = {
    "confirmed": "a flag of the batch",
    "requires_confirmation": "a flag of the batch",
    "total": "a count",
    "succeeded": "a count",
    "failed": "a count",
    "items": "each item's result is stamped like a single write result",
}

NOT_AN_IDENTITY: dict[str, dict[str, str]] = {
    "QueryStarResult": {"starred": "the flag the caller passed: an action argument, not a stored field value"},
    "BulkWorkPackageWriteResult": dict(_BATCH_MEMBERS),
    "BulkMeetingAgendaItemWriteResult": dict(_BATCH_MEMBERS),
}
