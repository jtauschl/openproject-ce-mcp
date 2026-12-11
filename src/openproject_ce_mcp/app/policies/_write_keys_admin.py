"""The write declaration of the admin, personal and user-schedule services. Pure data, no I/O.

Entities: user, group, storage, user_preferences, user_non_working_time, user_working_hours, notification. Each key is
the wire carrier as the request sends it; the owners are the result fields whose stored value the request sets.
"""

from __future__ import annotations

from .write_key_types import WriteKey, caller, constant, derived, key, locator, protocol

KEYS: dict[str, dict[str, WriteKey]] = {
    "user": {
        "login": key(("login",), caller("login")),
        "email": key(("email",), caller("email")),
        "firstName": key(("firstname", "name"), caller("firstname")),
        "lastName": key(("lastname", "name"), caller("lastname")),
        "admin": key(("admin",), caller("admin")),
        "status": key(("status", "locked"), caller("status")),
        "password": key((), caller("password"), reason="a write-only secret that no result field carries"),
        "language": key(("language",), caller("language")),
        "action.lock": key(("status", "locked"), caller("locked")),
        "action.unlock": key(("status", "locked"), caller("locked")),
    },
    "group": {
        "name": key(("name",), caller("name")),
        "_links.members": key(("members",), caller("user_ids"), derived("add_user_ids or remove_user_ids")),
    },
    "storage": {
        "name": key(("name",), caller("name")),
        "_links.type": key(("provider_type",), caller("provider_type")),
        "_links.origin": key(("host",), caller("host")),
        "_links.authenticationMethod": key(("authentication_method",), caller("authentication_method")),
        "tenantId": key(("tenant_id",), caller("tenant_id")),
        "driveId": key(("drive_id",), caller("drive_id")),
    },
    "user_preferences": {
        "timeZone": key(("time_zone",), caller("time_zone")),
        "commentSortDescending": key(("comment_sort_descending",), caller("comment_sort_descending")),
        "warnOnLeavingUnsaved": key(("warn_on_leaving_unsaved",), caller("warn_on_leaving_unsaved")),
        "autoHidePopups": key(("auto_hide_popups",), caller("auto_hide_popups")),
    },
    "user_non_working_time": {
        "path.user": key(
            ("user_id", "user_name"),
            caller("user_ref"),
            locator("user_ref"),
            reason="on update and delete the path user only finds an existing record and sets no field",
        ),
        "startDate": key(("start_date",), caller("start_date")),
        "endDate": key(("end_date",), caller("end_date")),
    },
    "user_working_hours": {
        "path.user": key(
            ("user_id", "user_name"),
            caller("user_ref"),
            locator("user_ref"),
            reason="on update and delete the path user only finds an existing record and sets no field",
        ),
        "validFrom": key(("valid_from",), caller("valid_from")),
        "mondayHours": key(("monday_hours",), caller("monday_hours"), constant("the default for monday_hours")),
        "tuesdayHours": key(("tuesday_hours",), caller("tuesday_hours"), constant("the default for tuesday_hours")),
        "wednesdayHours": key(
            ("wednesday_hours",), caller("wednesday_hours"), constant("the default for wednesday_hours")
        ),
        "thursdayHours": key(("thursday_hours",), caller("thursday_hours"), constant("the default for thursday_hours")),
        "fridayHours": key(("friday_hours",), caller("friday_hours"), constant("the default for friday_hours")),
        "saturdayHours": key(("saturday_hours",), caller("saturday_hours"), constant("the default for saturday_hours")),
        "sundayHours": key(("sunday_hours",), caller("sunday_hours"), constant("the default for sunday_hours")),
        "availabilityFactor": key(("availability_factor",), caller("availability_factor")),
    },
    "notification": {
        "action.mark_read": key(("read",), caller("notification_id")),
        "action.mark_unread": key(("read",), caller("notification_id")),
        "action.mark_all_read": key(("read",), caller("mark_notifications_read")),
        "action.mark_all_unread": key(("read",), caller("mark_notifications_unread")),
        "query.filters": key(
            (),
            protocol("the filter of the unread notifications"),
            reason=(
                "it selects which notifications the bulk action changes (the unread ones to mark read, the read "
                "ones to mark unread) and no result field carries it"
            ),
        ),
    },
}

ALIASES: dict[tuple[str, str], tuple[tuple[str, str], ...]] = {}
