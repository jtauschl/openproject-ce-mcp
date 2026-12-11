from __future__ import annotations

import dataclasses

import pytest
from _client_test_helpers import make_settings
from _work_package_target_helpers import resolved_record

from openproject_ce_mcp import policy_observation
from openproject_ce_mcp.app.errors import (
    InvalidInputError,
    OpenProjectServerError,
    PermissionDeniedError,
    ProjectScopeDeniedError,
)
from openproject_ce_mcp.app.policies import scope as scope_policy
from openproject_ce_mcp.app.ports.relation_api import RelationRecord
from openproject_ce_mcp.app.ports.work_package_ref import ResolvedRecord
from openproject_ce_mcp.app.services.relation_service import RelationService
from openproject_ce_mcp.models import RelationSummary

PROJECT_ID_TO_IDENTIFIER = {1: "demo", 20: "other"}
FROM_HREF = "/api/v3/work_packages/1"
TO_HREF = "/api/v3/work_packages/2"
INSIDE_PROJECT = {"href": "/api/v3/projects/1"}
OUTSIDE_PROJECT = {"href": "/api/v3/projects/20"}


def _summary(
    relation_id: int = 7,
    *,
    relation_type: str = "blocks",
    description: str | None = None,
    from_id: int | None = 1,
    from_subject: str | None = "Task A",
    to_id: int | None = 2,
    to_subject: str | None = "Task B",
) -> RelationSummary:
    return RelationSummary(
        id=relation_id,
        type=relation_type,
        description=description,
        from_id=from_id,
        from_subject=from_subject,
        to_id=to_id,
        to_subject=to_subject,
    )


def _record(
    relation_id: int = 7,
    *,
    from_href: str | None = "/api/v3/work_packages/1",
    to_href: str | None = "/api/v3/work_packages/2",
    summary: RelationSummary | None = None,
) -> RelationRecord:
    resolved_summary = summary or _summary(relation_id)
    from_link = {"href": from_href} if from_href is not None else None
    to_link = {"href": to_href} if to_href is not None else None
    return RelationRecord(summary=lambda: resolved_summary, from_link=from_link, to_link=to_link)


def _record_that_crashes_if_normalized(
    relation_id: int, *, from_href: str | None, to_href: str | None
) -> RelationRecord:
    """A record whose .summary() raises -- for proving list methods never
    normalize a record they have already decided to filter out. Mirrors the
    real HttpxRelationApi's actual failure mode: normalize_relation crashes
    with a KeyError on a payload missing "id", not a made-up test-only
    exception type."""

    def _boom() -> RelationSummary:
        raise AssertionError(
            f"summary() must never be called for relation {relation_id} once "
            "it has been filtered out by the allowlist check"
        )

    from_link = {"href": from_href} if from_href is not None else None
    to_link = {"href": to_href} if to_href is not None else None
    return RelationRecord(summary=_boom, from_link=from_link, to_link=to_link)


class _FakeRelationApi:
    def __init__(self, records: list[RelationRecord] | None = None, *, relation_id: int = 7) -> None:
        self._list_records = records if records is not None else [_record(relation_id)]
        self._by_id = {relation_id: self._list_records[0]} if len(self._list_records) == 1 else None
        self.fetch_page_calls: list[tuple[int, int, str | None]] = []
        self.get_calls: list[int] = []
        self.create_calls: list[tuple[str, dict]] = []
        self.update_calls: list[tuple[int, dict]] = []
        self.delete_calls: list[int] = []

    def to_record(self, payload: dict) -> RelationRecord:
        # Only used by the Service to re-derive a record from a raw page
        # element -- tests drive fetch_page's raw payloads directly, so this
        # must round-trip whatever _record()-shaped dict fetch_page returns.
        return payload["__record__"]

    async def fetch_page(self, *, offset: int, page_size: int, filters: str | None) -> dict:
        self.fetch_page_calls.append((offset, page_size, filters))
        # fetch_bounded_and_paginate's seen-ids guard reads element["id"]
        # directly off the raw dict, before to_record ever runs -- give each
        # element a distinct id. to_record (below) unwraps "__record__" back
        # to the real RelationRecord, ignoring "id" entirely.
        start = (offset - 1) * page_size
        page_records = self._list_records[start : start + page_size]
        elements = [{"id": start + i, "__record__": r} for i, r in enumerate(page_records)]
        return {"total": len(self._list_records), "_embedded": {"elements": elements}}

    async def get(self, relation_id: int) -> RelationRecord:
        self.get_calls.append(relation_id)
        assert self._by_id is not None, "get() needs a single-record fake"
        return self._by_id[relation_id]

    async def create(self, work_package_ref: str, payload: dict) -> RelationRecord:
        self.create_calls.append((work_package_ref, payload))
        return _record(650, summary=_summary(650, to_id=55))

    async def update(self, relation_id: int, payload: dict) -> RelationRecord:
        self.update_calls.append((relation_id, payload))
        assert self._by_id is not None, "update() needs a single-record fake constructed with relation_id="
        return self._by_id[relation_id]

    async def delete(self, relation_id: int) -> None:
        self.delete_calls.append(relation_id)


class _FakeWorkPackageLookupApi:
    def __init__(
        self,
        project_link: dict | None = None,
        *,
        by_id: dict[str, dict] | None = None,
        by_href: dict[str, dict] | None = None,
    ) -> None:
        self._project_link = project_link or {"href": "/api/v3/projects/1"}
        self._by_id = by_id
        self._by_href = by_href or {}
        self.get_calls: list[str] = []
        self.get_by_href_calls: list[str] = []

    async def get(self, work_package_ref: str) -> dict:
        self.get_calls.append(work_package_ref)
        if self._by_id is not None:
            return self._by_id[work_package_ref]
        return {"id": 42, "_links": {"project": self._project_link}}

    async def get_by_href(self, href: str) -> dict:
        self.get_by_href_calls.append(href)
        return {"_links": {"project": self._by_href.get(href, self._project_link)}}


