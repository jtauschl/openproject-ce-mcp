"""A board's filter values are judged from the values of the response the detail was built from.

The adapter keeps, per filter, the stored values of the very response a detail comes from (`get`, a confirmed create, a
confirmed update), as an attribute no result schema or serializer knows. The service withholds the values of a filter
whose evidence is missing or unreadable while any hide setting is active, because nothing can then be said about what
the server rendered. The evidence itself never leaves the process.
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any

import httpx
import pytest
from _client_test_helpers import make_settings
from _reduction_cases import KEY_OF, TUPLES

from openproject_ce_mcp.app.adapters.httpx_board_api import HttpxBoardApi
from openproject_ce_mcp.app.errors import InvalidInputError
from openproject_ce_mcp.app.ports.board_api import BoardRecord
from openproject_ce_mcp.app.services.board_service import BoardService
from openproject_ce_mcp.app.stored_query import LinkValue, stored_values_of, with_stored_values
from openproject_ce_mcp.app.transport.httpx_transport import HttpxTransport
from openproject_ce_mcp.models import BoardDetail, BoardFilter, BoardSummary
from openproject_ce_mcp.presentation import _to_payload

BASE_URL = "https://op.example.com"
ALICE = "Alice"
UNRELATED = {"hidden_fields": {"work_package": ("description",)}}
# an item `filter_values_of` cannot read: the link has neither an href nor a title
UNREADABLE = [{"title": 5}]


def _link_filter(key: str, values: list[Any]) -> dict[str, Any]:
    return {
        "_links": {
            "filter": {"href": f"/api/v3/queries/filters/{key}", "title": key.title()},
            "operator": {"href": "/api/v3/queries/operators/%3D", "title": "is"},
            "values": values,
        }
    }


def _board(filters: list[dict[str, Any]], *, board_id: int = 1, readable_definition: bool = True) -> dict[str, Any]:
    board: dict[str, Any] = {
        "id": board_id,
        "name": "Board",
        "_links": {
            "project": {"href": "/api/v3/projects/6", "title": "Demo"},
            "update": {"href": f"/api/v3/queries/{board_id}/form"},
            "delete": {"href": f"/api/v3/queries/{board_id}"},
        },
        "public": True,
        "includeSubprojects": False,
        "filters": filters,
    }
    if readable_definition:
        board["_links"].update({"sortBy": [], "groupBy": {"href": None}})
    return board


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=f"{BASE_URL}/api/v3/", transport=httpx.MockTransport(handler), follow_redirects=True
    )


def _service(handler, **hide: Any) -> tuple[BoardService, httpx.AsyncClient]:
    http_client = _client(handler)

    async def resolve_project_ref(project_ref: str, *, write: bool = False, context=None) -> dict:
        return {"id": 6, "identifier": "demo", "name": "Demo", "_links": {}}

    service = BoardService(
        api=HttpxBoardApi(HttpxTransport(http_client, redact_server_text=False)),
        settings=dataclasses.replace(make_settings(), read_projects=("demo",), write_projects=("demo",), **hide),
        project_id_to_identifier={6: "demo"},
        resolve_project_ref=resolve_project_ref,
        api_prefix="/api/v3/",
        origin=BASE_URL,
    )
    return service, http_client


def _routes(*, read: dict[str, Any], commit: dict[str, Any] | None = None):
    """GET and DELETE answer `read`; a form echoes the request over `read`; a commit answers `commit` or `read`."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/form"):
            form = {"payload": json.loads(request.content or b"{}") | read, "validationErrors": {}}
            return httpx.Response(200, json={"_embedded": form}, request=request)
        if request.method == "DELETE":
            return httpx.Response(204, request=request)
        if request.method in ("POST", "PATCH"):
            return httpx.Response(201 if request.method == "POST" else 200, json=commit or read, request=request)
        return httpx.Response(200, json=read, request=request)

    return handler


def _values_of(detail: Any) -> dict[str, Any]:
    """The `values` of each filter as the caller sees them; a filter whose values are hidden has none."""
    shown = _to_payload(detail, elide_none=False)
    return {item["key"]: item.get("values", "withheld") for item in shown["filters"]}


