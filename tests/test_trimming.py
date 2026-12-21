"""Tests for the context-reduction serialization seam.

The seam (``_to_payload`` + the trimming ``tool()`` wrapper) turns a result
dataclass into a trimmed plain dict: it drops ``payload`` on confirmed writes,
``count``/``truncated`` on list results, keys tagged ``_hidden_keys``, and
applies ``select`` to result rows. ``next_offset`` is never dropped. Whether
``None``-valued fields are elided (empty lists/dicts always survive) depends
on ``elide_none``, derived by the ``tool()`` wrapper from whether the tool's
own signature accepts ``select`` -- select-capable tools keep eliding None
when a field isn't requested, select-incapable tools keep None explicit as
``null`` since there's no way to ask for it back. Every tool is
registered with ``structured_output=False`` and emits the trimmed dict as one
compact JSON text block.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from openproject_ce_mcp import models as m
from openproject_ce_mcp.app.form_result import ValidationFailure
from openproject_ce_mcp.client import OpenProjectClient
from openproject_ce_mcp.config import Settings
from openproject_ce_mcp.presentation import _to_payload
from openproject_ce_mcp.server import create_app
from openproject_ce_mcp.tools import (
    list_meeting_agenda_items,
    list_meeting_outcomes,
    list_work_package_meeting_agenda_items,
)
from openproject_ce_mcp.tools_runtime import _normalize_select
from openproject_ce_mcp.tools_validation import _validate_select


def _wp_summary(**overrides) -> m.WorkPackageSummary:
    defaults = {
        "id": 5,
        "display_id": "DEMO-5",
        "subject": "Subject",
        "type": "Task",
        "status": "New",
        "priority": None,
        "project_phase": None,
        "assignee": None,
        "responsible": None,
        "project": "Demo",
        "version": None,
        "target_versions": [],
        "observed_in_versions": [],
        "sprint": None,
        "start_date": None,
        "due_date": None,
        "description": "desc",
        "has_description": True,
        "description_truncated": False,
        "description_length": 4,
    }
    defaults.update(overrides)
    return m.WorkPackageSummary(**defaults)


def _wp_list(results=None) -> m.WorkPackageListResult:
    results = results if results is not None else [_wp_summary()]
    return m.WorkPackageListResult(
        offset=1,
        limit=20,
        total=len(results),
        count=len(results),
        next_offset=None,
        truncated=False,
        results=results,
    )


def _wp_detail(**overrides) -> m.WorkPackageDetail:
    defaults = {
        "id": 5,
        "display_id": "DEMO-5",
        "subject": "Subject",
        "type": "Task",
        "status": "New",
        "priority": None,
        "project_phase": None,
        "assignee": None,
        "responsible": None,
        "project": "Demo",
        "version": None,
        "target_versions": [],
        "observed_in_versions": [],
        "sprint": None,
        "parent_id": None,
        "parent_display_id": None,
        "start_date": None,
        "due_date": None,
        "lock_version": 1,
        "description": "desc",
    }
    defaults.update(overrides)
    return m.WorkPackageDetail(**defaults)


def _batch_read(items=None) -> m.BatchWorkPackageReadResult:
    items = (
        items
        if items is not None
        else [m.BatchWorkPackageReadItemResult(id=5, index=0, success=True, work_package=_wp_detail(), error=None)]
    )
    return m.BatchWorkPackageReadResult(
        action="batch_read",
        total=len(items),
        succeeded=sum(1 for item in items if item.success),
        failed=sum(1 for item in items if not item.success),
        message="ok",
        results=items,
    )


def _wp_write(*, state: m.WriteResultState) -> m.WorkPackageWriteResult:
    confirmed = state == "confirmed"
    return m.WorkPackageWriteResult(
        action="create",
        state=state,
        ready=True,
        message="ok" if confirmed else "preview",
        work_package_id=9 if confirmed else None,
        project="Demo",
        payload={"subject": "x", "description": {"format": "markdown", "raw": "long text"}},
        validation_errors={},
        # A confirmed write's committed detail is non-None in practice (the
        # server just returned it); preview writes have no detail yet.
        result=_wp_detail(id=9, display_id="DEMO-9") if confirmed else None,
    )


def _wp_write_failed(*, state: m.WriteResultState) -> m.WorkPackageWriteResult:
    """A validation failure as the service builds it: not ready, the errors set, no detail, no work package yet."""
    return m.WorkPackageWriteResult(
        action="create",
        state=state,
        ready=False,
        message="invalid",
        work_package_id=None,
        project="Demo",
        payload={"subject": "x", "description": {"format": "markdown", "raw": "long text"}},
        validation_errors={"type": ValidationFailure("Type is invalid.")},
        result=None,
    )


# ── count / truncated dropped from list results ───────────────────────────────


def test_list_result_drops_count_and_truncated() -> None:
    out = _to_payload(_wp_list())
    # next_offset is a pagination control field and is never elided, even when
    # None (no next page) -- callers page until it comes back null, not until
    # it's absent.
    assert set(out) == {"offset", "limit", "total", "results", "next_offset"}
    assert "count" not in out
    assert "truncated" not in out
    assert out["next_offset"] is None


# ── None-valued fields elided, empty collections kept (Phase 1) ────────────────


def test_none_valued_field_is_elided_when_elide_none_true() -> None:
    detail = _wp_detail(priority=None, category=None, children=[])
    out = _to_payload(detail)  # default elide_none=True
    assert "priority" not in out
    assert "category" not in out
    # Empty list/dict fields are semantically "present but empty", distinct
    # from None ("not applicable") — they must survive regardless.
    assert out["children"] == []

    write_result = _wp_write(state="confirmed")  # validation_errors={} on success
    write_out = _to_payload(write_result)
    assert write_out["validation_errors"] == {}


def test_none_valued_field_kept_explicit_when_not_elide_none() -> None:
    # Tools with no `select` parameter (most single-entity reads, most write
    # results) are registered with elide_none=False, since there is no way
    # for a caller to ask for an elided field back. Simulate that policy
    # directly by passing elide_none=False explicitly -- WorkPackageDetail
    # itself is select-capable now (via get_work_package),
    # but this test exercises the _to_payload mechanism in isolation, not
    # get_work_package's actual registered elide_none policy.
    detail = _wp_detail(priority=None, category=None, children=[])
    out = _to_payload(detail, elide_none=False)
    assert out["priority"] is None
    assert out["category"] is None
    assert out["children"] == []


def test_select_field_with_none_value_stays_explicit_null() -> None:
    # Requesting a field via select guarantees its presence, even when its
    # value is None -- this is how a caller distinguishes "unset" from "not
    # requested". select trims either the top-level row list, or
    # a bare top-level entity directly -- see
    # _to_payload's docstring. This test exercises the row-list case; a
    # list result is used to actually exercise _select_fields via the
    # per-row branch.
    row = _wp_summary(priority=None)
    out = _to_payload(_wp_list(results=[row]), select=frozenset({"id", "priority"}))
    selected_row = out["results"][0]
    assert selected_row["priority"] is None
    assert selected_row["id"] == row.id


def test_unselected_none_field_still_absent_alongside_selected_null() -> None:
    # Contrast case in the same row: a requested None field is explicit null,
    # an unrequested None field remains fully absent.
    row = _wp_summary(priority=None, assignee=None)
    out = _to_payload(_wp_list(results=[row]), select=frozenset({"id", "priority"}))
    selected_row = out["results"][0]
    assert selected_row["priority"] is None
    assert "assignee" not in selected_row


# ── payload dropped only on confirmed writes ──────────────────────────────────


def test_confirmed_write_drops_payload_keeps_result() -> None:
    out = _to_payload(_wp_write(state="confirmed"))
    assert "payload" not in out
    assert "result" in out


def test_preview_write_keeps_payload() -> None:
    out = _to_payload(_wp_write(state="preview"))
    assert "payload" in out


def test_rejected_and_invalid_writes_keep_payload() -> None:
    # Only "confirmed" drops payload -- the other two non-preview states
    # ("rejected"/"invalid", both validation-error outcomes) must keep it too,
    # same as "preview" above.
    assert "payload" in _to_payload(_wp_write_failed(state="rejected"))
    assert "payload" in _to_payload(_wp_write_failed(state="invalid"))


def test_bulk_drops_nested_item_payload_on_confirm() -> None:
    inner = _wp_write(state="confirmed")
    bulk = m.BulkWorkPackageWriteResult(
        action="bulk_create",
        confirmed=True,
        requires_confirmation=False,
        total=1,
        succeeded=1,
        failed=0,
        message="ok",
        items=[m.BulkWorkPackageItemResult(index=0, success=True, error=None, result=inner)],
    )
    out = _to_payload(bulk)
    assert "payload" not in out["items"][0]["result"]
    assert out["items"][0]["result"]["state"] == "confirmed"


# ── select trims result rows ──────────────────────────────────────────────────


def test_select_keeps_only_requested_row_fields() -> None:
    out = _to_payload(_wp_list(), select=frozenset({"id", "subject"}))
    assert sorted(out["results"][0]) == ["id", "subject"]
    # non-row (wrapper) fields are untouched
    assert "offset" in out and "total" in out


def test_select_trims_exact_match_the_same_way_as_a_result_row() -> None:
    wp_list = m.WorkPackageListResult(
        offset=1,
        limit=20,
        total=0,
        count=0,
        next_offset=None,
        truncated=False,
        results=[],
        exact_match=_wp_summary(id=99),
    )
    out = _to_payload(wp_list, select=frozenset({"id", "subject"}))
    assert sorted(out["exact_match"]) == ["id", "subject"]


def test_exact_match_absent_from_payload_when_none() -> None:
    out = _to_payload(_wp_list())
    assert "exact_match" not in out


def test_validate_select_rejects_unknown_field() -> None:
    with pytest.raises(ValueError, match="not a valid WorkPackageSummary field"):
        _validate_select(["id", "bogus"], row_type=m.WorkPackageSummary)


def test_validate_select_rejects_empty() -> None:
    with pytest.raises(ValueError, match="at least one field"):
        _validate_select([], row_type=m.WorkPackageSummary)


def test_validate_select_none_passes() -> None:
    assert _validate_select(None, row_type=m.WorkPackageSummary) is None


def test_validate_select_accepts_meeting_agenda_item_fields() -> None:
    assert _validate_select(["id", "title", "notes"], row_type=m.MeetingAgendaItemSummary) == [
        "id",
        "title",
        "notes",
    ]


def test_validate_select_rejects_unknown_field_for_meeting_agenda_item() -> None:
    with pytest.raises(ValueError, match="not a valid MeetingAgendaItemSummary field"):
        _validate_select(["bogus"], row_type=m.MeetingAgendaItemSummary)


def test_validate_select_accepts_meeting_outcome_fields() -> None:
    assert _validate_select(["id", "kind", "notes"], row_type=m.MeetingOutcomeSummary) == ["id", "kind", "notes"]


def test_validate_select_rejects_unknown_field_for_meeting_outcome() -> None:
    with pytest.raises(ValueError, match="not a valid MeetingOutcomeSummary field"):
        _validate_select(["bogus"], row_type=m.MeetingOutcomeSummary)


def test_meeting_list_tools_accept_select_in_their_signature() -> None:
    """These three tools previously had no select parameter at
    all -- the tool() wrapper (see this module's docstring) derives
    elide_none from `"select" in inspect.signature(fn).parameters`, so this
    is the actual functional gate that determines whether the trimming
    wrapper elides unselected None fields for these tools."""
    import inspect

    for fn in (list_meeting_agenda_items, list_work_package_meeting_agenda_items, list_meeting_outcomes):
        assert "select" in inspect.signature(fn).parameters


def test_normalize_select_shapes_kwarg() -> None:
    assert _normalize_select(None) is None
    assert _normalize_select([]) is None
    assert _normalize_select(["id", " subject "]) == frozenset({"id", "subject"})


# ── select trims the nested work_package on batch reads ──────────────────────


def test_batch_read_select_trims_nested_work_package_fields() -> None:
    out = _to_payload(_batch_read(), select=frozenset({"id", "subject"}))
    row = out["results"][0]
    assert sorted(row["work_package"]) == ["id", "subject"]
    assert row["work_package"]["id"] == 5
    assert row["id"] == 5
    # wrapper fields survive whatever select says when they have a value and are
    # not hidden; error=None on this successful item is elided.
    assert sorted(row) == ["id", "index", "success", "work_package"]


def test_batch_read_select_with_only_wrapper_fields_keeps_the_full_work_package() -> None:
    out = _to_payload(_batch_read(), select=frozenset({"success", "error"}))
    row = out["results"][0]
    assert row["work_package"] == _to_payload(_batch_read())["results"][0]["work_package"]
    assert sorted(row) == ["id", "index", "success", "work_package"]


def test_batch_read_select_id_selects_the_work_package_id() -> None:
    out = _to_payload(_batch_read(), select=frozenset({"id"}))
    assert out["results"][0]["work_package"] == {"id": 5}


def test_batch_read_select_none_returns_full_detail() -> None:
    out = _to_payload(_batch_read())
    assert "description" in out["results"][0]["work_package"]


def test_batch_read_select_skips_failed_items_without_crash() -> None:
    items = [
        m.BatchWorkPackageReadItemResult(id=5, index=0, success=True, work_package=_wp_detail(), error=None),
        m.BatchWorkPackageReadItemResult(id=6, index=1, success=False, work_package=None, error="not found"),
    ]
    out = _to_payload(_batch_read(items=items), select=frozenset({"id", "subject"}))
    assert out["results"][1]["work_package"] is None
    assert out["results"][1]["error"] == "not found"
    assert out["results"][1]["id"] == 6
    assert out["results"][0]["work_package"]["id"] == 5


def test_validate_select_rejects_unknown_field_for_work_package_detail() -> None:
    with pytest.raises(ValueError, match="not a valid WorkPackageDetail field"):
        _validate_select(["bogus"], row_type=m.WorkPackageDetail)


# ── select=["custom_fields"] round-trip ───────────────────────────────


def test_select_custom_fields_keeps_only_that_field_on_list_row() -> None:
    """custom_fields is selectable/hideable only as a whole field, like every
    other WorkPackageSummary field -- confirmed automatic via
    dataclasses.fields(), no special-casing needed in _validate_select."""
    row = _wp_summary(custom_fields={"customField1": "Acme Corp"}, custom_comments={"customField1": "note"})

    out = _to_payload(_wp_list(results=[row]), select=frozenset({"id", "custom_fields"}))

    assert sorted(out["results"][0]) == ["custom_fields", "id"]
    assert out["results"][0]["custom_fields"] == {"customField1": "Acme Corp"}


def test_select_none_returns_custom_fields_and_custom_comments_by_default() -> None:
    row = _wp_summary(custom_fields={"customField1": "Acme Corp"}, custom_comments={"customField1": "note"})

    out = _to_payload(_wp_list(results=[row]))

    assert out["results"][0]["custom_fields"] == {"customField1": "Acme Corp"}
    assert out["results"][0]["custom_comments"] == {"customField1": "note"}


def test_select_custom_fields_round_trips_through_batch_nested_work_package() -> None:
    """get_work_packages'/list_my_open_work_packages' batch shape wraps each
    WorkPackageDetail in a list that trimming recurses through -- select
    must reach custom_fields there too, the same as any other field."""
    detail = _wp_detail(custom_fields={"customField1": "Acme Corp"}, custom_comments={"customField1": "note"})
    items = [m.BatchWorkPackageReadItemResult(id=5, index=0, success=True, work_package=detail, error=None)]

    out = _to_payload(_batch_read(items=items), select=frozenset({"id", "custom_fields"}))

    row = out["results"][0]["work_package"]
    assert sorted(row) == ["custom_fields", "id"]
    assert row["id"] == 5
    assert row["custom_fields"] == {"customField1": "Acme Corp"}


# ── select trims the nested result on bulk writes ────────────────────────────


def _bulk_write(*, items=None, confirm: bool = False) -> m.BulkWorkPackageWriteResult:
    items = (
        items
        if items is not None
        else [m.BulkWorkPackageItemResult(index=0, success=True, error=None, result=_wp_write(state="preview"))]
    )
    failed = sum(1 for item in items if not item.success)
    return m.BulkWorkPackageWriteResult(
        action="bulk_create",
        confirmed=confirm and failed == 0,
        requires_confirmation=not confirm and failed == 0,
        total=len(items),
        succeeded=len(items) - failed,
        failed=failed,
        message="ok",
        items=items,
    )


def test_bulk_select_none_keeps_full_preview_payload() -> None:
    out = _to_payload(_bulk_write())
    assert "payload" in out["items"][0]["result"]


def _confirmed_bulk_write() -> m.BulkWorkPackageWriteResult:
    item = m.BulkWorkPackageItemResult(index=0, success=True, error=None, result=_wp_write(state="confirmed"))
    return _bulk_write(items=[item], confirm=True)


def test_confirmed_bulk_item_never_returns_its_payload_even_when_selected() -> None:
    only_payload = _to_payload(_confirmed_bulk_write(), select=frozenset({"payload"}))
    assert only_payload["items"][0]["result"] == {}

    with_ready = _to_payload(_confirmed_bulk_write(), select=frozenset({"payload", "ready"}))
    assert with_ready["items"][0]["result"] == {"ready": True}


def test_preview_bulk_item_returns_its_payload_when_selected() -> None:
    out = _to_payload(_bulk_write(), select=frozenset({"payload"}))

    assert out["items"][0]["result"] == {"payload": _wp_write(state="preview").payload}


def test_a_preview_bulk_item_selecting_ready_omits_its_payload() -> None:
    out = _to_payload(_bulk_write(), select=frozenset({"ready"}))

    assert out["items"][0]["result"] == {"ready": True}


@pytest.mark.parametrize("state", ["rejected", "invalid"])
def test_a_rejected_or_invalid_bulk_item_returns_its_payload_when_selected(state: m.WriteResultState) -> None:
    failed = _wp_write_failed(state=state)
    item = m.BulkWorkPackageItemResult(index=0, success=False, error=failed.message, result=failed)

    out = _to_payload(_bulk_write(items=[item]), select=frozenset({"payload"}))

    assert out["items"][0]["result"] == {"payload": failed.payload}


def test_bulk_select_with_only_wrapper_fields_keeps_the_full_nested_result() -> None:
    out = _to_payload(_bulk_write(), select=frozenset({"index", "success"}))
    item = out["items"][0]
    assert item["result"] == _to_payload(_bulk_write())["items"][0]["result"]
    assert sorted(item) == ["index", "result", "success"]


def test_bulk_select_trims_nested_result_fields() -> None:
    out = _to_payload(_bulk_write(), select=frozenset({"ready", "work_package_id"}))
    row = out["items"][0]
    # work_package_id is None on this preview-write fixture, but selecting it
    # now guarantees its presence as an explicit null.
    assert sorted(row["result"]) == ["ready", "work_package_id"]
    assert row["result"]["work_package_id"] is None
    # wrapper fields always survive regardless of select, but None-valued ones
    # (error=None on this successful item) are still elided -- wrapper fields
    # are never select-targetable.
    assert sorted(row) == ["index", "result", "success"]


def test_bulk_select_skips_failed_items_without_crash() -> None:
    items = [
        m.BulkWorkPackageItemResult(index=0, success=True, error=None, result=_wp_write(state="preview")),
        m.BulkWorkPackageItemResult(index=1, success=False, error="boom", result=None),
    ]
    out = _to_payload(_bulk_write(items=items), select=frozenset({"ready", "work_package_id"}))
    assert out["items"][1]["result"] is None
    assert out["items"][1]["error"] == "boom"


# ── select reaches the written work package as result.<field> ─────────────────


def _confirmed_item(**detail_overrides) -> m.BulkWorkPackageItemResult:
    write = _wp_write(state="confirmed")
    if detail_overrides:
        write.result = _wp_detail(id=9, display_id="DEMO-9", **detail_overrides)
    return m.BulkWorkPackageItemResult(index=0, success=True, error=None, result=write)


def _bulk_item_result(item: m.BulkWorkPackageItemResult, select: set[str]) -> object:
    confirm = item.result is not None and item.result.state == "confirmed"
    return _to_payload(_bulk_write(items=[item], confirm=confirm), select=frozenset(select))["items"][0]["result"]


def test_bulk_select_picks_written_work_package_fields_by_path() -> None:
    selected = _bulk_item_result(_confirmed_item(), {"work_package_id", "result.status", "result.subject"})

    assert selected == {"work_package_id": 9, "result": {"status": "New", "subject": "Subject"}}


def test_bulk_select_path_keeps_a_requested_null_field() -> None:
    assert _bulk_item_result(_confirmed_item(), {"result.version"}) == {"result": {"version": None}}


def test_bulk_select_path_on_a_preview_reports_the_missing_work_package_as_null() -> None:
    item = m.BulkWorkPackageItemResult(index=0, success=True, error=None, result=_wp_write(state="preview"))

    assert _bulk_item_result(item, {"ready", "result.status"}) == {"ready": True, "result": None}


def test_bulk_select_whole_result_wins_over_a_path_into_it() -> None:
    selected = _bulk_item_result(_confirmed_item(), {"result", "result.status"})

    assert selected == {"result": _to_payload(_wp_detail(id=9, display_id="DEMO-9"))}


def test_bulk_select_bare_and_prefixed_project_name_different_levels() -> None:
    item = _confirmed_item(project="Inner")

    assert _bulk_item_result(item, {"project"}) == {"project": "Demo"}
    assert _bulk_item_result(item, {"result.project"}) == {"result": {"project": "Inner"}}


def test_bulk_select_path_respects_hidden_keys_of_the_written_work_package() -> None:
    item = _confirmed_item()
    object.__setattr__(item.result.result, "_hidden_keys", frozenset({"subject"}))

    assert _bulk_item_result(item, {"result.subject", "result.status"}) == {"result": {"status": "New"}}


def test_confirmed_write_never_returns_its_payload_even_when_selected() -> None:
    assert _bulk_item_result(_confirmed_item(), {"payload"}) == {}
    assert _bulk_item_result(_confirmed_item(), {"payload", "result.status"}) == {"result": {"status": "New"}}


def test_preview_write_returns_its_payload_when_selected() -> None:
    item = m.BulkWorkPackageItemResult(index=0, success=True, error=None, result=_wp_write(state="preview"))

    assert _bulk_item_result(item, {"payload"}) == {"payload": _wp_write(state="preview").payload}


def test_bulk_select_path_keeps_both_failure_shapes() -> None:
    rejected = m.WorkPackageWriteResult(
        action="create",
        state="rejected",
        ready=False,
        message="rejected",
        work_package_id=None,
        project="Demo",
        payload={"subject": ""},
        validation_errors={"subject": ValidationFailure("can't be blank")},
        result=None,
    )
    items = [
        m.BulkWorkPackageItemResult(index=0, success=False, error=None, result=rejected),
        m.BulkWorkPackageItemResult(index=1, success=False, error="boom", result=None),
    ]

    out = _to_payload(_bulk_write(items=items), select=frozenset({"validation_errors", "result.status"}))

    assert out["items"][0] == {
        "index": 0,
        "success": False,
        "result": {
            "validation_errors": {"subject": {"message": "can't be blank", "error_codes": []}},
            "result": None,
        },
    }
    assert out["items"][1] == {"index": 1, "success": False, "error": "boom", "result": None}


def test_validate_select_rejects_unknown_field_for_work_package_write_result() -> None:
    with pytest.raises(ValueError, match="not a valid WorkPackageWriteResult field"):
        _validate_select(["bogus"], row_type=m.WorkPackageWriteResult)


# ── forward-compat: _hidden_keys removed entirely ─────────────────────────────


def test_hidden_keys_attribute_removes_keys() -> None:
    row = _wp_summary()
    object.__setattr__(row, "_hidden_keys", frozenset({"description"}))
    out = _to_payload(_wp_list(results=[row]))
    assert "description" not in out["results"][0]
    assert "_hidden_keys" not in out["results"][0]


# ── passthrough: non-dataclass results are untouched ──────────────────────────


def test_non_dataclass_passthrough() -> None:
    assert _to_payload({"a": 1, "payload": {"x": 1}}) == {"a": 1, "payload": {"x": 1}}
    assert _to_payload([1, 2, 3]) == [1, 2, 3]
    assert _to_payload("text") == "text"


# ── registration: trimmed tools drop their output schema ──────────────────────


def _make_settings(**overrides) -> Settings:
    defaults = {
        "base_url": "https://op.example.com",
        "api_token": SecretStr("token"),
        "timeout": 12,
        "verify_ssl": True,
        "default_page_size": 20,
        "max_page_size": 50,
        "max_results": 100,
        "log_level": "WARNING",
        "enable_work_package_write": True,
        "enable_admin_read": True,
        "read_projects": ("*",),
        "write_projects": ("*",),
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _tools(mcp) -> dict:
    return {t.name: t for t in mcp._tool_manager.list_tools()}


def test_trimmed_tools_have_no_output_schema() -> None:
    tools = _tools(create_app(_make_settings()))
    for name in [
        "list_work_packages",
        "search_work_packages",
        "list_projects",
        "list_users",
        "create_work_package",
        "update_work_package",
        "bulk_create_work_packages",
        "update_relation",
        "get_work_packages",
        # now select-capable, hence trimmed.
        "get_work_package",
        "list_actions",
        "list_capabilities",
    ]:
        assert tools[name].output_schema is None, name


def test_list_tools_expose_select_param() -> None:
    tools = _tools(create_app(_make_settings()))
    for name in [
        "list_work_packages",
        "search_work_packages",
        "list_projects",
        "list_users",
        "get_work_packages",
        "bulk_create_work_packages",
        "bulk_update_work_packages",
        "get_work_package",
        "list_actions",
        "list_capabilities",
    ]:
        assert "select" in json.dumps(tools[name].parameters), name


# ── select is actually threaded through the registered wrapper ───────────────
#
# The test above only proves `select` is *published* in a tool's schema. It
# does NOT prove tools_runtime.py's register_selected_tools() trimming wrapper
# actually *reads* the kwarg and applies it via _to_payload -- and the
# _to_payload unit tests further up only prove the mechanism works in
# isolation, not that it's really wired up for these two tools. This test
# calls the real registered callable (`Tool.fn`, confirmed by inspection to be
# the `trimming` wrapper from register_selected_tools, not the raw tool
# function -- it returns the compact JSON text, not a dataclass) through a real
# OpenProjectClient, so
# it's the one assertion that proves the full path end-to-end. One bulk tool
# is enough: both share the same return type and the same generic wrapper
# mechanism: their own signatures/validators are already covered separately
# above.


@dataclass
class _FakeAppContext:
    client: OpenProjectClient


class _FakeContext:
    def __init__(self, client: OpenProjectClient) -> None:
        self.request_context = SimpleNamespace(lifespan_context=_FakeAppContext(client=client))


async def _emitted(fn, *args, **kwargs):
    """Call a registered tool and parse what it emits: the wrapper hands the SDK one compact JSON string."""
    text = await fn(*args, **kwargs)
    assert isinstance(text, str)  # proves the trimming seam ran, not a raw dataclass or a dict for the SDK
    assert "\n" not in text
    return json.loads(text)


@pytest.mark.asyncio
async def test_bulk_create_work_packages_select_is_threaded_through_the_registered_wrapper() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/v3/projects/demo":
            return httpx.Response(
                200,
                json={"_type": "Project", "id": 1, "name": "Demo", "identifier": "demo", "_links": {}},
                request=request,
            )
        if request.method == "GET" and request.url.path == "/api/v3/projects/1/types":
            return httpx.Response(200, json={"_embedded": {"elements": [{"id": 7, "name": "Task"}]}}, request=request)
        if request.method == "POST" and request.url.path == "/api/v3/projects/1/work_packages/form":
            body = json.loads(request.content)
            return httpx.Response(
                200,
                json={"_type": "Form", "_embedded": {"payload": body, "validationErrors": {}}},
                request=request,
            )
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    settings = _make_settings()
    client = OpenProjectClient(settings, transport=httpx.MockTransport(handler))
    fn = _tools(create_app(settings))["bulk_create_work_packages"].fn

    result = await _emitted(
        fn,
        _FakeContext(client),
        items=[{"project": "demo", "type": "Task", "subject": "WP 1"}],
        select=["ready", "work_package_id"],
        confirm=False,
    )

    row = result["items"][0]
    # This is a confirm=False preview, so work_package_id is None (not yet
    # created), but selecting it now guarantees its presence as an explicit
    # null.
    assert sorted(row["result"]) == ["ready", "work_package_id"]
    assert row["result"]["work_package_id"] is None
    # wrapper fields always survive regardless of select, but None-valued ones
    # (error=None on this successful item) are still elided -- wrapper fields
    # are never select-targetable.
    assert sorted(k for k in row if k != "result") == ["index", "success"]

    path_result = await _emitted(
        fn,
        _FakeContext(client),
        items=[{"project": "demo", "type": "Task", "subject": "WP 1"}],
        select=["ready", "result.status"],
        confirm=False,
    )

    assert path_result["items"][0]["result"] == {"ready": True, "result": None}

    await client.aclose()


@pytest.mark.asyncio
async def test_a_confirmed_bulk_create_returns_lean_items_through_the_registered_wrapper() -> None:
    created = {
        "id": 77,
        "displayId": "DEMO-77",
        "subject": "WP 1",
        "lockVersion": 1,
        "createdAt": "2026-11-02T20:22:38.520Z",
        "updatedAt": "2026-11-02T20:22:38.520Z",
        "_links": {
            "self": {"href": "/api/v3/work_packages/77"},
            "project": {"href": "/api/v3/projects/1", "title": "Demo"},
            "status": {"href": "/api/v3/statuses/1", "title": "New"},
            "type": {"href": "/api/v3/types/7", "title": "Task"},
            "author": {"href": "/api/v3/users/3", "title": "Ada"},
        },
    }

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/v3/projects/demo":
            return httpx.Response(
                200,
                json={"_type": "Project", "id": 1, "name": "Demo", "identifier": "demo", "_links": {}},
                request=request,
            )
        if request.method == "GET" and request.url.path == "/api/v3/projects/1/types":
            return httpx.Response(200, json={"_embedded": {"elements": [{"id": 7, "name": "Task"}]}}, request=request)
        if request.method == "POST" and request.url.path == "/api/v3/projects/1/work_packages/form":
            body = json.loads(request.content)
            return httpx.Response(
                200,
                json={"_type": "Form", "_embedded": {"payload": body, "validationErrors": {}}},
                request=request,
            )
        if request.method == "POST" and request.url.path == "/api/v3/work_packages":
            return httpx.Response(201, json=created, request=request)
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    settings = _make_settings()
    client = OpenProjectClient(settings, transport=httpx.MockTransport(handler))
    fn = _tools(create_app(settings))["bulk_create_work_packages"].fn
    items = [{"project": "demo", "type": "Task", "subject": "WP 1"} for _ in range(40)]

    lean = await _emitted(fn, _FakeContext(client), items=items, confirm=True)
    selected = await _emitted(
        fn, _FakeContext(client), items=items, select=["work_package_id", "state", "result"], confirm=True
    )

    assert max(len(json.dumps(item, separators=(",", ":"))) for item in lean["items"]) < 300
    assert lean["items"][0] == {
        "index": 0,
        "success": True,
        "result": {
            "state": "confirmed",
            "work_package_id": 77,
            "result": {"display_id": "DEMO-77", "status": "New"},
        },
    }
    assert set(selected["items"][0]["result"]["result"]) > {"display_id", "status", "created_at", "author", "subject"}

    await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool_name", "service_method", "items"),
    [
        ("bulk_create_work_packages", "bulk_create", [{"project": "demo", "type": "Task", "subject": "WP 1"}]),
        ("bulk_update_work_packages", "bulk_update", [{"work_package_id": 9, "subject": "WP 1"}]),
    ],
)
async def test_a_confirmed_bulk_write_hides_its_payload_through_the_registered_wrapper(
    tool_name: str, service_method: str, items: list[dict]
) -> None:
    async def stub(*, items, confirm):
        return _bulk_write(items=[_confirmed_item()], confirm=True)

    client = SimpleNamespace(work_package=SimpleNamespace(**{service_method: stub}))
    fn = _tools(create_app(_make_settings()))[tool_name].fn

    emitted = await _emitted(fn, _FakeContext(client), items=items, select=["payload", "ready"], confirm=True)

    assert emitted["items"][0]["result"] == {"ready": True}


# ── elide_none is derived from the tool's own signature, not its return type ─
#
# 14 list tools (e.g. list_statuses) return a `results`-bearing dataclass but
# have no `select` parameter at all -- a caller has no way to ask for an
# elided field back. If elide_none were derived from the return type's shape
# (row_field_name is not None) rather than the tool's real signature, these
# would be wrongly treated as select-driven and their None fields would be
# permanently unrecoverable. This must be proven end-to-end through the
# registered wrapper, not just by calling _to_payload with a manually-set
# flag, since only the wrapper actually inspects the tool's signature.


@pytest.mark.asyncio
async def test_select_less_list_tool_keeps_null_fields_through_registered_wrapper() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v3/statuses":
            return httpx.Response(
                200,
                json={
                    "_embedded": {
                        "elements": [
                            {
                                "id": 1,
                                "name": "New",
                                "isDefault": True,
                                "isClosed": False,
                                # color omitted -> normalizes to None; there is
                                # no `select` param on list_statuses, so this
                                # None field must stay explicit, not elided.
                                "position": 1,
                            }
                        ]
                    }
                },
                request=request,
            )
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    settings = _make_settings()
    client = OpenProjectClient(settings, transport=httpx.MockTransport(handler))
    fn = _tools(create_app(settings))["list_statuses"].fn

    result = await _emitted(fn, _FakeContext(client))

    assert "select" not in json.dumps(_tools(create_app(settings))["list_statuses"].parameters)
    assert result["results"][0]["color"] is None
    await client.aclose()


@pytest.mark.asyncio
async def test_select_capable_list_tool_still_elides_none_without_select_through_registered_wrapper() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/v3/work_packages":
            return httpx.Response(
                200,
                json={
                    "total": 1,
                    "count": 1,
                    "_embedded": {
                        "elements": [
                            {
                                "id": 5,
                                "subject": "Subject",
                                # priority omitted -> normalizes to None; list_work_packages
                                # has a `select` param, so without `select` this must still
                                # be elided (unlike the select-less list_statuses above).
                                "_links": {
                                    "self": {"href": "/api/v3/work_packages/5", "title": "DEMO-5"},
                                    "type": {"title": "Task"},
                                    "status": {"title": "New"},
                                    "project": {"href": "/api/v3/projects/1", "title": "Demo"},
                                },
                            }
                        ]
                    },
                    "_links": {},
                },
                request=request,
            )
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    settings = _make_settings()
    client = OpenProjectClient(settings, transport=httpx.MockTransport(handler))
    fn = _tools(create_app(settings))["list_work_packages"].fn

    result = await _emitted(fn, _FakeContext(client))

    # Contrast: list_work_packages DOES expose select, so its baseline
    # (no select passed) elide_none policy is True -- next_offset is still
    # always present regardless.
    assert "next_offset" in result
    assert "priority" not in result["results"][0]
    await client.aclose()
    assert result["next_offset"] is None


# ── elide_none is threaded unchanged through recursion, not re-derived ───────


def test_select_capable_tool_without_select_still_elides_nested_row_none_fields() -> None:
    # list_work_packages is select-capable; called without select, its nested
    # WorkPackageSummary rows must keep eliding None fields (unchanged Rule 2
    # behavior) -- elide_none is not re-evaluated per recursion level based on
    # whether the nested type itself has a results/items field.
    row = _wp_summary(priority=None)
    out = _to_payload(_wp_list(results=[row]), elide_none=True)
    assert "priority" not in out["results"][0]


# ── next_offset survives on a type that does not inherit PageResult ──────────


def test_notification_list_keeps_null_next_offset() -> None:
    result = m.NotificationListResult(count=0, total=0, truncated=False, next_offset=None, results=[])
    assert _to_payload(result)["next_offset"] is None


# ── hidden fields take precedence over select ─────────────────────────────────


def test_hidden_field_stays_absent_even_when_selected() -> None:
    row = _wp_summary()
    object.__setattr__(row, "_hidden_keys", frozenset({"priority"}))
    out = _to_payload(_wp_list(results=[row]), select=frozenset({"id", "priority"}))
    assert "priority" not in out["results"][0]
    assert "id" in out["results"][0]


# ── select on a bare top-level entity ───────────────────────


def test_top_level_select_trims_bare_dataclass_fields() -> None:
    # WorkPackageDetail has no results/items field -- this exercises the new
    # row_field_name-is-None branch in _to_payload directly, independent of
    # whether get_work_package itself is wired up (see the registered-wrapper
    # test below for that).
    detail = _wp_detail(priority=None)
    out = _to_payload(detail, select=frozenset({"id", "subject", "priority"}))
    assert sorted(out) == ["id", "priority", "subject"]
    assert out["priority"] is None  # selected None field stays an explicit null
    assert "description" not in out  # unselected field fully absent


def test_top_level_select_respects_hidden_keys() -> None:
    detail = _wp_detail()
    object.__setattr__(detail, "_hidden_keys", frozenset({"subject"}))
    out = _to_payload(detail, select=frozenset({"id", "subject"}))
    assert "subject" not in out
    assert "id" in out


def test_validate_select_rejects_unknown_field_for_action_summary() -> None:
    with pytest.raises(ValueError, match="not a valid ActionSummary field"):
        _validate_select(["bogus"], row_type=m.ActionSummary)


def test_validate_select_rejects_unknown_field_for_capability_summary() -> None:
    with pytest.raises(ValueError, match="not a valid CapabilitySummary field"):
        _validate_select(["bogus"], row_type=m.CapabilitySummary)


@pytest.mark.asyncio
async def test_get_work_package_select_is_threaded_through_the_registered_wrapper() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/v3/work_packages/5":
            return httpx.Response(
                200,
                json={
                    "id": 5,
                    "_type": "WorkPackage",
                    "subject": "Subject",
                    "lockVersion": 1,
                    "description": {"raw": "desc"},
                    "createdAt": "2026-01-01T00:00:00Z",
                    "updatedAt": "2026-01-02T00:00:00Z",
                    "_links": {
                        "type": {"title": "Task"},
                        "status": {"title": "New"},
                        "project": {"href": "/api/v3/projects/1", "title": "Demo Project"},
                    },
                },
                request=request,
            )
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    settings = _make_settings()
    client = OpenProjectClient(settings, transport=httpx.MockTransport(handler))
    fn = _tools(create_app(settings))["get_work_package"].fn

    result = await _emitted(fn, _FakeContext(client), work_package_id=5, select=["id", "subject"])

    assert sorted(result) == ["id", "subject"]

    await client.aclose()


@pytest.mark.asyncio
async def test_get_work_package_include_allowed_statuses_is_threaded_through_the_registered_wrapper() -> None:
    posted: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/v3/work_packages/5":
            return httpx.Response(
                200,
                json={
                    "id": 5,
                    "_type": "WorkPackage",
                    "subject": "Subject",
                    "lockVersion": 1,
                    "_links": {"project": {"href": "/api/v3/projects/1", "title": "Demo Project"}},
                },
                request=request,
            )
        if request.method == "POST" and request.url.path == "/api/v3/work_packages/5/form":
            posted.append(request.url.path)
            statuses = [{"name": "New", "_links": {"self": {"href": "/api/v3/statuses/1", "title": "New"}}}]
            form = {
                "_embedded": {
                    "payload": {},
                    "validationErrors": {},
                    "schema": {"status": {"_embedded": {"allowedValues": statuses}}},
                }
            }
            return httpx.Response(200, json=form, request=request)
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    settings = _make_settings()
    client = OpenProjectClient(settings, transport=httpx.MockTransport(handler))
    fn = _tools(create_app(settings))["get_work_package"].fn

    without = await _emitted(fn, _FakeContext(client), work_package_id=5, select=["id", "allowed_statuses"])
    with_statuses = await _emitted(
        fn, _FakeContext(client), work_package_id=5, include_allowed_statuses=True, select=["id", "allowed_statuses"]
    )

    assert without == {"id": 5, "allowed_statuses": None}
    assert with_statuses == {
        "id": 5,
        "allowed_statuses": [{"id": 1, "title": "New", "href": "/api/v3/statuses/1"}],
    }
    assert posted == ["/api/v3/work_packages/5/form"]

    await client.aclose()


# ── single-entity reads keep their other null fields when a field is hidden ──


def test_single_entity_read_keeps_other_null_fields_when_hide_config_active() -> None:
    # A select-less single-entity read (e.g. get_current_user) is registered with
    # elide_none=False, so it is routed through
    # _to_payload with elide_none=False (Rule 1 applies) purely to drop a
    # hidden key -- its other None fields must stay explicit, not newly
    # start being elided as a side effect of field-hiding being on.
    # WorkPackageDetail is just this test's fixture type here -- it exercises
    # _to_payload directly, independent of get_work_package's own
    # registration (which is now select-capable, elide_none=True;
    # unrelated to what this test verifies).
    detail = _wp_detail(priority=None, category=None)
    object.__setattr__(detail, "_hidden_keys", frozenset({"lock_version"}))
    out = _to_payload(detail, elide_none=False)
    assert "lock_version" not in out
    assert out["priority"] is None
    assert out["category"] is None


# ── ContentBundle: native content blocks alongside a trimmed body ─────────────


def test_returns_content_bundle_reads_string_and_union_annotations() -> None:
    from openproject_ce_mcp.presentation import ContentBundle
    from openproject_ce_mcp.tools_runtime import _returns_content_bundle

    async def bare() -> ContentBundle:  # string annotation (from __future__ import annotations)
        raise NotImplementedError

    async def union() -> m.AttachmentListResult | ContentBundle:
        raise NotImplementedError

    async def plain() -> m.AttachmentListResult:
        raise NotImplementedError

    assert _returns_content_bundle(bare) is True
    assert _returns_content_bundle(union) is True
    assert _returns_content_bundle(plain) is False


# ── error categorization must protect the trimming/serialization stage too ────


@pytest.mark.asyncio
async def test_trimming_stage_failure_is_sanitized_and_logged_as_an_error(caplog, monkeypatch) -> None:
    """Regression: _categorize_tool_errors wraps the trimming wrapper as a
    whole (not just the raw tool function it trims) -- a failure inside
    _to_payload/json.dumps (the trimming stage itself, e.g. a serialization
    bug) must go through the same [INTERNAL_ERROR] sanitization backstop as
    a bug in the tool body, and the structured log must record "error" for
    that call, never "success" for a call whose response was never actually
    produced. Before this fix, _categorize_tool_errors wrapped only the raw
    tool function, so a trimming-stage failure logged success (the raw
    function had already returned) and then raised an uncoded, unsanitized
    exception past every guarantee this module otherwise provides."""
    import logging

    from openproject_ce_mcp import tools_runtime

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v3/statuses":
            return httpx.Response(
                200,
                json={"_embedded": {"elements": [{"id": 1, "name": "New", "isDefault": True, "isClosed": False}]}},
                request=request,
            )
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    def broken_to_payload(value, *, select=None, elide_none=True):
        raise RuntimeError("simulated serialization bug: /etc/secrets/internal.yaml")

    monkeypatch.setattr(tools_runtime, "_to_payload", broken_to_payload)

    settings = _make_settings()
    client = OpenProjectClient(settings, transport=httpx.MockTransport(handler))
    fn = _tools(create_app(settings))["list_statuses"].fn

    with caplog.at_level(logging.WARNING, logger=tools_runtime.LOGGER.name):
        with pytest.raises(RuntimeError, match=r"^\[INTERNAL_ERROR\] An internal error occurred\.$") as exc_info:
            await fn(_FakeContext(client))
    await client.aclose()

    assert "/etc/secrets" not in str(exc_info.value)
    structured = [r.structured for r in caplog.records if hasattr(r, "structured")]
    assert len(structured) == 1
    assert structured[0]["status"] == "error"
    assert structured[0]["error_code"] == "INTERNAL_ERROR"


def test_a_validation_failure_serialises_as_message_and_a_list_of_codes() -> None:
    rejected = m.WorkPackageWriteResult(
        action="create",
        state="rejected",
        ready=False,
        message="rejected",
        work_package_id=None,
        project="Demo",
        payload={"subject": ""},
        validation_errors={
            "subject": ValidationFailure("can't be blank", ("PropertyConstraintViolation",)),
            "id": ValidationFailure("read-only", ("PropertyIsReadOnly", "PropertyConstraintViolation")),
            "free": ValidationFailure("no code"),
        },
        result=None,
    )

    assert _to_payload(rejected)["validation_errors"] == {
        "subject": {"message": "can't be blank", "error_codes": ["PropertyConstraintViolation"]},
        "id": {"message": "read-only", "error_codes": ["PropertyIsReadOnly", "PropertyConstraintViolation"]},
        "free": {"message": "no code", "error_codes": []},
    }
