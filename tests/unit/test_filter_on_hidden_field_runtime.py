"""Every tool that filters or looks up by a hidden field refuses before it sends a request.

For each (tool, parameter, field) of the filter table the field is hidden alone and the tool is called through the
tool function with the parameter set (and, where the tool has an optional `project`, once with and once without it;
a write tool once as a preview and once confirmed, because most previews make no request and would pass a refusal
that came too late). The call must raise the exact refusal and the fake server must have seen no request at all. The
same call without the hide setting must complete and reach the server (a write confirmed), so a tool that is refused
for another reason (a read group that is off, a validation error, a missing fake) cannot pass.
"""

from __future__ import annotations

import dataclasses
import inspect
import json
import re
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from _client_test_helpers import _base_settings, serving_projects
from _read_tool_harness import FOREIGN, OVERRIDES, READABLE, arguments, item, sentinel_serve
from _tools_test_helpers import FakeContext
from test_filter_policy import ALSO, EXPECTED, LOGIN_ROWS, value_of

from openproject_ce_mcp import tools  # noqa: F401 -- importing the tools registers them in _TOOL_FUNCTIONS
from openproject_ce_mcp.client import OpenProjectClient
from openproject_ce_mcp.config import HIDE_FIELD_ENV_BY_ENTITY, TOOL_GROUPS
from openproject_ce_mcp.tool_errors import ToolInputError
from openproject_ce_mcp.tools_meetings import _VALID_OCCURRENCE_FILTERS
from openproject_ce_mcp.tools_runtime import _TOOL_FUNCTIONS

# Arguments a tool needs besides the required ones the harness fills in and the parameter under test.
EXTRA: dict[str, dict[str, Any]] = {
    "get_category": {"category_id": 5},
    "list_user_non_working_times": {"user_ref": "7"},
    "create_user_working_hours": {"valid_from": "2030-01-01", "monday_hours": 8.0},
    "update_user_working_hours": {"monday_hours": 8.0},
    "create_user_non_working_time": {"start_date": "2030-01-01", "end_date": "2030-01-02"},
    "update_user_non_working_time": {"start_date": "2030-01-01"},
}
# The tools whose generic call the fake cannot serve, with the reason; the number is bounded.
CANNOT_CALL: dict[str, str] = {}


def _serve_in_the_readable_project(request: httpx.Request) -> httpx.Response:
    """The generic fake files a category under a project outside the read scope; the category of the project in
    the call has to sit in the project it is asked for, or the tool answers not found before it filters."""
    if request.url.path == "/api/v3/categories/5":
        return httpx.Response(200, json=item("Category", 5, READABLE, "readable"), request=request)
    return sentinel_serve(request)


Handler = Callable[[httpx.Request], httpx.Response | None]

_SCHEDULE = re.compile(r"/api/v3/users/([^/]+)/(working_hours|non_working_times)(?:/(\d+))?")


def _schedule_record(kind: str, record_id: int, user: str) -> dict[str, Any]:
    base: dict[str, Any] = {"id": record_id, "_links": {"user": {"href": f"/api/v3/users/{user}", "title": "Jane"}}}
    if kind == "non_working_times":
        return base | {"startDate": "2030-01-01", "endDate": "2030-01-02"}
    return base | {"validFrom": "2030-01-01", "mondayHours": 8, "availabilityFactor": 100}


def _serve_user_and_schedule(request: httpx.Request) -> httpx.Response | None:
    """The user a typed login names, and the schedule records of a user: the generic fake answers a collection to a
    path that does not end in a number, which a lookup by login and a create cannot parse."""
    if request.url.path == "/api/v3/users/jdoe" and request.method == "GET":
        return httpx.Response(200, json=item("User", 7, READABLE, "readable"), request=request)
    match = _SCHEDULE.fullmatch(request.url.path)
    if match is None:
        return None
    user, kind, number = match.groups()
    record = _schedule_record(kind, int(number or 9), "7" if user in ("jdoe", "me") else user)
    if request.method == "POST":
        return httpx.Response(201, json=record | json.loads(request.content), request=request)
    if request.method == "PATCH":
        return httpx.Response(200, json=record | json.loads(request.content), request=request)
    if request.method == "DELETE":
        return httpx.Response(204, request=request)
    if number:
        return httpx.Response(200, json=record, request=request)
    return httpx.Response(200, json={"_embedded": {"elements": [record]}, "total": 1}, request=request)


# The tools whose requests the generic fake cannot answer for the value `value_of` gives them.
TOOL_HANDLER: dict[str, Handler] = {tool: _serve_user_and_schedule for tool, _ in LOGIN_ROWS}


MAX_CANNOT_CALL = 3