def _resolve_work_package_record_ok(resolved_id: int = 55):
    calls: list[tuple[int | str, bool]] = []

    async def resolve(work_package_ref: int | str, *, write: bool = False) -> ResolvedRecord:
        calls.append((work_package_ref, write))
        return resolved_record(resolved_id)

    resolve.calls = calls  # type: ignore[attr-defined]
    return resolve


def _work_package_project_allowed_bulk_from(allowed_hrefs: set[str], *, errors: dict[str, Exception] | None = None):
    """Fake `WorkPackageProjectAllowedBulkCheck`: mirrors
    `WorkPackageResolver.project_links_allowed`'s real contract (dedupe,
    cache-aware, only successful bools written back to `context`) closely
    enough for Service-level tests -- concurrency itself is exercised at the
    resolver level (test_app_work_package_resolver.py), not re-proven here.
    `errors` lets a test force specific hrefs to resolve as a captured
    Exception outcome instead of a bool."""
    calls: list[list[str]] = []
    error_map = errors or {}

    async def check(hrefs, *, context) -> dict[str, bool | Exception]:
        unique = list(dict.fromkeys(hrefs))
        calls.append(unique)
        outcomes: dict[str, bool | Exception] = {}
        for href in unique:
            cached = context.get(href)
            if cached is not None:
                outcomes[href] = cached
                continue
            if href in error_map:
                outcomes[href] = error_map[href]
                continue
            allowed = href in allowed_hrefs
            context.set(href, allowed)
            outcomes[href] = allowed
        return outcomes

    check.calls = calls  # type: ignore[attr-defined]
    return check


def _service(
    *,
    api: _FakeRelationApi | None = None,
    work_package_lookup_api: _FakeWorkPackageLookupApi | None = None,
    settings=None,
    resolve_work_package_record=None,
    work_package_project_allowed_bulk=None,
) -> RelationService:
    return RelationService(
        api=api or _FakeRelationApi(),
        work_package_lookup_api=work_package_lookup_api or _FakeWorkPackageLookupApi(),
        settings=settings or make_settings(),
        project_id_to_identifier=PROJECT_ID_TO_IDENTIFIER,
        resolve_work_package_record=resolve_work_package_record or _resolve_work_package_record_ok(),
        work_package_project_allowed_bulk=work_package_project_allowed_bulk
        or _work_package_project_allowed_bulk_from({"/api/v3/work_packages/1", "/api/v3/work_packages/2"}),
        api_prefix="/api/v3/",
    )


# --- list_all / list_for_work_package ------------------------------------------


@pytest.mark.asyncio
async def test_list_all_returns_relations_under_wide_open_allowlist() -> None:
    api = _FakeRelationApi()
    settings = dataclasses.replace(make_settings(), read_projects=("*",))
    service = _service(api=api, settings=settings)

    result = await service.list_all()

    assert result.count == 1
    assert result.results[0].id == 7


@pytest.mark.asyncio
async def test_list_all_filters_by_read_allowlist_both_sides() -> None:
    """Drops a relation if EITHER linked work package is outside the allowlist."""
    kept = _record(1, from_href="/api/v3/work_packages/10", to_href="/api/v3/work_packages/11")
    dropped_source = _record_that_crashes_if_normalized(
        2, from_href="/api/v3/work_packages/20", to_href="/api/v3/work_packages/10"
    )
    dropped_target = _record_that_crashes_if_normalized(
        3, from_href="/api/v3/work_packages/30", to_href="/api/v3/work_packages/31"
    )
    api = _FakeRelationApi(records=[kept, dropped_source, dropped_target])
    settings = dataclasses.replace(make_settings(), read_projects=("allowed",))
    check = _work_package_project_allowed_bulk_from(
        {"/api/v3/work_packages/10", "/api/v3/work_packages/11", "/api/v3/work_packages/30"}
    )
    service = _service(api=api, settings=settings, work_package_project_allowed_bulk=check)

    result = await service.list_all()

    assert [r.id for r in result.results] == [1]


@pytest.mark.asyncio
async def test_list_for_work_package_resolves_anchor_and_sends_involved_filter() -> None:
    api = _FakeRelationApi()
    resolve = _resolve_work_package_record_ok(10)
    settings = dataclasses.replace(make_settings(), read_projects=("*",))
    service = _service(api=api, settings=settings, resolve_work_package_record=resolve)

    result = await service.list_for_work_package("PROJ-10")

    assert resolve.calls == [("PROJ-10", False)]
    assert api.fetch_page_calls[0][2] == '[{"involved": {"operator": "=", "values": ["10"]}}]'
    assert result.count == 1


@pytest.mark.asyncio
async def test_list_all_never_populates_queried_perspective() -> None:
    """No single anchor work package exists for an instance-wide listing --
    queried_perspective must stay None rather than guess one side."""
    api = _FakeRelationApi()
    settings = dataclasses.replace(make_settings(), read_projects=("*",))
    service = _service(api=api, settings=settings)

    result = await service.list_all()

    assert result.results[0].queried_perspective is None


@pytest.mark.asyncio
async def test_list_for_work_package_stamps_perspective_from_the_from_side() -> None:
    """Anchor == from_id: direction is "from", effective_type equals the
    stored type unchanged."""
    record = _record(1, summary=_summary(1, relation_type="blocks", from_id=10, to_id=11))
    api = _FakeRelationApi(records=[record])
    resolve = _resolve_work_package_record_ok(10)
    settings = dataclasses.replace(make_settings(), read_projects=("*",))
    service = _service(api=api, settings=settings, resolve_work_package_record=resolve)

    result = await service.list_for_work_package("PROJ-10")

    perspective = result.results[0].queried_perspective
    assert perspective is not None
    assert perspective.queried_work_package_id == 10
    assert perspective.direction == "from"
    assert perspective.effective_type == "blocks"
    assert perspective.predecessor_id is None
    assert perspective.successor_id is None


