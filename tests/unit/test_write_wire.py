"""The wire test of the write tools: where every parameter of every write tool lands on the request, compared with
the hand-written rows of `_wire_cases_*.py`, tied to the declaration (`WRITE_KEYS`) and to the guard calls the run
records. The rows are independent of `WRITE_KEYS`: a swapped owner, a missing key or a deleted preflight fails from
outside the declaration."""

from __future__ import annotations

import dataclasses
import inspect
import json
import re
from pathlib import Path

import httpx
import pytest
from _client_test_helpers import make_settings
from _wire_branches import WIRE_BRANCHES
from _wire_cases import WIRE_CASES
from _wire_not_written import NOT_WRITTEN
from _wire_sequences import WRITE_SEQUENCES
from _wire_trace import (
    GuardCall,
    Landing,
    Req,
    Run,
    SequenceChanged,
    _spied,
    body_leaf_keys,
    declared_form,
    is_optional,
    landings,
    record_request,
    resolve,
    run_case,
)
from _wire_types import ANY, Lands, WireCase

import openproject_ce_mcp.tools  # noqa: F401
from openproject_ce_mcp.app.policies import hidden_fields
from openproject_ce_mcp.app.policies.write_key_types import GUARDED_SOURCES, Send
from openproject_ce_mcp.app.policies.write_keys import WRITE_KEYS
from openproject_ce_mcp.tool_errors import ToolInputError
from openproject_ce_mcp.tools_runtime import _TOOL_FUNCTIONS

# Tools whose every guarded landing is preceded by a guard call of the declaration in the run. A tool joins this list
# in the commit that migrates its service and must then satisfy the check; a tool not in the list must still fail it,
# so the list cannot go stale.
MIGRATED_TOOLS: frozenset[str] = frozenset(
    {
        "create_meeting_agenda_item",
        "update_meeting_agenda_item",
        "bulk_create_meeting_agenda_items",
        "create_meeting_outcome",
        "update_meeting_outcome",
        "create_meeting_section",
        "update_meeting_section",
        "create_meeting",
        "update_meeting",
        "create_recurring_meeting",
        "update_recurring_meeting",
        "init_recurring_meeting_occurrence",
        "cancel_recurring_meeting_occurrence",
        "create_work_package",
        "create_subtask",
        "update_work_package",
        "bulk_create_work_packages",
        "bulk_update_work_packages",
        "add_work_package_comment",
        "update_work_package_comment",
        "create_project",
        "update_project",
        "copy_project",
        "set_project_favorite",
        "set_query_starred",
        "end_recurring_meeting",
        "create_time_entry",
        "create_time_entry_until",
        "update_time_entry",
        "update_time_entry_until",
        "create_work_package_relation",
        "update_relation",
        "create_membership",
        "update_membership",
        "create_user",
        "update_user",
        "set_user_locked",
        "create_group",
        "update_group",
        "create_storage",
        "update_storage",
        "update_my_preferences",
        "mark_notifications_read",
        "mark_notifications_unread",
        "create_user_non_working_time",
        "update_user_non_working_time",
        "create_user_working_hours",
        "update_user_working_hours",
        "create_board",
        "update_board",
        "create_grid",
        "update_grid",
        "create_work_package_reminder",
        "update_reminder",
        "create_news",
        "update_news",
        "update_document",
        "create_version",
        "update_version",
        "set_work_package_watcher",
        "toggle_activity_emoji_reaction",
        "create_work_package_attachment",
        "create_container_attachment",
        "create_work_package_wiki_link",
    }
)

# Parameters that are no input of a write: the confirmation, the field selection and the display-id expectations.
EXCLUDED_PARAMETERS = frozenset({"ctx", "confirm", "select"})


def _case_id(case: WireCase) -> str:
    return f"{case.tool}:{case.branch}"


def _param_pairs() -> list[tuple[WireCase, str]]:
    return [(case, name) for case in WIRE_CASES for name in case.params]


def _expected(rows: tuple[Lands, ...]) -> set[tuple[str, str, int, str, str]]:
    return {(row.method, row.route, row.instance, *declared_form(row.key)) for row in rows}


def _key(landing: Landing) -> tuple[str, str, int, str, str]:
    return (landing.method, landing.route, landing.instance, landing.kind, landing.name)


async def _observed(case: WireCase, name: str, tmp_path: Path) -> tuple[set[Landing], set[Landing], Run, Run]:
    """The landings of A against the others (indices of run A), the landings of B against the others (indices of run
    B); the others are the other value and, for an optional parameter, the run without it."""
    param = case.params[name]
    values = frozenset(str(v) for v in (param.a, param.b) if not callable(v))
    run_a = await run_case(case, {name: param.a}, tmp_path=tmp_path)
    run_b = await run_case(case, {name: param.b}, tmp_path=tmp_path)
    found_a = landings(run_a, run_b, values)
    found_b = landings(run_b, run_a, values)
    if is_optional(case.tool, name) and name not in case.present:
        absent = await run_case(case, absent=(name,), tmp_path=tmp_path)
        found_a |= landings(run_a, absent, values)
        found_b |= landings(run_b, absent, values)
    return found_a, found_b, run_a, run_b


@pytest.mark.asyncio
@pytest.mark.parametrize(("case", "name"), _param_pairs(), ids=lambda v: v if isinstance(v, str) else _case_id(v))
async def test_a_parameter_lands_where_its_rows_say(case: WireCase, name: str, tmp_path: Path) -> None:
    try:
        found, _, _, _ = await _observed(case, name, tmp_path)
    except SequenceChanged as error:
        pytest.fail(f"{case.tool}:{name} changes the write requests, give each shape its own branch: {error}")
    expected = _expected(case.lands.get(name, ()))
    assert {_key(landing) for landing in found} == expected, f"{case.tool}:{case.branch}:{name}"


