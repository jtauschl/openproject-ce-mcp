"""Wire cases of the work package record tools: time entries, relations, reminders, attachments, file links and
wiki page links."""

from __future__ import annotations

import dataclasses
import email
import email.policy
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from _client_test_helpers import make_settings
from _wire_types import Const, Lands, Param, WireCase

from openproject_ce_mcp.config import Settings

_PROJECT = {"href": "/api/v3/projects/1", "title": "Demo"}
_ACTIVITIES = {1: "Development", 2: "Testing"}
_PROJECT_IDS = {"demo": 1, "other": 2}
_PROJECT_NAMES = {1: "Demo", 2: "Other"}


def _json(request: httpx.Request, body: Any, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=body, request=request)


def _unexpected(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"Unexpected request: {request.method} {request.url}")


def _work_package(wp_id: int) -> dict:
    return {"id": wp_id, "subject": f"WP {wp_id}", "_links": {"project": _PROJECT}}


def _tail_id(link: dict) -> int:
    return int(link["href"].rsplit("/", 1)[1])


# --- time entries ------------------------------------------------------------------------------------------------


def _entry_links(links: dict, activity_titles: dict[int, str]) -> dict:
    out: dict = {}
    for rel, link in links.items():
        number = _tail_id(link)
        title = {"project": _PROJECT_NAMES.get(number), "workPackage": f"WP {number}", "user": f"User {number}"}.get(
            rel
        )
        out[rel] = {"href": link["href"], "title": activity_titles[number] if rel == "activity" else title}
    return out


def _entry_record(entry_id: int, body: dict | None, activity_titles: dict[int, str]) -> dict:
    base: dict = {"id": entry_id, "hours": "PT1H", "spentOn": "2026-08-01", "_links": {"project": _PROJECT}}
    sent = body or {}
    return {
        **base,
        **{key: value for key, value in sent.items() if key != "_links"},
        "_links": {**base["_links"], **_entry_links(sent.get("_links", {}), activity_titles)},
    }