@pytest.mark.asyncio
async def test_list_for_work_package_stamps_perspective_from_the_to_side() -> None:
    """Anchor == to_id: direction is "to", effective_type flips to the
    stored type's reverse label ("blocks" read from the blocked side reads
    as "blocked")."""
    record = _record(1, summary=_summary(1, relation_type="blocks", from_id=10, to_id=11))
    api = _FakeRelationApi(records=[record])
    resolve = _resolve_work_package_record_ok(11)
    settings = dataclasses.replace(make_settings(), read_projects=("*",))
    service = _service(api=api, settings=settings, resolve_work_package_record=resolve)

    result = await service.list_for_work_package("PROJ-11")

    perspective = result.results[0].queried_perspective
    assert perspective is not None
    assert perspective.queried_work_package_id == 11
    assert perspective.direction == "to"
    assert perspective.effective_type == "blocked"
    assert perspective.predecessor_id is None
    assert perspective.successor_id is None


@pytest.mark.asyncio
async def test_list_for_work_package_populates_predecessor_successor_only_for_follows() -> None:
    """precedes/follows is OpenProject's only relation-type pair with a
    genuine temporal-scheduling direction (Relation#predecessor_id/
    successor_id upstream) -- predecessor_id/successor_id must be populated
    for a stored "follows" relation and stay None for every other type."""
    record = _record(1, summary=_summary(1, relation_type="follows", from_id=10, to_id=11))
    api = _FakeRelationApi(records=[record])
    resolve = _resolve_work_package_record_ok(10)
    settings = dataclasses.replace(make_settings(), read_projects=("*",))
    service = _service(api=api, settings=settings, resolve_work_package_record=resolve)

    result = await service.list_for_work_package("PROJ-10")

    perspective = result.results[0].queried_perspective
    assert perspective is not None
    assert perspective.effective_type == "follows"
    # Mirrors OpenProject's own Relation#predecessor_id/successor_id
    # (relation.rb): predecessor = to, successor = from.
    assert perspective.predecessor_id == 11
    assert perspective.successor_id == 10


@pytest.mark.asyncio
async def test_list_for_work_package_treats_a_stored_precedes_type_as_unmapped() -> None:
    """OpenProject's before_validation reverse_if_needed always rewrites a
    "precedes" write into a stored "follows" (with from_id/to_id swapped) --
    "precedes" itself never actually appears as a stored type in practice
    (see create_work_package_relation's own docstring). This client's
    mapping table therefore only has "follows" as a key, not "precedes" --
    if a stored "precedes" ever did appear (a future OpenProject behavior
    change this client doesn't know about yet), effective_type falls back to
    the raw type unchanged on both sides, and predecessor_id/successor_id
    stay None, rather than guessing a direction this client has never
    verified for that literal stored type."""
    record = _record(1, summary=_summary(1, relation_type="precedes", from_id=10, to_id=11))
    api = _FakeRelationApi(records=[record])
    resolve = _resolve_work_package_record_ok(10)
    settings = dataclasses.replace(make_settings(), read_projects=("*",))
    service = _service(api=api, settings=settings, resolve_work_package_record=resolve)

    result = await service.list_for_work_package("PROJ-10")

    perspective = result.results[0].queried_perspective
    assert perspective is not None
    assert perspective.effective_type == "precedes"
    assert perspective.predecessor_id is None
    assert perspective.successor_id is None


@pytest.mark.asyncio
async def test_list_for_work_package_omits_perspective_when_from_id_or_to_id_hidden() -> None:
    """queried_perspective embeds from_id/to_id (as direction and
    predecessor_id/successor_id) -- apply_hidden_fields only drops a
    top-level field key and cannot see into this nested dataclass, so
    hiding "from_id"/"to_id" via OPENPROJECT_HIDE_RELATION_FIELDS must
    suppress queried_perspective entirely, not just the top-level
    from_id/to_id fields, or the hidden id would leak back out through the
    nested field."""
    record = _record(1, summary=_summary(1, relation_type="follows", from_id=10, to_id=11))
    api = _FakeRelationApi(records=[record])
    resolve = _resolve_work_package_record_ok(10)
    settings = dataclasses.replace(
        make_settings(),
        read_projects=("*",),
        hidden_fields={"relation": ("from_id", "to_id")},
    )
    service = _service(api=api, settings=settings, resolve_work_package_record=resolve)

    result = await service.list_for_work_package("PROJ-10")

    relation = result.results[0]
    assert relation.queried_perspective is None
    assert relation._hidden_keys == frozenset({"from_id", "to_id"})


@pytest.mark.asyncio
async def test_list_for_work_package_omits_perspective_when_only_to_id_hidden() -> None:
    """Hiding only ONE of the pair must also suppress queried_perspective --
    to_id alone hidden still leaks it via predecessor_id/successor_id if
    queried_perspective were computed regardless."""
    record = _record(1, summary=_summary(1, relation_type="follows", from_id=10, to_id=11))
    api = _FakeRelationApi(records=[record])
    resolve = _resolve_work_package_record_ok(10)
    settings = dataclasses.replace(
        make_settings(),
        read_projects=("*",),
        hidden_fields={"relation": ("to_id",)},
    )
    service = _service(api=api, settings=settings, resolve_work_package_record=resolve)

    result = await service.list_for_work_package("PROJ-10")

    assert result.results[0].queried_perspective is None