# --- the adapter keeps the values of the response a detail is built from ----------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["get", "commit_create", "commit_update"])
async def test_a_detail_carries_the_stored_values_of_its_own_response(path: str) -> None:
    read = _board([_link_filter("assignee", [{"href": "/api/v3/users/5", "title": ALICE}])])
    commit = _board(
        [_link_filter("assignee", [{"href": "/api/v3/users/9", "title": "Bob"}, {"href": "/api/v3/groups/3"}])]
    )
    async with _client(_routes(read=read, commit=commit)) as http_client:
        api = HttpxBoardApi(HttpxTransport(http_client, redact_server_text=False))
        if path == "get":
            detail = (await api.get(1)).detail
        elif path == "commit_create":
            detail = await api.commit_create({})
        else:
            detail = await api.commit_update(1, {})

    [board_filter] = detail.filters
    expected = (
        (LinkValue("/api/v3/users/5"),)
        if path == "get"
        else (LinkValue("/api/v3/users/9"), LinkValue("/api/v3/groups/3"))
    )
    assert stored_values_of(board_filter) == expected


@pytest.mark.asyncio
async def test_a_filter_whose_values_have_an_unknown_shape_has_no_readable_evidence() -> None:
    read = _board([_link_filter("assignee", UNREADABLE)])
    async with _client(_routes(read=read)) as http_client:
        record = await HttpxBoardApi(HttpxTransport(http_client, redact_server_text=False)).get(1)

    assert stored_values_of(record.detail.filters[0]) is None


def test_a_filter_with_no_evidence_has_none() -> None:
    assert stored_values_of(BoardFilter(key="assignee", name=None, operator=None, values=[])) is None


def test_the_evidence_is_no_field_of_the_filter() -> None:
    board_filter = with_stored_values(BoardFilter(key="k", name=None, operator=None, values=[]), (LinkValue("/x"),))

    assert {field.name for field in dataclasses.fields(BoardFilter)} == {"key", "name", "operator", "values"}
    assert stored_values_of(board_filter) == (LinkValue("/x"),)


# --- the service withholds what it cannot read -------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_get_board_withholds_the_values_of_a_filter_it_cannot_read_while_a_setting_is_active() -> None:
    read = _board(
        [_link_filter("assignee", UNREADABLE), _link_filter("author", [{"href": "/api/v3/users/5", "title": ALICE}])]
    )
    service, http_client = _service(_routes(read=read), **UNRELATED)
    async with http_client:
        assert _values_of(await service.get(1)) == {"assignee": "withheld", "author": [ALICE]}


@pytest.mark.asyncio
async def test_nothing_is_withheld_for_an_unreadable_filter_while_no_setting_is_active() -> None:
    read = _board([_link_filter("assignee", UNREADABLE)])
    service, http_client = _service(_routes(read=read))
    async with http_client:
        assert _values_of(await service.get(1)) == {"assignee": ["record (name withheld)"]}


@pytest.mark.asyncio
@pytest.mark.parametrize("readable_definition", [True, False], ids=["definition", "no-definition"])
async def test_a_readable_filter_stays_shown_whether_or_not_the_whole_definition_is_readable(
    readable_definition: bool,
) -> None:
    read = _board(
        [_link_filter("assignee", [{"href": "/api/v3/users/5", "title": ALICE}])],
        readable_definition=readable_definition,
    )
    service, http_client = _service(_routes(read=read), **UNRELATED)
    async with http_client:
        assert _values_of(await service.get(1)) == {"assignee": [ALICE]}


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["create", "update"])
async def test_a_confirmed_write_judges_the_filters_of_its_own_commit_response(action: str) -> None:
    read = _board([_link_filter("assignee", [{"href": "/api/v3/users/5", "title": ALICE}])])
    commit = _board([_link_filter("assignee", UNREADABLE)])
    service, http_client = _service(_routes(read=read, commit=commit), **UNRELATED)
    async with http_client:
        if action == "create":
            result = await service.create(name="Board", project="demo", confirm=True)
        else:
            result = await service.update(board_id=1, name="Renamed", confirm=True)

    assert _values_of(result.result) == {"assignee": "withheld"}


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["create", "update"])
async def test_a_confirmed_write_shows_the_values_of_its_own_readable_commit_response(action: str) -> None:
    read = _board([_link_filter("assignee", [{"href": "/api/v3/users/9", "title": "Bob"}])])
    commit = _board([_link_filter("assignee", [{"href": "/api/v3/users/5", "title": ALICE}])])
    service, http_client = _service(_routes(read=read, commit=commit), **UNRELATED)
    async with http_client:
        if action == "create":
            result = await service.create(name="Board", project="demo", confirm=True)
        else:
            result = await service.update(board_id=1, name="Renamed", confirm=True)

    assert _values_of(result.result) == {"assignee": [ALICE]}


@pytest.mark.asyncio
async def test_a_delete_judges_the_filters_of_the_board_it_read() -> None:
    read = _board([_link_filter("assignee", UNREADABLE)])
    service, http_client = _service(_routes(read=read), **UNRELATED)
    async with http_client:
        result = await service.delete(board_id=1, confirm=True)

    assert _values_of(result.result) == {"assignee": "withheld"}


