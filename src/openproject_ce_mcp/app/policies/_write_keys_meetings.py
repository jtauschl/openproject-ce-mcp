"""The write declaration of the meetings family: agenda item, outcome, section, meeting, recurring meeting (with the
occurrence operations), board, grid, reminder, news, document and version. Pure data, no I/O; `write_keys` merges it.
A nested constant such as the `format` of a `notes` object is part of its parent key and has no row of its own.
"""

from __future__ import annotations

from .write_key_types import WriteKey, caller, constant, derived, key, preserving

KEYS: dict[str, dict[str, WriteKey]] = {
    "meeting_agenda_item": {
        "title": key(("title",), caller("title")),
        "notes": key(("notes",), caller("notes")),
        "durationInMinutes": key(("duration_in_minutes",), caller("duration_in_minutes")),
        "itemType": key(("item_type",), caller("item_type")),
        "position": key(("position",), caller("position")),
        "_links.meeting": key(("meeting_id",), caller("meeting_id")),
        "_links.workPackage": key(("work_package_id",), caller("work_package_id")),
        "_links.section": key(("meeting_section_id",), caller("meeting_section_id")),
    },
    "meeting_outcome": {
        "kind": key(("kind",), caller("kind")),
        "notes": key(("notes",), caller("notes")),
        "_links.agendaItem": key(("meeting_agenda_item_id",), caller("agenda_item_id")),
        "_links.workPackage": key(("work_package_id",), caller("work_package_id")),
    },
    "meeting_section": {
        "title": key(("title",), caller("title")),
        "position": key(("position",), caller("position")),
        "backlog": key(("backlog",), caller("backlog")),
        "_links.meeting": key(("meeting_id",), caller("meeting_id")),
    },
    "meeting": {
        "title": key(("title",), caller("title")),
        "location": key(("location",), caller("location")),
        "startTime": key(("start_time",), caller("start_time")),
        "duration": key(("duration",), caller("duration")),
        "state": key(("state",), caller("state"), constant("the template state of an occurrence init")),
        "sharing": key(("sharing",), caller("sharing")),
        "notify": key(("notify",), caller("notify")),
        "lockVersion": key(
            ("lock_version",),
            caller("lock_version"),
            preserving("the template lock version of an occurrence init"),
            reason=(
                "the init of an occurrence sends the template's stored lockVersion back with the state, so it "
                "writes no value the caller chose"
            ),
        ),
        "_links.project": key(("project_id", "project"), caller("project")),
        "_links.participants": key(("participants",), caller("participant_user_refs")),
    },
    "recurring_meeting": {
        "title": key(
            ("title",),
            caller("title"),
            preserving("the stored series title"),
            reason=(
                "an update that names no title sends the stored title back, because OpenProject 17.4 and later "
                "would write NULL onto the titles of the future occurrences"
            ),
        ),
        "frequency": key(("frequency",), caller("frequency")),
        "startTime": key(("start_time",), caller("start_time")),
        "interval": key(("interval",), caller("interval")),
        "endAfter": key(("end_after",), caller("end_after")),
        "endDate": key(("end_date",), caller("end_date")),
        "iterations": key(("iterations",), caller("iterations")),
        "monthlyDay": key(("monthly_day",), caller("monthly_day")),
        "monthlyOrdinal": key(("monthly_ordinal",), caller("monthly_ordinal")),
        "monthlyWeekday": key(("monthly_weekday",), caller("monthly_weekday")),
        "_links.project": key(("project_id", "project"), caller("project")),
        "path.recurring_meeting": key((("meeting", "recurring_meeting_id"),), caller("recurring_meeting_id")),
        "path.start_time": key((("meeting", "start_time"),), caller("start_time")),
        "action.init": key((("meeting", "state"),), caller("init_recurring_meeting_occurrence")),
        "action.cancel": key((("meeting", "state"),), caller("cancel_recurring_meeting_occurrence")),
        "action.end": key(("end_after", "end_date"), caller("end_recurring_meeting")),
    },
    "board": {
        "name": key(("name",), caller("name")),
        "public": key(("public",), caller("public")),
        "starred": key(("starred",), caller("starred")),
        "includeSubprojects": key(("include_subprojects",), caller("include_subprojects")),
        "showHierarchies": key(("show_hierarchies",), caller("show_hierarchies"), derived("group_by")),
        "timelineVisible": key(("timeline_visible",), caller("timeline_visible")),
        "filters": key(("filters",), caller("filters")),
        "_links.project": key(("project_id", "project"), caller("project")),
        "_links.groupBy": key(("group_by",), caller("group_by")),
        "_links.columns": key(("columns",), caller("columns")),
        "_links.sortBy": key(("sort_by",), caller("sort_by")),
        "_links.highlightedAttributes": key(("highlighted_attributes",), caller("highlighted_attributes")),
    },
    "grid": {
        "name": key(
            (),
            caller("name"),
            reason="no result field carries the grid name; its alias keeps a configuration that hides name refusing",
        ),
        "rowCount": key(("row_count",), caller("row_count")),
        "columnCount": key(("column_count",), caller("column_count")),
        "_links.scope": key(("scope",), caller("scope")),
    },
    "reminder": {
        "remindAt": key(("remind_at",), caller("remind_at")),
        "note": key(("note",), caller("note")),
        "path.work_package": key(("work_package_id",), caller("work_package_id")),
    },
    "news": {
        "title": key(("title",), caller("title")),
        "summary": key(("summary",), caller("summary")),
        "description": key(("description",), caller("description")),
        "_links.project": key(("project_id", "project"), caller("project")),
    },
    "document": {
        "title": key(("title",), caller("title")),
        "description": key(("description",), caller("description")),
    },
    "version": {
        "name": key(("name",), caller("name")),
        "description": key(("description",), caller("description")),
        "startDate": key(("start_date",), caller("start_date")),
        "endDate": key(("end_date",), caller("end_date")),
        "status": key(("status",), caller("status")),
        "sharing": key(("sharing",), caller("sharing")),
        "_links.definingProject": key(("defining_project",), caller("project")),
    },
}

ALIASES: dict[tuple[str, str], tuple[tuple[str, str], ...]] = {
    ("meeting_agenda_item", "_links.meeting"): (("meeting_agenda_item", "meeting"),),
    ("meeting_agenda_item", "_links.workPackage"): (("meeting_agenda_item", "work_package"),),
    ("meeting_agenda_item", "_links.section"): (("meeting_agenda_item", "meeting_section"),),
    ("meeting_outcome", "_links.agendaItem"): (("meeting_outcome", "meeting_agenda_item"),),
    ("meeting_outcome", "_links.workPackage"): (("meeting_outcome", "work_package"),),
    ("meeting_section", "_links.meeting"): (("meeting_section", "meeting"),),
    ("grid", "name"): (("grid", "name"),),
}