def _settings(hidden: dict[str, tuple[str, ...]] | None = None, read_projects: tuple[str, ...] = ("*",)):
    enabled = {group.read_attr: True for group in TOOL_GROUPS}
    settings = _base_settings(
        read_projects=read_projects, write_projects=(), enable_user_schedule_write=True, **enabled
    )
    return dataclasses.replace(settings, hidden_fields=hidden or {})


async def _call(
    tool: str,
    parameter: str,
    hidden: dict[str, tuple[str, ...]] | None,
    *,
    with_project: bool,
    supply: bool = True,
    value: Any = None,
    handler: Handler | None = None,
    confirm: bool | None = None,
    read_projects: tuple[str, ...] = ("*",),
    startup: list[str] | None = None,
) -> tuple[Exception | None, int]:
    """The exception the call raised (or None) and the number of requests the server saw after start-up. A `value`
    replaces the one of `value_of`, and a `handler` (else the one of the tool) answers the requests it knows before the
    generic fake does. A `confirm` is passed to a write tool. The paths of the start-up requests are appended to
    `startup` when it is given."""
    function = _TOOL_FUNCTIONS[tool]
    seen: list[str] = []

    def serve(request: httpx.Request) -> httpx.Response:
        answered = (handler or TOOL_HANDLER.get(tool, lambda _: None))(request)
        return answered if answered is not None else _serve_in_the_readable_project(request)

    answer = serving_projects(serve, [(READABLE, "demo", "Demo"), (FOREIGN, "foreign", "Foreign")])

    def record_then_answer(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return answer(request)

    client = OpenProjectClient(_settings(hidden, read_projects), transport=httpx.MockTransport(record_then_answer))
    await client.initialize()
    if startup is not None:
        startup.extend(seen)
    seen.clear()
    given = {**arguments(function), **OVERRIDES.get(tool, {}), **EXTRA.get(tool, {})}
    if supply:
        given[parameter] = value_of(tool, parameter) if value is None else value
    if confirm is not None:
        given["confirm"] = confirm
    if with_project and "project" in inspect.signature(function).parameters:
        given["project"] = "demo"
    try:
        await function(FakeContext(client), **given)
    except Exception as error:  # noqa: BLE001 -- the refusal is what the test looks for
        return error, len(seen)
    finally:
        await client.aclose()
    return None, len(seen)


def _owners(tool: str, parameter: str) -> list[tuple[str, str]]:
    entity, fields, _ = EXPECTED[(tool, parameter)]
    return [(entity, field) for field in fields] + list(ALSO.get((tool, parameter), ()))


def _confirmations(tool: str) -> tuple[bool | None, ...]:
    return (False, True) if "confirm" in inspect.signature(_TOOL_FUNCTIONS[tool]).parameters else (None,)


CASES = [
    (tool, parameter, entity, field, with_project, confirm)
    for (tool, parameter) in sorted(EXPECTED)
    for entity, field in _owners(tool, parameter)
    for with_project in (
        (False, True) if "project" in inspect.signature(_TOOL_FUNCTIONS[tool]).parameters else (False,)
    )
    for confirm in _confirmations(tool)
]


def _refusal_text(entity: str, field: str, parameter: str) -> str:
    return (
        f"[VALIDATION_FAILED] OpenProject {entity.replace('_', ' ')} field '{field}' is hidden by "
        f"{HIDE_FIELD_ENV_BY_ENTITY[entity]} and cannot be used to filter ('{parameter}')."
    )


def test_every_table_row_is_a_registered_tool_with_that_parameter() -> None:
    for tool, parameter in EXPECTED:
        assert tool in _TOOL_FUNCTIONS, f"{tool} is not registered: a row of a tool that does not exist"
        assert parameter in inspect.signature(_TOOL_FUNCTIONS[tool]).parameters, (tool, parameter)
    assert len(CANNOT_CALL) <= MAX_CANNOT_CALL


@pytest.mark.asyncio
@pytest.mark.parametrize(("tool", "parameter", "entity", "field", "with_project", "confirm"), CASES)
async def test_a_hidden_field_refuses_the_filter_before_any_request(
    tool: str, parameter: str, entity: str, field: str, with_project: bool, confirm: bool | None
) -> None:
    # A preview makes no request, so the visible baseline of a write is its confirmed call.
    baseline_error, baseline_requests = await _call(
        tool, parameter, None, with_project=with_project, confirm=None if confirm is None else True
    )
    refusal, requests = await _call(tool, parameter, {entity: (field,)}, with_project=with_project, confirm=confirm)

    assert baseline_error is None, f"the visible baseline did not complete: {baseline_error!r}"
    assert baseline_requests >= 1, "the visible baseline reached no server: the scan would pass without a request"
    assert isinstance(refusal, ToolInputError), repr(refusal)
    assert str(refusal) == _refusal_text(entity, field, parameter)
    assert requests == 0, f"{requests} request(s) went out before the refusal"


# The fixtures of these tools answer with a record in a project outside the one-project read scope below, so their
# visible baseline is refused for the scope, not for the filter.
OUTSIDE_THE_RESTRICTED_SCOPE = frozenset(
    {
        "list_recurring_meeting_occurrences",
        "list_time_entries",
        "list_work_package_attachments",
        "list_work_package_available_relation_candidates",
    }
)


@pytest.mark.asyncio
async def test_the_recorder_sees_the_project_index_read_of_a_restricted_read_scope() -> None:
    """Positive control: the requests of the tests below are counted at the transport, so a read of the project
    index must show up in that count; a recorder placed behind the helper that answers the index would miss it."""
    startup: list[str] = []
    tool, parameter = next(row for row in sorted(EXPECTED) if row[0] not in OUTSIDE_THE_RESTRICTED_SCOPE)
    await _call(tool, parameter, None, with_project=False, read_projects=("demo",), startup=startup)

    assert "/api/v3/projects" in startup


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool", "parameter", "entity", "field", "with_project", "confirm"),
    [case for case in CASES if case[0] not in OUTSIDE_THE_RESTRICTED_SCOPE],
)
async def test_a_hidden_field_refuses_the_filter_before_the_project_index_is_read_too(
    tool: str, parameter: str, entity: str, field: str, with_project: bool, confirm: bool | None
) -> None:
    """A read allowlist that names a project makes the client scan the project index at start-up and again when it
    is stale; the refusal must come before that read as well, so the requests are counted at the transport."""
    restricted = ("demo",)
    baseline_error, _ = await _call(
        tool, parameter, None, with_project=with_project, read_projects=restricted, confirm=confirm
    )
    refusal, requests = await _call(
        tool, parameter, {entity: (field,)}, with_project=with_project, read_projects=restricted, confirm=confirm
    )

    assert baseline_error is None, repr(baseline_error)
    assert isinstance(refusal, ToolInputError), repr(refusal)
    assert requests == 0, f"{requests} request(s) went out before the refusal"