@pytest.mark.asyncio
@pytest.mark.parametrize("case", [c for c in WIRE_CASES if c.refused], ids=_case_id)
async def test_a_refused_input_sends_no_write(case: WireCase, tmp_path: Path) -> None:
    for name, (value, message) in case.refused.items():
        assert name not in case.params, (case.tool, name)
        with pytest.raises(ToolInputError, match=message) as caught:
            await run_case(case, {name: value}, tmp_path=tmp_path)
        run = caught.value.wire_run  # type: ignore[attr-defined]
        assert not run.sent, (case.tool, name, run.sent)


@pytest.mark.parametrize("case", WIRE_CASES, ids=_case_id)
def test_the_parameters_of_a_case_are_classified(case: WireCase) -> None:
    named = [set(case.params), set(case.refused), set(case.selects)]
    assert sum(len(group) for group in named) == len(set().union(*named)), (case.tool, "a parameter has two classes")
    assert set(case.lands) <= set(case.params), case.tool
    assert not set(case.lands) & set(case.no_landing), case.tool
    assert set(case.no_landing) <= set(case.params), (case.tool, "a read-only input is probed, so it has values")
    assert set(case.present) <= set(case.params), case.tool
    for name in case.selects:
        assert name in case.kwargs, (case.tool, name, "a selector is fixed in the kwargs of its branch")
        assert len([c for c in WIRE_CASES if c.tool == case.tool]) > 1, (case.tool, name, "a selector needs branches")


def _declared_sends(entity: str, key: str) -> set[str]:
    declaration = WRITE_KEYS.get(entity, {}).get(key)
    if declaration is None:
        return set()
    return {value for send in declaration.sends for value in (send.source, send.public)}


def _resolved_send(entity: str, key: str, send: str | None) -> Send | None:
    """The send a guard call names, resolved as the guard resolves it."""
    sends = WRITE_KEYS[entity][key].sends
    if send is None:
        return sends[0] if len(sends) == 1 else None
    by_source = [candidate for candidate in sends if candidate.source == send]
    by_public = [candidate for candidate in sends if candidate.public == send]
    matches = by_source if len(by_source) == 1 else by_public if not by_source else []
    return matches[0] if len(matches) == 1 else None


def _row_send(entity: str, key: str, source: str, public: str) -> Send:
    """The declared send a row stands for: its source, and its public name where the key declares several sends of
    that source."""
    candidates = [s for s in WRITE_KEYS[entity][key].sends if s.source == source and (not public or s.public == public)]
    assert len(candidates) == 1, (entity, key, source, public, "name the public send where the source is shared")
    return candidates[0]


def _is_target_slot(route: str) -> bool:
    """The last changing segment of the route is the record's own id: the final segment or the one before a single
    action segment (`/form`, `/lock`), never an enclosing resource with a sub-resource path behind it."""
    segments = route.split("/")
    positions = [index for index, segment in enumerate(segments) if segment == "{}"]
    return bool(positions) and positions[-1] >= len(segments) - 2


def _all_rows(case: WireCase) -> list[Lands]:
    return [row for rows in case.lands.values() for row in rows]


_TARGET_TOOL_PREFIXES = ("update_", "delete_", "bulk_update_")
_TARGET_TOOLS = frozenset({"set_user_locked", "set_project_favorite", "set_query_starred", "end_recurring_meeting"})
_TARGET_POST_ACTIONS = frozenset({("mark_notifications_read", "single"), ("mark_notifications_unread", "single")})


@pytest.mark.parametrize("case", WIRE_CASES, ids=_case_id)
def test_every_row_is_a_declared_send(case: WireCase) -> None:
    for row in _all_rows(case):
        if row.send == "custom_field":
            assert _CUSTOM_KEY.fullmatch(row.key), (case.tool, row.key)
            assert row.key not in WRITE_KEYS.get(row.entity, {}), (case.tool, row.key)
        elif row.send == "form_path":
            assert row.key.startswith("path.") and row.route.endswith("/form"), (case.tool, row.key, row.route)
            assert row.key not in WRITE_KEYS.get(row.entity, {}), (case.tool, row.key)
        elif row.send == "target":
            assert row.key == "path.id", (case.tool, row.key)
            assert row.key not in WRITE_KEYS.get(row.entity, {}), (case.tool, row.key)
            assert _is_target_slot(row.route), (
                case.tool,
                row.route,
                "the target id ends the route or precedes an action",
            )
            assert (
                case.tool.startswith(_TARGET_TOOL_PREFIXES)
                or case.tool in _TARGET_TOOLS
                or (case.tool, case.branch) in _TARGET_POST_ACTIONS
            ), (
                case.tool,
                row.route,
                "only a tool that acts on an existing record has a target id",
            )
        else:
            assert row.send in _declared_sends(row.entity, row.key), (case.tool, row.entity, row.key, row.send)
            _row_send(row.entity, row.key, row.send, row.public)
    for const in case.consts:
        assert const.send in _declared_sends(const.entity, const.key), (case.tool, const.entity, const.key, const.send)
        _row_send(const.entity, const.key, const.send, const.public)
    for action in case.actions:
        assert action.send in _declared_sends(action.entity, action.key), (case.tool, action.entity, action.key)
        _row_send(action.entity, action.key, action.send, action.public)


