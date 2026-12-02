"""Registry-driven behavioral contracts for every registered
write/delete MCP tool.

Properties proven here, generically across every tool in `WRITE_TOOL_CASES`
(see `_write_contract_cases.py`; `test_every_registered_write_tool_has_a_contract_case`
keeps that table exhaustive against the live tool registry, so no fixed count
is cited here):

(a) every write/delete tool returns a preview (requires_confirmation=True,
    confirmed=False) without confirm=true;
(b) no mutating HTTP call happens while confirm=false;
(c) authorization runs strictly before the mutating call, including for tools
    whose outer API contract absorbs the resulting error instead of
    propagating it (the two bulk work-package tools);
(d) the same holds when the write is disabled at the capability-flag layer
    (OPENPROJECT_ENABLE_<SCOPE>_WRITE) rather than the project-allowlist layer;
(e) a project-scoped write tool is denied when its target project is outside
    OPENPROJECT_WRITE_PROJECTS, for every scope with a project concept at all.

What this file does NOT prove: that authorization precedes *every* follow-up
request (several preview/form-based write paths deliberately issue their own
GET/POST-form requests before the write-scope gate is ever reached, and those
are expected, not violations). The stronger "zero follow-up requests at all
before the check trips" guarantee, for a representative handful of domains, is
`tests/unit/test_project_resolution.py`'s project-resolution policy matrix --
see its module docstring/comments for how the two complement each other.

Payload preview/confirm semantic equivalence (a different "c" from the
property list above) is proven separately in
`tests/unit/test_write_payload_equivalence.py`.
"""

from __future__ import annotations

import dataclasses
import inspect
from collections.abc import Callable

import httpx
import pytest
from _client_test_helpers import started_client
from _tools_test_helpers import FakeContext
from _write_contract_cases import WRITE_TOOL_CASES
from _write_contract_cases_types import WriteToolCase, materialize_case

from openproject_ce_mcp.client import OpenProjectClient
from openproject_ce_mcp.tools import (
    ADMIN_WRITE_TOOLS,
    ATTACHMENT_UPLOAD_TOOLS,
    PERSONAL_MUTATION_TOOLS,
    WRITE_TOOLS_BY_SCOPE,
)
from openproject_ce_mcp.tools_runtime import _TOOL_FUNCTIONS


def test_every_registered_write_tool_has_a_contract_case() -> None:
    all_write_tools: set[str] = set(ADMIN_WRITE_TOOLS) | set(PERSONAL_MUTATION_TOOLS) | set(ATTACHMENT_UPLOAD_TOOLS)
    for names in WRITE_TOOLS_BY_SCOPE.values():
        all_write_tools |= set(names)

    covered = set(WRITE_TOOL_CASES)
    missing = all_write_tools - covered
    stale = covered - all_write_tools
    assert not missing, f"registered write tools with no WriteToolCase: {sorted(missing)}"
    assert not stale, f"WRITE_TOOL_CASES entries for unregistered/removed tools: {sorted(stale)}"


# The projects the cases link to, as the server's project index lists them.
_CASE_PROJECTS = [(1, "demo", "Demo"), (6, "demo-six", "Demo")]


def _handler_rejecting_the_write_request(case: WriteToolCase) -> Callable[[httpx.Request], httpx.Response]:
    """Wrap `case.handler` so the parametrized preview test fails loudly if the
    mutating call is ever issued, without requiring every case's own handler to
    police this itself -- the case only needs to know how to *answer* its
    write_request when asked, not whether it *should* be asked this time.
    """

    async def handler(request: httpx.Request) -> httpx.Response:
        if (request.method, request.url.path) == case.write_request:
            raise AssertionError(f"Unexpected mutating request while confirm=False: {request.method} {request.url}")
        result = case.handler(request)
        if inspect.isawaitable(result):
            return await result
        return result

    return handler


@pytest.mark.asyncio
@pytest.mark.parametrize("case", WRITE_TOOL_CASES.values(), ids=list(WRITE_TOOL_CASES.keys()))
async def test_write_tool_returns_preview_and_issues_no_mutating_call_when_unconfirmed(
    case: WriteToolCase, tmp_path
) -> None:
    materialized = materialize_case(case, tmp_path)
    fn = _TOOL_FUNCTIONS[case.tool]
    client = OpenProjectClient(
        materialized.settings, transport=httpx.MockTransport(_handler_rejecting_the_write_request(case))
    )
    try:
        result = await fn(FakeContext(client), **materialized.kwargs, confirm=False)
        if case.denial_mode == "bulk_result":
            # The two bulk work-package tools return BulkWorkPackageWriteResult,
            # deliberately excluded from the ConfirmationHeader/state migration
            # (batch-shaped, keeps its own confirmed/requires_confirmation pair).
            assert result.requires_confirmation is True, case.tool
            assert result.confirmed is False, case.tool
        else:
            assert result.state == "preview", case.tool
    finally:
        await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("case", WRITE_TOOL_CASES.values(), ids=list(WRITE_TOOL_CASES.keys()))
