"""The branches of each write tool, written by hand from the services: a branch is a shape of the write requests that a
parameter value selects (another method, another route depth, another number of writes, another form sequence). A tool
that is not listed has the single branch `default`. The inventory is a second hand-written list: the test compares it
with the cases, so a branch missing from both is found only by review against the services."""

from __future__ import annotations

WIRE_BRANCHES: dict[str, tuple[str, ...]] = {
    "bulk_create_meeting_agenda_items": ("default", "two_items"),
    "bulk_create_work_packages": ("item_fields", "item_aliases", "item_project", "two_items"),
    "bulk_update_work_packages": (
        "item_fields",
        "item_aliases",
        "item_append",
        "item_replace",
        "item_work_package_id",
        "two_items",
    ),
    "copy_project": ("default", "custom_fields"),
    "create_container_attachment": ("wiki_page", "post", "meeting", "activity"),
    "create_subtask": ("default", "parent_in_other_project", "version_model"),
    "create_time_entry": ("default", "project"),
    "create_time_entry_until": ("default", "project"),
    "create_user_working_hours": ("default", "fills_defaults"),
    "create_work_package": ("default", "project", "parent", "version_model", "parent_version_model"),
    "init_recurring_meeting_occurrence": ("open_template", "draft_template"),
    "mark_notifications_read": ("single", "all"),
    "mark_notifications_unread": ("single", "all"),
    "set_project_favorite": ("favorite", "unfavorite"),
    "set_query_starred": ("star", "unstar"),
    "set_user_locked": ("lock", "unlock"),
    "set_work_package_watcher": ("watch", "unwatch"),
    "update_document": ("default", "append", "replace"),
    "update_news": ("default", "append", "replace"),
    "update_project": ("default", "clear", "append", "replace"),
    "update_time_entry": ("default", "activity_name"),
    "update_time_entry_until": ("default", "activity_name"),
    "update_version": ("default", "append", "replace"),
    "update_work_package_comment": ("default", "append", "replace"),
    "update_work_package": ("default", "closing_status", "version_model", "append", "replace"),
}