@pytest.mark.asyncio
async def test_a_detail_built_without_evidence_withholds_its_values_while_a_setting_is_active() -> None:
    summary = BoardSummary(
        id=1,
        name="Board",
        project_id=6,
        project="Demo",
        public=True,
        hidden=False,
        starred=False,
        include_subprojects=False,
        show_hierarchies=False,
        timeline_visible=False,
        filter_count=1,
        can_update=True,
        can_delete=True,
    )

    def detail() -> BoardDetail:
        return BoardDetail(
            **{f.name: getattr(summary, f.name) for f in dataclasses.fields(summary) if f.name != "filter_count"},
            timeline_zoom_level=None,
            highlighting_mode=None,
            group_by=None,
            columns=[],
            sort_by=[],
            highlighted_attributes=[],
            timestamps=[],
            filters=[BoardFilter(key="assignee", name=None, operator=None, values=[ALICE])],
            created_at=None,
            updated_at=None,
        )

    class _Api:
        async def get(self, board_id: int) -> BoardRecord:
            return BoardRecord(
                summary=summary,
                detail=detail(),
                project_link={"href": "/api/v3/projects/6", "title": "Demo"},
                definition=None,
            )

    async def resolve_project_ref(project_ref: str, *, write: bool = False, context=None) -> dict:
        return {"id": 6, "identifier": "demo", "name": "Demo", "_links": {}}

    def service(**hide: Any) -> BoardService:
        return BoardService(
            api=_Api(),  # type: ignore[arg-type]
            settings=dataclasses.replace(make_settings(), read_projects=("demo",), **hide),
            project_id_to_identifier={6: "demo"},
            resolve_project_ref=resolve_project_ref,
            api_prefix="/api/v3/",
            origin=BASE_URL,
        )

    assert _values_of(await service(**UNRELATED).get(1)) == {"assignee": "withheld"}
    assert _values_of(await service().get(1)) == {"assignee": [ALICE]}


# --- the evidence never leaves the process -----------------------------------------------------------------------------

SENTINEL_ID = 424242
SENTINEL_HREF = f"/api/v3/versions/{SENTINEL_ID}"
# a value without an href: its title is read into the evidence and is no title the detail shows
SENTINEL_TITLE = "Sentinel Deleted Person"


@pytest.mark.asyncio
@pytest.mark.parametrize("hide", [{}, UNRELATED], ids=["no-setting", "setting"])
async def test_no_result_carries_the_evidence_of_a_filter(hide: dict[str, Any]) -> None:
    board = _board([_link_filter("version", [{"href": SENTINEL_HREF, "title": "Sprint 1"}])])
    service, http_client = _service(_routes(read=board), **hide)
    async with http_client:
        results = [
            await service.get(1),
            (await service.create(name="Board", project="demo", confirm=True)).result,
            (await service.update(board_id=1, name="Renamed", confirm=True)).result,
            (await service.delete(board_id=1, confirm=True)).result,
        ]

    for result in results:
        shown = json.dumps(_to_payload(result, elide_none=False))
        assert str(SENTINEL_ID) not in shown and SENTINEL_HREF not in shown
        assert "_stored_values" not in shown


# --- a hidden field the server read to keep a value withholds the values of that filter ---------------------------------

REDUCTION_OWNER = {"hidden_fields": {"priority": ("is_active",)}}
PRIORITY_ID_OWNER = {"hidden_fields": {"priority": ("id",)}}
HIGH = "High"


def _priority_board(title: str = HIGH, ident: int = 8) -> dict[str, Any]:
    return _board([_link_filter("priority", [{"href": f"/api/v3/priorities/{ident}", "title": title}])])


@pytest.mark.asyncio
async def test_a_get_board_withholds_a_value_that_a_hidden_field_decided_and_keeps_the_others() -> None:
    read = _board(
        [
            _link_filter("priority", [{"href": "/api/v3/priorities/8", "title": HIGH}]),
            _link_filter("status", [{"href": "/api/v3/statuses/1", "title": "New"}]),
        ]
    )
    service, http_client = _service(_routes(read=read), **REDUCTION_OWNER)
    async with http_client:
        detail = await service.get(board_id=1)

    assert _values_of(detail) == {"priority": "withheld", "status": ["New"]}


@pytest.mark.asyncio
async def test_a_hidden_id_alone_keeps_the_title_of_a_value_on_the_board_detail() -> None:
    service, http_client = _service(_routes(read=_priority_board()), **PRIORITY_ID_OWNER)
    async with http_client:
        detail = await service.get(board_id=1)

    assert _values_of(detail) == {"priority": [HIGH]}