@pytest.mark.asyncio
async def test_list_for_work_package_leaves_perspective_none_when_anchor_is_neither_side() -> None:
    """Defensive: a relation whose from_id/to_id don't actually involve the
    queried anchor (shouldn't happen via the real `involved` server filter,
    but stay safe rather than mislabel a direction)."""
    record = _record(1, summary=_summary(1, relation_type="blocks", from_id=10, to_id=11))
    api = _FakeRelationApi(records=[record])
    resolve = _resolve_work_package_record_ok(99)
    settings = dataclasses.replace(make_settings(), read_projects=("*",))
    service = _service(api=api, settings=settings, resolve_work_package_record=resolve)

    result = await service.list_for_work_package("PROJ-99")

    assert result.results[0].queried_perspective is None


@pytest.mark.asyncio
async def test_list_all_checks_both_hrefs_and_reuses_one_cache() -> None:
    """Asserts the call-list on work_package_project_allowed_bulk, not just
    the filtered outcome -- a bug that swapped from_link/to_link or checked
    one side twice could otherwise produce a correct-looking result by
    coincidence. Also proves a SINGLE WorkPackageAllowedContext instance is
    threaded through every from/to check across the whole list() call
    (documented optimization in this Service's module docstring): both
    relations fit on the one server page this fake returns, so the bulk hook
    fires exactly once, with all four hrefs (deduped, none repeat here) in a
    single call -- the cache's actual hit/miss behavior is
    WorkPackageResolver's own responsibility and is tested in
    test_app_work_package_resolver.py; what belongs here is proving the
    Service resolves every from/to href, not skipping or duplicating one."""
    first = _record(1, from_href="/api/v3/work_packages/10", to_href="/api/v3/work_packages/11")
    second = _record(2, from_href="/api/v3/work_packages/12", to_href="/api/v3/work_packages/13")
    api = _FakeRelationApi(records=[first, second])
    settings = dataclasses.replace(make_settings(), read_projects=("allowed",))
    check = _work_package_project_allowed_bulk_from(
        {
            "/api/v3/work_packages/10",
            "/api/v3/work_packages/11",
            "/api/v3/work_packages/12",
            "/api/v3/work_packages/13",
        }
    )
    service = _service(api=api, settings=settings, work_package_project_allowed_bulk=check)

    result = await service.list_all()

    assert [r.id for r in result.results] == [1, 2]
    assert len(check.calls) == 1, "both relations fit on one server page -- the bulk hook must fire exactly once"
    assert set(check.calls[0]) == {
        "/api/v3/work_packages/10",
        "/api/v3/work_packages/11",
        "/api/v3/work_packages/12",
        "/api/v3/work_packages/13",
    }


@pytest.mark.asyncio
async def test_list_all_swallows_to_side_exception_when_from_side_already_denied() -> None:
    """With bulk resolution, a relation's `to` href is
    now speculatively resolved even when `from` is already denied -- the old
    sequential control flow would never have checked `to` at all in that
    case. If `to`'s speculative resolution fails (e.g. a transient 5xx), that
    failure must be silently swallowed (the relation is simply excluded, not
    an error) since `from` being False already means the old logic would
    never have reached `to`."""
    record = _record(1, from_href="/api/v3/work_packages/10", to_href="/api/v3/work_packages/11")
    api = _FakeRelationApi(records=[record])
    settings = dataclasses.replace(make_settings(), read_projects=("allowed",))
    check = _work_package_project_allowed_bulk_from(
        set(),  # from=10 denied
        errors={"/api/v3/work_packages/11": RuntimeError("to-side transient failure")},
    )
    service = _service(api=api, settings=settings, work_package_project_allowed_bulk=check)

    result = await service.list_all()

    assert result.results == []  # excluded, not raised


@pytest.mark.asyncio
async def test_list_all_raises_to_side_exception_when_from_side_allowed() -> None:
    """Counterpart: once `from` IS allowed, the old sequential logic WOULD
    have gone on to check `to` -- a failure resolving `to` must propagate."""
    record = _record(1, from_href="/api/v3/work_packages/10", to_href="/api/v3/work_packages/11")
    api = _FakeRelationApi(records=[record])
    settings = dataclasses.replace(make_settings(), read_projects=("allowed",))
    check = _work_package_project_allowed_bulk_from(
        {"/api/v3/work_packages/10"},  # from=10 allowed
        errors={"/api/v3/work_packages/11": RuntimeError("to-side transient failure")},
    )
    service = _service(api=api, settings=settings, work_package_project_allowed_bulk=check)

    with pytest.raises(RuntimeError, match="to-side transient failure"):
        await service.list_all()


@pytest.mark.asyncio
async def test_list_all_exception_past_the_limit_plus_one_lookahead_is_not_raised() -> None:
    """A relation whose from/to resolution fails, but which sits AFTER the
    limit+1-th allowed match on the same server page, must not raise -- the
    old one-at-a-time control flow would never have reached it either."""
    kept_1 = _record(1, from_href="/api/v3/work_packages/1", to_href="/api/v3/work_packages/2")
    kept_2 = _record(2, from_href="/api/v3/work_packages/3", to_href="/api/v3/work_packages/4")
    failing = _record(3, from_href="/api/v3/work_packages/5", to_href="/api/v3/work_packages/6")
    api = _FakeRelationApi(records=[kept_1, kept_2, failing])
    settings = dataclasses.replace(make_settings(), read_projects=("allowed",))
    check = _work_package_project_allowed_bulk_from(
        {
            "/api/v3/work_packages/1",
            "/api/v3/work_packages/2",
            "/api/v3/work_packages/3",
            "/api/v3/work_packages/4",
        },
        errors={
            "/api/v3/work_packages/5": RuntimeError("must never be raised"),
            "/api/v3/work_packages/6": RuntimeError("must never be raised"),
        },
    )
    service = _service(api=api, settings=settings, work_package_project_allowed_bulk=check)

    # limit=1 needs limit+1=2 confirmed matches to stop -- kept_1 and kept_2
    # both fit on this single server page (default max_page_size comfortably
    # covers 3 raw elements), so `failing`'s outcomes are resolved
    # speculatively but never consulted.
    result = await service._list(filters=None, offset=1, limit=1)

    assert [r.id for r in result.results] == [1]
    assert result.truncated is True