@pytest.mark.asyncio
@pytest.mark.parametrize("value", sorted(_VALID_OCCURRENCE_FILTERS))
async def test_every_filter_of_the_occurrence_list_is_refused_by_every_owner(value: str) -> None:
    """`always` makes the row ignore the passed value, so the refusal must hold for each value the tool accepts, not
    only the default; a call guarded by one value would pass the two tests around this one."""
    tool, parameter = "list_recurring_meeting_occurrences", "filter"
    for entity, field in _owners(tool, parameter):
        baseline_error, baseline_requests = await _call(tool, parameter, None, with_project=False, value=value)
        refusal, requests = await _call(tool, parameter, {entity: (field,)}, with_project=False, value=value)

        assert baseline_error is None, repr(baseline_error)
        assert baseline_requests >= 1
        assert isinstance(refusal, ToolInputError), repr(refusal)
        assert str(refusal) == _refusal_text(entity, field, parameter)
        assert requests == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool", "parameter"), sorted((tool, parameter) for (tool, parameter), (_, _, always) in EXPECTED.items() if always)
)
async def test_a_parameter_whose_default_selects_is_refused_without_the_parameter(tool: str, parameter: str) -> None:
    for entity, field in _owners(tool, parameter):
        baseline_error, baseline_requests = await _call(tool, parameter, None, with_project=False, supply=False)
        refusal, requests = await _call(tool, parameter, {entity: (field,)}, with_project=False, supply=False)

        assert baseline_error is None, repr(baseline_error)
        assert baseline_requests >= 1
        assert isinstance(refusal, ToolInputError), repr(refusal)
        assert str(refusal) == _refusal_text(entity, field, parameter)
        assert requests == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(("tool", "parameter"), LOGIN_ROWS)
@pytest.mark.parametrize("typed", ["me", "7"])
async def test_me_and_an_id_complete_while_the_login_is_hidden(tool: str, parameter: str, typed: str) -> None:
    error, requests = await _call(
        tool, parameter, {"user": ("login",)}, with_project=False, value=typed, confirm=_confirmations(tool)[-1]
    )

    assert error is None, repr(error)
    assert requests >= 1


@pytest.mark.asyncio
@pytest.mark.parametrize(("tool", "parameter"), LOGIN_ROWS)
@pytest.mark.parametrize("field", ["name", "email"])
async def test_a_login_completes_while_only_another_field_of_the_user_is_hidden(
    tool: str, parameter: str, field: str
) -> None:
    error, requests = await _call(
        tool, parameter, {"user": (field,)}, with_project=False, confirm=_confirmations(tool)[-1]
    )

    assert error is None, repr(error)
    assert requests >= 1