async def test_write_tool_commits_when_confirmed(case: WriteToolCase, tmp_path) -> None:
    materialized = materialize_case(case, tmp_path)
    fn = _TOOL_FUNCTIONS[case.tool]
    client = OpenProjectClient(materialized.settings, transport=httpx.MockTransport(case.handler))
    try:
        result = await fn(FakeContext(client), **materialized.kwargs, confirm=True)
        if case.denial_mode == "bulk_result":
            assert result.confirmed is True, case.tool
        else:
            assert result.state == "confirmed", case.tool
    finally:
        await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("case", WRITE_TOOL_CASES.values(), ids=list(WRITE_TOOL_CASES.keys()))
async def test_write_tool_denies_when_its_write_scope_is_disabled(case: WriteToolCase, tmp_path) -> None:
    """The third authorization state, not covered by the two tests above.

    Critical ordering: materialize() runs *first*, so the attachment case's
    disabled Settings still carries an attachment_root pointed at this test's
    actual tmp_path -- deriving the disabled variant from the case's static
    settings instead would leave a stale/empty attachment_root, and the call
    could fail on the file-path/root check before ever reaching the
    write-scope gate, proving nothing about authorization ordering.

    This is also the proof of "no admin/personal-data write without
    the matching capability flag" -- generalized here to every write scope
    (not just admin/personal), so no separate capability-flag test exists.
    """
    materialized = materialize_case(case, tmp_path)
    disabled_settings = dataclasses.replace(materialized.settings, **{f"enable_{case.write_scope}_write": False})
    fn = _TOOL_FUNCTIONS[case.tool]
    client = OpenProjectClient(
        disabled_settings, transport=httpx.MockTransport(_handler_rejecting_the_write_request(case))
    )
    try:
        if case.denial_mode == "raises":
            with pytest.raises(RuntimeError, match=r"\[CAPABILITY_DISABLED\]"):
                await fn(FakeContext(client), **materialized.kwargs, confirm=True)
        else:
            result = await fn(FakeContext(client), **materialized.kwargs, confirm=True)
            assert result.items, case.tool
            assert all(not item.success for item in result.items), case.tool
            assert result.succeeded == 0, case.tool
    finally:
        await client.aclose()


# Scopes with no project concept at all (verified: user_service.py,
# group_service.py, user_preferences_service.py, user_working_hours_service.py,
# and user_non_working_time_service.py contain zero ensure_project*/project-
# link-resolution calls) -- OPENPROJECT_WRITE_PROJECTS is meaningless for
# these, so they're excluded from the project-scope denial test below rather
# than given a vacuous pass.
_PROJECTLESS_WRITE_SCOPES = frozenset({"admin", "personal", "user_schedule"})

_PROJECT_SCOPED_CASES = {
    name: case for name, case in WRITE_TOOL_CASES.items() if case.write_scope not in _PROJECTLESS_WRITE_SCOPES
}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", _PROJECT_SCOPED_CASES.values(), ids=list(_PROJECT_SCOPED_CASES.keys()))
async def test_write_tool_denies_when_target_project_outside_write_projects_allowlist(
    case: WriteToolCase, tmp_path
) -> None:
    """OPENPROJECT_WRITE_PROJECTS, not just the enable-flag layer above --
    a project-scoped write tool must still be denied when its target
    project isn't in the write allowlist, even with its write scope fully
    enabled and every other setting left at the case's own permissive
    default."""
    materialized = materialize_case(case, tmp_path)
    denied_settings = dataclasses.replace(materialized.settings, write_projects=("definitely-not-this-project",))
    fn = _TOOL_FUNCTIONS[case.tool]
    client = await started_client(denied_settings, _handler_rejecting_the_write_request(case), _CASE_PROJECTS)
    try:
        if (case.project_denial_mode or case.denial_mode) == "raises":
            with pytest.raises(RuntimeError, match=r"\[PROJECT_SCOPE_DENIED\]"):
                await fn(FakeContext(client), **materialized.kwargs, confirm=True)
        else:
            result = await fn(FakeContext(client), **materialized.kwargs, confirm=True)
            assert result.items, case.tool
            assert all(not item.success for item in result.items), case.tool
            assert result.succeeded == 0, case.tool
    finally:
        await client.aclose()