@pytest.mark.asyncio
async def test_list_all_walks_every_server_page_and_paginates_survivors() -> None:
    """Regression: the pre-migration equivalent test
    (test_list_relations_walks_every_server_page_and_paginates_survivors,
    against real HTTP via httpx.MockTransport) had no Service-level
    replacement proving the same thing --
    that fetch_bounded_and_paginate's page-walking loop is actually exercised
    with more than one server page, not just a single bounded fetch. 5 raw
    items across 3 server pages (max_page_size=2: [1,2], [3,4], [5])."""
    records = [
        _record(i, from_href="/api/v3/work_packages/10", to_href=f"/api/v3/work_packages/{i}") for i in range(1, 6)
    ]
    api = _FakeRelationApi(records=records)
    settings = dataclasses.replace(make_settings(), read_projects=("*",), max_page_size=2)
    service = _service(api=api, settings=settings)

    # max_page_size doubles as both the server page size AND clamp_limit's
    # client-limit ceiling (see effective_limit) -- go through _list()
    # directly with an explicit client limit larger than the server page
    # size, exactly as list_all() would if max_results allowed a bigger page.
    result = await service._list(filters=None, offset=1, limit=10)

    assert [r.id for r in result.results] == [1, 2, 3, 4, 5]
    assert result.total == 5
    assert [call[:2] for call in api.fetch_page_calls] == [(1, 2), (2, 2), (3, 2)]


@pytest.mark.asyncio
async def test_list_all_hides_wp_subject_when_wp_subject_hidden() -> None:
    """from_subject/to_subject honor the work_package subject hide list, and
    stamping order must not lose relation-level hidden fields (verified
    together, per the dataclasses.replace-vs-apply_hidden_fields
    ordering risk)."""
    record = _record(5, summary=_summary(5, description="secret note", from_subject="Secret A", to_subject="Secret B"))
    api = _FakeRelationApi(records=[record])
    settings = dataclasses.replace(
        make_settings(),
        read_projects=("*",),
        hidden_fields={"work_package": ("subject",), "relation": ("description",)},
    )
    service = _service(api=api, settings=settings)

    result = await service.list_all()

    relation = result.results[0]
    assert relation.from_subject is None
    assert relation.to_subject is None
    assert relation._hidden_keys == frozenset({"description"})


@pytest.mark.asyncio
async def test_create_and_update_stamp_hidden_fields_on_their_committed_result() -> None:
    """Regression: only list_all()'s stamping was tested --
    create()/update() build their committed `.result` via the same _stamp()
    call (relation_service.py:230/280), but nothing proved a hidden `relation`
    field is actually masked there too."""
    api = _FakeRelationApi(records=[_record(7, summary=_summary(7, description="secret note"))])
    lookup = _FakeWorkPackageLookupApi()
    settings = dataclasses.replace(make_settings(), hidden_fields={"relation": ("description",)})
    service = _service(api=api, work_package_lookup_api=lookup, settings=settings)

    created = await service.create(
        work_package_id=42, related_to_work_package_id=55, relation_type="blocks", confirm=True
    )
    updated = await service.update(relation_id=7, relation_type="follows", confirm=True)

    assert created.result is not None
    assert created.result._hidden_keys == frozenset({"description"})
    assert updated.result is not None
    assert updated.result._hidden_keys == frozenset({"description"})


# --- create ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_previews_without_confirm() -> None:
    api = _FakeRelationApi()
    lookup = _FakeWorkPackageLookupApi()
    resolve = _resolve_work_package_record_ok(55)
    service = _service(api=api, work_package_lookup_api=lookup, resolve_work_package_record=resolve)

    result = await service.create(
        work_package_id=42, related_to_work_package_id=55, relation_type="blocks", confirm=False
    )

    assert result.state == "preview"
    assert api.create_calls == []
    assert resolve.calls == [(55, True)]


@pytest.mark.asyncio
async def test_create_commits_when_confirmed() -> None:
    api = _FakeRelationApi()
    lookup = _FakeWorkPackageLookupApi()
    resolve = _resolve_work_package_record_ok(55)
    service = _service(api=api, work_package_lookup_api=lookup, resolve_work_package_record=resolve)

    result = await service.create(
        work_package_id=42,
        related_to_work_package_id=55,
        relation_type="blocks",
        description="Blocked until API rollout finishes",
        confirm=True,
    )

    assert result.state == "confirmed"
    assert result.result is not None
    assert result.result.to_id == 55
    work_package_ref, payload = api.create_calls[0]
    assert work_package_ref == "42"
    assert payload["_links"]["to"]["href"] == "/api/v3/work_packages/55"


