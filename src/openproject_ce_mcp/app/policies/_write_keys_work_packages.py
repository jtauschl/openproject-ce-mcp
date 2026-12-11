"""The write declaration of the work package family: work package (with the comment, entity `activity`), relation,
watcher, emoji reaction, attachment, file link, wiki page link, project, time entry, membership and the star of a saved
query (entity `view`). Pure data, no I/O;
`write_keys` merges it.
"""

from __future__ import annotations

from .write_key_types import WriteKey, caller, constant, derived, key, locator, preserving, protocol

KEYS: dict[str, dict[str, WriteKey]] = {
    "work_package": {
        "subject": key(("subject",), caller("subject")),
        "description": key(("description",), caller("description")),
        "startDate": key(("start_date",), caller("start_date")),
        "dueDate": key(("due_date",), caller("due_date")),
        "estimatedTime": key(("estimated_time",), caller("estimated_time")),
        "remainingTime": key(("remaining_time",), caller("remaining_time"), derived("status")),
        "percentageDone": key(("percentage_done",), caller("percentage_done"), derived("status")),
        "duration": key(("duration",), caller("duration")),
        "lockVersion": key(
            ("lock_version",),
            preserving("the stored lockVersion"),
            reason="an update sends the lock version it read back, so the write conflicts on a concurrent change and sets no value the caller chose",
        ),
        "_links.type": key(("type",), caller("type")),
        "_links.version": key(("version",), caller("version")),
        "_links.targetVersions": key(("target_versions",), caller("target_versions"), caller("version")),
        "_links.observedInVersions": key(("observed_in_versions",), caller("observed_in_versions")),
        "_links.sprint": key(("sprint",), caller("sprint")),
        "_links.status": key(("status",), caller("status")),
        "_links.assignee": key(("assignee",), caller("assignee")),
        "_links.parent": key(("parent_id", "parent_display_id"), caller("parent"), caller("parent_work_package_id")),
        "_links.responsible": key(("responsible",), caller("responsible")),
        "_links.priority": key(("priority",), caller("priority")),
        "_links.category": key(("category",), caller("category")),
        "_links.projectPhase": key(("project_phase",), caller("project_phase")),
        "_links.project": key(("project",), caller("project"), derived("parent_work_package_id")),
    },
    "activity": {
        "comment": key(("comment",), caller("comment")),
        "internal": key((), caller("internal"), reason="no result field carries the internal flag of a comment"),
        "query.notify": key(
            (),
            protocol("notify"),
            reason="whether OpenProject mails the watchers of the comment is a delivery directive that no result field stores",
        ),
        "path.work_package": key(
            (),
            locator("work_package_id"),
            reason="the comment has no field for the work package it is posted on, the path only selects that work package",
        ),
    },
    "relation": {
        "type": key(("type",), caller("relation_type")),
        "description": key(("description",), caller("description")),
        "lag": key((), caller("lag"), reason="no result field carries the lag of a relation"),
        "_links.to": key(("to_id", "from_id"), caller("related_to_work_package_id")),
        "path.work_package": key(("from_id", "to_id"), caller("work_package_id")),
    },
    "watcher": {
        "_links.user": key(("id",), caller("user_id")),
        "path.work_package": key(
            (),
            locator("work_package_id"),
            reason="a watcher has no field for its work package, the path only selects the work package whose watcher list changes",
        ),
        "path.user": key(
            (),
            locator("user_id"),
            reason="a removal names the watcher to delete, it sets no field",
        ),
    },
    "emoji_reaction": {
        "reaction": key(("reaction",), caller("reaction")),
        "path.activity": key(
            (),
            locator("activity_id"),
            reason="a reaction has no field for the activity it is toggled on, the path only selects that activity",
        ),
    },
    "attachment": {
        "path.work_package": key(("container_id", "container_type"), caller("work_package_id")),
        "path.container": key(("container_id", "container_type"), caller("container_id")),
        "multipart.metadata.fileName": key(("file_name", "title"), derived("file_path")),
        "multipart.metadata.description": key(("description",), caller("description")),
        "multipart.file": key(("file_name", "title"), derived("file_path")),
    },
    "file_link": {},
    "wiki_page_link": {
        "path.work_package": key(("work_package_id",), caller("work_package_id")),
        "identifier": key(("identifier",), caller("identifier")),
        "_links.provider": key(("provider",), caller("provider")),
    },
    "project": {
        "name": key(("name",), caller("name")),
        "identifier": key(("identifier",), caller("identifier")),
        "description": key(("description",), caller("description")),
        "public": key(("public",), caller("public")),
        "active": key(("active",), caller("active")),
        "statusExplanation": key(("status_explanation",), caller("status_explanation")),
        "_links.status": key(("status",), caller("status")),
        "_links.parent": key(("parent_id", "parent_name"), caller("parent")),
        "path.source_project": key(
            (),
            locator("source_project"),
            reason="the source project of a copy is only read, the new project has no field that names it",
        ),
        "action.favorite": key(("favorited",), caller("favorite")),
    },
    "time_entry": {
        "hours": key(("hours",), caller("hours"), derived("end_time")),
        "spentOn": key(("spent_on",), caller("spent_on")),
        "startTime": key(("start_time",), caller("start_time")),
        "comment": key(("comment",), caller("comment")),
        "ongoing": key(("ongoing",), caller("ongoing"), constant("the default for ongoing")),
        "_links.workPackage": key(("entity_type", "entity_id", "entity_name"), caller("work_package_id")),
        "_links.project": key(("project",), caller("project")),
        "_links.user": key(("user", "user_id"), caller("user")),
        "_links.activity": key(("activity",), caller("activity")),
    },
    "view": {
        "action.set_starred": key(
            ("starred", ("board", "starred")),
            caller("starred"),
        ),
    },
    "membership": {
        "_links.project": key(("project_id", "project_name"), caller("project")),
        "_links.principal": key(("principal_id", "principal_name"), caller("principal")),
        "_links.roles": key(("role_ids", "role_names"), caller("roles")),
        "_meta.notificationMessage": key(
            (),
            protocol("notification_message"),
            reason="the message is mailed to the principal and no membership field stores it",
        ),
    },
}

ALIASES: dict[tuple[str, str], tuple[tuple[str, str], ...]] = {
    ("work_package", "_links.parent"): (("work_package", "parent"),),
    ("project", "_links.parent"): (("project", "parent"),),
    ("time_entry", "_links.workPackage"): (("time_entry", "entity"),),
    ("time_entry", "comment"): (("activity", "comment"),),
}