def _form_path_carried(row: Lands, same_parameter_rows: tuple[Lands, ...]) -> bool:
    """A value in the route of a form lands as a declared key of the commit, from the same parameter."""
    carrier = row.key.removeprefix("path.")
    commit_keys = {
        other.key
        for other in same_parameter_rows
        if other.entity == row.entity and other.send in GUARDED_SOURCES and not other.route.endswith("/form")
    }
    return carrier in commit_keys or f"_links.{carrier}" in commit_keys


@pytest.mark.parametrize("case", WIRE_CASES, ids=_case_id)
def test_a_form_path_row_has_its_commit_carrier(case: WireCase) -> None:
    for name, rows in case.lands.items():
        for row in (r for r in rows if r.send == "form_path"):
            assert _form_path_carried(row, rows), (case.tool, name, row.key)


def test_a_form_path_carrier_must_come_from_the_same_parameter_and_entity() -> None:
    path_row = Lands("POST", "/api/v3/projects/{}/form", "path.project", "work_package", "form_path")
    commit = Lands("POST", "/api/v3/work_packages", "_links.project", "work_package", "derived")
    other_key = Lands("POST", "/api/v3/work_packages", "_links.parent", "work_package", "caller")
    other_entity = Lands("POST", "/api/v3/work_packages", "_links.project", "project", "caller")
    on_form = Lands("POST", "/api/v3/projects/{}/form", "_links.project", "work_package", "derived")
    assert _form_path_carried(path_row, (path_row, commit))
    assert not _form_path_carried(path_row, (path_row, other_key))
    assert not _form_path_carried(path_row, (path_row, other_entity))
    assert not _form_path_carried(path_row, (path_row, on_form))
    assert not _form_path_carried(path_row, (path_row,))


@pytest.mark.parametrize("case", [c for c in WIRE_CASES if c.consts or c.actions], ids=_case_id)
def test_a_guarded_constant_or_action_names_its_owner(case: WireCase) -> None:
    for fixed in (*(c for c in case.consts if c.send in GUARDED_SOURCES), *case.actions):
        owners = _owners(fixed.entity, fixed.key)
        if not owners:
            assert fixed.ownerless.strip() and not fixed.owner, (case.tool, fixed.key, "an ownerless key says why")
            continue
        assert not fixed.ownerless, (case.tool, fixed.key, "a key with owners is not ownerless")
        assert (fixed.owner_entity or fixed.entity, fixed.owner) in owners, (case.tool, fixed.key, fixed.owner)


def _requests_of(run: Run, method: str, route: str) -> list[int]:
    """The positions among all requests of the write requests with this method and route (`{}` stands for a segment)."""
    pattern = re.compile("/".join("[^/]+" if segment == "{}" else re.escape(segment) for segment in route.split("/")))
    return [index for index, request in run.sent if request.method == method and pattern.fullmatch(request.path)]