@pytest.mark.asyncio
async def test_create_denies_write_outside_source_project_allowlist_even_without_confirm() -> None:
    """The source project write-allowlist check must run unconditionally,
    before the confirm branch -- not only when actually committing."""
    api = _FakeRelationApi()
    lookup = _FakeWorkPackageLookupApi(project_link={"href": "/api/v3/projects/1"})
    settings = dataclasses.replace(make_settings(), write_projects=("other",))
    service = _service(api=api, work_package_lookup_api=lookup, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.create(work_package_id=42, related_to_work_package_id=55, relation_type="blocks", confirm=False)


@pytest.mark.asyncio
async def test_create_denies_write_when_target_work_package_project_not_write_allowed() -> None:
    """The RELATION TARGET's own project must be write-authorized
    too, not just the source's -- a caller with write access to the source's
    project must not be able to link it to a work package in a project they
    can only read. Unlike the existing resolve-was-called-with-write-True
    tests, this uses a resolver that performs a REAL allowlist check
    (mirroring WorkPackageResolver.resolve_record's actual
    ensure_project_write_link_allowed call) instead of a fake that always
    succeeds, so the denial actually has to propagate out of create()."""
    api = _FakeRelationApi()
    lookup = _FakeWorkPackageLookupApi(project_link={"href": "/api/v3/projects/1"})
    settings = dataclasses.replace(make_settings(), read_projects=("*",), write_projects=("demo",))

    async def resolve_denying_target(work_package_ref: int | str, *, write: bool = False) -> ResolvedRecord:
        if write:
            scope_policy.ensure_project_write_link_allowed(
                {"href": "/api/v3/projects/20"}, settings=settings, project_id_to_identifier=PROJECT_ID_TO_IDENTIFIER
            )
        return resolved_record(int(work_package_ref))

    service = _service(
        api=api, work_package_lookup_api=lookup, settings=settings, resolve_work_package_record=resolve_denying_target
    )

    with pytest.raises(PermissionDeniedError, match="OPENPROJECT_WRITE_PROJECTS"):
        await service.create(work_package_id=42, related_to_work_package_id=55, relation_type="blocks", confirm=True)

    assert api.create_calls == []


@pytest.mark.asyncio
async def test_create_validates_source_reference_before_resolving_target() -> None:
    """Regression: the source reference must be validated
    (traversal-segment rejection) BEFORE the target is resolved -- otherwise
    an invalid source reference could trigger unnecessary I/O against the
    target before the error is raised."""
    resolve_calls: list[str] = []

    async def resolve(work_package_ref, *, write: bool = False) -> ResolvedRecord:
        resolve_calls.append(str(work_package_ref))
        return resolved_record(55)

    api = _FakeRelationApi()
    service = _service(api=api, resolve_work_package_record=resolve)

    with pytest.raises(InvalidInputError):
        await service.create(
            work_package_id="../work_packages/1",
            related_to_work_package_id=55,
            relation_type="blocks",
            confirm=True,
        )

    assert resolve_calls == [], "target must not be resolved before the source reference is validated"


# --- update -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_update_previews_without_confirm() -> None:
    api = _FakeRelationApi()
    service = _service(api=api)

    result = await service.update(relation_id=7, description="updated", confirm=False)

    assert result.state == "preview"
    assert api.update_calls == []


@pytest.mark.asyncio
async def test_update_commits_when_confirmed() -> None:
    api = _FakeRelationApi()
    service = _service(api=api)

    result = await service.update(relation_id=7, description="updated", confirm=True)

    assert result.result is not None
    assert api.update_calls == [(7, {"description": "updated"})]


@pytest.mark.asyncio
async def test_update_allows_an_empty_body_preview() -> None:
    """Original client.py's update_relation has no 'at least one field
    required' constraint -- an empty preview body must be allowed."""
    api = _FakeRelationApi()
    service = _service(api=api)

    result = await service.update(relation_id=7, confirm=False)

    assert result.payload == {}


@pytest.mark.asyncio
async def test_update_denies_write_when_source_outside_write_allowlist() -> None:
    api = _FakeRelationApi()
    lookup = _FakeWorkPackageLookupApi(project_link=INSIDE_PROJECT, by_href={FROM_HREF: OUTSIDE_PROJECT})
    settings = dataclasses.replace(make_settings(), write_projects=("demo",))
    service = _service(api=api, work_package_lookup_api=lookup, settings=settings)

    with pytest.raises(PermissionDeniedError, match="OPENPROJECT_WRITE_PROJECTS"):
        await service.update(relation_id=7, description="updated", confirm=True)

    assert api.update_calls == []
    assert lookup.get_by_href_calls == [FROM_HREF]


@pytest.mark.asyncio
async def test_update_denies_write_even_without_confirm() -> None:
    """The write-allowlist check must run unconditionally, before the
    confirm branch -- not only when actually committing."""
    api = _FakeRelationApi()
    lookup = _FakeWorkPackageLookupApi(project_link={"href": "/api/v3/projects/1"})
    settings = dataclasses.replace(make_settings(), write_projects=("other",))
    service = _service(api=api, work_package_lookup_api=lookup, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.update(relation_id=7, description="updated", confirm=False)


@pytest.mark.asyncio
async def test_update_raises_when_source_link_is_missing() -> None:
    record = _record(7, from_href=None)
    api = _FakeRelationApi(records=[record])
    service = _service(api=api)

    with pytest.raises(OpenProjectServerError):
        await service.update(relation_id=7, description="updated", confirm=True)


@pytest.mark.asyncio
async def test_update_looks_up_the_relations_own_from_and_to_hrefs_in_order() -> None:
    """Every other fixture shares the same hrefs, so a hardcoded-href,
    duplicated-href or argument-swap bug would otherwise slip through."""
    record = _record(7, from_href="/api/v3/work_packages/99", to_href="/api/v3/work_packages/2")
    api = _FakeRelationApi(records=[record])
    lookup = _FakeWorkPackageLookupApi()
    service = _service(api=api, work_package_lookup_api=lookup)

    await service.update(relation_id=7, description="updated", confirm=True)

    assert lookup.get_by_href_calls == ["/api/v3/work_packages/99", "/api/v3/work_packages/2"]


# --- delete -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_delete_previews_without_confirm() -> None:
    api = _FakeRelationApi()
    service = _service(api=api)

    result = await service.delete(relation_id=7, confirm=False)

    assert result.state == "preview"
    assert result.result is not None
    assert api.delete_calls == []


@pytest.mark.asyncio
async def test_delete_commits_when_confirmed() -> None:
    api = _FakeRelationApi()
    service = _service(api=api)

    result = await service.delete(relation_id=7, confirm=True)

    assert result.state == "confirmed"
    assert result.result is None
    assert api.delete_calls == [7]


@pytest.mark.asyncio
async def test_delete_denies_write_when_source_outside_write_allowlist() -> None:
    api = _FakeRelationApi()
    lookup = _FakeWorkPackageLookupApi(project_link=INSIDE_PROJECT, by_href={FROM_HREF: OUTSIDE_PROJECT})
    settings = dataclasses.replace(make_settings(), write_projects=("demo",))
    service = _service(api=api, work_package_lookup_api=lookup, settings=settings)

    with pytest.raises(PermissionDeniedError, match="OPENPROJECT_WRITE_PROJECTS"):
        await service.delete(relation_id=7, confirm=True)

    assert api.delete_calls == []
    assert lookup.get_by_href_calls == [FROM_HREF]


@pytest.mark.asyncio
async def test_delete_denies_write_even_without_confirm() -> None:
    api = _FakeRelationApi()
    lookup = _FakeWorkPackageLookupApi(project_link={"href": "/api/v3/projects/1"})
    settings = dataclasses.replace(make_settings(), write_projects=("other",))
    service = _service(api=api, work_package_lookup_api=lookup, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.delete(relation_id=7, confirm=False)


@pytest.mark.asyncio
async def test_delete_denies_malformed_from_link_even_under_open_scope() -> None:
    """Mirrors Reminders' equivalent malformed-link-under-wide-open-scope
    test -- delete()'s _ensure_relation_writable guard shares its code with
    update()'s, but only update() had a test proving the missing-link case
    fails closed even when both allowlists are wide open."""
    record = _record(7, from_href=None)
    api = _FakeRelationApi(records=[record])
    settings = dataclasses.replace(make_settings(), read_projects=("*",), write_projects=("*",))
    service = _service(api=api, settings=settings)

    with pytest.raises(OpenProjectServerError):
        await service.delete(relation_id=7, confirm=True)


# --- update/delete: both ends authorized -------------------------------------


def _scoped_service(
    *, read_projects: tuple[str, ...], write_projects: tuple[str, ...], by_href: dict[str, dict] | None = None
) -> tuple[RelationService, _FakeRelationApi, _FakeWorkPackageLookupApi]:
    api = _FakeRelationApi()
    lookup = _FakeWorkPackageLookupApi(project_link=INSIDE_PROJECT, by_href=by_href)
    settings = dataclasses.replace(make_settings(), read_projects=read_projects, write_projects=write_projects)
    return _service(api=api, work_package_lookup_api=lookup, settings=settings), api, lookup


@pytest.mark.asyncio
@pytest.mark.parametrize("confirm", [False, True])
async def test_update_and_delete_allowed_when_both_ends_inside_allowlists(confirm: bool) -> None:
    service, api, lookup = _scoped_service(read_projects=("demo",), write_projects=("demo",))

    updated = await service.update(relation_id=7, description="updated", confirm=confirm)
    deleted = await service.delete(relation_id=7, confirm=confirm)

    assert updated.state == deleted.state == ("confirmed" if confirm else "preview")
    assert api.update_calls == ([(7, {"description": "updated"})] if confirm else [])
    assert api.delete_calls == ([7] if confirm else [])
    assert lookup.get_by_href_calls == [FROM_HREF, TO_HREF, FROM_HREF, TO_HREF]


@pytest.mark.asyncio
@pytest.mark.parametrize("confirm", [False, True])
async def test_update_refuses_when_target_outside_read_allowlist(confirm: bool) -> None:
    service, api, _ = _scoped_service(
        read_projects=("demo",), write_projects=("demo",), by_href={TO_HREF: OUTSIDE_PROJECT}
    )

    with pytest.raises(PermissionDeniedError, match="OPENPROJECT_READ_PROJECTS"):
        await service.update(relation_id=7, description="updated", confirm=confirm)

    assert api.update_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("confirm", [False, True])
async def test_delete_refuses_when_target_outside_read_allowlist(confirm: bool) -> None:
    service, api, _ = _scoped_service(
        read_projects=("demo",), write_projects=("demo",), by_href={TO_HREF: OUTSIDE_PROJECT}
    )

    with pytest.raises(PermissionDeniedError, match="OPENPROJECT_READ_PROJECTS"):
        await service.delete(relation_id=7, confirm=confirm)

    assert api.delete_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["update", "delete"])
async def test_target_denial_records_the_target_project(operation: str) -> None:
    # The outer write check overrides the inner read decision, so a read denial is recorded as a write denial.
    service, _, _ = _scoped_service(
        read_projects=("demo",), write_projects=("demo",), by_href={TO_HREF: OUTSIDE_PROJECT}
    )

    policy_observation.reset()
    with pytest.raises(ProjectScopeDeniedError):
        if operation == "update":
            await service.update(relation_id=7, description="updated", confirm=True)
        else:
            await service.delete(relation_id=7, confirm=True)

    assert policy_observation.current_project_scope() == "other"
    assert policy_observation.current_policy_decision() == "project_scope_write_denied"


@pytest.mark.asyncio
@pytest.mark.parametrize("confirm", [False, True])
async def test_update_and_delete_refuse_when_target_readable_but_outside_write_allowlist(confirm: bool) -> None:
    service, api, _ = _scoped_service(
        read_projects=("demo", "other"), write_projects=("demo",), by_href={TO_HREF: OUTSIDE_PROJECT}
    )

    with pytest.raises(PermissionDeniedError, match="OPENPROJECT_WRITE_PROJECTS"):
        await service.update(relation_id=7, description="updated", confirm=confirm)
    with pytest.raises(PermissionDeniedError, match="OPENPROJECT_WRITE_PROJECTS"):
        await service.delete(relation_id=7, confirm=confirm)

    assert api.update_calls == []
    assert api.delete_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("confirm", [False, True])
async def test_update_and_delete_refuse_when_target_outside_write_allowlist_under_open_read(confirm: bool) -> None:
    service, api, _ = _scoped_service(
        read_projects=("*",), write_projects=("demo",), by_href={TO_HREF: OUTSIDE_PROJECT}
    )

    with pytest.raises(PermissionDeniedError, match="OPENPROJECT_WRITE_PROJECTS"):
        await service.update(relation_id=7, description="updated", confirm=confirm)
    with pytest.raises(PermissionDeniedError, match="OPENPROJECT_WRITE_PROJECTS"):
        await service.delete(relation_id=7, confirm=confirm)

    assert api.update_calls == []
    assert api.delete_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("confirm", [False, True])
async def test_update_and_delete_refuse_when_source_outside_allowlist_without_fetching_target(
    confirm: bool,
) -> None:
    service, api, lookup = _scoped_service(
        read_projects=("demo",), write_projects=("demo",), by_href={FROM_HREF: OUTSIDE_PROJECT}
    )

    with pytest.raises(PermissionDeniedError, match="OPENPROJECT_READ_PROJECTS"):
        await service.update(relation_id=7, description="updated", confirm=confirm)
    with pytest.raises(PermissionDeniedError, match="OPENPROJECT_READ_PROJECTS"):
        await service.delete(relation_id=7, confirm=confirm)

    assert api.update_calls == []
    assert api.delete_calls == []
    assert lookup.get_by_href_calls == [FROM_HREF, FROM_HREF]


@pytest.mark.asyncio
@pytest.mark.parametrize("to_href", [None, ""])
async def test_update_and_delete_raise_when_target_link_missing_even_under_open_scope(to_href: str | None) -> None:
    api = _FakeRelationApi(records=[_record(7, to_href=to_href)])
    lookup = _FakeWorkPackageLookupApi()
    settings = dataclasses.replace(make_settings(), read_projects=("*",), write_projects=("*",))
    service = _service(api=api, work_package_lookup_api=lookup, settings=settings)

    with pytest.raises(OpenProjectServerError, match="target work package link"):
        await service.update(relation_id=7, description="updated", confirm=True)
    with pytest.raises(OpenProjectServerError, match="target work package link"):
        await service.delete(relation_id=7, confirm=True)

    assert api.update_calls == []
    assert api.delete_calls == []
    assert lookup.get_by_href_calls == []


# ----------------------------------------------------------------------
# Write keys: a hidden owner refuses a key before either work package is read
# ----------------------------------------------------------------------

# (parameter, value, field whose hide owns the key, parameter the refusal names). Both ends of a relation share the
# owners `from_id` and `to_id`, so the source end, guarded first, is the one a hide of either field names.
_RELATION_CREATE_KEYS: list[tuple[str, object, str, str]] = [
    ("relation_type", "follows", "type", "relation_type"),
    ("description", "Text", "description", "description"),
    ("related_to_work_package_id", 56, "to_id", "work_package_id"),
    ("related_to_work_package_id", 56, "from_id", "work_package_id"),
    ("work_package_id", 43, "from_id", "work_package_id"),
    ("work_package_id", 43, "to_id", "work_package_id"),
]


def _hiding_relation(field: str):
    return dataclasses.replace(make_settings(), hidden_fields={"relation": (field,)})


@pytest.mark.asyncio
@pytest.mark.parametrize(("parameter", "value", "field", "named"), _RELATION_CREATE_KEYS)
async def test_a_relation_create_refuses_a_hidden_owner_before_any_work_package_is_read(
    parameter: str, value: object, field: str, named: str
) -> None:
    api = _FakeRelationApi()
    lookup = _FakeWorkPackageLookupApi()
    resolve = _resolve_work_package_record_ok(55)
    service = _service(
        api=api, work_package_lookup_api=lookup, resolve_work_package_record=resolve, settings=_hiding_relation(field)
    )
    arguments = {"work_package_id": 42, "related_to_work_package_id": 55, "relation_type": "blocks", parameter: value}

    with pytest.raises(InvalidInputError, match=f"'{named}' is hidden"):
        await service.create(**arguments, confirm=False)

    assert resolve.calls == []
    assert lookup.get_calls == []
    assert api.create_calls == []


@pytest.mark.asyncio
async def test_a_relation_create_with_a_lag_refuses_nothing_while_no_field_owns_the_lag() -> None:
    api = _FakeRelationApi()
    service = _service(api=api, settings=_hiding_relation("type"))

    with pytest.raises(InvalidInputError, match="'relation_type' is hidden"):
        await service.create(work_package_id=42, related_to_work_package_id=55, relation_type="blocks", lag=2)

    ok = _service(api=api, settings=_hiding_relation("description"))
    result = await ok.create(work_package_id=42, related_to_work_package_id=55, relation_type="blocks", lag=2)
    assert result.payload["lag"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("parameter", "value", "field"), [("relation_type", "follows", "type"), ("description", "Text", "description")]
)
async def test_a_relation_update_refuses_a_hidden_owner_after_the_scope_read(
    parameter: str, value: object, field: str
) -> None:
    api = _FakeRelationApi()
    service = _service(api=api, settings=_hiding_relation(field))

    with pytest.raises(InvalidInputError, match=f"'{parameter}' is hidden"):
        await service.update(relation_id=7, **{parameter: value}, confirm=False)

    assert api.get_calls == [7]
    assert api.update_calls == []


@pytest.mark.asyncio
async def test_a_relation_update_outside_the_write_scope_is_refused_before_the_hide() -> None:
    api = _FakeRelationApi()
    settings = dataclasses.replace(make_settings(), write_projects=("other",), hidden_fields={"relation": ("type",)})
    service = _service(api=api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.update(relation_id=7, relation_type="follows", confirm=False)

    assert api.update_calls == []


@pytest.mark.asyncio
async def test_an_unrelated_hide_does_not_refuse_a_relation_write() -> None:
    api = _FakeRelationApi()
    service = _service(api=api, settings=_hiding_relation("description"))

    result = await service.update(relation_id=7, relation_type="follows", confirm=False)

    assert result.ready is True