def _time_entry_handler(activity_titles: dict[int, str]) -> Callable[[httpx.Request], httpx.Response]:
    def handle(request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        if method == "GET" and (match := re.fullmatch(r"/api/v3/work_packages/(\d+)", path)):
            return _json(request, _work_package(int(match.group(1))))
        if method == "GET" and (match := re.fullmatch(r"/api/v3/projects/(demo|other)", path)):
            identifier = match.group(1)
            project_id = _PROJECT_IDS[identifier]
            project = {
                "_type": "Project",
                "id": project_id,
                "name": _PROJECT_NAMES[project_id],
                "identifier": identifier,
                "_links": {},
            }
            return _json(request, project)
        if method == "GET" and (match := re.fullmatch(r"/api/v3/time_entries/(\d+)", path)):
            return _json(request, _entry_record(int(match.group(1)), None, activity_titles))
        if method == "POST" and re.fullmatch(r"/api/v3/time_entries(/\d+)?/form", path):
            allowed = [{"id": number, "name": name} for number, name in _ACTIVITIES.items()]
            schema = {"activity": {"_embedded": {"allowedValues": allowed}}}
            payload = json.loads(request.content)
            return _json(request, {"_embedded": {"payload": payload, "validationErrors": {}, "schema": schema}})
        if method == "POST" and path == "/api/v3/time_entries":
            return _json(request, _entry_record(8, json.loads(request.content), activity_titles), 201)
        if method == "PATCH" and (match := re.fullmatch(r"/api/v3/time_entries/(\d+)", path)):
            record = _entry_record(int(match.group(1)), json.loads(request.content), activity_titles)
            return _json(request, record)
        if method == "DELETE" and re.fullmatch(r"/api/v3/time_entries/\d+", path):
            return httpx.Response(204, request=request)
        return _unexpected(request)

    return handle


_BY_NAME = _time_entry_handler(_ACTIVITIES)
_BY_ID = _time_entry_handler({number: str(number) for number in _ACTIVITIES})

_USER = Param("5", "6")
_ACTIVITY_NAME = Param("Development", "Testing")
_ACTIVITY_ID = Param("1", "2")
_SPENT_ON = Param("2026-08-02", "2026-08-03")
_COMMENT = Param("First comment", "Second comment")
_START = Param("2026-08-02T09:00:00Z", "2026-08-02T09:30:00Z")
_END = Param("2026-08-02T11:00:00Z", "2026-08-02T12:00:00Z")
_TE = "time_entry"
_TE_COLLECTION = "/api/v3/time_entries"
_TE_FORM = "/api/v3/time_entries/form"
_TE_ENTRY = "/api/v3/time_entries/8"
_TE_ENTRY_FORM = "/api/v3/time_entries/8/form"


def _te_lands(
    key: str,
    result_field: str | None,
    *,
    update: bool,
    send: str = "caller",
    expected: tuple[Any, Any] | None = None,
    lookup: bool = False,
) -> tuple[Lands, ...]:
    """A time entry key on its validation and commit request; `lookup` adds the activity lookup form of a create
    (the first POST to `time_entries/form`), which carries the entity link."""
    rows: list[Lands] = []
    if update:
        rows += [
            Lands("POST", _TE_ENTRY_FORM, key, _TE, send, result_field=result_field, expected=expected),
            Lands("PATCH", _TE_ENTRY, key, _TE, send, result_field=result_field, expected=expected),
        ]
    else:
        rows += [
            Lands("POST", _TE_FORM, key, _TE, send, instance=1, result_field=result_field, expected=expected),
            Lands("POST", _TE_COLLECTION, key, _TE, send, result_field=result_field, expected=expected),
        ]
    if lookup:
        rows.insert(0, Lands("POST", _TE_FORM, key, _TE, send, result_field=result_field, expected=expected))
    return tuple(rows)


def _te_target_lands() -> tuple[Lands, ...]:
    return (
        Lands("POST", "/api/v3/time_entries/{}/form", "path.id", _TE, "target"),
        Lands("PATCH", "/api/v3/time_entries/{}", "path.id", _TE, "target"),
    )


_STOP = "2026-08-02T10:00:00Z"
_BEGIN = "2026-08-02T09:00:00Z"
# Written by hand: the stored end is 10:00, so a start of 09:00 or 09:30 gives one hour or 30 minutes; the stored
# start is 09:00, so an end of 11:00 or 12:00 gives two or three hours.
_HOURS_BY_START = ("PT1H", "PT30M")
_HOURS_BY_END = ("PT2H", "PT3H")
_USER_IDS = (5, 6)
_PROJECT_TITLES = ("Demo", "Other")


def _until_lands(*, update: bool) -> dict[str, tuple[Lands, ...]]:
    return {
        "start_time": (
            *_te_lands("startTime", "start_time", update=update),
            *_te_lands("hours", "hours", update=update, send="derived", expected=_HOURS_BY_START),
        ),
        "end_time": _te_lands("hours", "hours", update=update, send="derived", expected=_HOURS_BY_END),
    }


def _create_lands(*, until: bool, project: bool) -> dict[str, tuple[Lands, ...]]:
    if project:
        entity = {
            "project": _te_lands("_links.project", "project", update=False, lookup=True, expected=_PROJECT_TITLES)
        }
    else:
        entity = {"work_package_id": _te_lands("_links.workPackage", "entity_id", update=False, lookup=True)}
    lands: dict[str, tuple[Lands, ...]] = {
        **entity,
        "activity": _te_lands("_links.activity", "activity", update=False),
        "spent_on": _te_lands("spentOn", "spent_on", update=False),
        "user": _te_lands("_links.user", "user_id", update=False, expected=_USER_IDS),
        "comment": _te_lands("comment", "comment", update=False),
    }
    if until:
        lands |= _until_lands(update=False)
    else:
        lands["hours"] = _te_lands("hours", "hours", update=False)
        lands["start_time"] = _te_lands("startTime", "start_time", update=False)
        lands["ongoing"] = _te_lands("ongoing", "ongoing", update=False)
    return lands


_PROJECT_IGNORED = (
    "the work package link replaces the project link in the payload and the activity lookup, and the project "
    "itself is only read"
)


def _create_case(tool: str, *, project: bool) -> WireCase:
    until = tool.endswith("_until")
    if until:
        base = {"activity": "Development", "start_time": _BEGIN, "end_time": _STOP, "spent_on": "2026-08-01"}
        params: dict[str, Param] = {"activity": _ACTIVITY_NAME, "start_time": _START, "end_time": _END}
        params["spent_on"] = _SPENT_ON
    else:
        base = {"activity": "Development", "hours": "PT1H", "spent_on": "2026-08-01"}
        params = {"activity": _ACTIVITY_NAME, "hours": Param("PT2H", "PT3H"), "spent_on": _SPENT_ON}
    if project:
        params["project"] = Param("demo", "other")
        entity_kwargs: dict[str, Any] = {"project": "demo"}
    else:
        params["work_package_id"] = Param(42, 44)
        entity_kwargs = {"work_package_id": 42}
    params["user"] = _USER
    params["comment"] = _COMMENT
    if not until:
        params["start_time"] = _START
        params["ongoing"] = Param(True, False)
    return WireCase(
        tool=tool,
        branch="project" if project else "default",
        kwargs={**base, **entity_kwargs},
        settings=make_settings(),
        handler=_BY_NAME,
        params={**params, **({} if project else {"project": Param("demo", "other")})},
        lands=_create_lands(until=until, project=project),
        no_landing={} if project else {"project": _PROJECT_IGNORED},
        present=frozenset({"project" if project else "work_package_id"}),
    )


def _update_case(tool: str, *, by_name: bool) -> WireCase:
    until = tool.endswith("_until")
    if until:
        kwargs: dict[str, Any] = {"time_entry_id": 8, "start_time": _BEGIN, "end_time": _STOP}
        params: dict[str, Param] = {"time_entry_id": Param(8, 9), "start_time": _START, "end_time": _END}
    else:
        kwargs = {"time_entry_id": 8, "hours": "PT1H", "comment": "Base comment"}
        params = {"time_entry_id": Param(8, 9), "hours": Param("PT2H", "PT3H"), "start_time": _START}
    params["user"] = _USER
    params["activity"] = _ACTIVITY_NAME if by_name else _ACTIVITY_ID
    params["spent_on"] = _SPENT_ON
    params["comment"] = _COMMENT
    if not until:
        params["ongoing"] = Param(True, False)
    lands: dict[str, tuple[Lands, ...]] = {
        "time_entry_id": _te_target_lands(),
        "user": _te_lands("_links.user", "user_id", update=True, expected=_USER_IDS),
        "activity": _te_lands("_links.activity", "activity", update=True),
        "spent_on": _te_lands("spentOn", "spent_on", update=True),
        "comment": _te_lands("comment", "comment", update=True),
    }
    consts: tuple[Const, ...] = ()
    if until:
        lands |= _until_lands(update=True)
        consts = (
            Const("POST", _TE_ENTRY_FORM, "ongoing", _TE, "constant", value=False, owner="ongoing"),
            Const("PATCH", _TE_ENTRY, "ongoing", _TE, "constant", value=False, owner="ongoing"),
        )
    else:
        lands["hours"] = _te_lands("hours", "hours", update=True)
        lands["start_time"] = _te_lands("startTime", "start_time", update=True)
        lands["ongoing"] = _te_lands("ongoing", "ongoing", update=True)
    return WireCase(
        tool=tool,
        branch="activity_name" if by_name else "default",
        kwargs={**kwargs, **({"activity": "Development"} if by_name else {})},
        settings=make_settings(),
        handler=_BY_NAME if by_name else _BY_ID,
        params=params,
        lands=lands,
        consts=consts,
        present=frozenset({"activity"} if by_name else ()),
    )


# --- relations ---------------------------------------------------------------------------------------------------

_REL = "relation"


def _relation_record(relation_id: int, from_id: int, body: dict | None = None) -> dict:
    sent = body or {}
    to_link = sent.get("_links", {}).get("to", {"href": "/api/v3/work_packages/43"})
    return {
        "id": relation_id,
        "type": "relates",
        **{key: value for key, value in sent.items() if key != "_links"},
        "_links": {"from": {"href": f"/api/v3/work_packages/{from_id}"}, "to": to_link},
    }


def _relation_handler(request: httpx.Request) -> httpx.Response:
    path, method = request.url.path, request.method
    if method == "GET" and (match := re.fullmatch(r"/api/v3/work_packages/(\d+)", path)):
        return _json(request, _work_package(int(match.group(1))))
    if method == "GET" and (match := re.fullmatch(r"/api/v3/relations/(\d+)", path)):
        return _json(request, _relation_record(int(match.group(1)), 42))
    if method == "POST" and (match := re.fullmatch(r"/api/v3/work_packages/(\d+)/relations", path)):
        return _json(request, _relation_record(99, int(match.group(1)), json.loads(request.content)), 201)
    if method == "PATCH" and (match := re.fullmatch(r"/api/v3/relations/(\d+)", path)):
        return _json(request, _relation_record(int(match.group(1)), 42, json.loads(request.content)))
    if method == "DELETE" and re.fullmatch(r"/api/v3/relations/\d+", path):
        return httpx.Response(204, request=request)
    return _unexpected(request)


# --- reminders ---------------------------------------------------------------------------------------------------

_REMINDER = "reminder"
_REMIND_AT = Param("2026-12-01T09:00:00Z", "2026-12-02T09:00:00Z")


def _reminder_record(reminder_id: int, work_package_id: int, body: dict | None = None) -> dict:
    return {
        "id": reminder_id,
        "remindAt": "2026-12-01T09:00:00Z",
        **(body or {}),
        "_links": {"remindable": {"href": f"/api/v3/work_packages/{work_package_id}"}},
    }


def _reminder_handler(request: httpx.Request) -> httpx.Response:
    path, method = request.url.path, request.method
    if method == "GET" and (match := re.fullmatch(r"/api/v3/work_packages/(\d+)", path)):
        return _json(request, _work_package(int(match.group(1))))
    if method == "GET" and path == "/api/v3/reminders":
        elements = [_reminder_record(5, 42), _reminder_record(6, 42)]
        return _json(request, {"_embedded": {"elements": elements}, "total": 2})
    if method == "POST" and (match := re.fullmatch(r"/api/v3/work_packages/(\d+)/reminders", path)):
        return _json(request, _reminder_record(5, int(match.group(1)), json.loads(request.content)), 201)
    if method == "PATCH" and (match := re.fullmatch(r"/api/v3/reminders/(\d+)", path)):
        return _json(request, _reminder_record(int(match.group(1)), 42, json.loads(request.content)))
    if method == "DELETE" and re.fullmatch(r"/api/v3/reminders/\d+", path):
        return httpx.Response(204, request=request)
    return _unexpected(request)


# --- attachments and file links ----------------------------------------------------------------------------------

_ATTACHMENT = "attachment"
_FILE_LINK = "file_link"
_FILE_BYTES = "the result carries the file name and title of the upload, not its bytes"


def _upload(name: str, content: str) -> Callable[[Path], str]:
    def make(tmp_path: Path) -> str:
        path = tmp_path / name
        path.write_text(content)
        return str(path)

    return make


def _materialize_attachment(tmp_path: Path) -> tuple[dict[str, Any], Settings]:
    kwargs = {"work_package_id": 42, "file_path": _upload("base.txt", "base file")(tmp_path), "description": "Base"}
    return kwargs, dataclasses.replace(make_settings(), attachment_root=str(tmp_path))


def _multipart_parts(request: httpx.Request) -> dict[str, Any]:
    message = email.message_from_bytes(
        b"Content-Type: " + request.headers["content-type"].encode() + b"\r\n\r\n" + request.content,
        policy=email.policy.HTTP,
    )
    return {part.get_param("name", header="content-disposition"): part for part in message.iter_parts()}


def _attachment_record(attachment_id: int, work_package_id: int, metadata: dict | None = None) -> dict:
    return {
        "id": attachment_id,
        "fileName": "notes.txt",
        "fileSize": 12,
        **(metadata or {}),
        "_links": {"container": {"href": f"/api/v3/work_packages/{work_package_id}"}},
    }


def _attachment_handler(request: httpx.Request) -> httpx.Response:
    path, method = request.url.path, request.method
    if method == "GET" and (match := re.fullmatch(r"/api/v3/work_packages/(\d+)", path)):
        return _json(request, _work_package(int(match.group(1))))
    if method == "GET" and path == "/api/v3/configuration":
        return _json(request, {"maximumAttachmentFileSize": 5000})
    if method == "GET" and (match := re.fullmatch(r"/api/v3/attachments/(\d+)", path)):
        return _json(request, _attachment_record(int(match.group(1)), 42))
    if method == "POST" and (match := re.fullmatch(r"/api/v3/work_packages/(\d+)/attachments", path)):
        metadata = json.loads(_multipart_parts(request)["metadata"].get_content())
        return _json(request, _attachment_record(99, int(match.group(1)), metadata), 201)
    if method == "GET" and (match := re.fullmatch(r"/api/v3/(wiki_pages|posts|meetings|activities)/(\d+)", path)):
        links = {"workPackage": {"href": "/api/v3/work_packages/42"}} if match.group(1) == "activities" else {}
        return _json(request, {"id": int(match.group(2)), "_links": {"project": _PROJECT, **links}})
    if method == "POST" and (
        match := re.fullmatch(r"/api/v3/(wiki_pages|posts|meetings|activities)/(\d+)/attachments", path)
    ):
        metadata = json.loads(_multipart_parts(request)["metadata"].get_content())
        return _json(request, _attachment_record(99, int(match.group(2)), metadata), 201)
    if method == "DELETE" and re.fullmatch(r"/api/v3/attachments/\d+", path):
        return httpx.Response(204, request=request)
    return _unexpected(request)


def _file_link_handler(request: httpx.Request) -> httpx.Response:
    path, method = request.url.path, request.method
    if method == "GET" and (match := re.fullmatch(r"/api/v3/file_links/(\d+)", path)):
        link = {"id": int(match.group(1)), "_links": {"container": {"href": "/api/v3/work_packages/9"}}}
        return _json(request, link)
    if method == "GET" and path == "/api/v3/work_packages/9":
        return _json(request, _work_package(9))
    if method == "DELETE" and re.fullmatch(r"/api/v3/file_links/\d+", path):
        return httpx.Response(204, request=request)
    return _unexpected(request)


# --- wiki page links ---------------------------------------------------------------------------------------------

_WIKI_LINK = "wiki_page_link"
_RELATION_LINK = "urn:openproject-org:api:v3:wikiPageLinks:Relation"


def _wiki_link_record(link_id: int, work_package_id: int, identifier: str = "Home", provider: str = "internal") -> dict:
    return {
        "id": link_id,
        "identifier": identifier,
        "wikiPageLinkType": _RELATION_LINK,
        "_links": {
            "provider": {"href": f"/api/v3/wiki_providers/{provider}", "title": provider},
            "linkable": {"href": f"/api/v3/work_packages/{work_package_id}", "title": f"WP {work_package_id}"},
        },
    }


def _wiki_link_handler(request: httpx.Request) -> httpx.Response:
    path, method = request.url.path, request.method
    if method == "GET" and path == "/api/v3/users/me":
        return _json(request, {"id": 9, "name": "Me", "login": "me"})
    if method == "GET" and (match := re.fullmatch(r"/api/v3/work_packages/(\d+)", path)):
        return _json(request, _work_package(int(match.group(1))))
    if method == "GET" and (match := re.fullmatch(r"/api/v3/work_packages/(\d+)/wiki_page_links", path)):
        elements = [_wiki_link_record(9, int(match.group(1))), _wiki_link_record(10, int(match.group(1)))]
        return _json(request, {"total": 2, "_embedded": {"elements": elements}})
    if method == "POST" and (match := re.fullmatch(r"/api/v3/work_packages/(\d+)/wiki_page_links", path)):
        sent = json.loads(request.content)["_embedded"]["elements"][0]
        record = _wiki_link_record(
            9, int(match.group(1)), sent["identifier"], sent["_links"]["provider"]["href"].rsplit("/", 1)[1]
        )
        return _json(request, {"_embedded": {"elements": [record]}}, 201)
    if method == "DELETE" and re.fullmatch(r"/api/v3/wiki_page_links/\d+", path):
        return httpx.Response(204, request=request)
    return _unexpected(request)


_TIME_ENTRY_CASES: tuple[WireCase, ...] = (
    _create_case("create_time_entry", project=False),
    _create_case("create_time_entry", project=True),
    _create_case("create_time_entry_until", project=False),
    _create_case("create_time_entry_until", project=True),
    _update_case("update_time_entry", by_name=False),
    _update_case("update_time_entry", by_name=True),
    _update_case("update_time_entry_until", by_name=False),
    _update_case("update_time_entry_until", by_name=True),
    WireCase(
        tool="delete_time_entry",
        branch="default",
        kwargs={"time_entry_id": 8},
        settings=make_settings(),
        handler=_BY_NAME,
        params={"time_entry_id": Param(8, 9)},
        lands={"time_entry_id": (Lands("DELETE", "/api/v3/time_entries/{}", "path.id", _TE, "target"),)},
    ),
)

_CONTAINERS = (("wiki_page", "wiki_pages"), ("post", "posts"), ("meeting", "meetings"), ("activity", "activities"))


def _container_attachment_case(container_type: str, segment: str) -> WireCase:
    route = f"/api/v3/{segment}/{{}}/attachments"
    first = f"/api/v3/{segment}/7/attachments"
    return WireCase(
        tool="create_container_attachment",
        branch=container_type,
        kwargs={"container_type": container_type},
        settings=make_settings(),
        materialize=lambda tmp_path: (
            {
                "container_type": container_type,
                "container_id": 7,
                "file_path": _upload("base.txt", "base file")(tmp_path),
                "description": "Base",
            },
            dataclasses.replace(make_settings(), attachment_root=str(tmp_path)),
        ),
        handler=_attachment_handler,
        params={
            "container_id": Param(7, 8),
            "file_path": Param(_upload("first.txt", "first file content"), _upload("second.txt", "second file")),
            "description": Param("First description", "Second description"),
        },
        lands={
            "container_id": (Lands("POST", route, "path.container", _ATTACHMENT, result_field="container_id"),),
            "file_path": (
                Lands(
                    "POST",
                    first,
                    "multipart.metadata.fileName",
                    _ATTACHMENT,
                    "derived",
                    result_field="file_name",
                    expected=("first.txt", "second.txt"),
                ),
                Lands("POST", first, "multipart.file", _ATTACHMENT, "derived", no_echo=_FILE_BYTES, owner="file_name"),
            ),
            "description": (
                Lands("POST", first, "multipart.metadata.description", _ATTACHMENT, result_field="description"),
            ),
        },
        selects={"container_type": "selects the container segment of the route; one case per type"},
    )


WIRE_CASES: tuple[WireCase, ...] = (
    *_TIME_ENTRY_CASES,
    *(_container_attachment_case(kind, segment) for kind, segment in _CONTAINERS),
    WireCase(
        tool="create_work_package_relation",
        branch="default",
        kwargs={"work_package_id": 42, "related_to_work_package_id": 43, "relation_type": "relates"},
        settings=make_settings(),
        handler=_relation_handler,
        params={
            "work_package_id": Param(42, 44),
            "related_to_work_package_id": Param(43, 45),
            "relation_type": Param("relates", "blocks"),
            "description": Param("First note", "Second note"),
            "lag": Param(1, 2),
        },
        lands={
            "work_package_id": (
                Lands("POST", "/api/v3/work_packages/{}/relations", "path.work_package", _REL, result_field="from_id"),
            ),
            "related_to_work_package_id": (
                Lands("POST", "/api/v3/work_packages/42/relations", "_links.to", _REL, result_field="to_id"),
            ),
            "relation_type": (Lands("POST", "/api/v3/work_packages/42/relations", "type", _REL, result_field="type"),),
            "description": (
                Lands(
                    "POST",
                    "/api/v3/work_packages/42/relations",
                    "description",
                    _REL,
                    result_field="description",
                ),
            ),
            "lag": (
                Lands(
                    "POST",
                    "/api/v3/work_packages/42/relations",
                    "lag",
                    _REL,
                    ownerless="the relation result carries no lag field",
                ),
            ),
        },
    ),
    WireCase(
        tool="update_relation",
        branch="default",
        kwargs={"relation_id": 99, "relation_type": "relates", "description": "Base note"},
        settings=make_settings(),
        handler=_relation_handler,
        params={
            "relation_id": Param(99, 100),
            "relation_type": Param("relates", "follows"),
            "description": Param("First note", "Second note"),
        },
        lands={
            "relation_id": (Lands("PATCH", "/api/v3/relations/{}", "path.id", _REL, "target"),),
            "relation_type": (Lands("PATCH", "/api/v3/relations/99", "type", _REL, result_field="type"),),
            "description": (Lands("PATCH", "/api/v3/relations/99", "description", _REL, result_field="description"),),
        },
    ),
    WireCase(
        tool="delete_relation",
        branch="default",
        kwargs={"relation_id": 99},
        settings=make_settings(),
        handler=_relation_handler,
        params={"relation_id": Param(99, 100)},
        lands={"relation_id": (Lands("DELETE", "/api/v3/relations/{}", "path.id", _REL, "target"),)},
    ),
    WireCase(
        tool="create_work_package_reminder",
        branch="default",
        kwargs={"work_package_id": 42, "remind_at": "2026-12-01T09:00:00Z"},
        settings=make_settings(),
        handler=_reminder_handler,
        params={
            "work_package_id": Param(42, 44),
            "remind_at": _REMIND_AT,
            "note": Param("First note", "Second note"),
        },
        lands={
            "work_package_id": (
                Lands(
                    "POST",
                    "/api/v3/work_packages/{}/reminders",
                    "path.work_package",
                    _REMINDER,
                    result_field="work_package_id",
                ),
            ),
            "remind_at": (
                Lands("POST", "/api/v3/work_packages/42/reminders", "remindAt", _REMINDER, result_field="remind_at"),
            ),
            "note": (Lands("POST", "/api/v3/work_packages/42/reminders", "note", _REMINDER, result_field="note"),),
        },
    ),
    WireCase(
        tool="update_reminder",
        branch="default",
        kwargs={"reminder_id": 5, "remind_at": "2026-12-01T09:00:00Z", "note": "Base note"},
        settings=make_settings(),
        handler=_reminder_handler,
        params={
            "reminder_id": Param(5, 6),
            "remind_at": _REMIND_AT,
            "note": Param("First note", "Second note"),
        },
        lands={
            "reminder_id": (Lands("PATCH", "/api/v3/reminders/{}", "path.id", _REMINDER, "target"),),
            "remind_at": (Lands("PATCH", "/api/v3/reminders/5", "remindAt", _REMINDER, result_field="remind_at"),),
            "note": (Lands("PATCH", "/api/v3/reminders/5", "note", _REMINDER, result_field="note"),),
        },
    ),
    WireCase(
        tool="delete_reminder",
        branch="default",
        kwargs={"reminder_id": 5},
        settings=make_settings(),
        handler=_reminder_handler,
        params={"reminder_id": Param(5, 6)},
        lands={"reminder_id": (Lands("DELETE", "/api/v3/reminders/{}", "path.id", _REMINDER, "target"),)},
    ),
    WireCase(
        tool="create_work_package_attachment",
        branch="default",
        kwargs={},
        settings=make_settings(),
        materialize=_materialize_attachment,
        handler=_attachment_handler,
        params={
            "work_package_id": Param(42, 44),
            "file_path": Param(_upload("first.txt", "first file content"), _upload("second.txt", "second file")),
            "description": Param("First description", "Second description"),
        },
        lands={
            "work_package_id": (
                Lands(
                    "POST",
                    "/api/v3/work_packages/{}/attachments",
                    "path.work_package",
                    _ATTACHMENT,
                    result_field="container_id",
                ),
            ),
            "file_path": (
                Lands(
                    "POST",
                    "/api/v3/work_packages/42/attachments",
                    "multipart.metadata.fileName",
                    _ATTACHMENT,
                    "derived",
                    result_field="file_name",
                    expected=("first.txt", "second.txt"),
                ),
                Lands(
                    "POST",
                    "/api/v3/work_packages/42/attachments",
                    "multipart.file",
                    _ATTACHMENT,
                    "derived",
                    no_echo=_FILE_BYTES,
                    owner="file_name",
                ),
            ),
            "description": (
                Lands(
                    "POST",
                    "/api/v3/work_packages/42/attachments",
                    "multipart.metadata.description",
                    _ATTACHMENT,
                    result_field="description",
                ),
            ),
        },
    ),
    WireCase(
        tool="delete_attachment",
        branch="default",
        kwargs={"attachment_id": 7},
        settings=make_settings(),
        handler=_attachment_handler,
        params={"attachment_id": Param(7, 8)},
        lands={"attachment_id": (Lands("DELETE", "/api/v3/attachments/{}", "path.id", _ATTACHMENT, "target"),)},
    ),
    WireCase(
        tool="delete_file_link",
        branch="default",
        kwargs={"file_link_id": 5},
        settings=make_settings(),
        handler=_file_link_handler,
        params={"file_link_id": Param(5, 6)},
        lands={"file_link_id": (Lands("DELETE", "/api/v3/file_links/{}", "path.id", _FILE_LINK, "target"),)},
    ),
    WireCase(
        tool="create_work_package_wiki_link",
        branch="default",
        kwargs={"work_package_id": 42, "identifier": "Home", "provider": "internal"},
        settings=make_settings(),
        handler=_wiki_link_handler,
        params={
            "work_package_id": Param(42, 44),
            "identifier": Param("Home", "Docs"),
            "provider": Param("internal", "external"),
        },
        lands={
            "work_package_id": (
                Lands(
                    "POST",
                    "/api/v3/work_packages/{}/wiki_page_links",
                    "path.work_package",
                    _WIKI_LINK,
                    result_field="work_package_id",
                ),
            ),
            "identifier": (
                Lands(
                    "POST",
                    "/api/v3/work_packages/42/wiki_page_links",
                    "identifier",
                    _WIKI_LINK,
                    result_field="identifier",
                ),
            ),
            "provider": (
                Lands(
                    "POST",
                    "/api/v3/work_packages/42/wiki_page_links",
                    "_links.provider",
                    _WIKI_LINK,
                    result_field="provider",
                ),
            ),
        },
    ),
    WireCase(
        tool="delete_work_package_wiki_link",
        branch="default",
        kwargs={"work_package_id": 42, "link_id": 9},
        settings=make_settings(),
        handler=_wiki_link_handler,
        params={"work_package_id": Param(42, 44), "link_id": Param(9, 10)},
        lands={"link_id": (Lands("DELETE", "/api/v3/wiki_page_links/{}", "path.id", _WIKI_LINK, "target"),)},
        no_landing={
            "work_package_id": "only authorizes the delete: the link list of this work package must hold link_id, "
            "and the DELETE carries the link id alone"
        },
    ),
)
