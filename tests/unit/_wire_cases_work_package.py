"""Wire cases of the work package tools: create, subtask, update, delete, the bulk pair, comment, watcher, reaction."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from typing import Any

import httpx
from _client_test_helpers import make_settings
from _wire_types import Const, Lands, Param, WireCase

_SETTINGS = make_settings()
_API = "/api/v3"
_WP = "work_package"

_PROJECTS = {1: "demo", 2: "demo2"}
_TYPES = {7: "Task", 8: "Bug"}
_STATUSES = {1: ("New", False), 2: ("In progress", False), 3: ("On hold", False), 4: ("Closed", True)}
_VERSIONS = {11: "v1", 12: "v2"}
_USERS = {5: "Alice", 6: "Bob"}
_PRIORITIES = {1: "High", 2: "Low", 3: "Normal"}
_CATEGORIES = {1: "Dev", 2: "Ops", 3: "Docs"}
_PHASES = {1: "Initiation", 2: "Planning"}
_SPRINTS = {21: "Sprint 1", 22: "Sprint 2"}
_TITLES = {
    "projects": _PROJECTS,
    "types": _TYPES,
    "versions": _VERSIONS,
    "users": _USERS,
    "priorities": _PRIORITIES,
    "categories": _CATEGORIES,
    "project_phases": _PHASES,
    "sprints": _SPRINTS,
    "statuses": {key: name for key, (name, _closed) in _STATUSES.items()},
}
# Work package id to the id of its project; 45 lives in another project than the rest.
_WORK_PACKAGE_PROJECT = {42: 1, 43: 1, 44: 1, 45: 2}


def _href(kind: str, record_id: int) -> str:
    return f"{_API}/{kind}/{record_id}"


def _link(kind: str, record_id: int) -> dict[str, str]:
    return {"href": _href(kind, record_id), "title": _TITLES[kind][record_id]}


def _titled(link: Any) -> Any:
    if isinstance(link, list):
        return [_titled(item) for item in link]
    match = re.fullmatch(rf"{_API}/(\w+)/(\d+)", link.get("href") or "")
    if match is None or match.group(1) not in _TITLES:
        return link
    return _link(match.group(1), int(match.group(2)))


def _options(kind: str) -> list[dict[str, Any]]:
    return [
        {"name": name, "_links": {"self": {"href": _href(kind, record_id), "title": name}}}
        for record_id, name in _TITLES[kind].items()
    ]


def _schema(*, version_model: bool = False) -> dict[str, Any]:
    """The form schema; an instance that allows several versions per work package has no writable `version`."""
    schema = {
        "responsible": {"_embedded": {"allowedValues": _options("users")}},
        "priority": {"_embedded": {"allowedValues": _options("priorities")}},
        "category": {"_embedded": {"allowedValues": _options("categories")}},
        "projectPhase": {"_embedded": {"allowedValues": _options("project_phases")}},
        "customField1": {"name": "Notes", "type": "String", "location": "_meta", "writable": True},
        "percentageDone": {"writable": True},
        "remainingTime": {"writable": True},
        "observedInVersions": {"writable": True},
    }
    schema["targetVersions" if version_model else "version"] = {"writable": True}
    return schema


def _current_work_package(wp_id: int) -> dict[str, Any]:
    return {
        "id": wp_id,
        "subject": "Old title",
        "lockVersion": 4,
        "_links": {
            "project": _link("projects", _WORK_PACKAGE_PROJECT[wp_id]),
            "status": _link("statuses", 1),
            "type": _link("types", 7),
        },
    }


def _written(wp_id: int, body: dict[str, Any], stored: dict[str, Any]) -> dict[str, Any]:
    """The work package after a write: the stored one overlaid with what the request body sent."""
    links = {**stored.get("_links", {}), **{rel: _titled(value) for rel, value in body.get("_links", {}).items()}}
    return {**stored, **{key: value for key, value in body.items() if key != "_links"}, "id": wp_id, "_links": links}


def _collection(elements: list[dict[str, Any]]) -> dict[str, Any]:
    return {"_embedded": {"elements": elements}, "total": len(elements)}


def _reply(request: httpx.Request, payload: Any, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=payload, request=request)


def _unexpected(request: httpx.Request) -> AssertionError:
    return AssertionError(f"Unexpected request: {request.method} {request.url}")


def _read(request: httpx.Request) -> httpx.Response | None:
    """The reads the work package flows make: projects, types, versions, statuses, sprints and work packages."""
    path = request.url.path
    if match := re.fullmatch(rf"{_API}/projects/(\w+)", path):
        project_id = next((pid for pid, name in _PROJECTS.items() if match.group(1) in (str(pid), name)), None)
        if project_id is not None:
            name = _PROJECTS[project_id]
            return _reply(
                request, {"_type": "Project", "id": project_id, "identifier": name, "name": name, "_links": {}}
            )
    if re.fullmatch(rf"{_API}/projects/\d+/types", path):
        return _reply(request, _collection([{"id": key, "name": name} for key, name in _TYPES.items()]))
    if match := re.fullmatch(rf"{_API}/projects/(\d+)/versions", path):
        defining = {"definingProject": _link("projects", int(match.group(1)))}
        return _reply(
            request,
            _collection([{"id": key, "name": name, "_links": defining} for key, name in _VERSIONS.items()]),
        )
    if path == f"{_API}/statuses":
        statuses = [{"id": key, "name": name, "isClosed": closed} for key, (name, closed) in _STATUSES.items()]
        return _reply(request, _collection(statuses))
    if match := re.fullmatch(rf"{_API}/statuses/(\d+)", path):
        name, closed = _STATUSES[int(match.group(1))]
        return _reply(request, {"id": int(match.group(1)), "name": name, "isClosed": closed})
    if match := re.fullmatch(rf"{_API}/projects/(\d+)/sprints", path):
        defining = {"definingWorkspace": _link("projects", int(match.group(1)))}
        sprints = [{"id": key, "name": name, "_links": defining} for key, name in _SPRINTS.items()]
        return _reply(request, _collection(sprints))
    if match := re.fullmatch(rf"{_API}/work_packages/(\d+)", path):
        return _reply(request, _current_work_package(int(match.group(1))))
    return None


def _work_package_handler(request: httpx.Request, *, version_model: bool = False) -> httpx.Response:
    """A form echoes the body it validates (a create form adds the project link of its route); the commit answers
    with the work package that body would store."""
    path = request.url.path
    body = json.loads(request.content) if request.content else None
    if request.method == "GET":
        if (answer := _read(request)) is not None:
            return answer
    elif request.method == "POST":
        if match := re.fullmatch(rf"{_API}/projects/(\d+)/work_packages/form", path):
            links = {**body.get("_links", {}), "project": {"href": _href("projects", int(match.group(1)))}}
            payload = {**body, "_links": links}
            embedded = {"payload": payload, "schema": _schema(version_model=version_model), "validationErrors": {}}
            return _reply(request, {"_type": "Form", "_embedded": embedded})
        if re.fullmatch(rf"{_API}/work_packages/\d+/form", path):
            embedded = {"payload": body, "schema": _schema(version_model=version_model), "validationErrors": {}}
            return _reply(request, {"_type": "Form", "_embedded": embedded})
        if path == f"{_API}/work_packages":
            return _reply(request, _written(501, body, {"lockVersion": 1}), 201)
    elif request.method == "PATCH" and (match := re.fullmatch(rf"{_API}/work_packages/(\d+)", path)):
        wp_id = int(match.group(1))
        return _reply(request, _written(wp_id, body, _current_work_package(wp_id)))
    elif request.method == "DELETE" and re.fullmatch(rf"{_API}/work_packages/\d+", path):
        return httpx.Response(204, request=request)
    raise _unexpected(request)


def _stored_description_handler(request: httpx.Request) -> httpx.Response:
    """The update flow of `_work_package_handler` over a work package that stores a description, which the
    in-place edits of the description are computed against."""
    answer = _work_package_handler(request)
    if request.method == "GET" and re.fullmatch(rf"{_API}/work_packages/\d+", request.url.path):
        return _reply(request, {**json.loads(answer.content), "description": {"raw": _STORED_DESCRIPTION}})
    return answer


def _comment_handler(request: httpx.Request) -> httpx.Response:
    if request.method == "GET" and (answer := _read(request)) is not None:
        return answer
    if request.method == "POST" and re.fullmatch(rf"{_API}/work_packages/\d+/activities", request.url.path):
        comment = json.loads(request.content)["comment"]
        return _reply(request, {"id": 77, "_type": "Activity", "version": 3, "comment": comment, "_links": {}}, 201)
    raise _unexpected(request)


def _comment_edit_handler(request: httpx.Request) -> httpx.Response:
    """An activity that stores a comment, edited in place with `PATCH activities/{id}`."""
    path = request.url.path
    if request.method == "GET" and (match := re.fullmatch(rf"{_API}/activities/(\d+)", path)):
        links = {"workPackage": {"href": f"{_API}/work_packages/42"}, "update": {"href": path, "method": "patch"}}
        return _reply(
            request,
            {"id": int(match.group(1)), "_type": "Activity", "comment": {"raw": _STORED_COMMENT}, "_links": links},
        )
    if request.method == "GET" and (answer := _read(request)) is not None:
        return answer
    if request.method == "PATCH" and (match := re.fullmatch(rf"{_API}/activities/(\d+)", path)):
        comment = json.loads(request.content)["comment"]
        body = {"id": int(match.group(1)), "_type": "Activity", "version": 3, "comment": {"raw": comment}, "_links": {}}
        return _reply(request, body)
    raise _unexpected(request)


def _watcher_handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if request.method == "GET":
        if match := re.fullmatch(rf"{_API}/users/(\d+)", path):
            return _reply(request, {"id": int(match.group(1)), "name": match.group(1)})
        if (answer := _read(request)) is not None:
            return answer
    if request.method == "POST" and re.fullmatch(rf"{_API}/work_packages/\d+/watchers", path):
        user_id = int(json.loads(request.content)["_links"]["user"]["href"].rsplit("/", 1)[1])
        return _reply(request, {"id": user_id, "name": str(user_id)})
    if request.method == "DELETE" and re.fullmatch(rf"{_API}/work_packages/\d+/watchers/\d+", path):
        return httpx.Response(204, request=request)
    raise _unexpected(request)


def _reaction_handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if request.method == "GET":
        if match := re.fullmatch(rf"{_API}/activities/(\d+)", path):
            links = {"workPackage": {"href": _href("work_packages", 42)}}
            return _reply(request, {"id": int(match.group(1)), "_links": links})
        if (answer := _read(request)) is not None:
            return answer
    if request.method == "PATCH" and re.fullmatch(rf"{_API}/activities/\d+/emoji_reactions", path):
        reaction = json.loads(request.content)["reaction"]
        users = [{"title": "Alice"}]
        row = {"reaction": reaction, "emoji": "x", "reactionsCount": 1, "_links": {"reactingUsers": users}}
        return _reply(request, _collection([row]))
    raise _unexpected(request)


@dataclass(frozen=True)
class _Field:
    """A work package field a tool takes: the declared key it travels as, the result field that carries it after the
    write (or why none does) and the form requests it lands on. `plain` fields are in the body of every form request
    (the schema probe included), `schema` fields are resolved against the schema the probe returns and so first
    land on the request after it, `parent` is in the probe and in the request that adds it back, `commit` is not in
    any form request."""

    key: str
    owner: str | None
    kind: str
    values: Param
    send: str = "caller"
    expected: tuple[Any, Any] | None = None


_FIELDS: dict[str, _Field] = {
    "type": _Field("_links.type", "type", "plain", Param("Task", "Bug")),
    "subject": _Field("subject", "subject", "plain", Param("Subject A", "Subject B")),
    "description": _Field("description", "description", "plain", Param("Text A", "Text B")),
    "version": _Field("_links.version", "version", "plain", Param("v1", "v2")),
    "observed_in_versions": _Field(
        "_links.observedInVersions", "observed_in_versions", "plain", Param(["v1"], ["v2"]), expected=(["v1"], ["v2"])
    ),
    "project_phase": _Field("_links.projectPhase", "project_phase", "schema", Param("Initiation", "Planning")),
    "assignee": _Field("_links.assignee", "assignee", "plain", Param(5, 6), expected=("Alice", "Bob")),
    "responsible": _Field("_links.responsible", "responsible", "schema", Param(5, 6), expected=("Alice", "Bob")),
    "priority": _Field("_links.priority", "priority", "schema", Param("High", "Low")),
    "category": _Field("_links.category", "category", "schema", Param("Dev", "Ops")),
    "custom_fields": _Field(
        "customField1", None, "schema", Param({"customField1": "a"}, {"customField1": "b"}), "custom_field"
    ),
    "start_date": _Field("startDate", "start_date", "plain", Param("2026-08-02", "2026-08-03")),
    "due_date": _Field("dueDate", "due_date", "plain", Param("2026-09-02", "2026-09-03")),
    "estimated_time": _Field("estimatedTime", "estimated_time", "plain", Param("PT8H", "PT9H")),
    "remaining_time": _Field("remainingTime", "remaining_time", "plain", Param("PT4H", "PT5H")),
    "duration": _Field("duration", "duration", "plain", Param("P1D", "P2D")),
}
_STORED_DESCRIPTION = "Stored text"
_STORED_COMMENT = "Stored comment"
_DESCRIPTION_APPEND = _Field(
    "description",
    "description",
    "plain",
    Param("Added A", "Added B"),
    expected=(f"{_STORED_DESCRIPTION}\n\nAdded A", f"{_STORED_DESCRIPTION}\n\nAdded B"),
)
_DESCRIPTION_REPLACE = _Field(
    "description",
    "description",
    "plain",
    Param({"old": "Stored", "new": "Edited A"}, {"old": "Stored", "new": "Edited B"}),
    expected=("Edited A text", "Edited B text"),
)
_TARGET_VERSIONS = _Field("_links.targetVersions", "target_versions", "plain", Param(["v1"], ["v2"]))
_PROJECT = _Field("_links.project", "project", "commit", Param("demo", "demo2"))
_CREATE_PARENT = _Field("_links.parent", "parent_id", "parent", Param(42, 43))
_UPDATE_PARENT = _Field("_links.parent", "parent_id", "plain", Param(43, 44))
_UPDATE_ONLY: dict[str, _Field] = {
    "sprint": _Field("_links.sprint", "sprint", "plain", Param("Sprint 1", "Sprint 2")),
    "status": _Field("_links.status", "status", "plain", Param("In progress", "On hold")),
    "percentage_done": _Field("percentageDone", "percentage_done", "plain", Param(20, 30)),
}
_SUBTASK_LESS = frozenset({"estimated_time", "remaining_time", "duration"})


_MANY_CALLER_SENDS = frozenset({"_links.parent", "_links.targetVersions"})


@dataclass(frozen=True)
class _Flow:
    """The write requests of one tool shape: the form route, the commit and the form requests (their instance among
    equal requests) that each kind of field lands on. `item` is the position of the item a bulk flow writes."""

    form: str
    commit_method: str
    commit: str
    forms: Mapping[str, tuple[int, ...]]
    commit_instance: int = 0
    item: int | None = None

    def on(self, name: str, field: _Field) -> tuple[Lands, ...]:
        echo: dict[str, Any] = {}
        if field.owner and field.send != "custom_field":
            prefix = "" if self.item is None else f"items.{self.item}.result.result."
            echo["result_field"] = prefix + field.owner
            echo["value_path"] = "" if self.item is None else f"{self.item}.{name}"
            echo["expected"] = field.expected
        if field.key in _MANY_CALLER_SENDS:
            echo["public"] = name
        rows = [Lands("POST", self.form, field.key, _WP, field.send, i, **echo) for i in self.forms[field.kind]]
        rows.append(Lands(self.commit_method, self.commit, field.key, _WP, field.send, self.commit_instance, **echo))
        return tuple(rows)


_PROJECT_FORM = f"{_API}/projects/{{}}/work_packages/form"
_CREATE_FORM = f"{_API}/projects/1/work_packages/form"
_COMMIT_CREATE = f"{_API}/work_packages"
_UPDATE_FORM = f"{_API}/work_packages/42/form"
_COMMIT_UPDATE = f"{_API}/work_packages/42"
_CREATE_FORMS = {"plain": (0, 1), "schema": (1,), "parent": (0, 2), "commit": ()}
_PARENTED_FORMS = {"plain": (0, 1, 2), "schema": (1, 2), "parent": (0, 2), "commit": ()}
_UPDATE_FORMS = {"plain": (0, 1), "schema": (1,)}

_CREATE = _Flow(_CREATE_FORM, "POST", _COMMIT_CREATE, _CREATE_FORMS)
_SUBTASK = _Flow(_CREATE_FORM, "POST", _COMMIT_CREATE, _PARENTED_FORMS)
_UPDATE = _Flow(_UPDATE_FORM, "PATCH", _COMMIT_UPDATE, _UPDATE_FORMS)
_BULK_CREATE = _Flow(_CREATE_FORM, "POST", _COMMIT_CREATE, _PARENTED_FORMS, item=0)
_BULK_UPDATE = _Flow(_UPDATE_FORM, "PATCH", _COMMIT_UPDATE, _UPDATE_FORMS, item=0)

_FILLERS = {"priority": "Normal", "category": "Docs"}
_CREATE_BASE = {"project": "demo", "type": "Task", "subject": "Subject", **_FILLERS}
_SUBTASK_BASE = {"parent_work_package_id": 42, "type": "Task", "subject": "Subject", **_FILLERS}
_UPDATE_BASE = {"work_package_id": 42, **_FILLERS}


def _case(
    tool: str,
    branch: str,
    kwargs: Mapping[str, Any],
    params: Mapping[str, Param],
    lands: Mapping[str, tuple[Lands, ...]],
    *,
    consts: tuple[Const, ...] = (),
    selects: Mapping[str, str] | None = None,
    present: frozenset[str] = frozenset(),
    handler: Callable[[httpx.Request], httpx.Response] = _work_package_handler,
) -> WireCase:
    return WireCase(
        tool=tool,
        branch=branch,
        kwargs=kwargs,
        settings=_SETTINGS,
        handler=handler,
        params=params,
        lands=lands,
        consts=consts,
        selects=selects or {},
        present=present,
    )


def _comment_edit_case(
    branch: str,
    kwargs: Mapping[str, Any],
    params: Mapping[str, Param],
    lands: Mapping[str, tuple[Lands, ...]],
    *,
    present: frozenset[str] = frozenset(),
) -> WireCase:
    return _case(
        "update_work_package_comment",
        branch,
        kwargs,
        {"activity_id": Param(77, 78), **params},
        {"activity_id": (Lands("PATCH", f"{_API}/activities/{{}}", "path.id", "activity", "target"),), **lands},
        present=present,
        handler=_comment_edit_handler,
    )


def _fields_case(
    tool: str,
    branch: str,
    base: Mapping[str, Any],
    flow: _Flow,
    fields: Mapping[str, _Field],
    *,
    consts: tuple[Const, ...] = (),
    present: frozenset[str] = frozenset(),
    handler: Callable[[httpx.Request], httpx.Response] = _work_package_handler,
) -> WireCase:
    return _case(
        tool,
        branch,
        base,
        {name: field.values for name, field in fields.items()},
        {name: flow.on(name, field) for name, field in fields.items()},
        consts=consts,
        present=present,
        handler=handler,
    )


def _items_case(
    tool: str,
    branch: str,
    base: Mapping[str, Any],
    rows: tuple[Lands, ...],
    values: Mapping[str, Param],
    *,
    consts: tuple[Const, ...] = (),
    handler: Callable[[httpx.Request], httpx.Response] = _work_package_handler,
) -> WireCase:
    """The items of A and of B differ in every field of `values` at once, so one case covers one shape."""
    return _case(
        tool,
        branch,
        {"items": [base]},
        {
            "items": Param(
                [{**base, **{name: value.a for name, value in values.items()}}],
                [{**base, **{name: value.b for name, value in values.items()}}],
            )
        },
        {"items": rows},
        consts=consts,
        handler=handler,
    )


def _values(fields: Mapping[str, _Field]) -> dict[str, Param]:
    return {name: field.values for name, field in fields.items()}


def _item_rows(flow: _Flow, fields: Mapping[str, _Field]) -> tuple[Lands, ...]:
    return tuple(row for name, field in fields.items() for row in flow.on(name, field))


def _two_items_case(tool: str, items: list[dict[str, Any]], flow: _Flow) -> WireCase:
    """The second item's subject changes: its requests are the ones after the first item's."""
    subject = _FIELDS["subject"]
    return _case(
        tool,
        "two_items",
        {"items": items},
        {
            "items": Param(
                [items[0], {**items[1], "subject": subject.values.a}],
                [items[0], {**items[1], "subject": subject.values.b}],
            )
        },
        {"items": flow.on("subject", subject)},
    )


def _project_path_rows(instances: tuple[int, ...]) -> tuple[Lands, ...]:
    return tuple(Lands("POST", _PROJECT_FORM, "path.project", _WP, "form_path", i) for i in instances)


_CREATE_FIELDS = dict(_FIELDS)
_SUBTASK_FIELDS = {name: field for name, field in _FIELDS.items() if name not in _SUBTASK_LESS}
_UPDATE_FIELDS = {**_FIELDS, **_UPDATE_ONLY, "parent": _UPDATE_PARENT}
_ITEM_CREATE_FIELDS = {**_CREATE_FIELDS, "parent": _CREATE_PARENT}
_ITEM_ALIASES = {"target_versions": _TARGET_VERSIONS, "parent_work_package_id": _CREATE_PARENT}
_ITEM_UPDATE_ALIASES = {"target_versions": _TARGET_VERSIONS, "parent_work_package_id": _UPDATE_PARENT}
_TARGET_VERSIONS_FIELDS = {"target_versions": _TARGET_VERSIONS}
_ITEM_APPEND = {"description_append": _DESCRIPTION_APPEND}
_ITEM_REPLACE = {"description_replace": _DESCRIPTION_REPLACE}


def _lock_version(*forms: int) -> tuple[Const, ...]:
    return (
        *(Const("POST", _UPDATE_FORM, "lockVersion", _WP, "preserving", i, 4) for i in forms),
        Const("PATCH", _COMMIT_UPDATE, "lockVersion", _WP, "preserving", 0, 4),
    )


_CLOSING_PROGRESS = (
    Const("POST", _UPDATE_FORM, "percentageDone", _WP, "derived", 1, 100, owner="percentage_done"),
    Const("POST", _UPDATE_FORM, "remainingTime", _WP, "derived", 1, None, owner="remaining_time"),
    Const("PATCH", _COMMIT_UPDATE, "percentageDone", _WP, "derived", 0, 100, owner="percentage_done"),
    Const("PATCH", _COMMIT_UPDATE, "remainingTime", _WP, "derived", 0, None, owner="remaining_time"),
)
_UPDATE_TARGET = (
    *(Lands("POST", f"{_API}/work_packages/{{}}/form", "path.id", _WP, "target", i) for i in (0, 1)),
    Lands("PATCH", f"{_API}/work_packages/{{}}", "path.id", _WP, "target"),
)
_SUBTASK_PROJECT = (
    Const("POST", _CREATE_FORM, "_links.project", _WP, "derived", 2, owner="project"),
    Const("POST", _COMMIT_CREATE, "_links.project", _WP, "derived", 0, owner="project"),
)

_ACTIVITIES = f"{_API}/work_packages/{{}}/activities"
_COMMENT_ROUTE = f"{_API}/work_packages/42/activities"
_WATCHERS = f"{_API}/work_packages/{{}}/watchers"
_REACTIONS = f"{_API}/activities/{{}}/emoji_reactions"

# The result lists the one version that the one-element `targetVersions` link names.
_LISTED = (["v1"], ["v2"])
_PROJECTS_OF = ("demo", "demo2")
_VERSION_MODEL = partial(_work_package_handler, version_model=True)


def _version_model_case(
    tool: str, base: Mapping[str, Any], form: str, commit_method: str, commit: str, later_forms: tuple[int, ...] = (1,)
) -> WireCase:
    """No writable `version` in the schema: the form is validated again with the version as `targetVersions`, so the
    value lands as `_links.version` on the first form and as `_links.targetVersions` on the later requests."""
    first = Lands("POST", form, "_links.version", _WP, instance=0, result_field="version")
    later = (
        *(
            Lands(
                "POST",
                form,
                "_links.targetVersions",
                _WP,
                instance=i,
                result_field="target_versions",
                expected=_LISTED,
                public="version",
            )
            for i in later_forms
        ),
        Lands(
            commit_method,
            commit,
            "_links.targetVersions",
            _WP,
            result_field="target_versions",
            expected=_LISTED,
            public="version",
        ),
    )
    return _case(
        tool,
        "version_model",
        {**base, "version": "v1"},
        {"version": Param("v1", "v2")},
        {"version": (first, *later)},
        present=frozenset({"version"}),
        handler=_VERSION_MODEL,
    )


_BULK_CREATE_BASE = {"project": "demo", "type": "Task", "subject": "Subject"}
_BULK_UPDATE_BASE = {"work_package_id": 42, "subject": "Subject"}
_ALIAS_CREATE = _Flow(_CREATE_FORM, "POST", _COMMIT_CREATE, {"plain": (0, 1), "parent": (1,)}, item=0)
_ALIAS_UPDATE = _Flow(_UPDATE_FORM, "PATCH", _COMMIT_UPDATE, {"plain": (0,)}, item=0)
_BULK_PROJECT = _Flow(_CREATE_FORM, "POST", _COMMIT_CREATE, {"commit": ()}, item=0)
_SECOND_CREATE = _Flow(_CREATE_FORM, "POST", _COMMIT_CREATE, {"plain": (1,)}, commit_instance=1, item=1)
_SECOND_UPDATE = _Flow(f"{_API}/work_packages/43/form", "PATCH", f"{_API}/work_packages/43", {"plain": (0,)}, item=1)

WIRE_CASES: tuple[WireCase, ...] = (
    _fields_case(
        "create_work_package",
        "default",
        _CREATE_BASE,
        _CREATE,
        {**_CREATE_FIELDS, "target_versions": _TARGET_VERSIONS},
    ),
    _case(
        "create_work_package",
        "project",
        _CREATE_BASE,
        {"project": _PROJECT.values},
        {"project": (*_project_path_rows((0, 1)), *_CREATE.on("project", _PROJECT))},
    ),
    _fields_case(
        "create_work_package",
        "parent",
        {**_CREATE_BASE, "parent": 42},
        _CREATE,
        {"parent": _CREATE_PARENT},
        present=frozenset({"parent"}),
    ),
    _version_model_case(
        "create_work_package",
        {"project": "demo", "type": "Task", "subject": "Subject"},
        _CREATE_FORM,
        "POST",
        _COMMIT_CREATE,
    ),
    _case(
        "create_work_package",
        "parent_version_model",
        {"project": "demo", "type": "Task", "subject": "Subject", "version": "v1", "parent": 42},
        {"version": Param("v1", "v2"), "parent": _CREATE_PARENT.values},
        {
            "version": (
                Lands("POST", _CREATE_FORM, "_links.version", _WP, instance=0, result_field="version"),
                *(
                    Lands(
                        "POST",
                        _CREATE_FORM,
                        "_links.targetVersions",
                        _WP,
                        instance=i,
                        result_field="target_versions",
                        expected=_LISTED,
                        public="version",
                    )
                    for i in (1, 2)
                ),
                Lands(
                    "POST",
                    _COMMIT_CREATE,
                    "_links.targetVersions",
                    _WP,
                    result_field="target_versions",
                    expected=_LISTED,
                    public="version",
                ),
            ),
            "parent": (
                Lands(
                    "POST", _CREATE_FORM, "_links.parent", _WP, instance=2, result_field="parent_id", public="parent"
                ),
                Lands("POST", _COMMIT_CREATE, "_links.parent", _WP, result_field="parent_id", public="parent"),
            ),
        },
        present=frozenset({"version", "parent"}),
        handler=_VERSION_MODEL,
    ),
    _fields_case(
        "create_subtask",
        "default",
        _SUBTASK_BASE,
        _SUBTASK,
        {"parent_work_package_id": _CREATE_PARENT, **_SUBTASK_FIELDS, "target_versions": _TARGET_VERSIONS},
        consts=_SUBTASK_PROJECT,
    ),
    _case(
        "create_subtask",
        "parent_in_other_project",
        _SUBTASK_BASE,
        {"parent_work_package_id": Param(42, 45)},
        {
            "parent_work_package_id": (
                *_project_path_rows((0, 1, 2)),
                *_Flow(_PROJECT_FORM, "POST", _COMMIT_CREATE, _PARENTED_FORMS).on(
                    "parent_work_package_id", _CREATE_PARENT
                ),
                Lands(
                    "POST",
                    _PROJECT_FORM,
                    "_links.project",
                    _WP,
                    "derived",
                    2,
                    result_field="project",
                    expected=_PROJECTS_OF,
                ),
                Lands(
                    "POST",
                    _COMMIT_CREATE,
                    "_links.project",
                    _WP,
                    "derived",
                    result_field="project",
                    expected=_PROJECTS_OF,
                ),
            )
        },
    ),
    _version_model_case(
        "create_subtask",
        {"parent_work_package_id": 42, "type": "Task", "subject": "Subject"},
        _CREATE_FORM,
        "POST",
        _COMMIT_CREATE,
        later_forms=(1, 2),
    ),
    _case(
        "update_work_package",
        "default",
        _UPDATE_BASE,
        {
            "work_package_id": Param(42, 43),
            **{name: field.values for name, field in _UPDATE_FIELDS.items()},
            "target_versions": _TARGET_VERSIONS.values,
        },
        {
            "work_package_id": _UPDATE_TARGET,
            **{name: _UPDATE.on(name, field) for name, field in _UPDATE_FIELDS.items()},
            "target_versions": _UPDATE.on("target_versions", _TARGET_VERSIONS),
        },
        consts=_lock_version(0, 1),
    ),
    _case(
        "update_work_package",
        "closing_status",
        {"work_package_id": 42, "status": "Closed"},
        {},
        {},
        consts=_CLOSING_PROGRESS,
    ),
    _version_model_case(
        "update_work_package", {"work_package_id": 42, "subject": "Subject"}, _UPDATE_FORM, "PATCH", _COMMIT_UPDATE
    ),
    _fields_case(
        "update_work_package",
        "append",
        _UPDATE_BASE,
        _UPDATE,
        {"description_append": _DESCRIPTION_APPEND},
        handler=_stored_description_handler,
    ),
    _fields_case(
        "update_work_package",
        "replace",
        _UPDATE_BASE,
        _UPDATE,
        {"description_replace": _DESCRIPTION_REPLACE},
        handler=_stored_description_handler,
    ),
    _case(
        "delete_work_package",
        "default",
        {"work_package_id": 42},
        {"work_package_id": Param(42, 43)},
        {"work_package_id": (Lands("DELETE", f"{_API}/work_packages/{{}}", "path.id", _WP, "target"),)},
    ),
    _items_case(
        "bulk_create_work_packages",
        "item_fields",
        _BULK_CREATE_BASE,
        _item_rows(_BULK_CREATE, _ITEM_CREATE_FIELDS),
        _values(_ITEM_CREATE_FIELDS),
    ),
    _items_case(
        "bulk_create_work_packages",
        "item_aliases",
        _BULK_CREATE_BASE,
        _item_rows(_ALIAS_CREATE, _ITEM_ALIASES),
        _values(_ITEM_ALIASES),
    ),
    _items_case(
        "bulk_create_work_packages",
        "item_project",
        _BULK_CREATE_BASE,
        (*_project_path_rows((0,)), *_BULK_PROJECT.on("project", _PROJECT)),
        {"project": _PROJECT.values},
    ),
    _two_items_case(
        "bulk_create_work_packages", [_BULK_CREATE_BASE, {**_BULK_CREATE_BASE, "subject": "Second"}], _SECOND_CREATE
    ),
    _items_case(
        "bulk_update_work_packages",
        "item_fields",
        _BULK_UPDATE_BASE,
        _item_rows(_BULK_UPDATE, _UPDATE_FIELDS),
        _values(_UPDATE_FIELDS),
        consts=_lock_version(0),
    ),
    _items_case(
        "bulk_update_work_packages",
        "item_aliases",
        _BULK_UPDATE_BASE,
        _item_rows(_ALIAS_UPDATE, _ITEM_UPDATE_ALIASES),
        _values(_ITEM_UPDATE_ALIASES),
    ),
    _items_case(
        "bulk_update_work_packages",
        "item_append",
        _BULK_UPDATE_BASE,
        _item_rows(_ALIAS_UPDATE, _ITEM_APPEND),
        _values(_ITEM_APPEND),
        handler=_stored_description_handler,
    ),
    _items_case(
        "bulk_update_work_packages",
        "item_replace",
        _BULK_UPDATE_BASE,
        _item_rows(_ALIAS_UPDATE, _ITEM_REPLACE),
        _values(_ITEM_REPLACE),
        handler=_stored_description_handler,
    ),
    _items_case(
        "bulk_update_work_packages",
        "item_work_package_id",
        _BULK_UPDATE_BASE,
        (
            Lands("POST", f"{_API}/work_packages/{{}}/form", "path.id", _WP, "target"),
            Lands("PATCH", f"{_API}/work_packages/{{}}", "path.id", _WP, "target"),
        ),
        {"work_package_id": Param(42, 43)},
    ),
    _two_items_case(
        "bulk_update_work_packages",
        [_BULK_UPDATE_BASE, {**_BULK_UPDATE_BASE, "work_package_id": 43}],
        _SECOND_UPDATE,
    ),
    _case(
        "add_work_package_comment",
        "default",
        {"work_package_id": 42, "comment": "Comment"},
        {
            "work_package_id": Param(42, 43),
            "comment": Param("Comment A", "Comment B"),
            "internal": Param(True, False),
            "notify": Param(True, False),
        },
        {
            "work_package_id": (Lands("POST", _ACTIVITIES, "path.work_package", "activity", "locator"),),
            "comment": (Lands("POST", _COMMENT_ROUTE, "comment", "activity", result_field="comment"),),
            "internal": (
                Lands(
                    "POST",
                    _COMMENT_ROUTE,
                    "internal",
                    "activity",
                    ownerless="the internal flag of a comment is a write option no result field carries",
                ),
            ),
            "notify": (Lands("POST", _COMMENT_ROUTE, "query.notify", "activity", "protocol"),),
        },
        handler=_comment_handler,
    ),
    _comment_edit_case(
        "default",
        {"activity_id": 77, "comment": "Base"},
        {"comment": Param("Comment A", "Comment B")},
        {"comment": (Lands("PATCH", f"{_API}/activities/77", "comment", "activity", result_field="comment"),)},
        present=frozenset({"comment"}),
    ),
    _comment_edit_case(
        "append",
        {"activity_id": 77, "comment_append": "Added"},
        {"comment_append": Param("Added A", "Added B")},
        {
            "comment_append": (
                Lands(
                    "PATCH",
                    f"{_API}/activities/77",
                    "comment",
                    "activity",
                    result_field="comment",
                    expected=(f"{_STORED_COMMENT}\n\nAdded A", f"{_STORED_COMMENT}\n\nAdded B"),
                ),
            )
        },
        present=frozenset({"comment_append"}),
    ),
    _comment_edit_case(
        "replace",
        {"activity_id": 77, "comment_replace": {"old": "Stored", "new": "Base"}},
        {"comment_replace": Param({"old": "Stored", "new": "Edited A"}, {"old": "Stored", "new": "Edited B"})},
        {
            "comment_replace": (
                Lands(
                    "PATCH",
                    f"{_API}/activities/77",
                    "comment",
                    "activity",
                    result_field="comment",
                    expected=("Edited A comment", "Edited B comment"),
                ),
            )
        },
        present=frozenset({"comment_replace"}),
    ),
    _case(
        "set_work_package_watcher",
        "watch",
        {"work_package_id": 42, "user_id": 5, "watching": True},
        {"work_package_id": Param(42, 43), "user_id": Param(5, 6)},
        {
            "work_package_id": (Lands("POST", _WATCHERS, "path.work_package", "watcher", "locator"),),
            "user_id": (
                Lands("POST", f"{_API}/work_packages/42/watchers", "_links.user", "watcher", result_field="id"),
            ),
        },
        selects={"watching": "selects the branch; the cases watch and unwatch carry the two values"},
        handler=_watcher_handler,
    ),
    _case(
        "set_work_package_watcher",
        "unwatch",
        {"work_package_id": 42, "user_id": 5, "watching": False},
        {"work_package_id": Param(42, 43), "user_id": Param(5, 6)},
        {
            "work_package_id": (
                Lands("DELETE", f"{_API}/work_packages/{{}}/watchers/5", "path.work_package", "watcher", "locator"),
            ),
            "user_id": (Lands("DELETE", f"{_API}/work_packages/42/watchers/{{}}", "path.user", "watcher", "locator"),),
        },
        selects={"watching": "selects the branch; the cases watch and unwatch carry the two values"},
        handler=_watcher_handler,
    ),
    _case(
        "toggle_activity_emoji_reaction",
        "default",
        {"activity_id": 1988, "reaction": "heart"},
        {"activity_id": Param(1988, 1989), "reaction": Param("heart", "rocket")},
        {
            "activity_id": (Lands("PATCH", _REACTIONS, "path.activity", "emoji_reaction", "locator"),),
            "reaction": (
                Lands(
                    "PATCH",
                    f"{_API}/activities/1988/emoji_reactions",
                    "reaction",
                    "emoji_reaction",
                    result_field="result.results.0.reaction",
                ),
            ),
        },
        handler=_reaction_handler,
    ),
)
