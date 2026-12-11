"""The write requests of the base run of every case that sends more than one, in order (method, route): a form or
validation request before the commit, a lookup that is a POST, the second item of a bulk. The landing rows say where a
value lands; this table says which requests a run sends at all, so a dropped or reordered request fails even when no
parameter lands on it. A case with a single write request has no entry; its rows pin it."""

from __future__ import annotations

WRITE_SEQUENCES: dict[tuple[str, str], tuple[tuple[str, str], ...]] = {
    ("create_user", "default"): (
        ("POST", "/api/v3/users/form"),
        ("POST", "/api/v3/users"),
    ),
    ("update_user", "default"): (
        ("POST", "/api/v3/users/9/form"),
        ("PATCH", "/api/v3/users/9"),
    ),
    ("create_membership", "default"): (
        ("POST", "/api/v3/memberships/form"),
        ("POST", "/api/v3/memberships"),
    ),
    ("update_membership", "default"): (
        ("POST", "/api/v3/memberships/3/form"),
        ("PATCH", "/api/v3/memberships/3"),
    ),
    ("create_meeting", "default"): (
        ("POST", "/api/v3/meetings/form"),
        ("POST", "/api/v3/meetings"),
    ),
    ("update_meeting", "default"): (
        ("POST", "/api/v3/meetings/12/form"),
        ("PATCH", "/api/v3/meetings/12"),
    ),
    ("bulk_create_meeting_agenda_items", "two_items"): (
        ("POST", "/api/v3/meeting_agenda_items"),
        ("POST", "/api/v3/meeting_agenda_items"),
    ),
    ("init_recurring_meeting_occurrence", "draft_template"): (
        ("PATCH", "/api/v3/meetings/60"),
        ("POST", "/api/v3/recurring_meetings/51/occurrences/2026-09-08T09:00:00Z/init"),
    ),
    ("create_project", "default"): (
        ("POST", "/api/v3/projects/form"),
        ("POST", "/api/v3/projects/form"),
        ("POST", "/api/v3/projects"),
    ),
    ("update_project", "default"): (
        ("POST", "/api/v3/projects/1/form"),
        ("POST", "/api/v3/projects/1/form"),
        ("PATCH", "/api/v3/projects/1"),
    ),
    ("update_project", "clear"): (
        ("POST", "/api/v3/projects/1/form"),
        ("POST", "/api/v3/projects/1/form"),
        ("PATCH", "/api/v3/projects/1"),
    ),
    ("update_project", "append"): (
        ("POST", "/api/v3/projects/1/form"),
        ("POST", "/api/v3/projects/1/form"),
        ("PATCH", "/api/v3/projects/1"),
    ),
    ("update_project", "replace"): (
        ("POST", "/api/v3/projects/1/form"),
        ("POST", "/api/v3/projects/1/form"),
        ("PATCH", "/api/v3/projects/1"),
    ),
    ("copy_project", "default"): (
        ("POST", "/api/v3/projects/form"),
        ("POST", "/api/v3/projects/1/copy/form"),
        ("POST", "/api/v3/projects/1/copy"),
    ),
    ("copy_project", "custom_fields"): (
        ("POST", "/api/v3/projects/form"),
        ("POST", "/api/v3/projects/1/copy/form"),
        ("POST", "/api/v3/projects/1/copy/form"),
        ("POST", "/api/v3/projects/1/copy"),
    ),
    ("create_grid", "default"): (
        ("POST", "/api/v3/grids/form"),
        ("POST", "/api/v3/grids"),
    ),
    ("update_grid", "default"): (
        ("POST", "/api/v3/grids/55/form"),
        ("PATCH", "/api/v3/grids/55"),
    ),
    ("create_version", "default"): (
        ("POST", "/api/v3/versions/form"),
        ("POST", "/api/v3/versions"),
    ),
    ("update_version", "default"): (
        ("POST", "/api/v3/versions/8/form"),
        ("PATCH", "/api/v3/versions/8"),
    ),
    ("update_version", "append"): (
        ("POST", "/api/v3/versions/8/form"),
        ("PATCH", "/api/v3/versions/8"),
    ),
    ("update_version", "replace"): (
        ("POST", "/api/v3/versions/8/form"),
        ("PATCH", "/api/v3/versions/8"),
    ),
    ("create_board", "default"): (
        ("POST", "/api/v3/queries/form"),
        ("POST", "/api/v3/queries"),
    ),
    ("update_board", "default"): (
        ("POST", "/api/v3/queries/12/form"),
        ("PATCH", "/api/v3/queries/12"),
    ),
    ("create_work_package", "default"): (
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/work_packages"),
    ),
    ("create_work_package", "project"): (
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/work_packages"),
    ),
    ("create_work_package", "parent"): (
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/work_packages"),
    ),
    ("create_work_package", "version_model"): (
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/work_packages"),
    ),
    ("create_work_package", "parent_version_model"): (
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/work_packages"),
    ),
    ("create_subtask", "default"): (
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/work_packages"),
    ),
    ("create_subtask", "parent_in_other_project"): (
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/work_packages"),
    ),
    ("create_subtask", "version_model"): (
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/work_packages"),
    ),
    ("update_work_package", "default"): (
        ("POST", "/api/v3/work_packages/42/form"),
        ("POST", "/api/v3/work_packages/42/form"),
        ("PATCH", "/api/v3/work_packages/42"),
    ),
    ("update_work_package", "closing_status"): (
        ("POST", "/api/v3/work_packages/42/form"),
        ("POST", "/api/v3/work_packages/42/form"),
        ("PATCH", "/api/v3/work_packages/42"),
    ),
    ("update_work_package", "version_model"): (
        ("POST", "/api/v3/work_packages/42/form"),
        ("POST", "/api/v3/work_packages/42/form"),
        ("PATCH", "/api/v3/work_packages/42"),
    ),
    ("update_work_package", "append"): (
        ("POST", "/api/v3/work_packages/42/form"),
        ("POST", "/api/v3/work_packages/42/form"),
        ("PATCH", "/api/v3/work_packages/42"),
    ),
    ("update_work_package", "replace"): (
        ("POST", "/api/v3/work_packages/42/form"),
        ("POST", "/api/v3/work_packages/42/form"),
        ("PATCH", "/api/v3/work_packages/42"),
    ),
    ("bulk_create_work_packages", "item_fields"): (
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/work_packages"),
    ),
    ("bulk_create_work_packages", "item_aliases"): (
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/work_packages"),
    ),
    ("bulk_create_work_packages", "item_project"): (
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/work_packages"),
    ),
    ("bulk_create_work_packages", "two_items"): (
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/work_packages"),
        ("POST", "/api/v3/projects/1/work_packages/form"),
        ("POST", "/api/v3/work_packages"),
    ),
    ("bulk_update_work_packages", "item_fields"): (
        ("POST", "/api/v3/work_packages/42/form"),
        ("PATCH", "/api/v3/work_packages/42"),
    ),
    ("bulk_update_work_packages", "item_aliases"): (
        ("POST", "/api/v3/work_packages/42/form"),
        ("PATCH", "/api/v3/work_packages/42"),
    ),
    ("bulk_update_work_packages", "item_append"): (
        ("POST", "/api/v3/work_packages/42/form"),
        ("PATCH", "/api/v3/work_packages/42"),
    ),
    ("bulk_update_work_packages", "item_replace"): (
        ("POST", "/api/v3/work_packages/42/form"),
        ("PATCH", "/api/v3/work_packages/42"),
    ),
    ("bulk_update_work_packages", "item_work_package_id"): (
        ("POST", "/api/v3/work_packages/42/form"),
        ("PATCH", "/api/v3/work_packages/42"),
    ),
    ("bulk_update_work_packages", "two_items"): (
        ("POST", "/api/v3/work_packages/42/form"),
        ("PATCH", "/api/v3/work_packages/42"),
        ("POST", "/api/v3/work_packages/43/form"),
        ("PATCH", "/api/v3/work_packages/43"),
    ),
    ("create_time_entry", "default"): (
        ("POST", "/api/v3/time_entries/form"),
        ("POST", "/api/v3/time_entries/form"),
        ("POST", "/api/v3/time_entries"),
    ),
    ("create_time_entry", "project"): (
        ("POST", "/api/v3/time_entries/form"),
        ("POST", "/api/v3/time_entries/form"),
        ("POST", "/api/v3/time_entries"),
    ),
    ("create_time_entry_until", "default"): (
        ("POST", "/api/v3/time_entries/form"),
        ("POST", "/api/v3/time_entries/form"),
        ("POST", "/api/v3/time_entries"),
    ),
    ("create_time_entry_until", "project"): (
        ("POST", "/api/v3/time_entries/form"),
        ("POST", "/api/v3/time_entries/form"),
        ("POST", "/api/v3/time_entries"),
    ),
    ("update_time_entry", "default"): (
        ("POST", "/api/v3/time_entries/8/form"),
        ("PATCH", "/api/v3/time_entries/8"),
    ),
    ("update_time_entry", "activity_name"): (
        ("POST", "/api/v3/time_entries/form"),
        ("POST", "/api/v3/time_entries/8/form"),
        ("PATCH", "/api/v3/time_entries/8"),
    ),
    ("update_time_entry_until", "default"): (
        ("POST", "/api/v3/time_entries/8/form"),
        ("PATCH", "/api/v3/time_entries/8"),
    ),
    ("update_time_entry_until", "activity_name"): (
        ("POST", "/api/v3/time_entries/form"),
        ("POST", "/api/v3/time_entries/8/form"),
        ("PATCH", "/api/v3/time_entries/8"),
    ),
}