@pytest.mark.asyncio
async def test_a_value_is_shown_while_no_field_it_was_decided_by_is_hidden() -> None:
    service, http_client = _service(_routes(read=_priority_board()), **UNRELATED)
    async with http_client:
        detail = await service.get(board_id=1)

    assert _values_of(detail) == {"priority": [HIGH]}


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["create", "update"])
async def test_a_confirmed_write_judges_the_values_of_its_own_commit_response_for_the_reads(action: str) -> None:
    read = _board([_link_filter("status", [{"href": "/api/v3/statuses/1", "title": "New"}])])
    commit = _priority_board()
    service, http_client = _service(_routes(read=read, commit=commit), **REDUCTION_OWNER)
    async with http_client:
        if action == "create":
            result = await service.create(name="Board", project="demo", confirm=True)
        else:
            result = await service.update(board_id=1, name="Renamed", confirm=True)

    assert _values_of(result.result) == {"priority": "withheld"}


@pytest.mark.asyncio
async def test_a_delete_withholds_the_values_a_hidden_field_decided() -> None:
    service, http_client = _service(_routes(read=_priority_board()), **REDUCTION_OWNER)
    async with http_client:
        result = await service.delete(board_id=1, confirm=True)

    assert _values_of(result.result) == {"priority": "withheld"}


@pytest.mark.asyncio
@pytest.mark.parametrize("hide", [{}, UNRELATED], ids=["no-setting", "setting"])
async def test_the_title_of_a_value_without_a_reference_stays_in_the_evidence(hide: dict[str, Any]) -> None:
    board = _board([_link_filter("assignee", [{"title": SENTINEL_TITLE}])])
    service, http_client = _service(_routes(read=board), **hide)
    async with http_client:
        results = [await service.get(1), (await service.delete(board_id=1, confirm=True)).result]

    for result in results:
        assert SENTINEL_TITLE not in json.dumps(_to_payload(result, elide_none=False))


# --- every reduction owner withholds the values of the filter it decided, on every board result ---------------------------


def _tuple_board(collection: str) -> dict[str, Any]:
    return _board([_link_filter(KEY_OF[collection], [{"href": f"/api/v3/{collection}/8", "title": "T"}])])


def _status_board() -> dict[str, Any]:
    return _board([_link_filter("status", [{"href": "/api/v3/statuses/1", "title": "New"}])])


def _owner_hidden(owner: tuple[str, str]) -> dict[str, Any]:
    return {"hidden_fields": {owner[0]: (owner[1],)}}


def _tuple_id(item: Any) -> str:
    return "/".join(item) if isinstance(item, tuple) else item


@pytest.mark.asyncio
@pytest.mark.parametrize(("collection", "owner"), TUPLES, ids=_tuple_id)
async def test_a_get_board_withholds_the_values_each_reduction_owner_decided(
    collection: str, owner: tuple[str, str]
) -> None:
    service, http_client = _service(_routes(read=_tuple_board(collection)), **_owner_hidden(owner))
    async with http_client:
        detail = await service.get(board_id=1)

    assert _values_of(detail) == {KEY_OF[collection]: "withheld"}


@pytest.mark.asyncio
@pytest.mark.parametrize(("collection", "owner"), TUPLES, ids=_tuple_id)
async def test_a_delete_withholds_the_values_each_reduction_owner_decided(
    collection: str, owner: tuple[str, str]
) -> None:
    service, http_client = _service(_routes(read=_tuple_board(collection)), **_owner_hidden(owner))
    async with http_client:
        result = await service.delete(board_id=1, confirm=True)

    assert _values_of(result.result) == {KEY_OF[collection]: "withheld"}


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["create", "update"])
@pytest.mark.parametrize(("collection", "owner"), TUPLES, ids=_tuple_id)
async def test_a_confirmed_write_withholds_the_values_each_reduction_owner_decided_in_its_commit(
    action: str, collection: str, owner: tuple[str, str]
) -> None:
    service, http_client = _service(
        _routes(read=_status_board(), commit=_tuple_board(collection)), **_owner_hidden(owner)
    )
    async with http_client:
        if action == "create" and owner == ("work_package", "project"):
            # a board is created inside a project, which the stored selection names: that write is refused outright
            with pytest.raises(InvalidInputError, match="work package field 'project' is hidden"):
                await service.create(name="Board", project="demo", confirm=True)
            return
        if action == "create":
            result = await service.create(name="Board", project="demo", confirm=True)
        else:
            result = await service.update(board_id=1, name="Renamed", confirm=True)

    assert _values_of(result.result) == {KEY_OF[collection]: "withheld"}