def _custom_key_positions(run: Run) -> set[tuple[int, str]]:
    return {
        (index, str(key))
        for index, request in run.sent
        if isinstance(request.body, dict) and "__multipart__" not in request.body
        for key in request.body
        if _CUSTOM_KEY.fullmatch(str(key))
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("case", WIRE_CASES, ids=_case_id)
async def test_custom_field_keys_appear_only_with_their_rows(case: WireCase, tmp_path: Path) -> None:
    """A `customField<N>` key is on the wire only at a request (method, route, instance) and with a key that a
    `custom_field` row names, in the base run and in every run of a parameter that has such a row, and a parameter
    that has such a row sends none when it is omitted."""
    custom_rows = [row for row in _all_rows(case) if row.send == "custom_field"]
    runs = [await run_case(case, tmp_path=tmp_path)]
    for name, name_rows in case.lands.items():
        if any(row.send == "custom_field" for row in name_rows):
            param = case.params[name]
            runs += [await run_case(case, {name: value}, tmp_path=tmp_path) for value in (param.a, param.b)]
            if is_optional(case.tool, name) and name not in case.present:
                omitted = await run_case(case, absent=(name,), tmp_path=tmp_path)
                assert not _custom_key_positions(omitted), (case.tool, name)
    for run in runs:
        allowed = set()
        for row in custom_rows:
            positions = _requests_of(run, row.method, row.route)
            if row.instance < len(positions):
                allowed.add((positions[row.instance], row.key))
        observed = _custom_key_positions(run)
        assert observed <= allowed, (case.tool, case.branch, sorted(observed - allowed))


_CUSTOM_KEY = re.compile(r"customField\d+")


def _shape(route: str) -> str:
    """A fixed row names its route literally; a run of a parameter may carry another id there."""
    return re.sub(r"/\d+(?=/|$)", "/{}", route)


def _guard_befores(run: Run, entity: str, key: str, send: Send) -> list[int]:
    return sorted(
        call.before
        for call in run.guards
        if call.kind == "declared"
        and (call.entity, call.key) == (entity, key)
        and _resolved_send(entity, key, call.send) == send
    )


def _matching_guards(run: Run, entity: str, key: str, send: Send, index: int) -> int:
    return sum(1 for before in _guard_befores(run, entity, key, send) if before <= index)


def _item_window_start(run: Run, index: int, items: int) -> int:
    """The position of the last write request of the item before the one that sends the request at `index`, -1 for
    the first item. Every item sends the same write requests (method and route shape), so the observed requests are
    one block repeated `items` times; a trace that is not that (a 1 + 3 split of four requests, a shared request) has
    no item boundaries to attribute a guard to and fails."""
    writes = run.sent
    size, rest = divmod(len(writes), items)
    shape = [(request.method, _shape(request.path)) for _, request in writes]
    assert rest == 0 and size and shape == shape[:size] * items, (
        f"a bulk case sends the same write requests for each item: {shape} for {items}"
    )
    chunk = [position for position, _ in writes].index(index) // size
    return -1 if chunk == 0 else writes[chunk * size - 1][0]


def _guards_needed_at(route: str, instance: int) -> int:
    """The instance a guard call must cover: the later requests of a form route only validate the draft that the
    operation built once, so one preflight guards every one of them (the draft grows by the server's answers and by
    the keys of other preflights, never by a key of its own); the requests of any other route each need a guard call."""
    return 0 if route.rsplit("/", 1)[-1] == "form" else instance


def _guarded(run: Run, entity: str, key: str, send: Send, *, index: int, instance: int, items: int) -> bool:
    """A guard call of the declaration with this entity, key and exact send precedes the landing: once for each
    earlier request of the route, as `instance` counts them (`_guards_needed_at` relaxes a `/form` route to one
    call for all its validations); in a bulk (`items` > 0) the guard call
    lies between the last request of the previous item and the landing, so each item has a guard call of its own."""
    befores = _guard_befores(run, entity, key, send)
    if items:
        start = _item_window_start(run, index, items)
        return any(start < before <= index for before in befores)
    return sum(1 for before in befores if before <= index) >= instance + 1


async def _fixed_runs(case: WireCase, tmp_path: Path) -> list[Run]:
    runs = [await run_case(case, tmp_path=tmp_path)]
    for name, param in case.params.items():
        runs += [await run_case(case, {name: value}, tmp_path=tmp_path) for value in (param.a, param.b)]
    return runs


@pytest.mark.asyncio
@pytest.mark.parametrize("case", WIRE_CASES, ids=_case_id)
async def test_guards_precede_the_guarded_sends(case: WireCase, tmp_path: Path) -> None:
    """Every guarded send of the case has a guard call of the declaration, with the same entity, key and exact send,
    before the request that carries it, in the run of value A and of value B. A tool joins `MIGRATED_TOOLS` in the
    commit that migrates its service and must satisfy all of them; a tool not in the list must fail at least one, so
    the list cannot go stale."""
    items = len(case.kwargs["items"]) if case.tool.startswith("bulk_") else 0
    obligations = 0
    satisfied = 0
    for name, rows in case.lands.items():
        guarded = [row for row in rows if row.send in GUARDED_SOURCES]
        if not guarded:
            continue
        found_a, found_b, run_a, run_b = await _observed(case, name, tmp_path)
        for row in guarded:
            wanted = (row.method, row.route, row.instance, *declared_form(row.key))
            send = _row_send(row.entity, row.key, row.send, row.public)
            landing_a = next(item for item in found_a if _key(item) == wanted)
            landing_b = next((item for item in found_b if _key(item) == wanted), None)
            obligations += 1
            if all(
                _guarded(
                    run,
                    row.entity,
                    row.key,
                    send,
                    index=landing.index,
                    instance=_guards_needed_at(row.route, landing.instance),
                    items=items,
                )
                for run, landing in ((run_a, landing_a), (run_b, landing_b))
                if landing is not None
            ):
                satisfied += 1
    fixed = [
        (c.method, c.route, c.entity, c.key, _row_send(c.entity, c.key, c.send, c.public), c.instance)
        for c in case.consts
        if c.send in GUARDED_SOURCES
    ] + [
        (a.method, a.route, a.entity, a.key, _row_send(a.entity, a.key, a.send, a.public), a.instance)
        for a in case.actions
    ]
    if fixed:
        runs = await _fixed_runs(case, tmp_path)
        for method, route, entity, key, send, instance in fixed:
            for run in runs:
                positions = _requests_of(run, method, _shape(route))
                assert instance < len(positions), (
                    case.tool,
                    case.branch,
                    method,
                    route,
                    "the fixed row finds no request",
                )
                obligations += 1
                if _guarded(run, entity, key, send, index=positions[instance], instance=0, items=items):
                    satisfied += 1
    if obligations == 0:
        return
    if case.tool in MIGRATED_TOOLS:
        assert satisfied == obligations, case.tool
    else:
        assert satisfied < obligations, f"{case.tool} satisfies every guard obligation: add it to MIGRATED_TOOLS"


def _run_with_guards(*calls: GuardCall) -> Run:
    return Run(guards=list(calls))


_HOURS_CALLER = Send("caller", "hours")
_HOURS_DERIVED = Send("derived", "end_time")


def test_a_fixed_route_matches_another_id_but_not_another_endpoint() -> None:
    run = Run(requests=[Req("POST", "/api/v3/time_entries/9/form", (), {})])
    assert _requests_of(run, "POST", _shape("/api/v3/time_entries/8/form")) == [0]
    assert _requests_of(run, "POST", _shape("/api/v3/time_entries/8/stale_form")) == []
    assert _shape("/api/v3/users/5/lock") == "/api/v3/users/{}/lock"


def test_one_preflight_guards_every_validation_of_a_form_route_but_not_a_second_write() -> None:
    # The forms of one operation validate the draft it built once; a second request of any other route is a write
    # that needs a guard call of its own.
    assert _guards_needed_at("/api/v3/projects/1/work_packages/form", 2) == 0
    assert _guards_needed_at("/api/v3/work_packages/42/form", 1) == 0
    assert _guards_needed_at("/api/v3/work_packages", 1) == 1
    assert _guards_needed_at("/api/v3/work_packages/42/stale_form", 1) == 1
    send = Send("caller", "subject")
    one = _run_with_guards(GuardCall("declared", "work_package", "subject", None, 1))
    assert _guarded(one, "work_package", "subject", send, index=5, instance=0, items=0)
    assert not _guarded(one, "work_package", "subject", send, index=5, instance=1, items=0)
    assert not _guarded(Run(), "work_package", "subject", send, index=5, instance=0, items=0)


def test_a_guard_call_counts_only_for_the_send_it_names() -> None:
    # `hours` of a time entry has a caller send (`hours`) and a derived send (`end_time`).
    caller_call = GuardCall("declared", "time_entry", "hours", "hours", 0)
    derived_call = GuardCall("declared", "time_entry", "hours", "end_time", 0)
    assert _matching_guards(_run_with_guards(caller_call), "time_entry", "hours", _HOURS_CALLER, 1) == 1
    assert _matching_guards(_run_with_guards(caller_call), "time_entry", "hours", _HOURS_DERIVED, 1) == 0
    assert _matching_guards(_run_with_guards(derived_call), "time_entry", "hours", _HOURS_DERIVED, 1) == 1
    assert _matching_guards(_run_with_guards(derived_call), "time_entry", "hours", _HOURS_CALLER, 1) == 0


def test_a_guard_call_counts_only_for_the_public_send_it_names() -> None:
    # `targetVersions` of a work package has two caller sends: the guard names one by its public name.
    version = Send("caller", "version")
    target_versions = Send("caller", "target_versions")
    call = GuardCall("declared", "work_package", "_links.targetVersions", "version", 0)
    run = _run_with_guards(call)
    assert _matching_guards(run, "work_package", "_links.targetVersions", version, 1) == 1
    assert _matching_guards(run, "work_package", "_links.targetVersions", target_versions, 1) == 0
    ambiguous = _run_with_guards(GuardCall("declared", "work_package", "_links.targetVersions", "caller", 0))
    assert _matching_guards(ambiguous, "work_package", "_links.targetVersions", version, 1) == 0
    assert _matching_guards(ambiguous, "work_package", "_links.targetVersions", target_versions, 1) == 0


def test_a_guard_call_without_a_send_matches_no_key_with_two_sends() -> None:
    assert len(WRITE_KEYS["time_entry"]["hours"].sends) == 2
    ambiguous = GuardCall("declared", "time_entry", "hours", None, 0)
    assert _matching_guards(_run_with_guards(ambiguous), "time_entry", "hours", _HOURS_CALLER, 1) == 0
    assert _matching_guards(_run_with_guards(ambiguous), "time_entry", "hours", _HOURS_DERIVED, 1) == 0


def test_a_guard_call_of_another_entity_key_or_the_old_guard_does_not_count() -> None:
    calls = (
        GuardCall("old", "time_entry", "hours", "hours", 0),
        GuardCall("declared", "time_entry", "comment", "hours", 0),
        GuardCall("declared", "work_package", "hours", "hours", 0),
    )
    assert _matching_guards(_run_with_guards(*calls), "time_entry", "hours", _HOURS_CALLER, 1) == 0


def test_a_guard_call_of_the_walk_is_no_preflight() -> None:
    walked = GuardCall("walk", "time_entry", "hours", "hours", 0)
    assert _matching_guards(_run_with_guards(walked), "time_entry", "hours", _HOURS_CALLER, 1) == 0


def test_the_spy_records_the_calls_of_a_walk_as_walk_calls_and_the_others_as_preflights() -> None:
    settings = make_settings()
    run = Run()
    with _spied(run):
        hidden_fields.ensure_payload_key_writable("meeting_section", "title", settings=settings)
        hidden_fields.guard_built_payload("meeting_section", {"title": "T", "position": 1}, settings=settings)
        hidden_fields.ensure_payload_key_writable("meeting_section", "position", settings=settings)
    assert [(call.kind, call.key) for call in run.guards] == [
        ("declared", "title"),
        ("walk", "title"),
        ("walk", "position"),
        ("declared", "position"),
    ]


def test_the_spy_classifies_a_walk_held_by_a_pre_bound_reference_as_a_walk() -> None:
    pre_bound = hidden_fields.guard_built_payload
    run = Run()
    with _spied(run):
        pre_bound("meeting_section", {"title": "T"}, settings=make_settings())
    assert [(call.kind, call.key) for call in run.guards] == [("walk", "title")]


def test_the_spy_classifies_a_walk_that_delegates_each_key_to_a_helper_as_a_walk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def helper(entity: str, key: str, settings: object) -> None:
        hidden_fields.ensure_payload_key_writable(entity, key, settings=settings)  # type: ignore[arg-type]

    def delegating_walk(entity: str, payload: dict[str, object], *, settings: object) -> None:
        for key in payload:
            helper(entity, key, settings)

    monkeypatch.setattr(hidden_fields, "guard_built_payload", delegating_walk)
    run = Run()
    with _spied(run):
        hidden_fields.guard_built_payload("meeting_section", {"title": "T"}, settings=make_settings())  # type: ignore[arg-type]
        hidden_fields.ensure_payload_key_writable("meeting_section", "position", settings=make_settings())
    assert [(call.kind, call.key) for call in run.guards] == [("walk", "title"), ("declared", "position")]


def test_a_guard_call_after_the_request_does_not_count() -> None:
    late = GuardCall("declared", "time_entry", "hours", "hours", 3)
    assert _matching_guards(_run_with_guards(late), "time_entry", "hours", _HOURS_CALLER, 2) == 0
    assert _matching_guards(_run_with_guards(late), "time_entry", "hours", _HOURS_CALLER, 3) == 1


def _bulk_run(*guard_positions: int) -> Run:
    """Two items: a POST at position 1 and a POST at position 3 on the same route, guard calls before them."""
    post = Req("POST", "/api/v3/meetings/5/agenda_items", (), {})
    read = Req("GET", "/api/v3/meetings/5", (), None)
    run = Run(requests=[read, post, read, post])
    run.guards = [GuardCall("declared", "meeting_agenda_item", "notes", "notes", at) for at in guard_positions]
    return run


def _is_guarded(run: Run, instance: int, *, items: int) -> bool:
    send = Send("caller", "notes")
    return _guarded(run, "meeting_agenda_item", "notes", send, index=(1, 3)[instance], instance=instance, items=items)


def test_one_guard_call_covers_one_request_of_a_route_not_two() -> None:
    one = _bulk_run(0)
    assert _is_guarded(one, 0, items=0)
    assert not _is_guarded(one, 1, items=0)
    assert _is_guarded(_bulk_run(0, 2), 1, items=0)


def test_a_bulk_item_needs_a_guard_call_after_the_last_request_of_the_previous_item() -> None:
    # Two preflight batches before the first item satisfy the count of a bulk but guard no second item.
    assert not _is_guarded(_bulk_run(0, 0), 1, items=2)
    assert _is_guarded(_bulk_run(0, 2), 1, items=2)
    assert _is_guarded(_bulk_run(0, 2), 0, items=2)
    assert not _is_guarded(_bulk_run(2), 0, items=2)


def test_a_bulk_guard_is_not_credited_to_a_form_request_of_the_next_item() -> None:
    # Each item sends a form POST and a commit POST on two routes: guards before form 1, commit 1 and commit 2
    # satisfy a per-route count for all four requests, but none lies between commit 1 and form 2.
    form = Req("POST", "/api/v3/meetings/5/agenda_items/form", (), {})
    commit = Req("POST", "/api/v3/meetings/5/agenda_items", (), {})
    run = Run(requests=[form, commit, form, commit])
    run.guards = [GuardCall("declared", "meeting_agenda_item", "notes", "notes", at) for at in (0, 1, 3)]
    send = Send("caller", "notes")

    def guarded(index: int) -> bool:
        return _guarded(run, "meeting_agenda_item", "notes", send, index=index, instance=0, items=2)

    assert [guarded(index) for index in range(4)] == [True, True, False, True]


def test_a_bulk_case_with_unequal_item_shapes_fails_loudly() -> None:
    post = Req("POST", "/api/v3/meetings/5/agenda_items", (), {})
    run = Run(requests=[post, post, post])
    with pytest.raises(AssertionError, match="same write requests"):
        _item_window_start(run, 0, 2)
    # A divisible total with unequal item boundaries (one request for item 1, three for item 2) is no 2 + 2 split.
    form = Req("POST", "/api/v3/meetings/5/agenda_items/form", (), {})
    uneven = Run(requests=[post, form, post, post])
    with pytest.raises(AssertionError, match="same write requests"):
        _item_window_start(uneven, 2, 2)
    with pytest.raises(AssertionError, match="same write requests"):
        _guarded(uneven, "meeting_agenda_item", "notes", Send("caller", "notes"), index=2, instance=0, items=2)
    # Also without any guard call: the malformed trace must not read as "not guarded".
    with pytest.raises(AssertionError, match="same write requests"):
        _guarded(run, "meeting_agenda_item", "notes", Send("caller", "notes"), index=0, instance=0, items=2)


def _unwrapped(value: object) -> object:
    if isinstance(value, str) and value.startswith("<user-content>") and value.endswith("</user-content>"):
        return value.removeprefix("<user-content>").removesuffix("</user-content>")
    return value


def _same(value: object, expected: object) -> bool:
    """Type-strict equality through nested values: `True` is not `1`, `1` is not `1.0`, a list or an object compares
    member by member. A normalised result is compared through the row's `expected`, never by a looser rule."""
    value = _unwrapped(value)
    if isinstance(value, list) and isinstance(expected, list):
        return len(value) == len(expected) and all(_same(v, e) for v, e in zip(value, expected, strict=True))
    if isinstance(value, dict) and isinstance(expected, dict):
        return value.keys() == expected.keys() and all(_same(value[key], expected[key]) for key in value)
    return type(value) is type(expected) and value == expected


def test_the_echo_comparison_is_type_strict_through_nested_values() -> None:
    assert _same("a", "a")
    assert _same(["a", 1], ["a", 1])
    assert _same("<user-content>a</user-content>", "a")
    assert not _same(1, 1.0)
    assert not _same(True, 1)
    assert not _same(True, "1")
    assert not _same([1], [1.0])
    assert not _same([True], ["1"])
    assert not _same({"x": True}, {"x": 1})
    assert not _same({"x": 1}, {"y": 1})
    assert not _same("<user-content>1</user-content>", "01")


def _walk(value: object, path: str) -> object:
    for part in path.split(".") if path else ():
        value = value[int(part)] if part.isdigit() else value[part]  # type: ignore[index]
    return value


def _owners(entity: str, key: str) -> set[tuple[str, str]]:
    return {(entity, owner) if isinstance(owner, str) else owner for owner in WRITE_KEYS[entity][key].owners}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", WIRE_CASES, ids=_case_id)
async def test_the_result_echoes_each_value_at_an_owner_field(case: WireCase, tmp_path: Path) -> None:
    for name, rows in case.lands.items():
        for row in rows:
            if row.send not in GUARDED_SOURCES:
                continue
            owners = _owners(row.entity, row.key)
            if not owners:
                assert row.ownerless.strip(), (case.tool, row.key, "a key without an owner says why in `ownerless`")
                assert row.result_field is None and not row.no_echo, (case.tool, row.key)
                continue
            assert not row.ownerless, (case.tool, row.key, "a key with owners is not ownerless")
            if row.result_field is None:
                assert row.no_echo, f"{case.tool}:{name}:{row.key} names neither a result field nor why it has none"
                assert (row.owner_entity or row.entity, row.owner) in owners, (
                    case.tool,
                    row.key,
                    "an echo exception still names the expected owner",
                )
                continue
            assert not row.no_echo, (case.tool, row.key, "a row has a result field or a reason, not both")
            owner = (row.owner_entity or row.entity, row.owner or row.result_field.split(".")[-1])
            assert owner in owners, (case.tool, row.key, owner)
            for position, value in enumerate((case.params[name].a, case.params[name].b)):
                run = await run_case(case, {name: value}, tmp_path=tmp_path)
                expected_value = (
                    row.expected[position]
                    if row.expected is not None
                    else _walk(resolve(value, tmp_path), row.value_path)
                )
                root = dataclasses.asdict(run.result)
                first = row.result_field.split(".")[0]
                record = root["result"] if isinstance(root.get("result"), dict) and first in root["result"] else root
                assert _same(_walk(record, row.result_field), expected_value), (case.tool, name, position)


# The fields every write result has around the record it reports: the confirmation state, the echoed request and
# the record itself (judged as its own model).
_ENVELOPE_FIELDS = frozenset({"action", "message", "payload", "ready", "state", "validation_errors", "result", "items"})


def _result_models(result: object) -> list[tuple[object, frozenset[str]]]:
    """Every model a write result reports, with the fields that are not its own domain fields: the reported record
    (and each bulk item's), and the write result itself without its envelope."""
    models: list[tuple[object, frozenset[str]]] = []
    record = getattr(result, "result", None)
    if dataclasses.is_dataclass(record):
        models.append((record, frozenset()))
    for item in getattr(result, "items", None) or []:
        inner = getattr(getattr(item, "result", None), "result", None)
        if dataclasses.is_dataclass(inner):
            models.append((inner, frozenset()))
    if dataclasses.is_dataclass(result):
        models.append((result, _ENVELOPE_FIELDS))
    return models


@pytest.mark.asyncio
async def test_every_result_field_is_carried_by_an_owner_or_listed(tmp_path: Path) -> None:
    """A field of a write result is carried by an owner of a declared key of an entity the tool writes, or listed in
    `NOT_WRITTEN` with its reason; a stale entry or an empty reason fails as well."""
    carried: dict[str, set[str]] = {}
    fields: dict[str, set[str]] = {}
    for case in WIRE_CASES:
        run = await run_case(case, tmp_path=tmp_path)
        entities = {row.entity for row in _all_rows(case)} | {c.entity for c in case.consts}
        entities |= {a.entity for a in case.actions}
        names = {
            owner if isinstance(owner, str) else owner[1]
            for entity in entities
            for declaration in WRITE_KEYS[entity].values()
            for owner in declaration.owners
        }
        for model, excluded in _result_models(run.result):
            model_name = type(model).__name__
            carried.setdefault(model_name, set()).update(names)
            domain = {f.name for f in dataclasses.fields(model)} - excluded  # type: ignore[arg-type]
            fields.setdefault(model_name, set()).update(domain)
    for model_name, field_names in sorted(fields.items()):
        assert field_names - carried[model_name] == set(NOT_WRITTEN.get(model_name, {})), model_name
    assert set(NOT_WRITTEN) <= set(fields), sorted(set(NOT_WRITTEN) - set(fields))
    for model_name, reasons in NOT_WRITTEN.items():
        for field_name, reason in reasons.items():
            assert len(reason.split()) >= 3, (model_name, field_name, "a field needs its reason in words")


@pytest.mark.asyncio
@pytest.mark.parametrize("case", [c for c in WIRE_CASES if c.consts], ids=_case_id)
async def test_constant_sends_are_present(case: WireCase, tmp_path: Path) -> None:
    run = await run_case(case, tmp_path=tmp_path)
    for const in case.consts:
        leaves = body_leaf_keys(run, const.method, const.route, const.instance)
        assert const.key in leaves, (case.tool, const.key, sorted(leaves))
        if const.value is not ANY:
            assert leaves[const.key] == const.value, (case.tool, const.key)


@pytest.mark.asyncio
@pytest.mark.parametrize("case", WIRE_CASES, ids=_case_id)
async def test_the_write_requests_of_a_case_are_pinned(case: WireCase, tmp_path: Path) -> None:
    """A case that sends more than one write request has its requests pinned in order; a case with one has no entry
    (its rows pin it), so a stale entry fails."""
    run = await run_case(case, tmp_path=tmp_path)
    observed = tuple((request.method, request.path) for _, request in run.sent)
    pinned = WRITE_SEQUENCES.get((case.tool, case.branch))
    assert pinned == (observed if len(observed) >= 2 else None), (case.tool, case.branch, observed)


def _writes(*requests: Req) -> Run:
    return Run(requests=list(requests))


def _post(path: str, body: object = None, query: tuple[tuple[str, str], ...] = ()) -> Req:
    return Req("POST", path, query, body)


def test_the_trace_rejects_another_endpoint_where_no_value_changes() -> None:
    with pytest.raises(SequenceChanged):
        landings(_writes(_post("/api/alpha")), _writes(_post("/api/beta")))
    found = landings(_writes(_post("/api/5")), _writes(_post("/api/7")))
    assert {(item.route, item.kind) for item in found} == {("/api/{}", "path")}


def test_the_trace_counts_an_instance_in_the_reference_run() -> None:
    x = _writes(_post("/api/1", {"a": 1}), _post("/api/1", {"a": 1}))
    y = _writes(_post("/api/2", {"a": 1}), _post("/api/1", {"a": 2}))
    assert {(item.route, item.instance, item.name) for item in landings(x, y)} == {
        ("/api/{}", 0, "path"),
        ("/api/1", 1, "a"),
    }


def test_the_trace_keeps_query_multiplicity_and_json_types() -> None:
    multi_x = _post("/api/1", None, (("k", "1"), ("k", "2")))
    multi_y = _post("/api/1", None, (("k", "9"), ("k", "2")))
    assert {item.name for item in landings(_writes(multi_x), _writes(multi_y))} == {"query.k"}
    assert {item.name for item in landings(_writes(_post("/a", {"x": True})), _writes(_post("/a", {"x": 1})))} == {"x"}


def test_the_trace_attributes_only_the_first_envelope_element_and_keeps_dotted_keys_apart() -> None:
    def envelope(second: int) -> Req:
        return _post("/a", {"_embedded": {"elements": [{"a": 1}, {"a": second}]}})

    with pytest.raises(AssertionError, match="element 1"):
        landings(_writes(envelope(1)), _writes(envelope(2)))
    nested = {
        item.name
        for item in landings(_writes(_post("/a", {"_meta": {"x": 1}})), _writes(_post("/a", {"_meta": {"x": 2}})))
    }
    assert nested == {"_meta.x"}
    with pytest.raises(AssertionError, match="collides"):
        landings(_writes(_post("/a", {"_meta.x": 1})), _writes(_post("/a", {"_meta.x": 2})))


def _upload(file_name: str, metadata: dict[str, object], content: bytes = b"bytes", mime: str = "text/plain") -> Req:
    request = httpx.Request(
        "POST",
        "http://op.test/api/v3/attachments",
        files={
            "metadata": (None, json.dumps(metadata), "application/json"),
            "file": (file_name, content, mime),
        },
    )
    request.read()
    return record_request(request)


def test_the_trace_takes_the_metadata_part_by_role_and_every_file_as_bytes() -> None:
    # A JSON file is a file, not metadata: object and array content keep their name, type and bytes.
    for old, new in ((b"{}", b'{"k": 1}'), (b"[1]", b"[2]")):
        changed = landings(
            _writes(_upload("a.json", {"k": 1}, old, "application/json")),
            _writes(_upload("a.json", {"k": 1}, new, "application/json")),
        )
        assert {(item.kind, item.name) for item in changed} == {("multipart", "multipart.file")}


def test_the_trace_sees_a_multipart_file_name_and_a_missing_null_member() -> None:
    upload = _upload

    renamed = landings(_writes(upload("a.txt", {"k": 1})), _writes(upload("b.txt", {"k": 1})))
    assert {(item.kind, item.name) for item in renamed} == {("multipart", "multipart.file")}
    dropped = landings(_writes(upload("a.txt", {"k": None})), _writes(upload("a.txt", {})))
    assert {(item.kind, item.name) for item in dropped} == {("multipart", "multipart.metadata.k")}


def test_the_cases_are_the_listed_branches() -> None:
    observed: dict[str, list[str]] = {}
    for case in WIRE_CASES:
        observed.setdefault(case.tool, []).append(case.branch)
    expected = {tool: list(WIRE_BRANCHES.get(tool, ("default",))) for tool in observed}
    assert {tool: sorted(branches) for tool, branches in observed.items()} == {
        tool: sorted(branches) for tool, branches in expected.items()
    }
    assert set(WIRE_BRANCHES) <= set(observed), sorted(set(WIRE_BRANCHES) - set(observed))
    for tool, branches in observed.items():
        assert len(branches) == len(set(branches)), (tool, branches)


def test_every_write_tool_parameter_is_covered() -> None:
    from _write_contract_cases import WRITE_TOOL_CASES

    covered: dict[str, set[str]] = {}
    for case in WIRE_CASES:
        covered.setdefault(case.tool, set()).update(case.params, case.selects, case.refused)
    missing_tools = set(WRITE_TOOL_CASES) - set(covered)
    assert not missing_tools, f"write tools without a wire case: {sorted(missing_tools)}"
    stale = set(covered) - set(WRITE_TOOL_CASES)
    assert not stale, f"wire cases for unregistered tools: {sorted(stale)}"
    for tool, names in sorted(covered.items()):
        parameters = {
            name
            for name in inspect.signature(_TOOL_FUNCTIONS[tool]).parameters
            if name not in EXCLUDED_PARAMETERS and not name.startswith("expect_")
        }
        assert names == parameters, (
            f"{tool}: uncovered {sorted(parameters - names)}, stale {sorted(names - parameters)}"
        )
