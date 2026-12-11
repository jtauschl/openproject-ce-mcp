"""The fields of the write results that no write key carries, with the reason (plan D7(d)). A result field is carried
by an owner of a declared key or listed here, so a new field of a result model forces the decision whether a write can set
it and a hide of it must refuse that write. Keyed by the class of the result model."""

from __future__ import annotations

_ASSIGNED = "assigned or stamped by the server"
_CAPABILITY = "what the caller may do with the record, computed by the server"
_SIZE = "size accounting of a text the model carries"
_CUSTOM_FIELDS = "custom fields are written as customField<N> keys by the custom-field writer"
_DERIVED = "derived or read by the server from other records"
_RECORD_ID = (
    "the id of the record the write names: a locator in the request path or assigned by the server, not a write key"
)
_TARGET_ECHO = "the work package the write names, echoed so the caller can check it before the confirmation; the key that names it is judged under its own owner"
_PROJECT_ECHO = "the project the write names, echoed from the identifier the caller gave; the key that names it is judged under its own owner"
_SOURCE_PROJECT = "the project a copy reads from; the tool only reads it and the new project has no field that names it"
_BULK_COUNT = "a counter of the bulk run, computed by the tool"

NOT_WRITTEN: dict[str, dict[str, str]] = {
    "ActivitySummary": {
        "comment_length": _SIZE,
        "comment_truncated": _SIZE,
        "created_at": _ASSIGNED,
        "details": "the journal changes the server records for the activity",
        "details_omitted": _SIZE,
        "details_truncated": _SIZE,
        "id": _ASSIGNED,
        "type": "the kind of the activity, assigned by the server",
        "user": "the author of the activity, set by the server from the token",
        "version": "the journal version, assigned by the server",
    },
    "AttachmentSummary": {
        "author": _ASSIGNED,
        "content_type": "the tool derives the MIME type from the file name and sends it as the type of the multipart file part, no caller input; the server stores its own detected type",
        "created_at": _ASSIGNED,
        "download_url": "a link built by the server",
        "file_size_bytes": "measured by the server from the upload (owner decision: a hide of it does not refuse an upload)",
        "id": _ASSIGNED,
        "status": "the scan state, assigned by the server",
    },
    "BoardDetail": {
        "can_delete": _CAPABILITY,
        "can_update": _CAPABILITY,
        "created_at": _ASSIGNED,
        "hidden": "OpenProject ignores it on write: the tool accepts the input and sends nothing",
        "highlighting_mode": "no write tool sets it",
        "id": _ASSIGNED,
        "timeline_zoom_level": "no write tool sets it",
        "timestamps": "no write tool sets it",
        "updated_at": _ASSIGNED,
    },
    "DocumentDetail": {
        "attachment_count": "counted by the server",
        "can_update": _CAPABILITY,
        "created_at": _ASSIGNED,
        "description_length": _SIZE,
        "description_truncated": _SIZE,
        "id": _ASSIGNED,
        "project": "an update does not move the document",
        "project_id": "an update does not move the document",
    },
    "EmojiReactionListResult": {
        "count": "the reaction list the server returns after the toggle",
        "results": "the reaction list the server returns after the toggle",
    },
    "GridSummary": {
        "created_at": _ASSIGNED,
        "id": _ASSIGNED,
        "updated_at": _ASSIGNED,
    },
    "GroupSummary": {
        "can_delete": _CAPABILITY,
        "can_update": _CAPABILITY,
        "created_at": _ASSIGNED,
        "id": _ASSIGNED,
        "member_count": "counted from the members",
        "updated_at": _ASSIGNED,
    },
    "MeetingAgendaItemSummary": {
        "author": _ASSIGNED,
        "created_at": _ASSIGNED,
        "id": _ASSIGNED,
        "lock_version": _ASSIGNED,
        "notes_length": _SIZE,
        "notes_truncated": _SIZE,
        "outcome_ids": "outcomes are attached by their own tools",
        "presenter": "no write tool sets the presenter",
        "updated_at": _ASSIGNED,
    },
    "MeetingOutcomeSummary": {
        "author": _ASSIGNED,
        "created_at": _ASSIGNED,
        "id": _ASSIGNED,
        "notes_length": _SIZE,
        "notes_truncated": _SIZE,
        "updated_at": _ASSIGNED,
    },
    "MeetingSectionSummary": {
        "created_at": _ASSIGNED,
        "id": _ASSIGNED,
        "updated_at": _ASSIGNED,
    },
    "MeetingSummary": {
        "author": _ASSIGNED,
        "created_at": _ASSIGNED,
        "end_time": "derived by the server from the start time and the duration",
        "id": _ASSIGNED,
        "template": "no write tool sets the template flag",
        "updated_at": _ASSIGNED,
    },
    "MembershipSummary": {
        "can_update": _CAPABILITY,
        "can_update_immediately": _CAPABILITY,
        "created_at": _ASSIGNED,
        "id": _ASSIGNED,
        "updated_at": _ASSIGNED,
    },
    "NewsDetail": {
        "author": _ASSIGNED,
        "can_delete": _CAPABILITY,
        "can_update": _CAPABILITY,
        "created_at": _ASSIGNED,
        "description_length": _SIZE,
        "description_truncated": _SIZE,
        "id": _ASSIGNED,
    },
    "ProjectDetail": {
        "ancestors": _DERIVED,
        "ancestors_truncated": _SIZE,
        "can_delete": _CAPABILITY,
        "can_update": _CAPABILITY,
        "created_at": _ASSIGNED,
        "custom_comments": _CUSTOM_FIELDS,
        "custom_comments_truncated": _SIZE,
        "custom_fields": _CUSTOM_FIELDS,
        "custom_fields_truncated": _SIZE,
        "description_length": _SIZE,
        "description_truncated": _SIZE,
        "id": _ASSIGNED,
        "status_explanation_length": _SIZE,
        "status_explanation_truncated": _SIZE,
        "updated_at": _ASSIGNED,
    },
    "RecurringMeetingSummary": {
        "author": _ASSIGNED,
        "created_at": _ASSIGNED,
        "duration": "no write tool sets the series duration",
        "id": _ASSIGNED,
        "location": "no write tool sets the series location",
        "notify": "no write tool sets the series notification flag",
        "template_meeting_id": "assigned by the server",
        "time_zone": "no write tool sets the series time zone",
        "updated_at": _ASSIGNED,
    },
    "RelationSummary": {
        "description_length": _SIZE,
        "description_truncated": _SIZE,
        "from_subject": "the subject of the linked work package, read by the server",
        "id": _ASSIGNED,
        "queried_perspective": "a read-side view of the relation",
        "to_subject": "the subject of the linked work package, read by the server",
    },
    "ReminderSummary": {
        "creator": _ASSIGNED,
        "id": _ASSIGNED,
    },
    "StorageDetail": {
        "authorization_state": "computed by the server",
        "configured": "computed by the server",
        "created_at": _ASSIGNED,
        "forbidden_file_name_characters": "returned by the server for the storage type",
        "has_application_password": "computed by the server from the stored secret",
        "id": _ASSIGNED,
        "updated_at": _ASSIGNED,
    },
    "TimeEntrySummary": {
        "comment_length": _SIZE,
        "comment_truncated": _SIZE,
        "created_at": _ASSIGNED,
        "end_time": "derived by the server from the start time and the hours",
        "id": _ASSIGNED,
        "updated_at": _ASSIGNED,
    },
    "UserDetail": {
        "auth_source": "no write tool sets the authentication source",
        "avatar_url": "a link built by the server",
        "created_at": _ASSIGNED,
        "id": _ASSIGNED,
        "identity_url": "assigned by the server",
        "updated_at": _ASSIGNED,
    },
    "UserNonWorkingTimeSummary": {
        "id": _ASSIGNED,
    },
    "UserWorkingHoursSummary": {
        "id": _ASSIGNED,
    },
    "VersionDetail": {
        "created_at": _ASSIGNED,
        "description_length": _SIZE,
        "description_truncated": _SIZE,
        "id": _ASSIGNED,
        "updated_at": _ASSIGNED,
    },
    "WatcherSummary": {
        "login": "the profile of the watching user",
        "name": "the profile of the watching user",
    },
    "WikiPageLinkSummary": {
        "author": "the adapter sends `_links.author` explicitly as the current user, no caller input; the plan leaves its declaration to the wiki-link author item of OPM-953",
        "created_at": _ASSIGNED,
        "id": _ASSIGNED,
        "link_type": "assigned by the server",
        "updated_at": _ASSIGNED,
    },
    "WorkPackageDetail": {
        "allowed_statuses": "read on request from the update form; no write key carries it",
        "ancestors": _DERIVED,
        "ancestors_truncated": _SIZE,
        "author": _ASSIGNED,
        "children": _DERIVED,
        "children_truncated": _SIZE,
        "created_at": _ASSIGNED,
        "custom_comments": _CUSTOM_FIELDS,
        "custom_comments_truncated": _SIZE,
        "custom_fields": _CUSTOM_FIELDS,
        "custom_fields_truncated": _SIZE,
        "derived_due_date": _DERIVED,
        "derived_estimated_time": _DERIVED,
        "derived_percentage_done": _DERIVED,
        "derived_remaining_time": _DERIVED,
        "derived_start_date": _DERIVED,
        "description_length": _SIZE,
        "description_truncated": _SIZE,
        "display_id": _DERIVED,
        "has_project_attributes": _DERIVED,
        "id": _ASSIGNED,
        "ignore_non_working_days": "no write tool sets the scheduling mode",
        "schedule_manually": "no write tool sets the scheduling mode",
        "spent_time": _DERIVED,
        "updated_at": _ASSIGNED,
    },
    "ActivityWriteResult": {
        "target": _TARGET_ECHO,
        "work_package_id": _RECORD_ID,
    },
    "AttachmentWriteResult": {
        "attachment_id": _RECORD_ID,
        "target": _TARGET_ECHO,
        "work_package_id": _RECORD_ID,
    },
    "BoardWriteResult": {
        "board_id": _RECORD_ID,
    },
    "ContainerAttachmentWriteResult": {
        "attachment_id": _RECORD_ID,
    },
    "QueryStarResult": {
        "query_id": _RECORD_ID,
    },
    "BulkMeetingAgendaItemWriteResult": {
        "confirmed": _BULK_COUNT,
        "failed": _BULK_COUNT,
        "requires_confirmation": _BULK_COUNT,
        "succeeded": _BULK_COUNT,
        "total": _BULK_COUNT,
    },
    "BulkWorkPackageWriteResult": {
        "confirmed": _BULK_COUNT,
        "failed": _BULK_COUNT,
        "requires_confirmation": _BULK_COUNT,
        "succeeded": _BULK_COUNT,
        "total": _BULK_COUNT,
    },
    "DocumentWriteResult": {
        "document_id": _RECORD_ID,
        "project": _PROJECT_ECHO,
    },
    "EmojiReactionWriteResult": {
        "activity_id": _RECORD_ID,
    },
    "FavoriteWriteResult": {
        "project": _PROJECT_ECHO,
        "project_id": _PROJECT_ECHO,
    },
    "FileLinkWriteResult": {
        "file_link_id": _RECORD_ID,
        "work_package_id": _RECORD_ID,
    },
    "GridWriteResult": {
        "grid_id": _RECORD_ID,
    },
    "GroupWriteResult": {
        "group_id": _RECORD_ID,
    },
    "MeetingAgendaItemWriteResult": {
        "agenda_item_id": _RECORD_ID,
        "target": _TARGET_ECHO,
    },
    "MeetingOutcomeWriteResult": {
        "outcome_id": _RECORD_ID,
        "target": _TARGET_ECHO,
    },
    "MeetingSectionWriteResult": {
        "section_id": _RECORD_ID,
    },
    "MeetingWriteResult": {
        "meeting_id": _RECORD_ID,
    },
    "MembershipWriteResult": {
        "membership_id": _RECORD_ID,
        "project": _PROJECT_ECHO,
    },
    "NewsWriteResult": {
        "news_id": _RECORD_ID,
    },
    "NotificationMarkResult": {
        "notification_id": _RECORD_ID,
    },
    "ProjectCopyResult": {
        "job_status_id": "the id of the server job that runs the copy, assigned by the server",
        "parent_target": _TARGET_ECHO,
        "source_project": _SOURCE_PROJECT,
        "source_project_id": _SOURCE_PROJECT,
    },
    "ProjectWriteResult": {
        "parent_target": _TARGET_ECHO,
        "project": _PROJECT_ECHO,
        "project_id": _PROJECT_ECHO,
    },
    "RelationUpdateResult": {
        "relation_id": _RECORD_ID,
    },
    "RelationWriteResult": {
        "related_target": _TARGET_ECHO,
        "relation_id": _RECORD_ID,
        "target": _TARGET_ECHO,
        "work_package_id": _RECORD_ID,
    },
    "ReminderWriteResult": {
        "reminder_id": _RECORD_ID,
        "target": _TARGET_ECHO,
    },
    "StorageWriteResult": {
        "storage_id": _RECORD_ID,
    },
    "TimeEntryWriteResult": {
        "target": _TARGET_ECHO,
        "time_entry_id": _RECORD_ID,
    },
    "UserNonWorkingTimeWriteResult": {
        "non_working_time_id": _RECORD_ID,
    },
    "UserWorkingHoursWriteResult": {
        "working_hours_id": _RECORD_ID,
    },
    "UserWriteResult": {
        "user_id": _RECORD_ID,
    },
    "VersionWriteResult": {
        "project": _PROJECT_ECHO,
        "version_id": _RECORD_ID,
    },
    "WatcherWriteResult": {
        "target": _TARGET_ECHO,
        "watcher_user_id": "echo of the user the caller named, a locator the declaration lists without an owner",
        "work_package_id": _RECORD_ID,
    },
    "WikiPageLinkWriteResult": {
        "link_id": _RECORD_ID,
        "target": _TARGET_ECHO,
    },
    "WorkPackageWriteResult": {
        "parent_target": _TARGET_ECHO,
        "target": _TARGET_ECHO,
        "work_package_id": _RECORD_ID,
    },
}
