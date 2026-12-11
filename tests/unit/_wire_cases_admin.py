"""Wire cases of the admin (user, group, storage), membership and personal (notification, preferences) tools."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

import httpx
from _wire_types import Action, Const, Lands, Param, WireCase
from _write_contract_cases_membership_version_board_admin import _admin_settings, _settings
from _write_contract_cases_personal_attachment import _base_personal_settings

_USER = "user"
_GROUP = "group"
_STORAGE = "storage"
_MEMBERSHIP = "membership"
_PREFERENCES = "user_preferences"
_NOTIFICATION = "notification"

_Handler = Callable[[httpx.Request], httpx.Response]


def _body(request: httpx.Request) -> dict[str, Any]:
    return json.loads(request.content) if request.content else {}


def _reply(request: httpx.Request, status: int, body: Any = None) -> httpx.Response:
    return (
        httpx.Response(status, json=body, request=request)
        if body is not None
        else httpx.Response(status, request=request)
    )


def _form(request: httpx.Request, payload: dict[str, Any]) -> httpx.Response:
    return _reply(request, 200, {"_embedded": {"payload": payload, "validationErrors": {}}})


def _unexpected(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"Unexpected request: {request.method} {request.url}")


_NO_PASSWORD_FIELD = "the password is a secret that no result field carries"


def _both(
    method: str,
    form_route: str,
    route: str,
    key: str,
    entity: str,
    result_field: str | None,
    send: str = "caller",
    expected: tuple[Any, Any] | None = None,
    ownerless: str = "",
) -> tuple[Lands, ...]:
    """The landing of a value on the validation form and on the commit of a create or an update."""
    return (
        Lands("POST", form_route, key, entity, send, result_field=result_field, expected=expected, ownerless=ownerless),
        Lands(method, route, key, entity, send, result_field=result_field, expected=expected, ownerless=ownerless),
    )


# --- users ---------------------------------------------------------------------------------------------------------


def _user_handler(request: httpx.Request) -> httpx.Response:
    path, method = request.url.path, request.method
    if path == "/api/v3/users/form" and method == "POST":
        return _form(request, {key: value for key, value in _body(request).items() if key != "password"})
    if path == "/api/v3/users" and method == "POST":
        return _reply(request, 201, {"id": 9, **_body(request)})
    match = re.fullmatch(r"/api/v3/users/(\d+)(/form|/lock)?", path)
    if match is None:
        return _unexpected(request)
    user_id, suffix = int(match.group(1)), match.group(2)
    if suffix == "/form" and method == "POST":
        return _form(request, _body(request))
    if suffix == "/lock" and method in {"POST", "DELETE"}:
        return _reply(
            request, 200, {"id": user_id, "login": "ada", "status": "locked" if method == "POST" else "active"}
        )
    if suffix is None and method == "PATCH":
        return _reply(request, 200, {"id": user_id, **_body(request)})
    if suffix is None and method == "DELETE":
        return _reply(request, 202)
    if suffix is None and method == "GET":
        return _reply(request, 200, {"_type": "User", "id": user_id, "login": "ada", "name": "Ada", "_links": {}})
    return _unexpected(request)


_USER_ID = Param(9, 10)
_CREATE_USER = "/api/v3/users"
_UPDATE_USER_FORM = "/api/v3/users/9/form"
_UPDATE_USER = "/api/v3/users/9"
_USER_FIELDS = (
    ("login", "login", "login", Param("ada", "grace")),
    ("email", "email", "email", Param("ada@example.com", "grace@example.com")),
    ("firstname", "firstName", "firstname", Param("Ada", "Grace")),
    ("lastname", "lastName", "lastname", Param("Lovelace", "Hopper")),
    ("admin", "admin", "admin", Param(True, False)),
    ("language", "language", "language", Param("en", "de")),
)


def _user_lands(method: str, form_route: str, route: str, fields: tuple[tuple[Any, ...], ...]) -> dict[str, Any]:
    return {param: _both(method, form_route, route, key, _USER, field) for param, key, field, _ in fields}


_USER_CASES = (
    WireCase(
        tool="create_user",
        branch="default",
        kwargs={"login": "ada", "email": "ada@example.com", "firstname": "Ada", "lastname": "Lovelace"},
        settings=_admin_settings(),
        handler=_user_handler,
        params={
            **{param: values for param, _, _, values in _USER_FIELDS},
            "password": Param("secret-one", "secret-two"),
            "status": Param("active", "invited"),
        },
        lands={
            **_user_lands("POST", "/api/v3/users/form", _CREATE_USER, _USER_FIELDS),
            "password": _both(
                "POST", "/api/v3/users/form", _CREATE_USER, "password", _USER, None, ownerless=_NO_PASSWORD_FIELD
            ),
            "status": _both("POST", "/api/v3/users/form", _CREATE_USER, "status", _USER, "status"),
        },
    ),
    WireCase(
        tool="update_user",
        branch="default",
        kwargs={
            "user_id": 9,
            "login": "ada",
            "email": "ada@example.com",
            "firstname": "Ada",
            "lastname": "Lovelace",
            "admin": True,
            "language": "en",
        },
        settings=_admin_settings(),
        handler=_user_handler,
        params={"user_id": _USER_ID, **{param: values for param, _, _, values in _USER_FIELDS}},
        lands={
            "user_id": (
                Lands("POST", "/api/v3/users/{}/form", "path.id", _USER, "target"),
                Lands("PATCH", "/api/v3/users/{}", "path.id", _USER, "target"),
            ),
            **_user_lands("PATCH", _UPDATE_USER_FORM, _UPDATE_USER, _USER_FIELDS),
        },
    ),
    WireCase(
        tool="delete_user",
        branch="default",
        kwargs={"user_id": 9},
        settings=_admin_settings(),
        handler=_user_handler,
        params={"user_id": _USER_ID},
        lands={"user_id": (Lands("DELETE", "/api/v3/users/{}", "path.id", _USER, "target"),)},
    ),
    WireCase(
        tool="set_user_locked",
        branch="lock",
        kwargs={"user_id": 9, "locked": True},
        settings=_admin_settings(),
        handler=_user_handler,
        params={"user_id": _USER_ID},
        lands={"user_id": (Lands("POST", "/api/v3/users/{}/lock", "path.id", _USER, "target"),)},
        actions=(Action("POST", "/api/v3/users/{}/lock", _USER, "action.lock", "caller", owner="status"),),
        selects={"locked": "selects the branch; covered by the cases lock and unlock"},
    ),
    WireCase(
        tool="set_user_locked",
        branch="unlock",
        kwargs={"user_id": 9, "locked": False},
        settings=_admin_settings(),
        handler=_user_handler,
        params={"user_id": _USER_ID},
        lands={"user_id": (Lands("DELETE", "/api/v3/users/{}/lock", "path.id", _USER, "target"),)},
        actions=(Action("DELETE", "/api/v3/users/{}/lock", _USER, "action.unlock", "caller", owner="status"),),
        selects={"locked": "selects the branch; covered by the cases lock and unlock"},
    ),
)


# --- groups --------------------------------------------------------------------------------------------------------

_GROUP_MEMBERS = (1, 2, 3, 4)


def _member_links(ids: tuple[int, ...] | list[int]) -> list[dict[str, str]]:
    return [{"href": f"/api/v3/users/{user_id}"} for user_id in ids]


def _group_handler(request: httpx.Request) -> httpx.Response:
    path, method = request.url.path, request.method
    if path == "/api/v3/groups" and method == "POST":
        return _reply(request, 201, {"id": 3, **_body(request)})
    match = re.fullmatch(r"/api/v3/groups/(\d+)", path)
    if match is None:
        return _unexpected(request)
    group_id = int(match.group(1))
    if method == "GET":
        return _reply(
            request,
            200,
            {"_type": "Group", "id": group_id, "name": "Backend", "_links": {"members": _member_links(_GROUP_MEMBERS)}},
        )
    if method == "PATCH":
        return _reply(request, 200, {"id": group_id, **_body(request)})
    if method == "DELETE":
        return _reply(request, 202)
    return _unexpected(request)


_GROUP_ID = Param(3, 4)
_MEMBERS_NO_ECHO = "the write result is a group summary that carries member_count only, no member list"

_GROUP_CASES = (
    WireCase(
        tool="create_group",
        branch="default",
        kwargs={"name": "Developers"},
        settings=_admin_settings(),
        handler=_group_handler,
        params={"name": Param("Developers", "Operators"), "user_ids": Param([10, 11], [12, 13])},
        lands={
            "name": (Lands("POST", "/api/v3/groups", "name", _GROUP, result_field="name"),),
            "user_ids": (
                Lands("POST", "/api/v3/groups", "_links.members", _GROUP, no_echo=_MEMBERS_NO_ECHO, owner="members"),
            ),
        },
    ),
    WireCase(
        tool="update_group",
        branch="default",
        kwargs={"group_id": 3, "name": "Backend", "add_user_ids": [10, 11]},
        settings=_admin_settings(),
        handler=_group_handler,
        params={
            "group_id": _GROUP_ID,
            "name": Param("Backend", "Platform"),
            "add_user_ids": Param([10, 11], [12, 13]),
            "remove_user_ids": Param([1, 2], [3, 4]),
        },
        lands={
            "group_id": (Lands("PATCH", "/api/v3/groups/{}", "path.id", _GROUP, "target"),),
            "name": (Lands("PATCH", "/api/v3/groups/3", "name", _GROUP, result_field="name"),),
            "add_user_ids": (
                Lands(
                    "PATCH",
                    "/api/v3/groups/3",
                    "_links.members",
                    _GROUP,
                    "derived",
                    no_echo=_MEMBERS_NO_ECHO,
                    owner="members",
                ),
            ),
            "remove_user_ids": (
                Lands(
                    "PATCH",
                    "/api/v3/groups/3",
                    "_links.members",
                    _GROUP,
                    "derived",
                    no_echo=_MEMBERS_NO_ECHO,
                    owner="members",
                ),
            ),
        },
    ),
    WireCase(
        tool="delete_group",
        branch="default",
        kwargs={"group_id": 3},
        settings=_admin_settings(),
        handler=_group_handler,
        params={"group_id": _GROUP_ID},
        lands={"group_id": (Lands("DELETE", "/api/v3/groups/{}", "path.id", _GROUP, "target"),)},
    ),
)


# --- storages ------------------------------------------------------------------------------------------------------

_STORAGE_TYPE = "urn:openproject-org:api:v3:storages:"


def _storage_handler(request: httpx.Request) -> httpx.Response:
    path, method = request.url.path, request.method
    if path == "/api/v3/storages" and method == "POST":
        return _reply(request, 201, {"id": 7, **_body(request)})
    match = re.fullmatch(r"/api/v3/storages/(\d+)", path)
    if match is None:
        return _unexpected(request)
    storage_id = int(match.group(1))
    if method == "PATCH":
        return _reply(request, 200, {"id": storage_id, **_body(request)})
    if method == "DELETE":
        return _reply(request, 204)
    if method == "GET":
        return _reply(
            request,
            200,
            {"id": storage_id, "name": "Seed Storage", "_links": {"type": {"href": _STORAGE_TYPE + "Nextcloud"}}},
        )
    return _unexpected(request)


_STORAGE_ID = Param(7, 8)
_STORAGE_ROUTE = "/api/v3/storages"

_STORAGE_CASES = (
    WireCase(
        tool="create_storage",
        branch="default",
        kwargs={"name": "Files", "provider_type": "OneDrive"},
        settings=_admin_settings(),
        handler=_storage_handler,
        params={
            "name": Param("Files", "Archive"),
            "provider_type": Param("OneDrive", "Sharepoint"),
            "host": Param("https://one.example.com/", "https://two.example.com/"),
            "authentication_method": Param("two_way_oauth2", "oauth2_sso"),
            "tenant_id": Param("tenant-one", "tenant-two"),
            "drive_id": Param("drive-one", "drive-two"),
        },
        lands={
            "name": (Lands("POST", _STORAGE_ROUTE, "name", _STORAGE, result_field="name"),),
            "provider_type": (Lands("POST", _STORAGE_ROUTE, "_links.type", _STORAGE, result_field="provider_type"),),
            "host": (Lands("POST", _STORAGE_ROUTE, "_links.origin", _STORAGE, result_field="host"),),
            "authentication_method": (
                Lands(
                    "POST",
                    _STORAGE_ROUTE,
                    "_links.authenticationMethod",
                    _STORAGE,
                    result_field="authentication_method",
                ),
            ),
            "tenant_id": (Lands("POST", _STORAGE_ROUTE, "tenantId", _STORAGE, result_field="tenant_id"),),
            "drive_id": (Lands("POST", _STORAGE_ROUTE, "driveId", _STORAGE, result_field="drive_id"),),
        },
    ),
    WireCase(
        tool="update_storage",
        branch="default",
        kwargs={"storage_id": 7, "name": "Files", "host": "https://one.example.com/"},
        settings=_admin_settings(),
        handler=_storage_handler,
        params={
            "storage_id": _STORAGE_ID,
            "name": Param("Files", "Archive"),
            "host": Param("https://one.example.com/", "https://two.example.com/"),
        },
        lands={
            "storage_id": (Lands("PATCH", "/api/v3/storages/{}", "path.id", _STORAGE, "target"),),
            "name": (Lands("PATCH", "/api/v3/storages/7", "name", _STORAGE, result_field="name"),),
            "host": (Lands("PATCH", "/api/v3/storages/7", "_links.origin", _STORAGE, result_field="host"),),
        },
    ),
    WireCase(
        tool="delete_storage",
        branch="default",
        kwargs={"storage_id": 7},
        settings=_admin_settings(),
        handler=_storage_handler,
        params={"storage_id": _STORAGE_ID},
        lands={"storage_id": (Lands("DELETE", "/api/v3/storages/{}", "path.id", _STORAGE, "target"),)},
    ),
)


# --- memberships ---------------------------------------------------------------------------------------------------

_PROJECTS = {"alpha": 6, "beta": 7}
_ROLES = {1: "Developer", 2: "Member", 3: "Manager", 4: "Reader"}


def _project_name(project_id: int) -> str:
    return next(name for name, known in _PROJECTS.items() if known == project_id)


def _id_of(href: str) -> int:
    return int(href.rsplit("/", 1)[-1])


def _membership_record(membership_id: int, links: dict[str, Any]) -> dict[str, Any]:
    project_id = _id_of(links["project"]["href"])
    principal_id = _id_of(links["principal"]["href"])
    return {
        "id": membership_id,
        "_links": {
            "project": {"href": f"/api/v3/projects/{project_id}", "title": _project_name(project_id)},
            "principal": {"href": f"/api/v3/users/{principal_id}", "title": f"User {principal_id}"},
            "roles": [{"href": role["href"], "title": _ROLES[_id_of(role["href"])]} for role in links.get("roles", [])],
        },
    }


_STORED_MEMBERSHIP_LINKS = {
    "project": {"href": "/api/v3/projects/6"},
    "principal": {"href": "/api/v3/users/5"},
    "roles": [{"href": "/api/v3/roles/1"}],
}


def _membership_handler(request: httpx.Request) -> httpx.Response:
    path, method = request.url.path, request.method
    if method == "GET" and path.startswith("/api/v3/projects/"):
        identifier = path.rsplit("/", 1)[-1]
        if identifier in _PROJECTS:
            return _reply(
                request,
                200,
                {"_type": "Project", "id": _PROJECTS[identifier], "name": identifier, "identifier": identifier},
            )
        return _unexpected(request)
    if method == "GET" and path == "/api/v3/roles":
        elements = [
            {"id": role_id, "name": name, "_links": {"self": {"href": f"/api/v3/roles/{role_id}"}}}
            for role_id, name in _ROLES.items()
        ]
        return _reply(request, 200, {"_embedded": {"elements": elements}, "total": len(elements)})
    if path == "/api/v3/memberships/form" and method == "POST":
        return _form(request, _body(request))
    if path == "/api/v3/memberships" and method == "POST":
        return _reply(request, 201, _membership_record(14, _body(request)["_links"]))
    match = re.fullmatch(r"/api/v3/memberships/(\d+)(/form)?", path)
    if match is None:
        return _unexpected(request)
    membership_id = int(match.group(1))
    if match.group(2) and method == "POST":
        return _form(request, _body(request))
    if method == "GET":
        return _reply(request, 200, _membership_record(membership_id, _STORED_MEMBERSHIP_LINKS))
    if method == "PATCH":
        links = {**_STORED_MEMBERSHIP_LINKS, **_body(request)["_links"]}
        return _reply(request, 200, _membership_record(membership_id, links))
    if method == "DELETE":
        return _reply(request, 204)
    return _unexpected(request)


_MEMBERSHIP_ID = Param(3, 4)
_ROLES_PARAM = Param(["Member", "Reader"], ["Developer", "Manager"])
_NOTIFICATION_MESSAGE = Param("Welcome aboard", "Welcome back")
_CREATE_MEMBERSHIP = "/api/v3/memberships"
_CREATE_MEMBERSHIP_FORM = "/api/v3/memberships/form"
_MEMBERSHIP_MESSAGE = "_meta.notificationMessage"


def _membership_message_lands(method: str, form_route: str, route: str) -> tuple[Lands, ...]:
    return _both(method, form_route, route, _MEMBERSHIP_MESSAGE, _MEMBERSHIP, None, "protocol")


_MEMBERSHIP_CASES = (
    WireCase(
        tool="create_membership",
        branch="default",
        kwargs={"project": "alpha", "principal": "5", "roles": ["Member"]},
        settings=_settings(),
        handler=_membership_handler,
        params={
            "project": Param("alpha", "beta"),
            "principal": Param("5", "6"),
            "roles": _ROLES_PARAM,
            "notification_message": _NOTIFICATION_MESSAGE,
        },
        lands={
            "project": _both(
                "POST", _CREATE_MEMBERSHIP_FORM, _CREATE_MEMBERSHIP, "_links.project", _MEMBERSHIP, "project_name"
            ),
            "principal": _both(
                "POST",
                _CREATE_MEMBERSHIP_FORM,
                _CREATE_MEMBERSHIP,
                "_links.principal",
                _MEMBERSHIP,
                "principal_id",
                expected=(5, 6),
            ),
            "roles": _both(
                "POST", _CREATE_MEMBERSHIP_FORM, _CREATE_MEMBERSHIP, "_links.roles", _MEMBERSHIP, "role_names"
            ),
            "notification_message": _membership_message_lands("POST", _CREATE_MEMBERSHIP_FORM, _CREATE_MEMBERSHIP),
        },
    ),
    WireCase(
        tool="update_membership",
        branch="default",
        kwargs={"membership_id": 3, "roles": ["Member"]},
        settings=_settings(),
        handler=_membership_handler,
        params={"membership_id": _MEMBERSHIP_ID, "roles": _ROLES_PARAM, "notification_message": _NOTIFICATION_MESSAGE},
        lands={
            "membership_id": (
                Lands("POST", "/api/v3/memberships/{}/form", "path.id", _MEMBERSHIP, "target"),
                Lands("PATCH", "/api/v3/memberships/{}", "path.id", _MEMBERSHIP, "target"),
            ),
            "roles": _both(
                "PATCH",
                "/api/v3/memberships/3/form",
                "/api/v3/memberships/3",
                "_links.roles",
                _MEMBERSHIP,
                "role_names",
            ),
            "notification_message": _membership_message_lands(
                "PATCH", "/api/v3/memberships/3/form", "/api/v3/memberships/3"
            ),
        },
    ),
    WireCase(
        tool="delete_membership",
        branch="default",
        kwargs={"membership_id": 3},
        settings=_settings(),
        handler=_membership_handler,
        params={"membership_id": _MEMBERSHIP_ID},
        lands={"membership_id": (Lands("DELETE", "/api/v3/memberships/{}", "path.id", _MEMBERSHIP, "target"),)},
    ),
)


# --- notifications and preferences -------------------------------------------------------------------------------


def _notification_handler(request: httpx.Request) -> httpx.Response:
    path, method = request.url.path, request.method
    if method == "POST" and re.fullmatch(r"/api/v3/notifications/(\d+/)?(un)?read_ian", path):
        return _reply(request, 204)
    return _unexpected(request)


def _preferences_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/v3/my_preferences" and request.method == "PATCH":
        return _reply(request, 200, _body(request))
    return _unexpected(request)


_PERSONAL_SETTINGS = _base_personal_settings()
_NOTIFICATION_SELECTS_BRANCH = (
    "selects the branch (omitted: all unread notifications, this case; given: the case single)"
)
_NOTIFICATION_SELECTS_BRANCH_UNREAD = (
    "selects the branch (omitted: all read notifications, this case; given: the case single)"
)
_PREFERENCES_ROUTE = "/api/v3/my_preferences"

_PERSONAL_CASES = (
    WireCase(
        tool="mark_notifications_read",
        branch="single",
        kwargs={"notification_id": 10},
        settings=_PERSONAL_SETTINGS,
        handler=_notification_handler,
        params={"notification_id": Param(10, 11)},
        lands={
            "notification_id": (Lands("POST", "/api/v3/notifications/{}/read_ian", "path.id", _NOTIFICATION, "target"),)
        },
        actions=(
            Action(
                "POST", "/api/v3/notifications/{}/read_ian", _NOTIFICATION, "action.mark_read", "caller", owner="read"
            ),
        ),
        present=frozenset({"notification_id"}),
    ),
    WireCase(
        tool="mark_notifications_read",
        branch="all",
        kwargs={"notification_id": None},
        settings=_PERSONAL_SETTINGS,
        handler=_notification_handler,
        params={},
        lands={},
        consts=(Const("POST", "/api/v3/notifications/read_ian", "query.filters", _NOTIFICATION, "protocol"),),
        actions=(
            Action(
                "POST", "/api/v3/notifications/read_ian", _NOTIFICATION, "action.mark_all_read", "caller", owner="read"
            ),
        ),
        selects={"notification_id": _NOTIFICATION_SELECTS_BRANCH},
    ),
    WireCase(
        tool="mark_notifications_unread",
        branch="single",
        kwargs={"notification_id": 10},
        settings=_PERSONAL_SETTINGS,
        handler=_notification_handler,
        params={"notification_id": Param(10, 11)},
        lands={
            "notification_id": (
                Lands("POST", "/api/v3/notifications/{}/unread_ian", "path.id", _NOTIFICATION, "target"),
            )
        },
        actions=(
            Action(
                "POST",
                "/api/v3/notifications/{}/unread_ian",
                _NOTIFICATION,
                "action.mark_unread",
                "caller",
                owner="read",
            ),
        ),
        present=frozenset({"notification_id"}),
    ),
    WireCase(
        tool="mark_notifications_unread",
        branch="all",
        kwargs={"notification_id": None},
        settings=_PERSONAL_SETTINGS,
        handler=_notification_handler,
        params={},
        lands={},
        consts=(Const("POST", "/api/v3/notifications/unread_ian", "query.filters", _NOTIFICATION, "protocol"),),
        actions=(
            Action(
                "POST",
                "/api/v3/notifications/unread_ian",
                _NOTIFICATION,
                "action.mark_all_unread",
                "caller",
                owner="read",
            ),
        ),
        selects={"notification_id": _NOTIFICATION_SELECTS_BRANCH_UNREAD},
    ),
    WireCase(
        tool="update_my_preferences",
        branch="default",
        kwargs={"time_zone": "Europe/Berlin", "auto_hide_popups": True},
        settings=_PERSONAL_SETTINGS,
        handler=_preferences_handler,
        params={
            "time_zone": Param("Europe/Berlin", "America/New_York"),
            "comment_sort_descending": Param(True, False),
            "warn_on_leaving_unsaved": Param(True, False),
            "auto_hide_popups": Param(True, False),
        },
        lands={
            "time_zone": (Lands("PATCH", _PREFERENCES_ROUTE, "timeZone", _PREFERENCES, result_field="time_zone"),),
            "comment_sort_descending": (
                Lands(
                    "PATCH",
                    _PREFERENCES_ROUTE,
                    "commentSortDescending",
                    _PREFERENCES,
                    result_field="comment_sort_descending",
                ),
            ),
            "warn_on_leaving_unsaved": (
                Lands(
                    "PATCH",
                    _PREFERENCES_ROUTE,
                    "warnOnLeavingUnsaved",
                    _PREFERENCES,
                    result_field="warn_on_leaving_unsaved",
                ),
            ),
            "auto_hide_popups": (
                Lands("PATCH", _PREFERENCES_ROUTE, "autoHidePopups", _PREFERENCES, result_field="auto_hide_popups"),
            ),
        },
    ),
)

WIRE_CASES: tuple[WireCase, ...] = (
    *_USER_CASES,
    *_GROUP_CASES,
    *_STORAGE_CASES,
    *_MEMBERSHIP_CASES,
    *_PERSONAL_CASES,
)
