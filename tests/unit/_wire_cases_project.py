"""Wire cases of the project family: projects, news, documents, grids, boards and versions."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

import httpx
from _wire_types import Action, Lands, Param, WireCase
from _write_contract_cases_project import _settings

_PROJECT = "project"

_PROJECT_TABLE: dict[int, tuple[str, str]] = {
    1: ("demo", "Demo"),
    2: ("other", "Other"),
    3: ("parent-a", "Parent A"),
    4: ("parent-b", "Parent B"),
}
_STATUS_TITLES = {"on_track": "On track", "at_risk": "At risk"}

Route = tuple[str, str, Callable[..., httpx.Response]]


def _router(*routes: Route) -> Callable[[httpx.Request], httpx.Response]:
    def handle(request: httpx.Request) -> httpx.Response:
        for method, pattern, answer in routes:
            match = re.fullmatch(pattern, request.url.path)
            if request.method == method and match:
                return answer(request, *match.groups())
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    return handle


def _json(request: httpx.Request, body: Any, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=body, request=request)


def _empty(request: httpx.Request, status: int = 204) -> httpx.Response:
    return httpx.Response(status, request=request)


def _body(request: httpx.Request) -> dict[str, Any]:
    return json.loads(request.content)


def _project_id(ref: str) -> int:
    if ref.isdigit():
        return int(ref)
    return next(
        project_id
        for project_id, (identifier, name) in _PROJECT_TABLE.items()
        if ref.casefold() in (identifier, name.casefold())
    )


def _project_json(project_id: int) -> dict[str, Any]:
    identifier, name = _PROJECT_TABLE.get(project_id, (f"project-{project_id}", f"Project {project_id}"))
    return {"_type": "Project", "id": project_id, "identifier": identifier, "name": name, "_links": {}}


def _project_echo(project_id: int, body: dict[str, Any]) -> dict[str, Any]:
    """The project the server stores and returns after it took `body`."""
    record = _project_json(project_id)
    links: dict[str, Any] = {}
    for rel, link in body.get("_links", {}).items():
        href = link.get("href")
        if rel == "status":
            links[rel] = {"href": href, "title": _STATUS_TITLES[href.rsplit("/", 1)[-1]]}
        elif rel == "parent":
            title = None if href is None else _PROJECT_TABLE[int(href.rsplit("/", 1)[-1])][1]
            links[rel] = {"href": href, "title": title}
        else:
            links[rel] = link
    record.update({key: value for key, value in body.items() if key != "_links"})
    record["_links"] = links
    return record


def _project_schema() -> dict[str, Any]:
    return {
        "status": {
            "_links": {
                "allowedValues": [
                    {"href": f"/api/v3/project_statuses/{slug}", "title": title}
                    for slug, title in _STATUS_TITLES.items()
                ]
            }
        },
        "customField1": {"name": "Budget", "type": "String", "writable": True},
    }


def _project_form(request: httpx.Request, *_: str) -> httpx.Response:
    embedded = {"schema": _project_schema(), "payload": _body(request), "validationErrors": {}}
    return _json(request, {"_embedded": embedded})


def _get_project(request: httpx.Request, ref: str) -> httpx.Response:
    return _json(request, _project_json(_project_id(ref)))


def _create_project(request: httpx.Request) -> httpx.Response:
    return _json(request, _project_echo(9, _body(request)), 201)


def _update_project(request: httpx.Request, project_id: str) -> httpx.Response:
    return _json(request, _project_echo(int(project_id), _body(request)))


_PROJECT_ROUTES: tuple[Route, ...] = (
    ("GET", r"/api/v3/projects/([^/]+)", _get_project),
    ("POST", r"/api/v3/projects/form", _project_form),
    ("POST", r"/api/v3/projects/(\d+)/form", _project_form),
    ("POST", r"/api/v3/projects/(\d+)/copy/form", _project_form),
    ("POST", r"/api/v3/projects", lambda request: _create_project(request)),
    ("PATCH", r"/api/v3/projects/(\d+)", _update_project),
    ("DELETE", r"/api/v3/projects/(\d+)", lambda request, _: _empty(request)),
    (
        "POST",
        r"/api/v3/projects/(\d+)/copy",
        lambda request, _: httpx.Response(302, headers={"Location": "/api/v3/job_statuses/job-77"}, request=request),
    ),
    ("GET", r"/api/v3/job_statuses/job-77", lambda request: _json(request, {"_type": "JobStatus", "id": 77})),
    ("POST", r"/api/v3/workspaces/(\d+)/favorite", lambda request, _: _empty(request)),
    ("DELETE", r"/api/v3/workspaces/(\d+)/favorite", lambda request, _: _empty(request)),
)

_PROJECT_HANDLER = _router(*_PROJECT_ROUTES)

_NAME = Param("Alpha", "Beta")
_IDENTIFIER = Param("alpha", "beta")
_TEXT = Param("Alpha text", "Beta text")
_FLAG = Param(True, False)
_STATUS = Param("On track", "At risk")
_PARENT = Param("3", "4")
_CUSTOM_FIELDS = Param({"customField1": "Alpha"}, {"customField1": "Beta"})


Request = tuple[str, str, int]


def _rows(
    entity: str,
    requests: tuple[Request, ...],
    key: str,
    *,
    send: str = "caller",
    result_field: str | None = None,
    no_echo: str = "",
    owner: str = "",
    expected: tuple[Any, Any] | None = None,
    ownerless: str = "",
) -> tuple[Lands, ...]:
    return tuple(
        Lands(
            method,
            route,
            key,
            entity,
            send,
            instance,
            result_field,
            no_echo,
            owner=owner,
            expected=expected,
            ownerless=ownerless,
        )
        for method, route, instance in requests
    )


_STORED = "Stored text"
_STORED_TEXT = {"raw": _STORED}


def _serving_stored_text(
    handler: Callable[[httpx.Request], httpx.Response], pattern: str, record: Callable[..., dict[str, Any]]
) -> Callable[[httpx.Request], httpx.Response]:
    """`handler` with the record GET at `pattern` answering `record(id)`: the stored text an edit in place reads."""

    def handle(request: httpx.Request) -> httpx.Response:
        match = re.fullmatch(pattern, request.url.path)
        if request.method == "GET" and match:
            return _json(request, record(match.group(1)))
        return handler(request)

    return handle


def _appended(text: str) -> str:
    return f"{_STORED}\n\n{text}"


_PROJECT_EDIT_HANDLER = _serving_stored_text(
    _PROJECT_HANDLER,
    r"/api/v3/projects/([^/]+)",
    lambda ref: _project_json(_project_id(ref)) | {"description": _STORED_TEXT, "statusExplanation": _STORED_TEXT},
)
_APPEND = Param("Alpha text", "Beta text")
_APPENDED = (_appended("Alpha text"), _appended("Beta text"))
# News, document and version results carry the read form of the text, whitespace runs folded to one space.
_APPENDED_READ = ("Stored text Alpha text", "Stored text Beta text")
_REPLACE = Param({"old": "Stored", "new": "Alpha"}, {"old": "Stored", "new": "Beta"})
_REPLACED = ("Alpha text", "Beta text")


_CREATE_PROJECT: tuple[Request, ...] = (("POST", "/api/v3/projects/form", 1), ("POST", "/api/v3/projects", 0))


def _project_rows(requests: tuple[Request, ...]) -> dict[str, tuple[Lands, ...]]:
    return {
        "name": _rows(_PROJECT, requests, "name", result_field="name"),
        "identifier": _rows(_PROJECT, requests, "identifier", result_field="identifier"),
        "description": _rows(_PROJECT, requests, "description", result_field="description"),
        "public": _rows(_PROJECT, requests, "public", result_field="public"),
        "active": _rows(_PROJECT, requests, "active", result_field="active"),
        "status": _rows(_PROJECT, requests, "_links.status", result_field="status"),
        "status_explanation": _rows(_PROJECT, requests, "statusExplanation", result_field="status_explanation"),
        "parent": _rows(_PROJECT, requests, "_links.parent", result_field="parent_id", expected=(3, 4)),
        "custom_fields": _rows(_PROJECT, requests, "customField1", send="custom_field"),
    }


_NEWS = "news"
_DOCUMENT = "document"
_GRID = "grid"


def _project_link(project_id: int = 1) -> dict[str, Any]:
    return {"href": f"/api/v3/projects/{project_id}", "title": _PROJECT_TABLE[project_id][1]}


def _news_echo(news_id: int, body: dict[str, Any]) -> dict[str, Any]:
    links = {rel: _project_link(int(link["href"].rsplit("/", 1)[-1])) for rel, link in body.get("_links", {}).items()}
    return {"_type": "News", "id": news_id, "title": "Stored", "_links": {"project": _project_link(), **links}} | {
        key: value for key, value in body.items() if key != "_links"
    }


def _stored_news(request: httpx.Request, news_id: str) -> httpx.Response:
    return _json(request, _news_echo(int(news_id), {}))


_NEWS_HANDLER = _router(
    ("GET", r"/api/v3/projects/([^/]+)", _get_project),
    ("GET", r"/api/v3/news/(\d+)", _stored_news),
    ("POST", r"/api/v3/news", lambda request: _json(request, _news_echo(8, _body(request)), 201)),
    ("PATCH", r"/api/v3/news/(\d+)", lambda request, news_id: _json(request, _news_echo(int(news_id), _body(request)))),
    ("DELETE", r"/api/v3/news/(\d+)", lambda request, _: _empty(request, 202)),
)


def _document_echo(document_id: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "_type": "Document",
        "id": document_id,
        "title": "Stored",
        "_links": {"project": _project_link()},
        "_embedded": {"attachments": {"count": 0, "total": 0}},
    } | body


_DOCUMENT_HANDLER = _router(
    (
        "GET",
        r"/api/v3/documents/(\d+)",
        lambda request, document_id: _json(request, _document_echo(int(document_id), {})),
    ),
    (
        "PATCH",
        r"/api/v3/documents/(\d+)",
        lambda request, document_id: _json(request, _document_echo(int(document_id), _body(request))),
    ),
)


_NEWS_EDIT_HANDLER = _serving_stored_text(
    _NEWS_HANDLER, r"/api/v3/news/(\d+)", lambda news_id: _news_echo(int(news_id), {"description": _STORED_TEXT})
)
_DOCUMENT_EDIT_HANDLER = _serving_stored_text(
    _DOCUMENT_HANDLER,
    r"/api/v3/documents/(\d+)",
    lambda document_id: _document_echo(int(document_id), {"description": _STORED_TEXT}),
)


def _grid_echo(grid_id: int, body: dict[str, Any]) -> dict[str, Any]:
    return (
        {
            "_type": "Grid",
            "id": grid_id,
            "rowCount": 2,
            "columnCount": 3,
            "_links": {"scope": {"href": "/projects/demo"}},
        }
        | {key: value for key, value in body.items() if key != "_links"}
        | {"_links": {"scope": {"href": "/projects/demo"}, **body.get("_links", {})}}
    )


def _grid_form(request: httpx.Request, *_: str) -> httpx.Response:
    return _json(request, {"_embedded": {"payload": _body(request), "validationErrors": {}}})


_GRID_HANDLER = _router(
    ("GET", r"/api/v3/projects/([^/]+)", _get_project),
    ("GET", r"/api/v3/grids/(\d+)", lambda request, grid_id: _json(request, _grid_echo(int(grid_id), {}))),
    ("POST", r"/api/v3/grids/form", _grid_form),
    ("POST", r"/api/v3/grids/(\d+)/form", _grid_form),
    ("POST", r"/api/v3/grids", lambda request: _json(request, _grid_echo(55, _body(request)), 201)),
    (
        "PATCH",
        r"/api/v3/grids/(\d+)",
        lambda request, grid_id: _json(request, _grid_echo(int(grid_id), _body(request))),
    ),
    ("DELETE", r"/api/v3/grids/(\d+)", lambda request, _: _empty(request)),
)

_TITLE_A, _TITLE_B = "Alpha title", "Beta title"
_SUMMARY = Param("Alpha summary", "Beta summary")
_TITLE = Param(_TITLE_A, _TITLE_B)
_SCOPE = Param("/projects/demo", "/projects/other")
_COUNT = Param(2, 3)

_VERSION = "version"
_BOARD = "board"
_VIEW = "view"


def _version_echo(version_id: int, body: dict[str, Any]) -> dict[str, Any]:
    links = {rel: _project_link(int(link["href"].rsplit("/", 1)[-1])) for rel, link in body.get("_links", {}).items()}
    record = {"id": version_id, "name": "Stored", "status": "open", "sharing": "none"}
    record |= {key: value for key, value in body.items() if key != "_links"}
    return record | {"_links": {"definingProject": _project_link(), **links}}


def _stored_version(request: httpx.Request, version_id: str) -> httpx.Response:
    return _json(request, _version_echo(int(version_id), {}))


def _version_form(request: httpx.Request, *_: str) -> httpx.Response:
    return _json(request, {"_embedded": {"payload": _body(request), "validationErrors": {}}})


_VERSION_HANDLER = _router(
    ("GET", r"/api/v3/projects/([^/]+)", _get_project),
    ("GET", r"/api/v3/versions/(\d+)", _stored_version),
    ("POST", r"/api/v3/versions/form", _version_form),
    ("POST", r"/api/v3/versions/(\d+)/form", _version_form),
    ("POST", r"/api/v3/versions", lambda request: _json(request, _version_echo(8, _body(request)), 201)),
    (
        "PATCH",
        r"/api/v3/versions/(\d+)",
        lambda request, version_id: _json(request, _version_echo(int(version_id), _body(request))),
    ),
    ("DELETE", r"/api/v3/versions/(\d+)", lambda request, _: _empty(request)),
)


_VERSION_EDIT_HANDLER = _serving_stored_text(
    _VERSION_HANDLER,
    r"/api/v3/versions/(\d+)",
    lambda version_id: _version_echo(int(version_id), {"description": _STORED_TEXT}),
)


def _board_echo(board_id: int, body: dict[str, Any]) -> dict[str, Any]:
    links = {
        rel: _project_link(int(link["href"].rsplit("/", 1)[-1])) if rel == "project" else link
        for rel, link in body.get("_links", {}).items()
    }
    record = {"_type": "Query", "id": board_id, "name": "Stored", "filters": [], "includeSubprojects": False}
    record |= {key: value for key, value in body.items() if key != "_links"}
    return record | {"_links": {"project": _project_link(), **links}}


def _board_form(request: httpx.Request, *_: str) -> httpx.Response:
    return _json(request, {"_embedded": {"payload": _body(request), "validationErrors": {}}})


_BOARD_HANDLER = _router(
    ("GET", r"/api/v3/projects/([^/]+)", _get_project),
    ("GET", r"/api/v3/queries/(\d+)", lambda request, board_id: _json(request, _board_echo(int(board_id), {}))),
    ("POST", r"/api/v3/queries/form", _board_form),
    ("POST", r"/api/v3/queries/(\d+)/form", _board_form),
    ("POST", r"/api/v3/queries", lambda request: _json(request, _board_echo(14, _body(request)), 201)),
    (
        "PATCH",
        r"/api/v3/queries/(\d+)",
        lambda request, board_id: _json(request, _board_echo(int(board_id), _body(request))),
    ),
    ("DELETE", r"/api/v3/queries/(\d+)", lambda request, _: _empty(request)),
)


def _query_star_handler(*, starred: bool) -> Callable[[httpx.Request], httpx.Response]:
    link = "unstar" if starred else "star"

    def record(request: httpx.Request, query_id: str) -> httpx.Response:
        links = {"project": {"href": "/api/v3/projects/1", "title": "Demo"}, link: {"href": "x", "method": "patch"}}
        return _json(request, {"id": int(query_id), "starred": starred, "public": True, "_links": links})

    return _router(
        ("GET", r"/api/v3/queries/(\d+)", record),
        (
            "PATCH",
            r"/api/v3/queries/(\d+)/(?:un)?star",
            lambda request, query_id: _json(request, {"id": int(query_id)}),
        ),
    )


_STATUS_FILTER = {
    "_links": {
        "filter": {"href": "/api/v3/queries/filters/status"},
        "operator": {"href": "/api/v3/queries/operators/o"},
        "values": [],
    }
}
_TYPE_FILTER = {
    "_links": {
        "filter": {"href": "/api/v3/queries/filters/type"},
        "operator": {"href": "/api/v3/queries/operators/%3D"},
        "values": [{"href": "/api/v3/types/1", "title": "Bug"}],
    }
}
_FILTERS = Param([_STATUS_FILTER], [_TYPE_FILTER])
_BOARD_PARAMS: dict[str, Param] = {
    "name": _NAME,
    "public": _FLAG,
    "starred": _FLAG,
    "include_subprojects": _FLAG,
    "show_hierarchies": _FLAG,
    "timeline_visible": _FLAG,
    "group_by": Param("status", "type"),
    "columns": Param(["id", "subject"], ["id", "status"]),
    "sort_by": Param(["status:asc"], ["id:desc"]),
    "highlighted_attributes": Param(["status"], ["type"]),
    "filters": _FILTERS,
}
_BOARD_PROJECT = Param("1", "2")
_FILTER_LABELS = (
    [{"key": "status", "name": None, "operator": "o", "values": []}],
    [{"key": "type", "name": None, "operator": "=", "values": ["Bug"]}],
)


def _board_rows(requests: tuple[Request, ...], *, with_project: bool) -> dict[str, tuple[Lands, ...]]:
    rows = {
        "name": _rows(_BOARD, requests, "name", result_field="name"),
        "public": _rows(_BOARD, requests, "public", result_field="public"),
        "starred": _rows(_BOARD, requests, "starred", result_field="starred"),
        "include_subprojects": _rows(_BOARD, requests, "includeSubprojects", result_field="include_subprojects"),
        "show_hierarchies": _rows(_BOARD, requests, "showHierarchies", result_field="show_hierarchies"),
        "timeline_visible": _rows(_BOARD, requests, "timelineVisible", result_field="timeline_visible"),
        "group_by": (
            *_rows(_BOARD, requests, "_links.groupBy", result_field="group_by"),
            *_rows(
                _BOARD,
                requests,
                "showHierarchies",
                send="derived",
                result_field="show_hierarchies",
                expected=(False, False),
            ),
        ),
        "columns": _rows(_BOARD, requests, "_links.columns", result_field="columns"),
        "sort_by": _rows(
            _BOARD, requests, "_links.sortBy", result_field="sort_by", expected=(["status-asc"], ["id-desc"])
        ),
        "highlighted_attributes": _rows(
            _BOARD, requests, "_links.highlightedAttributes", result_field="highlighted_attributes"
        ),
        "filters": _rows(_BOARD, requests, "filters", result_field="filters", expected=_FILTER_LABELS),
    }
    if with_project:
        rows["project"] = _rows(_BOARD, requests, "_links.project", result_field="project_id", expected=(1, 2))
    return rows


_CREATE_BOARD: tuple[Request, ...] = (("POST", "/api/v3/queries/form", 0), ("POST", "/api/v3/queries", 0))
_UPDATE_BOARD: tuple[Request, ...] = (("POST", "/api/v3/queries/12/form", 0), ("PATCH", "/api/v3/queries/12", 0))


def _version_rows(requests: tuple[Request, ...]) -> dict[str, tuple[Lands, ...]]:
    return {
        "name": _rows(_VERSION, requests, "name", result_field="name"),
        "description": _rows(_VERSION, requests, "description", result_field="description"),
        "start_date": _rows(_VERSION, requests, "startDate", result_field="start_date"),
        "end_date": _rows(_VERSION, requests, "endDate", result_field="end_date"),
        "status": _rows(_VERSION, requests, "status", result_field="status"),
        "sharing": _rows(_VERSION, requests, "sharing", result_field="sharing"),
    }


_CREATE_VERSION: tuple[Request, ...] = (("POST", "/api/v3/versions/form", 0), ("POST", "/api/v3/versions", 0))
_UPDATE_VERSION: tuple[Request, ...] = (("POST", "/api/v3/versions/8/form", 0), ("PATCH", "/api/v3/versions/8", 0))
_VERSION_PARAMS: dict[str, Param] = {
    "name": _NAME,
    "description": _TEXT,
    "start_date": Param("2026-08-02", "2026-08-03"),
    "end_date": Param("2026-09-02", "2026-09-03"),
    "status": Param("open", "locked"),
    "sharing": Param("none", "descendants"),
}

_UPDATE_PROJECT: tuple[Request, ...] = (("POST", "/api/v3/projects/1/form", 1), ("PATCH", "/api/v3/projects/1", 0))
_UPDATE_PROJECT_TARGET: tuple[Request, ...] = (
    ("POST", "/api/v3/projects/{}/form", 0),
    ("POST", "/api/v3/projects/{}/form", 1),
    ("PATCH", "/api/v3/projects/{}", 0),
)
_COPY_PROJECT: tuple[Request, ...] = (
    ("POST", "/api/v3/projects/1/copy/form", 0),
    ("POST", "/api/v3/projects/1/copy", 0),
)
_COPY_PROJECT_SOURCE: tuple[Request, ...] = (
    ("POST", "/api/v3/projects/{}/copy/form", 0),
    ("POST", "/api/v3/projects/{}/copy", 0),
)
_CREATE_GRID: tuple[Request, ...] = (("POST", "/api/v3/grids/form", 0), ("POST", "/api/v3/grids", 0))
_UPDATE_GRID: tuple[Request, ...] = (("POST", "/api/v3/grids/55/form", 0), ("PATCH", "/api/v3/grids/55", 0))


def _grid_rows(requests: tuple[Request, ...]) -> dict[str, tuple[Lands, ...]]:
    return {
        "name": _rows(_GRID, requests, "name", ownerless="no grid result field carries the grid name"),
        "scope": _rows(_GRID, requests, "_links.scope", result_field="scope"),
        "row_count": _rows(_GRID, requests, "rowCount", result_field="row_count"),
        "column_count": _rows(_GRID, requests, "columnCount", result_field="column_count"),
    }


WIRE_CASES: tuple[WireCase, ...] = (
    WireCase(
        tool="create_project",
        branch="default",
        kwargs={"name": "Gamma", "identifier": "gamma"},
        settings=_settings(),
        handler=_PROJECT_HANDLER,
        params={
            "name": _NAME,
            "identifier": _IDENTIFIER,
            "description": _TEXT,
            "public": _FLAG,
            "active": _FLAG,
            "status": _STATUS,
            "status_explanation": _TEXT,
            "parent": _PARENT,
            "custom_fields": _CUSTOM_FIELDS,
        },
        lands=_project_rows(_CREATE_PROJECT),
    ),
    WireCase(
        tool="update_project",
        branch="default",
        kwargs={"project": "demo", "name": "Gamma", "description": "Gamma text"},
        settings=_settings(),
        handler=_PROJECT_HANDLER,
        params={
            "project": Param("demo", "other"),
            "name": _NAME,
            "identifier": _IDENTIFIER,
            "description": _TEXT,
            "public": _FLAG,
            "active": _FLAG,
            "status": _STATUS,
            "status_explanation": _TEXT,
            "parent": _PARENT,
            "custom_fields": _CUSTOM_FIELDS,
        },
        lands={
            "project": _rows(_PROJECT, _UPDATE_PROJECT_TARGET, "path.id", send="target"),
            **_project_rows(_UPDATE_PROJECT),
        },
    ),
    WireCase(
        tool="update_project",
        branch="clear",
        kwargs={"project": "demo", "name": "Gamma"},
        settings=_settings(),
        handler=_PROJECT_HANDLER,
        params={
            "description": Param("", "Alpha text"),
            "status_explanation": Param("", "Alpha text"),
            "parent": Param("none", "3"),
        },
        lands={
            "description": _rows(
                _PROJECT, _UPDATE_PROJECT, "description", result_field="description", expected=(None, "Alpha text")
            ),
            "status_explanation": _rows(
                _PROJECT,
                _UPDATE_PROJECT,
                "statusExplanation",
                result_field="status_explanation",
                expected=(None, "Alpha text"),
            ),
            "parent": _rows(_PROJECT, _UPDATE_PROJECT, "_links.parent", result_field="parent_id", expected=(None, 3)),
        },
    ),
    WireCase(
        tool="update_project",
        branch="append",
        kwargs={"project": "demo", "name": "Gamma"},
        settings=_settings(),
        handler=_PROJECT_EDIT_HANDLER,
        params={"description_append": _APPEND, "status_explanation_append": _APPEND},
        lands={
            "description_append": _rows(
                _PROJECT, _UPDATE_PROJECT, "description", result_field="description", expected=_APPENDED
            ),
            "status_explanation_append": _rows(
                _PROJECT, _UPDATE_PROJECT, "statusExplanation", result_field="status_explanation", expected=_APPENDED
            ),
        },
    ),
    WireCase(
        tool="update_project",
        branch="replace",
        kwargs={"project": "demo", "name": "Gamma"},
        settings=_settings(),
        handler=_PROJECT_EDIT_HANDLER,
        params={"description_replace": _REPLACE, "status_explanation_replace": _REPLACE},
        lands={
            "description_replace": _rows(
                _PROJECT, _UPDATE_PROJECT, "description", result_field="description", expected=_REPLACED
            ),
            "status_explanation_replace": _rows(
                _PROJECT, _UPDATE_PROJECT, "statusExplanation", result_field="status_explanation", expected=_REPLACED
            ),
        },
    ),
    WireCase(
        tool="copy_project",
        branch="default",
        kwargs={"source_project": "demo", "name": "Gamma", "identifier": "gamma"},
        settings=_settings(),
        handler=_PROJECT_HANDLER,
        params={
            "source_project": Param("demo", "other"),
            "name": _NAME,
            "identifier": _IDENTIFIER,
            "description": _TEXT,
            "public": _FLAG,
            "active": _FLAG,
            "status": _STATUS,
            "status_explanation": _TEXT,
            "parent": _PARENT,
        },
        lands={
            "source_project": _rows(_PROJECT, _COPY_PROJECT_SOURCE, "path.source_project", send="locator"),
            "name": _rows(_PROJECT, _COPY_PROJECT, "name", result_field="payload.name"),
            "identifier": _rows(_PROJECT, _COPY_PROJECT, "identifier", result_field="payload.identifier"),
            "description": _rows(
                _PROJECT, _COPY_PROJECT, "description", result_field="payload.description.raw", owner="description"
            ),
            "public": _rows(_PROJECT, _COPY_PROJECT, "public", result_field="payload.public"),
            "active": _rows(_PROJECT, _COPY_PROJECT, "active", result_field="payload.active"),
            "status": _rows(
                _PROJECT,
                _COPY_PROJECT,
                "_links.status",
                result_field="payload._links.status.href",
                owner="status",
                expected=("/api/v3/project_statuses/on_track", "/api/v3/project_statuses/at_risk"),
            ),
            "status_explanation": _rows(
                _PROJECT,
                _COPY_PROJECT,
                "statusExplanation",
                result_field="payload.statusExplanation.raw",
                owner="status_explanation",
            ),
            "parent": _rows(
                _PROJECT,
                _COPY_PROJECT,
                "_links.parent",
                result_field="payload._links.parent.href",
                owner="parent_id",
                expected=("/api/v3/projects/3", "/api/v3/projects/4"),
            ),
        },
    ),
    WireCase(
        tool="copy_project",
        branch="custom_fields",
        kwargs={
            "source_project": "demo",
            "name": "Gamma",
            "identifier": "gamma",
            "custom_fields": {"customField1": "x"},
        },
        settings=_settings(),
        handler=_PROJECT_HANDLER,
        params={"custom_fields": _CUSTOM_FIELDS},
        lands={
            "custom_fields": _rows(
                _PROJECT,
                (("POST", "/api/v3/projects/1/copy/form", 1), ("POST", "/api/v3/projects/1/copy", 0)),
                "customField1",
                send="custom_field",
            )
        },
        present=frozenset({"custom_fields"}),
    ),
    WireCase(
        tool="delete_project",
        branch="default",
        kwargs={"project": "demo"},
        settings=_settings(),
        handler=_PROJECT_HANDLER,
        params={"project": Param("demo", "other")},
        lands={"project": _rows(_PROJECT, (("DELETE", "/api/v3/projects/{}", 0),), "path.id", send="target")},
    ),
    WireCase(
        tool="set_project_favorite",
        branch="favorite",
        kwargs={"project": "demo", "favorite": True},
        settings=_settings(),
        handler=_PROJECT_HANDLER,
        params={"project": Param("demo", "other")},
        lands={"project": _rows(_PROJECT, (("POST", "/api/v3/workspaces/{}/favorite", 0),), "path.id", send="target")},
        selects={"favorite": "true picks POST; the case unfavorite carries false and DELETE"},
        actions=(
            Action("POST", "/api/v3/workspaces/{}/favorite", _PROJECT, "action.favorite", "caller", owner="favorited"),
        ),
    ),
    WireCase(
        tool="set_project_favorite",
        branch="unfavorite",
        kwargs={"project": "demo", "favorite": False},
        settings=_settings(),
        handler=_PROJECT_HANDLER,
        params={"project": Param("demo", "other")},
        lands={
            "project": _rows(_PROJECT, (("DELETE", "/api/v3/workspaces/{}/favorite", 0),), "path.id", send="target")
        },
        selects={"favorite": "false picks DELETE; the case favorite carries true and POST"},
        actions=(
            Action(
                "DELETE", "/api/v3/workspaces/{}/favorite", _PROJECT, "action.favorite", "caller", owner="favorited"
            ),
        ),
    ),
    WireCase(
        tool="create_news",
        branch="default",
        kwargs={"project": "1", "title": "Gamma"},
        settings=_settings(),
        handler=_NEWS_HANDLER,
        params={
            "project": Param("1", "2"),
            "title": _TITLE,
            "summary": _SUMMARY,
            "description": _TEXT,
        },
        lands={
            "project": _rows(
                _NEWS, (("POST", "/api/v3/news", 0),), "_links.project", result_field="project_id", expected=(1, 2)
            ),
            "title": _rows(_NEWS, (("POST", "/api/v3/news", 0),), "title", result_field="title"),
            "summary": _rows(_NEWS, (("POST", "/api/v3/news", 0),), "summary", result_field="summary"),
            "description": _rows(_NEWS, (("POST", "/api/v3/news", 0),), "description", result_field="description"),
        },
    ),
    WireCase(
        tool="update_news",
        branch="default",
        kwargs={"news_id": 7, "title": "Gamma", "summary": "Gamma summary"},
        settings=_settings(),
        handler=_NEWS_HANDLER,
        params={"news_id": Param(7, 8), "title": _TITLE, "summary": _SUMMARY, "description": _TEXT},
        lands={
            "news_id": _rows(_NEWS, (("PATCH", "/api/v3/news/{}", 0),), "path.id", send="target"),
            "title": _rows(_NEWS, (("PATCH", "/api/v3/news/7", 0),), "title", result_field="title"),
            "summary": _rows(_NEWS, (("PATCH", "/api/v3/news/7", 0),), "summary", result_field="summary"),
            "description": _rows(_NEWS, (("PATCH", "/api/v3/news/7", 0),), "description", result_field="description"),
        },
    ),
    WireCase(
        tool="update_news",
        branch="append",
        kwargs={"news_id": 7, "title": "Gamma"},
        settings=_settings(),
        handler=_NEWS_EDIT_HANDLER,
        params={"description_append": _APPEND},
        lands={
            "description_append": _rows(
                _NEWS,
                (("PATCH", "/api/v3/news/7", 0),),
                "description",
                result_field="description",
                expected=_APPENDED_READ,
            )
        },
    ),
    WireCase(
        tool="update_news",
        branch="replace",
        kwargs={"news_id": 7, "title": "Gamma"},
        settings=_settings(),
        handler=_NEWS_EDIT_HANDLER,
        params={"description_replace": _REPLACE},
        lands={
            "description_replace": _rows(
                _NEWS, (("PATCH", "/api/v3/news/7", 0),), "description", result_field="description", expected=_REPLACED
            )
        },
    ),
    WireCase(
        tool="delete_news",
        branch="default",
        kwargs={"news_id": 7},
        settings=_settings(),
        handler=_NEWS_HANDLER,
        params={"news_id": Param(7, 8)},
        lands={"news_id": _rows(_NEWS, (("DELETE", "/api/v3/news/{}", 0),), "path.id", send="target")},
    ),
    WireCase(
        tool="update_document",
        branch="default",
        kwargs={"document_id": 5, "title": "Gamma", "description": "Gamma text"},
        settings=_settings(),
        handler=_DOCUMENT_HANDLER,
        params={"document_id": Param(5, 6), "title": _TITLE, "description": _TEXT},
        lands={
            "document_id": _rows(_DOCUMENT, (("PATCH", "/api/v3/documents/{}", 0),), "path.id", send="target"),
            "title": _rows(_DOCUMENT, (("PATCH", "/api/v3/documents/5", 0),), "title", result_field="title"),
            "description": _rows(
                _DOCUMENT, (("PATCH", "/api/v3/documents/5", 0),), "description", result_field="description"
            ),
        },
    ),
    WireCase(
        tool="update_document",
        branch="append",
        kwargs={"document_id": 5, "title": "Gamma"},
        settings=_settings(),
        handler=_DOCUMENT_EDIT_HANDLER,
        params={"description_append": _APPEND},
        lands={
            "description_append": _rows(
                _DOCUMENT,
                (("PATCH", "/api/v3/documents/5", 0),),
                "description",
                result_field="description",
                expected=_APPENDED_READ,
            )
        },
    ),
    WireCase(
        tool="update_document",
        branch="replace",
        kwargs={"document_id": 5, "title": "Gamma"},
        settings=_settings(),
        handler=_DOCUMENT_EDIT_HANDLER,
        params={"description_replace": _REPLACE},
        lands={
            "description_replace": _rows(
                _DOCUMENT,
                (("PATCH", "/api/v3/documents/5", 0),),
                "description",
                result_field="description",
                expected=_REPLACED,
            )
        },
    ),
    WireCase(
        tool="create_grid",
        branch="default",
        kwargs={"name": "Gamma", "scope": "/projects/demo"},
        settings=_settings(),
        handler=_GRID_HANDLER,
        params={"name": _NAME, "scope": _SCOPE, "row_count": _COUNT, "column_count": _COUNT},
        lands=_grid_rows(_CREATE_GRID),
    ),
    WireCase(
        tool="update_grid",
        branch="default",
        kwargs={"grid_id": 55, "name": "Gamma", "row_count": 4},
        settings=_settings(),
        handler=_GRID_HANDLER,
        params={"grid_id": Param(55, 56), "name": _NAME, "row_count": _COUNT, "column_count": _COUNT},
        lands={
            "grid_id": _rows(
                _GRID,
                (("POST", "/api/v3/grids/{}/form", 0), ("PATCH", "/api/v3/grids/{}", 0)),
                "path.id",
                send="target",
            ),
            **{name: rows for name, rows in _grid_rows(_UPDATE_GRID).items() if name != "scope"},
        },
    ),
    WireCase(
        tool="delete_grid",
        branch="default",
        kwargs={"grid_id": 55},
        settings=_settings(),
        handler=_GRID_HANDLER,
        params={"grid_id": Param(55, 56)},
        lands={"grid_id": _rows(_GRID, (("DELETE", "/api/v3/grids/{}", 0),), "path.id", send="target")},
    ),
    WireCase(
        tool="create_version",
        branch="default",
        kwargs={"project": "Demo", "name": "Gamma"},
        settings=_settings(),
        handler=_VERSION_HANDLER,
        params={"project": Param("Demo", "Other"), **_VERSION_PARAMS},
        lands={
            "project": _rows(_VERSION, _CREATE_VERSION, "_links.definingProject", result_field="defining_project"),
            **_version_rows(_CREATE_VERSION),
        },
    ),
    WireCase(
        tool="update_version",
        branch="default",
        kwargs={"version_id": 8, "name": "Gamma", "description": "Gamma text"},
        settings=_settings(),
        handler=_VERSION_HANDLER,
        params={"version_id": Param(8, 9), **_VERSION_PARAMS},
        lands={
            "version_id": _rows(
                _VERSION,
                (("POST", "/api/v3/versions/{}/form", 0), ("PATCH", "/api/v3/versions/{}", 0)),
                "path.id",
                send="target",
            ),
            **_version_rows(_UPDATE_VERSION),
        },
    ),
    WireCase(
        tool="update_version",
        branch="append",
        kwargs={"version_id": 8, "name": "Gamma"},
        settings=_settings(),
        handler=_VERSION_EDIT_HANDLER,
        params={"description_append": _APPEND},
        lands={
            "description_append": _rows(
                _VERSION, _UPDATE_VERSION, "description", result_field="description", expected=_APPENDED_READ
            )
        },
    ),
    WireCase(
        tool="update_version",
        branch="replace",
        kwargs={"version_id": 8, "name": "Gamma"},
        settings=_settings(),
        handler=_VERSION_EDIT_HANDLER,
        params={"description_replace": _REPLACE},
        lands={
            "description_replace": _rows(
                _VERSION, _UPDATE_VERSION, "description", result_field="description", expected=_REPLACED
            )
        },
    ),
    WireCase(
        tool="delete_version",
        branch="default",
        kwargs={"version_id": 8},
        settings=_settings(),
        handler=_VERSION_HANDLER,
        params={"version_id": Param(8, 9)},
        lands={"version_id": _rows(_VERSION, (("DELETE", "/api/v3/versions/{}", 0),), "path.id", send="target")},
    ),
    WireCase(
        tool="create_board",
        branch="default",
        kwargs={"name": "Gamma"},
        settings=_settings(),
        handler=_BOARD_HANDLER,
        params={**_BOARD_PARAMS, "project": _BOARD_PROJECT},
        lands=_board_rows(_CREATE_BOARD, with_project=True),
    ),
    WireCase(
        tool="update_board",
        branch="default",
        kwargs={"board_id": 12, "name": "Gamma", "public": True},
        settings=_settings(),
        handler=_BOARD_HANDLER,
        params={**_BOARD_PARAMS, "board_id": Param(12, 13), "project": _BOARD_PROJECT},
        lands={
            "board_id": _rows(
                _BOARD,
                (("POST", "/api/v3/queries/{}/form", 0), ("PATCH", "/api/v3/queries/{}", 0)),
                "path.id",
                send="target",
            ),
            **_board_rows(_UPDATE_BOARD, with_project=True),
        },
    ),
    WireCase(
        tool="set_query_starred",
        branch="star",
        kwargs={"query_id": 3, "starred": True},
        settings=_settings(),
        handler=_query_star_handler(starred=False),
        params={"query_id": Param(3, 4)},
        lands={"query_id": _rows(_VIEW, (("PATCH", "/api/v3/queries/{}/star", 0),), "path.id", send="target")},
        selects={"starred": "true picks .../star; the case unstar carries false and .../unstar"},
        actions=(Action("PATCH", "/api/v3/queries/{}/star", _VIEW, "action.set_starred", "caller", owner="starred"),),
    ),
    WireCase(
        tool="set_query_starred",
        branch="unstar",
        kwargs={"query_id": 3, "starred": False},
        settings=_settings(),
        handler=_query_star_handler(starred=True),
        params={"query_id": Param(3, 4)},
        lands={"query_id": _rows(_VIEW, (("PATCH", "/api/v3/queries/{}/unstar", 0),), "path.id", send="target")},
        selects={"starred": "false picks .../unstar; the case star carries true and .../star"},
        actions=(Action("PATCH", "/api/v3/queries/{}/unstar", _VIEW, "action.set_starred", "caller", owner="starred"),),
    ),
    WireCase(
        tool="delete_board",
        branch="default",
        kwargs={"board_id": 12},
        settings=_settings(),
        handler=_BOARD_HANDLER,
        params={"board_id": Param(12, 13)},
        lands={"board_id": _rows(_BOARD, (("DELETE", "/api/v3/queries/{}", 0),), "path.id", send="target")},
    ),
)
