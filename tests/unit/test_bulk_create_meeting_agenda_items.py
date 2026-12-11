"""`bulk_create_meeting_agenda_items`: order, isolation, preview, send phase and select.

Two seams. The registered tool over the real HTTP adapters on a recording `httpx.MockTransport` shows what reaches
the wire and what the caller gets back; the service over fake ports shows the parts the wire cannot (cancellation,
the work package scope, a failure in a preparatory read).
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
from collections.abc import Callable

import httpx
import pytest
from _client_test_helpers import make_settings
from _tools_test_helpers import FakeContext
from test_app_meeting_agenda_item_service import (
    _agenda_summary,
    _FakeMeetingAgendaItemApi,
    _FakeMeetingApi,
    _resolve_work_package_record_ok,
    _service,
)

from openproject_ce_mcp.app.errors import OpenProjectServerError, PermissionDeniedError, TransportError
from openproject_ce_mcp.app.ports.meeting_agenda_item_api import MeetingAgendaItemRecord
from openproject_ce_mcp.client import OpenProjectClient
from openproject_ce_mcp.config import Settings
from openproject_ce_mcp.server import create_app

TOOL = "bulk_create_meeting_agenda_items"
SERVICE_LOGGER = "openproject_ce_mcp.app.services.meeting_agenda_item_service"


def _meeting() -> dict:
    return {
        "id": 12,
        "title": "Planning",
        "lockVersion": 0,
        "state": "open",
        "template": False,
        "_links": {"project": {"href": "/api/v3/projects/6", "title": "Demo"}},
        "_embedded": {"participants": []},
    }


def _item_response(body: dict, item_id: int, position: int) -> dict:
    section = (body.get("_links") or {}).get("section", {"href": "/api/v3/meeting_sections/4"})
    return {
        "id": item_id,
        "title": body["title"],
        "notes": None,
        "position": body.get("position", position),
        "durationInMinutes": None,
        "itemType": "simple",
        "lockVersion": 0,
        "_links": {"meeting": {"href": "/api/v3/meetings/12"}, "section": section},
        "_embedded": {"outcomes": []},
    }


def _rejection(message: str, *, status: int = 422) -> Callable[[httpx.Request], httpx.Response]:
    def answer(request: httpx.Request) -> httpx.Response:
        error = {
            "_type": "Error",
            "errorIdentifier": "urn:openproject-org:api:v3:errors:PropertyConstraintViolation",
            "message": message,
            "_embedded": {"details": {"attribute": "title"}},
        }
        return httpx.Response(status, json=error, request=request)

    return answer


class _Server:
    """Answers like OpenProject; `post` overrides the answer to the agenda item POST per title."""

    def __init__(self, post: dict[str, Callable[[httpx.Request], httpx.Response]] | None = None) -> None:
        self.log: list[tuple[str, str, dict | None]] = []
        self._post = post or {}
        self._stored = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.log.append((request.method, request.url.path, body))
        if (request.method, request.url.path) == ("GET", "/api/v3/meetings/12"):
            return httpx.Response(200, json=_meeting(), request=request)
        if (request.method, request.url.path) == ("POST", "/api/v3/meeting_agenda_items"):
            override = self._post.get(body["title"])
            if override is not None:
                return override(request)
            self._stored += 1
            return httpx.Response(201, json=_item_response(body, 100 + self._stored, self._stored), request=request)
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    def posts(self) -> list[dict]:
        return [body for method, path, body in self.log if (method, path) == ("POST", "/api/v3/meeting_agenda_items")]


def _failing(exc: Exception) -> Callable[[httpx.Request], httpx.Response]:
    def answer(request: httpx.Request) -> httpx.Response:
        raise exc

    return answer


def _tool_settings(**overrides: object) -> Settings:
    return dataclasses.replace(make_settings(), enable_meeting_write=True, enable_meeting_read=True, **overrides)


async def _call(server: _Server, settings: Settings | None = None, **kwargs):
    settings = settings or _tool_settings()
    client = OpenProjectClient(settings, transport=httpx.MockTransport(server))
    fn = {t.name: t for t in create_app(settings)._tool_manager.list_tools()}[TOOL].fn
    try:
        return json.loads(await fn(FakeContext(client), meeting_id=12, **kwargs))
    finally:
        await client.aclose()


THREE = [{"title": "Welcome", "position": 1}, {"title": "Status"}, {"title": "Close", "meeting_section_id": 9}]


# --- order, scope and the wire -----------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_items_are_sent_one_after_the_other_in_list_order_and_the_meeting_is_read_once() -> None:
    server = _Server()

    result = await _call(server, items=THREE, meeting_section_id=4, confirm=True)

    assert server.log == [
        ("GET", "/api/v3/meetings/12", None),
        (
            "POST",
            "/api/v3/meeting_agenda_items",
            {
                "title": "Welcome",
                "position": 1,
                "_links": {
                    "meeting": {"href": "/api/v3/meetings/12"},
                    "section": {"href": "/api/v3/meeting_sections/4"},
                },
            },
        ),
        (
            "POST",
            "/api/v3/meeting_agenda_items",
            {
                "title": "Status",
                "_links": {
                    "meeting": {"href": "/api/v3/meetings/12"},
                    "section": {"href": "/api/v3/meeting_sections/4"},
                },
            },
        ),
        (
            "POST",
            "/api/v3/meeting_agenda_items",
            {
                "title": "Close",
                "_links": {
                    "meeting": {"href": "/api/v3/meetings/12"},
                    "section": {"href": "/api/v3/meeting_sections/9"},
                },
            },
        ),
    ]
    assert [item["index"] for item in result["items"]] == [0, 1, 2]
    assert result["confirmed"] is True and result["succeeded"] == 3 and result["failed"] == 0
    assert result["message"] == "3 of 3 agenda items created successfully."


@pytest.mark.asyncio
async def test_without_a_section_an_item_carries_no_section_link() -> None:
    server = _Server()

    await _call(server, items=[{"title": "Only"}], confirm=True)

    assert server.posts() == [{"title": "Only", "_links": {"meeting": {"href": "/api/v3/meetings/12"}}}]


@pytest.mark.asyncio
async def test_each_item_reports_the_position_it_was_stored_at() -> None:
    result = await _call(_Server(), items=THREE, confirm=True, select=["agenda_item_id", "position"])

    assert [item["result"]["position"] for item in result["items"]] == [1, 2, 3]


@pytest.mark.asyncio
async def test_a_rejected_item_is_skipped_and_the_rest_go_on() -> None:
    server = _Server(post={"Status": _rejection("Title is too long.")})

    result = await _call(server, items=THREE, confirm=True)

    assert [item["success"] for item in result["items"]] == [True, False, True]
    assert "Title is too long." in result["items"][1]["error"]
    assert "result" not in result["items"][1]
    assert [body["title"] for body in server.posts()] == ["Welcome", "Status", "Close"]
    assert result["confirmed"] is False and result["succeeded"] == 2 and result["failed"] == 1
    assert result["message"] == "2 created, 1 failed."


# --- preview -----------------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_preview_sends_nothing_and_says_it_only_prepared_the_items() -> None:
    server = _Server()

    result = await _call(server, items=THREE[:2])

    assert server.log == [("GET", "/api/v3/meetings/12", None)]
    assert result["requires_confirmation"] is True and result["confirmed"] is False
    assert result["message"] == (
        "Prepared 2 of 2 agenda items. OpenProject checks each item when you confirm. "
        "Call again with confirm=true to create them."
    )
    for item in result["items"]:
        assert item["result"]["state"] == "preview"
        assert "OpenProject checks it when you confirm" in item["result"]["message"]
        assert "position" not in item["result"]


@pytest.mark.asyncio
async def test_a_preview_names_the_position_it_would_send() -> None:
    result = await _call(_Server(), items=[{"title": "Welcome", "position": 3}])

    assert result["items"][0]["result"]["payload"]["position"] == 3


# --- input validation, before any request ------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"items": []}, "items must not be empty"),
        (
            {"items": [{"title": "A"}, {"title": "B", "colour": "red"}]},
            r"items\[1\] has unsupported field\(s\): colour",
        ),
        ({"items": [{"title": "A", "position": 0}]}, r"items\[0\]\.position"),
        ({"items": [{"title": "A"}, {"title": "B", "position": True}]}, r"items\[1\]\.position"),
        ({"items": [{"title": "A", "meeting_section_id": 0}]}, r"items\[0\]\.meeting_section_id"),
        ({"items": [{"title": ""}]}, r"items\[0\]\.title"),
        ({"items": [{"position": 1}]}, r"items\[0\]\.title"),
        ({"items": [{"title": "A"}, {"title": "x" * 256}]}, r"items\[1\]\.title"),
        ({"items": [{"title": "A", "notes": "x" * 50_001}]}, r"items\[0\]\.notes"),
        ({"items": [{"title": "A", "work_package_id": 0}]}, r"items\[0\]\.work_package_id"),
        ({"items": [{"title": "A"}], "meeting_section_id": 0}, "meeting_section_id"),
        ({"items": [{"title": "A"}], "select": ["nonsense"]}, "nonsense"),
    ],
)
async def test_invalid_input_is_refused_before_any_request(kwargs: dict, message: str) -> None:
    server = _Server()

    with pytest.raises(ValueError, match=message):
        await _call(server, confirm=True, **kwargs)

    assert server.log == []


# --- the send phase of a transport failure -----------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "stored"),
    [
        (httpx.ReadTimeout("read timed out"), "unknown"),
        (httpx.ReadError("connection reset"), "unknown"),
        (httpx.RemoteProtocolError("server disconnected"), "unknown"),
        (httpx.ConnectError("refused"), "not stored"),
        (httpx.ConnectTimeout("connect timed out"), "not stored"),
    ],
)
async def test_a_transport_failure_of_the_post_says_whether_the_item_can_be_stored(
    failure: Exception, stored: str
) -> None:
    server = _Server(post={"Status": _failing(failure)})

    result = await _call(server, items=THREE, confirm=True, meeting_section_id=4)

    error = result["items"][1]["error"]
    if stored == "unknown":
        assert error.endswith("The outcome is unknown: the item may be stored. List the agenda before retrying.")
    else:
        assert error.endswith("The item was not stored.")
    assert [item["success"] for item in result["items"]] == [True, False, True]
    assert [item["index"] for item in result["items"]] == [0, 1, 2]


@pytest.mark.asyncio
async def test_a_server_error_of_the_post_is_not_a_transport_failure_and_adds_no_storage_claim() -> None:
    server = _Server(post={"Status": _rejection("Title is too long.")})

    result = await _call(server, items=THREE, confirm=True)

    assert result["items"][1]["error"].endswith("Title is too long.")
    assert "stored" not in result["items"][1]["error"]


def _duration_conflict(request: httpx.Request) -> httpx.Response:
    errors = [
        {
            "_type": "Error",
            "errorIdentifier": "urn:openproject-org:api:v3:errors:PropertyConstraintViolation",
            "message": "ZQSECRET is invalid",
            "_embedded": {"details": {"attribute": "durationInMinutes"}},
        },
        {
            "_type": "Error",
            "errorIdentifier": "urn:openproject-org:api:v3:errors:UpdateConflict",
            "message": "ZQVISIBLE the agenda changed meanwhile",
        },
    ]
    body = {
        "_type": "Error",
        "errorIdentifier": "urn:openproject-org:api:v3:errors:MultipleErrors",
        "message": "Multiple field constraints have been violated.",
        "_embedded": {"errors": errors},
    }
    return httpx.Response(422, json=body, request=request)


@pytest.mark.asyncio
async def test_a_hidden_value_of_a_server_error_stays_out_of_the_row_and_the_visible_reason_stays() -> None:
    settings = _tool_settings(hidden_fields={"meeting_agenda_item": ("duration_in_minutes",)})

    result = await _call(_Server(post={"Status": _duration_conflict}), settings, items=THREE, confirm=True)

    error = result["items"][1]["error"]
    assert "ZQVISIBLE" in error
    assert "ZQSECRET" not in error


@pytest.mark.asyncio
async def test_a_server_error_of_a_visible_field_shows_under_the_hide_of_another_field() -> None:
    settings = _tool_settings(hidden_fields={"meeting_agenda_item": ("notes",)})

    result = await _call(_Server(post={"Status": _duration_conflict}), settings, items=THREE, confirm=True)

    error = result["items"][1]["error"]
    assert "ZQVISIBLE" in error
    assert "ZQSECRET" in error


# --- select and the payload --------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_select_trims_each_write_result_and_keeps_a_null_result_of_a_failed_item() -> None:
    server = _Server(post={"Status": _rejection("Title is too long.")})

    result = await _call(server, items=THREE, confirm=True, select=["agenda_item_id", "position", "ready", "error"])

    first, failed, _ = result["items"]
    assert set(first) == {"index", "success", "result"}
    assert set(first["result"]) == {"agenda_item_id", "position", "ready"}
    assert set(failed) == {"index", "success", "error", "result"}
    assert failed["result"] is None


@pytest.mark.asyncio
async def test_a_selected_position_is_null_on_a_preview() -> None:
    result = await _call(_Server(), items=THREE[:1], select=["position", "agenda_item_id"])

    assert result["items"][0]["result"] == {"position": None, "agenda_item_id": None}


@pytest.mark.asyncio
async def test_a_select_of_wrapper_fields_only_returns_the_whole_write_result() -> None:
    selected = await _call(_Server(), items=THREE[:1], confirm=True, select=["index", "success"])
    everything = await _call(_Server(), items=THREE[:1], confirm=True)

    assert selected["items"][0]["result"] == everything["items"][0]["result"]


@pytest.mark.asyncio
async def test_a_confirmed_write_never_returns_its_payload_even_when_selected() -> None:
    result = await _call(_Server(), items=THREE[:1], confirm=True, select=["payload", "agenda_item_id"])

    assert result["items"][0]["result"] == {"agenda_item_id": 101}


@pytest.mark.asyncio
async def test_a_preview_returns_its_payload_when_selected() -> None:
    result = await _call(_Server(), items=THREE[:1], select=["payload"])

    assert result["items"][0]["result"]["payload"]["title"] == "Welcome"


@pytest.mark.asyncio
async def test_a_hidden_position_is_left_out_of_a_selected_result() -> None:
    settings = _tool_settings(hidden_fields={"meeting_agenda_item": ("position",)})

    result = await _call(_Server(), settings, items=[{"title": "Only"}], confirm=True, select=["position", "ready"])

    assert result["items"][0]["result"] == {"ready": True}


# --- the service over fake ports ---------------------------------------------------------------------------------


class _ApiThatOverlaps(_FakeMeetingAgendaItemApi):
    def __init__(self) -> None:
        super().__init__()
        self.in_flight = 0
        self.most_in_flight = 0

    async def create(self, payload: dict) -> MeetingAgendaItemRecord:
        self.in_flight += 1
        self.most_in_flight = max(self.most_in_flight, self.in_flight)
        await asyncio.sleep(0)
        self.in_flight -= 1
        return await super().create(payload)


@pytest.mark.asyncio
async def test_the_items_are_never_in_flight_together() -> None:
    api = _ApiThatOverlaps()

    await _service(api=api).bulk_create(meeting_id=12, items=[{"title": f"Item {n}"} for n in range(4)], confirm=True)

    assert [call["title"] for call in api.create_calls] == [f"Item {n}" for n in range(4)]
    assert api.most_in_flight == 1


@pytest.mark.asyncio
async def test_the_meeting_is_checked_once_for_the_whole_call() -> None:
    meeting_api = _FakeMeetingApi()

    await _service(meeting_api=meeting_api).bulk_create(
        meeting_id=12, items=[{"title": "A"}, {"title": "B"}, {"title": "C"}], confirm=True
    )

    assert meeting_api.get_calls == [12]


@pytest.mark.asyncio
@pytest.mark.parametrize("confirm", [False, True])
async def test_a_meeting_outside_the_write_projects_refuses_the_whole_call_before_any_item(confirm: bool) -> None:
    api = _FakeMeetingAgendaItemApi()
    settings = dataclasses.replace(make_settings(), write_projects=("other-project",))

    with pytest.raises(PermissionDeniedError):
        await _service(api=api, settings=settings).bulk_create(
            meeting_id=12, items=[{"title": "A"}, {"title": "B"}], confirm=confirm
        )

    assert api.create_calls == []


@pytest.mark.asyncio
async def test_a_work_package_outside_the_write_projects_fails_its_item_alone() -> None:
    api = _FakeMeetingAgendaItemApi()
    resolved_for_write: list[tuple[object, bool]] = []

    async def resolve(ref, *, write: bool = False):
        resolved_for_write.append((ref, write))
        if ref == 5:
            raise PermissionDeniedError("Work package 5 is outside the write projects.")
        return await _resolve_work_package_record_ok(ref, write=write)

    result = await _service(api=api, resolve_work_package_record=resolve).bulk_create(
        meeting_id=12,
        items=[{"title": "A", "work_package_id": 7}, {"title": "B", "work_package_id": 5}, {"title": "C"}],
        confirm=True,
    )

    assert [row.success for row in result.items] == [True, False, True]
    assert result.items[1].error == "Work package 5 is outside the write projects."
    assert [call["title"] for call in api.create_calls] == ["A", "C"]
    assert resolved_for_write == [(7, True), (5, True)]


@pytest.mark.asyncio
async def test_a_hidden_position_field_fails_only_the_items_that_set_it() -> None:
    settings = dataclasses.replace(make_settings(), hidden_fields={"meeting_agenda_item": ("position",)})
    api = _FakeMeetingAgendaItemApi()

    result = await _service(api=api, settings=settings).bulk_create(
        meeting_id=12, items=[{"title": "A", "position": 2}, {"title": "B"}], confirm=True
    )

    assert [row.success for row in result.items] == [False, True]
    assert "position" in (result.items[0].error or "")
    assert [call["title"] for call in api.create_calls] == ["B"]


@pytest.mark.asyncio
async def test_an_item_section_overrides_the_default_and_the_default_fills_the_rest() -> None:
    api = _FakeMeetingAgendaItemApi()

    await _service(api=api).bulk_create(
        meeting_id=12,
        items=[{"title": "A"}, {"title": "B", "meeting_section_id": 9}],
        meeting_section_id=4,
        confirm=True,
    )

    sections = [call["_links"]["section"]["href"] for call in api.create_calls]
    assert sections == ["/api/v3/meeting_sections/4", "/api/v3/meeting_sections/9"]


@pytest.mark.asyncio
async def test_an_unexpected_exception_fails_its_item_with_a_generic_text_and_the_loop_goes_on() -> None:
    class _Api(_FakeMeetingAgendaItemApi):
        async def create(self, payload: dict) -> MeetingAgendaItemRecord:
            if payload["title"] == "B":
                raise RuntimeError("internal detail that must not reach the caller")
            return await super().create(payload)

    result = await _service(api=_Api()).bulk_create(
        meeting_id=12, items=[{"title": "A"}, {"title": "B"}, {"title": "C"}], confirm=True
    )

    assert [row.success for row in result.items] == [True, False, True]
    assert result.items[1].error == "Internal error creating this item."


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [OpenProjectServerError("OpenProject answered 500."), PermissionDeniedError("no")])
async def test_an_error_of_the_service_family_shows_its_own_text(failure: Exception) -> None:
    class _Api(_FakeMeetingAgendaItemApi):
        async def create(self, payload: dict) -> MeetingAgendaItemRecord:
            raise failure

    result = await _service(api=_Api()).bulk_create(meeting_id=12, items=[{"title": "A"}], confirm=True)

    assert result.items[0].error == str(failure)


@pytest.mark.asyncio
async def test_a_transport_failure_in_a_preparatory_read_says_the_item_was_not_stored() -> None:
    async def resolve(ref, *, write: bool = False):
        raise TransportError("Could not reach OpenProject.")

    api = _FakeMeetingAgendaItemApi()
    result = await _service(api=api, resolve_work_package_record=resolve).bulk_create(
        meeting_id=12, items=[{"title": "A", "work_package_id": 7}], confirm=True
    )

    assert result.items[0].error == "Could not reach OpenProject. The item was not stored."
    assert api.create_calls == []


@pytest.mark.asyncio
async def test_a_transport_failure_that_left_before_the_first_byte_says_not_stored_and_a_later_one_unknown() -> None:
    class _Api(_FakeMeetingAgendaItemApi):
        async def create(self, payload: dict) -> MeetingAgendaItemRecord:
            raise TransportError("Could not reach OpenProject.", request_sent=payload["title"] == "B")

    result = await _service(api=_Api()).bulk_create(meeting_id=12, items=[{"title": "A"}, {"title": "B"}], confirm=True)

    assert result.items[0].error == "Could not reach OpenProject. The item was not stored."
    assert result.items[1].error == (
        "Could not reach OpenProject. The outcome is unknown: the item may be stored. List the agenda before retrying."
    )


@pytest.mark.asyncio
async def test_a_cancelled_call_logs_what_finished_and_reraises(caplog) -> None:
    class _Api(_FakeMeetingAgendaItemApi):
        async def create(self, payload: dict) -> MeetingAgendaItemRecord:
            if payload["title"] == "B":
                raise asyncio.CancelledError
            return await super().create(payload)

    caplog.set_level(logging.WARNING, logger=SERVICE_LOGGER)
    with pytest.raises(asyncio.CancelledError):
        await _service(api=_Api()).bulk_create(
            meeting_id=12, items=[{"title": "A"}, {"title": "B"}, {"title": "C"}], confirm=True
        )

    message = next(r.message for r in caplog.records if "bulk_create_meeting_agenda_items cancelled" in r.message)
    assert "1/3 item(s) completed before cancellation (indices 0-0)" in message
    assert "item at index 1 has an unknown outcome" in message
    assert "1 item(s) were not yet attempted" in message


@pytest.mark.asyncio
async def test_the_reported_position_is_the_one_of_the_item_own_response() -> None:
    class _Api(_FakeMeetingAgendaItemApi):
        async def create(self, payload: dict) -> MeetingAgendaItemRecord:
            stored = 41 if "position" in payload else 7
            return MeetingAgendaItemRecord(summary=_agenda_summary(stored, position=stored))

    result = await _service(api=_Api()).bulk_create(
        meeting_id=12, items=[{"title": "A"}, {"title": "B", "position": 1}], confirm=True
    )

    assert [row.result.position for row in result.items if row.result] == [7, 41]


# --- a preview that finds an item it cannot prepare, and the wire of a section ---------------------------------------


@pytest.mark.asyncio
async def test_a_preview_with_an_item_that_cannot_be_prepared_asks_for_no_confirmation() -> None:
    async def resolve(ref, *, write: bool = False):
        raise PermissionDeniedError("Work package 5 is outside the write projects.")

    result = await _service(resolve_work_package_record=resolve).bulk_create(
        meeting_id=12, items=[{"title": "A"}, {"title": "B", "work_package_id": 5}], confirm=False
    )

    assert [row.success for row in result.items] == [True, False]
    assert (result.confirmed, result.requires_confirmation) == (False, False)
    assert result.message == "1 prepared, 1 could not be prepared."


@pytest.mark.asyncio
async def test_a_transport_failure_while_preparing_a_previewed_item_says_it_was_not_stored() -> None:
    async def resolve(ref, *, write: bool = False):
        raise TransportError("Could not reach OpenProject.")

    result = await _service(resolve_work_package_record=resolve).bulk_create(
        meeting_id=12, items=[{"title": "A", "work_package_id": 7}], confirm=False
    )

    assert result.items[0].error == "Could not reach OpenProject. The item was not stored."


@pytest.mark.asyncio
async def test_a_section_is_passed_on_without_a_lookup_so_the_server_decides_which_sections_belong() -> None:
    server = _Server()

    result = await _call(server, items=[{"title": "Backlog item", "meeting_section_id": 77}], confirm=True)

    assert result["items"][0]["success"] is True
    assert [(method, path) for method, path, _ in server.log] == [
        ("GET", "/api/v3/meetings/12"),
        ("POST", "/api/v3/meeting_agenda_items"),
    ]
    assert server.posts()[0]["_links"]["section"] == {"href": "/api/v3/meeting_sections/77"}
