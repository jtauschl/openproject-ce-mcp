from __future__ import annotations

import asyncio
import dataclasses
import inspect
import json
from collections.abc import Iterable
from typing import Any

import httpx
import pytest
from _client_test_helpers import make_settings

from openproject_ce_mcp import policy_observation
from openproject_ce_mcp.app.adapters.httpx_work_package_api import HttpxWorkPackageApi
from openproject_ce_mcp.app.errors import (
    InvalidInputError,
    NotFoundError,
    OpenProjectPermissionDeniedError,
    OpenProjectServerError,
    PermissionDeniedError,
    ProjectLinkPrefixError,
    ProjectScopeDeniedError,
    TransportError,
)
from openproject_ce_mcp.app.form_result import ValidationFailure
from openproject_ce_mcp.app.ports.activity_api import ActivityRecord
from openproject_ce_mcp.app.ports.scoped_reference import ScopedReference
from openproject_ce_mcp.app.ports.status_priority_type_api import StatusRecord
from openproject_ce_mcp.app.ports.work_package_api import (
    WorkPackageFormResult,
    WorkPackageGroupRecord,
    WorkPackagePage,
    WorkPackageRecord,
)
from openproject_ce_mcp.app.ports.work_package_ref import ResolvedRecord
from openproject_ce_mcp.app.ports.work_package_resolution import WorkPackageAllowedContext
from openproject_ce_mcp.app.resolvers.work_package_resolver import WorkPackageResolver
from openproject_ce_mcp.app.services._schema_write_helpers import with_offered_version_values
from openproject_ce_mcp.app.services.work_package_service import CLEAR_VERSION, WorkPackageService
from openproject_ce_mcp.app.transport.errors import raise_for_status
from openproject_ce_mcp.app.transport.httpx_transport import HttpxTransport
from openproject_ce_mcp.models import (
    ActivitySummary,
    CurrentUser,
    OptionValue,
    SortCriterion,
    StatusSummary,
    WorkPackageDetail,
    WorkPackageGroupSums,
    WorkPackageSummary,
)
from openproject_ce_mcp.work_package_columns import FILTER_RESULT_FIELDS

PROJECT_ID_TO_IDENTIFIER = {1: "demo", 20: "other"}


def _summary(
    wp_id: int = 6,
    *,
    subject: str = "Demo WP",
    project: str | None = "Demo",
    description: str | None = "Some description",
    description_truncated: bool = False,
    description_length: int | None = None,
    version: str | None = None,
    target_versions: list[str] | None = None,
    parent_id: int | None = None,
    parent_display_id: str | None = None,
) -> WorkPackageSummary:
    return WorkPackageSummary(
        id=wp_id,
        display_id=None,
        subject=subject,
        type="Task",
        status="New",
        priority=None,
        project_phase=None,
        assignee=None,
        responsible=None,
        project=project,
        version=version,
        target_versions=target_versions if target_versions is not None else [],
        observed_in_versions=[],
        sprint=None,
        parent_id=parent_id,
        parent_display_id=parent_display_id,
        start_date=None,
        due_date=None,
        description=description,
        has_description=description is not None,
        description_truncated=description_truncated,
        description_length=description_length,
    )


def _detail(
    wp_id: int = 6,
    *,
    children=None,
    ancestors=None,
    version: str | None = None,
    target_versions: list[str] | None = None,
    parent_id: int | None = None,
    parent_display_id: str | None = None,
) -> WorkPackageDetail:
    return WorkPackageDetail(
        id=wp_id,
        display_id=None,
        subject="Demo WP",
        type="Task",
        status="New",
        priority=None,
        project_phase=None,
        assignee=None,
        responsible=None,
        project="Demo",
        version=version,
        target_versions=target_versions if target_versions is not None else [],
        observed_in_versions=[],
        sprint=None,
        parent_id=parent_id,
        parent_display_id=parent_display_id,
        start_date=None,
        due_date=None,
        lock_version=1,
        description="Some description",
        children=children,
        ancestors=ancestors,
    )


def _payload(wp_id: int = 6, *, project_href: str = "/api/v3/projects/1", project_title: str = "Demo") -> dict:
    return {
        "id": wp_id,
        "subject": "Demo WP",
        "_links": {"project": {"href": project_href, "title": project_title}},
    }


def _record(wp_id: int = 6, *, summary=None, detail=None, payload=None, references=None) -> WorkPackageRecord:
    s = summary or _summary(wp_id)
    d = detail or _detail(wp_id)
    return WorkPackageRecord(
        id=s.id,
        project=s.project,
        references=references or {},
        payload=payload or _payload(wp_id),
        summary_factory=lambda _visible: s,
        detail_factory=lambda _visible: d,
    )


class _FakeWorkPackageApi:
    def __init__(
        self,
        *,
        raw_elements: list[dict] | None = None,
        server_total: int | None = None,
        raw_groups: list[dict] | None = None,
        raw_total_sums: dict | None = None,
    ) -> None:
        self._raw_elements = raw_elements if raw_elements is not None else [_payload()]
        self._server_total = server_total if server_total is not None else len(self._raw_elements)
        self._raw_groups = raw_groups
        self._raw_total_sums = raw_total_sums
        self._records_by_id: dict[int, WorkPackageRecord] = {6: _record(6)}
        self.list_calls: list[dict] = []
        self.get_calls: list[str] = []
        self.validate_create_calls: list[tuple[str, dict]] = []
        self.validate_update_calls: list[tuple[str, dict]] = []
        self.commit_create_calls: list[dict] = []
        self.commit_update_calls: list[tuple[str, dict]] = []
        self.delete_calls: list[str] = []
        self.post_comment_calls: list[dict] = []
        # Each entry in validation_errors_queue is consumed once per
        # validate_create/validate_update call, in order -- lets a test force
        # a rejection on a specific call without affecting others.
        self.validation_errors_queue: list[dict[str, ValidationFailure]] = []
        self.next_schema: dict = {}
        self.field_options_calls: list[tuple[dict, object]] = []

    async def list(
        self, *, filters, offset, limit, sort_by, group_by, include_sums: bool = False, include_subprojects=None
    ) -> WorkPackagePage:
        self.list_calls.append(
            {
                "filters": filters,
                "offset": offset,
                "limit": limit,
                "group_by": group_by,
                "include_sums": include_sums,
                "include_subprojects": include_subprojects,
            }
        )
        return WorkPackagePage(
            raw_elements=self._raw_elements,
            server_total=self._server_total,
            groups=(
                [
                    WorkPackageGroupRecord(
                        value=g.get("value"), count=g.get("count", 0), sums=g.get("sums"), references=frozenset()
                    )
                    for g in self._raw_groups
                ]
                if include_sums and self._raw_groups is not None
                else None
            ),
            raw_total_sums=self._raw_total_sums if include_sums else None,
        )

    def to_record(self, payload: dict, *, text_limit: int | None) -> WorkPackageRecord:
        wp_id = payload["id"]
        if wp_id in self._records_by_id:
            return self._records_by_id[wp_id]
        return _record(wp_id, payload=payload)

    async def get(self, work_package_ref: str, *, text_limit: int | None = None) -> WorkPackageRecord:
        self.get_calls.append(work_package_ref)
        wp_id = int(work_package_ref)
        if wp_id in self._records_by_id:
            return self._records_by_id[wp_id]
        raise NotFoundError(f"OpenProject work package {wp_id} was not found.")

    def _next_validation_errors(self) -> dict[str, ValidationFailure]:
        return self.validation_errors_queue.pop(0) if self.validation_errors_queue else {}

    async def validate_create(self, project_id: str, payload: dict) -> dict:
        self.validate_create_calls.append((project_id, payload))
        return {
            "_embedded": {
                "payload": payload,
                "validationErrors": self._next_validation_errors(),
                "schema": self.next_schema,
            }
        }

    async def validate_update(self, work_package_ref: str, payload: dict) -> dict:
        self.validate_update_calls.append((work_package_ref, payload))
        return {
            "_embedded": {
                "payload": payload,
                "validationErrors": self._next_validation_errors(),
                "schema": self.next_schema,
            }
        }

    def parse_form(self, form: dict) -> WorkPackageFormResult:
        embedded = form.get("_embedded", {})
        return WorkPackageFormResult(
            payload=embedded.get("payload", {}),
            validation_errors=embedded.get("validationErrors", {}),
            schema=embedded.get("schema", {}),
        )

    async def field_options(self, field: dict, *, cache=None) -> dict:
        self.field_options_calls.append((field, cache))
        return field

    async def commit_create(self, payload: dict, *, text_limit: int | None) -> WorkPackageRecord:
        self.commit_create_calls.append(payload)
        return _record(99, summary=_summary(99), payload=_payload(99))

    async def commit_update(self, work_package_ref: str, payload: dict, *, text_limit: int | None) -> WorkPackageRecord:
        self.commit_update_calls.append((work_package_ref, payload))
        wp_id = int(work_package_ref)
        return self._records_by_id.get(wp_id, _record(wp_id, payload=payload))

    async def delete(self, work_package_ref: str) -> None:
        self.delete_calls.append(work_package_ref)

    async def post_comment(self, work_package_ref: str, *, comment: str, internal: bool, notify: bool) -> dict:
        self.post_comment_calls.append(
            {"work_package_ref": work_package_ref, "comment": comment, "internal": internal, "notify": notify}
        )
        # An aggregated journal answers with the details of the other entry it merged into.
        return {
            "id": 55,
            "_type": "Activity",
            "comment": {"raw": comment},
            "details": [{"raw": "Parent set to FOREIGN"}],
            "_links": {},
        }


class _TargetVersionsEchoingWorkPackageApi(_FakeWorkPackageApi):
    """Simulates OpenProject 17.7/17.8's real form-echo bug: the work-package
    form response's `_embedded.payload._links.targetVersions` doesn't
    reflect the request -- it echoes `echoed_target_versions` regardless of
    what was actually sent. Defaults to `[]` (the observed live behavior for
    a fresh work package), but a test can override it to a stale non-empty
    value to prove a repair actually overwrites the echo rather than merely
    happening to already match it.
    """

    def __init__(self, *, echoed_target_versions: list[dict] | None = None) -> None:
        super().__init__()
        self.echoed_target_versions = echoed_target_versions if echoed_target_versions is not None else []

    async def validate_create(self, project_id: str, payload: dict) -> dict:
        form = await super().validate_create(project_id, payload)
        form["_embedded"]["payload"] = {
            **form["_embedded"]["payload"],
            "_links": {
                **form["_embedded"]["payload"].get("_links", {}),
                "targetVersions": self.echoed_target_versions,
            },
        }
        return form

    async def validate_update(self, work_package_ref: str, payload: dict) -> dict:
        form = await super().validate_update(work_package_ref, payload)
        form["_embedded"]["payload"] = {
            **form["_embedded"]["payload"],
            "_links": {
                **form["_embedded"]["payload"].get("_links", {}),
                "targetVersions": self.echoed_target_versions,
            },
        }
        return form


class _FakeStatusApi:
    def __init__(self, *, is_closed: bool = False) -> None:
        self.is_closed = is_closed
        self.get_status_calls: list[int] = []

    async def get_status(self, status_id: int) -> StatusRecord:
        self.get_status_calls.append(status_id)
        name = "Closed" if self.is_closed else "New"
        return StatusRecord(
            summary=StatusSummary(
                id=status_id,
                name=name,
                is_default=False,
                is_closed=self.is_closed,
                color=None,
                position=1,
            ),
            lookup_name=name,
        )

    async def list_statuses(self):
        raise NotImplementedError

    async def list_priorities(self):
        raise NotImplementedError

    async def list_types(self, *, project_id):
        raise NotImplementedError


class _FakeActivityApi:
    def __init__(self) -> None:
        self.details_requested: list[bool] = []

    async def list_for_work_package(self, work_package_id: int):
        return []

    def to_record(self, payload: dict) -> ActivityRecord:
        def to_summary(text_limit, *, details, user):
            self.details_requested.append(details)
            return ActivitySummary(
                id=payload["id"],
                type=payload.get("_type"),
                version=None,
                user=user,
                comment=(payload.get("comment") or {}).get("raw"),
                created_at=payload.get("createdAt"),
                details=[{"raw": d["raw"]} for d in payload.get("details", [])] if details else None,
                details_omitted=not details,
            )

        href = payload.get("_links", {}).get("user", {}).get("href")
        return ActivityRecord(to_summary=to_summary, user_id=int(href.rsplit("/", 1)[-1]) if href else None)


async def _no_project_allowed(href: str, *, context: WorkPackageAllowedContext | None = None) -> bool:
    return False


async def _no_user_names(user_ids):
    return dict.fromkeys(user_ids)


async def _all_references_allowed(references):
    return dict.fromkeys(references, True)


async def _all_project_allowed(href: str, *, context: WorkPackageAllowedContext | None = None) -> bool:
    return True


def _bulk_from_single(single):
    """Builds a `WorkPackageProjectAllowedBulkCheck` fake from an existing
    single-href `WorkPackageProjectAllowedCheck` fake: since
    `_filter_hierarchy_allowlist` now resolves children+ancestors through the
    bulk seam exclusively, every single-href fake in this file needs a bulk
    equivalent too -- this derives one generically instead of hand-writing a
    bulk version of each (`_all_project_allowed`, `_no_project_allowed`,
    per-test custom predicates)."""

    async def bulk(hrefs, *, context) -> dict[str, bool | Exception]:
        outcomes: dict[str, bool | Exception] = {}
        for href in dict.fromkeys(hrefs):
            cached = context.get(href)
            if cached is not None:
                outcomes[href] = cached
                continue
            allowed = await single(href, context=None)
            context.set(href, allowed)
            outcomes[href] = allowed
        return outcomes

    return bulk


class _ReadableIds:
    def __init__(self, readable: Iterable[int], *, descendants: dict[int, Iterable[int]] | None = None) -> None:
        self._readable = frozenset(readable)
        self._descendants = {key: frozenset(value) for key, value in (descendants or {}).items()}
        self.calls = 0
        self.descendant_calls: list[int] = []

    async def current_readable_project_ids(self) -> frozenset[int]:
        self.calls += 1
        return self._readable

    async def readable_descendant_ids(self, project_id: int) -> frozenset[int]:
        self.descendant_calls.append(project_id)
        return self._descendants.get(project_id, frozenset())


def _service(
    api: Any = None,
    *,
    settings=None,
    project_id_to_identifier: dict[int, str] | None = None,
    readable_projects: _ReadableIds | None = None,
    work_package_project_allowed=None,
    work_package_project_allowed_bulk=None,
    references_allowed=None,
    status_api: _FakeStatusApi | None = None,
    activity_api: _FakeActivityApi | None = None,
    user_names=None,
    resolve_work_package_record=None,
) -> tuple[WorkPackageService, Any]:
    fake_api = api or _FakeWorkPackageApi()

    async def resolve_project_ref(project_ref, *, write=False, context=None):
        return {"id": 1, "identifier": "demo", "name": "Demo"}

    async def resolve_type_id(type_ref, *, project=None, context=None):
        return "3"

    async def resolve_version_id(version_ref, *, project=None, context=None):
        return "4"

    async def resolve_status_id(status_ref):
        return "5"

    async def resolve_priority_id(priority_ref):
        return "7"

    async def resolve_principal_id(principal_ref):
        return "8"

    async def resolve_assignee_id(assignee_ref):
        if assignee_ref.casefold() == "me":
            return "42"
        if assignee_ref.isdigit():
            return assignee_ref
        raise InvalidInputError("assignee must be a positive integer user id or 'me'.")

    async def resolve_sprint_id(sprint_ref, *, project, context=None):
        return "9"

    async def default_resolve_work_package_record(ref, *, write=False):
        try:
            return ResolvedRecord(id=int(ref), payload=_payload(int(ref)))
        except ValueError:
            raise NotFoundError(f"OpenProject work package '{ref}' was not found.") from None

    async def current_user():
        return CurrentUser(id=42, name="Admin", login="admin")

    known_projects = (
        project_id_to_identifier if project_id_to_identifier is not None else dict(PROJECT_ID_TO_IDENTIFIER)
    )
    service = WorkPackageService(
        api=fake_api,
        settings=settings or make_settings(),
        project_id_to_identifier=known_projects,
        readable_projects=readable_projects or _ReadableIds(known_projects),
        resolve_project_ref=resolve_project_ref,
        resolve_type_id=resolve_type_id,
        resolve_version_id=resolve_version_id,
        resolve_status_id=resolve_status_id,
        resolve_priority_id=resolve_priority_id,
        resolve_principal_id=resolve_principal_id,
        resolve_assignee_id=resolve_assignee_id,
        resolve_sprint_id=resolve_sprint_id,
        resolve_work_package_record=resolve_work_package_record or default_resolve_work_package_record,
        status_api=status_api or _FakeStatusApi(),
        activity_api=activity_api or _FakeActivityApi(),
        user_names=user_names or _no_user_names,
        current_user=current_user,
        work_package_project_allowed_bulk=work_package_project_allowed_bulk
        or _bulk_from_single(work_package_project_allowed or _all_project_allowed),
        references_allowed=references_allowed or _all_references_allowed,
        api_prefix="/api/v3/",
    )
    return service, fake_api


@pytest.mark.asyncio
async def test_list_returns_stamped_summaries() -> None:
    service, _ = _service()

    result = await service.list()

    assert result.total == 1
    assert result.results[0].id == 6


@pytest.mark.asyncio
async def test_search_requires_search_term_builds_filter() -> None:
    service, api = _service()

    await service.search(search="foo")

    assert {"subject_or_id": {"operator": "**", "values": ["foo"]}} in api.list_calls[0]["filters"]


@pytest.mark.asyncio
async def test_list_checks_read_enabled_before_any_resolution_or_request() -> None:
    settings = dataclasses.replace(make_settings(), enable_work_package_read=False)
    service, api = _service(settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.list(project="demo")

    assert api.list_calls == []


@pytest.mark.asyncio
async def test_list_without_project_records_policy_decision_when_no_project_readable() -> None:
    """Regression: with no `project` filter, a non-wildcard read_projects
    scope, and an empty project_id_to_identifier (nothing readable at all),
    this fail-closed branch raised ProjectScopeDeniedError directly without
    recording policy_observation."""
    settings = dataclasses.replace(make_settings(), read_projects=("some-other-project",))
    service, api = _service(settings=settings, project_id_to_identifier={})

    policy_observation.reset()
    with pytest.raises(ProjectScopeDeniedError):
        await service.list()
    assert policy_observation.current_policy_decision() == "project_scope_read_denied"
    assert policy_observation.current_project_scope() is None
    assert api.list_calls == []


@pytest.mark.asyncio
async def test_search_checks_read_enabled_before_any_resolution_or_request() -> None:
    settings = dataclasses.replace(make_settings(), enable_work_package_read=False)
    service, api = _service(settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.search(search="foo")

    assert api.list_calls == []


@pytest.mark.asyncio
async def test_list_my_open_checks_read_enabled_before_current_user_lookup() -> None:
    settings = dataclasses.replace(make_settings(), enable_work_package_read=False)
    service, api = _service(settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.list_my_open()

    assert api.list_calls == []


@pytest.mark.asyncio
async def test_list_my_open_exposes_custom_fields_via_same_normalize_path() -> None:
    """Smoke-level regression guard: list_my_open_work_packages
    reuses the same normalize_work_package_summary/stamp_summary
    path as list()/search() -- custom_fields must appear automatically, with
    no list_my_open-specific production code required."""
    summary_with_cf = dataclasses.replace(_summary(6), custom_fields={"customField1": "Acme Corp"})
    payload = _payload(6)
    api = _FakeWorkPackageApi(raw_elements=[payload])
    api._records_by_id[6] = _record(6, summary=summary_with_cf, payload=payload)
    service, _ = _service(api)

    result = await service.list_my_open()

    assert result.results[0].custom_fields == {"customField1": "Acme Corp"}


@pytest.mark.asyncio
async def test_get_checks_read_enabled_before_fetching() -> None:
    settings = dataclasses.replace(make_settings(), enable_work_package_read=False)
    service, api = _service(settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.get(6)

    assert api.get_calls == []


@pytest.mark.asyncio
async def test_list_exposes_real_total_when_scope_unrestricted() -> None:
    api = _FakeWorkPackageApi(
        raw_elements=[_payload(1), _payload(2)],
        server_total=5,
    )
    service, _ = _service(api, settings=dataclasses.replace(make_settings(), read_projects=("*",)))

    result = await service.list(limit=2)

    assert result.total == 5
    assert result.count == 2
    assert result.next_offset == 2
    assert result.truncated is True


@pytest.mark.asyncio
async def test_list_denies_when_project_cache_empty_under_restricted_scope() -> None:
    """Restricted scope, no explicit project, and the allowed-project-id cache
    is empty -- there is no way to send a server-side project filter that
    provably restricts the query, so this must fail closed with an explicit
    error rather than silently narrow to an untrustworthy page-count total."""
    service, api = _service(
        settings=dataclasses.replace(make_settings(), read_projects=("demo",)),
        project_id_to_identifier={},
    )

    with pytest.raises(ProjectScopeDeniedError, match="OPENPROJECT_READ_PROJECTS"):
        await service.list(limit=2)

    assert api.list_calls == []


@pytest.mark.asyncio
async def test_list_exposes_real_total_when_restricted_scope_filter_sent() -> None:
    """Restricted scope, no explicit project, but the allowed-project-id cache
    IS populated -- a server-side project_id filter covering exactly the
    allowed projects is sent, so the query is provably restricted and the
    server's real total is safe to expose."""
    api = _FakeWorkPackageApi(raw_elements=[_payload(1), _payload(2)], server_total=5)
    service, _ = _service(
        api,
        settings=dataclasses.replace(make_settings(), read_projects=("demo",)),
        project_id_to_identifier={1: "demo"},
    )

    result = await service.list(limit=2)

    assert result.total == 5
    assert result.count == 2
    assert {"project_id": {"operator": "=", "values": ["1"]}} in api.list_calls[0]["filters"]


@pytest.mark.asyncio
async def test_list_with_a_project_names_its_readable_descendants_and_turns_the_expansion_off() -> None:
    """OpenProject adds every descendant of a named project, readable or not, and counts and
    sums them; under a restricted scope the filter names the readable ones itself."""
    api = _FakeWorkPackageApi(raw_elements=[_payload(1)], server_total=1)
    readable_projects = _ReadableIds({1, 5, 9}, descendants={1: {5}})
    service, _ = _service(
        api,
        settings=dataclasses.replace(make_settings(), read_projects=("demo",)),
        project_id_to_identifier={1: "demo"},
        readable_projects=readable_projects,
    )

    await service.list(project="demo", limit=2)

    call = api.list_calls[0]
    assert {"project_id": {"operator": "=", "values": ["1", "5"]}} in call["filters"]
    assert call["include_subprojects"] is False
    assert readable_projects.descendant_calls == [1]


@pytest.mark.asyncio
async def test_search_with_a_project_names_its_readable_descendants_and_turns_the_expansion_off() -> None:
    api = _FakeWorkPackageApi(raw_elements=[_payload(1)], server_total=1)
    service, _ = _service(
        api,
        settings=dataclasses.replace(make_settings(), read_projects=("demo",)),
        project_id_to_identifier={1: "demo"},
        readable_projects=_ReadableIds({1, 5}, descendants={1: {5}}),
    )

    await service.search(search="x", project="demo", limit=2)

    call = api.list_calls[0]
    assert {"project_id": {"operator": "=", "values": ["1", "5"]}} in call["filters"]
    assert call["include_subprojects"] is False


@pytest.mark.asyncio
async def test_list_without_a_project_under_a_restricted_scope_turns_the_expansion_off() -> None:
    api = _FakeWorkPackageApi(raw_elements=[_payload(1)], server_total=1)
    service, _ = _service(
        api,
        settings=dataclasses.replace(make_settings(), read_projects=("demo",)),
        project_id_to_identifier={1: "demo"},
        readable_projects=_ReadableIds({1}),
    )

    await service.list(limit=2)

    assert api.list_calls[0]["include_subprojects"] is False


@pytest.mark.asyncio
async def test_list_under_every_project_leaves_the_server_expansion_alone() -> None:
    api = _FakeWorkPackageApi(raw_elements=[_payload(1)], server_total=1)
    readable_projects = _ReadableIds({1})
    service, _ = _service(api, readable_projects=readable_projects)

    await service.list(project="demo", limit=2)

    call = api.list_calls[0]
    assert {"project_id": {"operator": "=", "values": ["1"]}} in call["filters"]
    assert call["include_subprojects"] is None
    assert readable_projects.descendant_calls == []


@pytest.mark.asyncio
async def test_list_filters_on_freshly_readable_projects_not_on_every_known_one() -> None:
    """A project allowlisted only for writes is known to the link checks but
    must not widen the read filter."""
    api = _FakeWorkPackageApi(raw_elements=[_payload(1)], server_total=1)
    readable_projects = _ReadableIds({1})
    service, _ = _service(
        api,
        settings=dataclasses.replace(make_settings(), read_projects=("demo",), write_projects=("ops",)),
        project_id_to_identifier={1: "demo", 2: "ops"},
        readable_projects=readable_projects,
    )

    await service.list(limit=2)

    assert readable_projects.calls == 1
    assert {"project_id": {"operator": "=", "values": ["1"]}} in api.list_calls[0]["filters"]


@pytest.mark.asyncio
async def test_search_pagination_hints_do_not_leak_untrusted_total() -> None:
    """search() has no restricted-scope project_id filter branch at all --
    next_offset/truncated must NOT be derived from the server's secret total,
    only from whether the raw page came back full."""
    hidden = [_payload(100 + n, project_href="/api/v3/projects/2", project_title="Secret") for n in range(49)]
    api = _FakeWorkPackageApi(raw_elements=[_payload(1), *hidden], server_total=50)
    service, _ = _service(api, settings=dataclasses.replace(make_settings(), read_projects=("demo",)))

    result = await service.search(search="foo", limit=5)

    assert result.total == 1  # NOT the server's secret total of 50
    assert result.next_offset is None
    assert result.truncated is False


@pytest.mark.asyncio
async def test_list_include_sums_populates_groups_and_total_sums_under_open_scope() -> None:
    raw_groups = [{"value": "New", "count": 3, "sums": {"estimatedTime": "P1D"}}]
    raw_total_sums = {"estimatedTime": "P2D"}
    api = _FakeWorkPackageApi(raw_groups=raw_groups, raw_total_sums=raw_total_sums)
    service, _ = _service(api, settings=dataclasses.replace(make_settings(), read_projects=("*",)))

    result = await service.list(group_by="status", include_sums=True)

    assert result.groups == [WorkPackageGroupSums(value="New", count=3, sums={"estimatedTime": "P1D"})]
    assert result.total_sums == {"estimatedTime": "P2D"}
    assert api.list_calls[0]["include_sums"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["estimated_time", "remaining_time", "percentage_done"])
async def test_list_leaves_the_progress_sum_out_of_the_total_and_of_every_group(field: str) -> None:
    sums = {"percentageDone": 40, "storyPoints": 8}
    api = _FakeWorkPackageApi(raw_groups=[{"value": "New", "count": 3, "sums": dict(sums)}], raw_total_sums=dict(sums))
    settings = dataclasses.replace(make_settings(), read_projects=("*",), hidden_fields={"work_package": (field,)})
    service, _ = _service(api, settings=settings)

    result = await service.list(group_by="status", include_sums=True)

    assert result.groups == [WorkPackageGroupSums(value="New", count=3, sums={"storyPoints": 8})]
    assert result.total_sums == {"storyPoints": 8}


@pytest.mark.asyncio
async def test_list_include_sums_without_group_by_still_populates_total_sums() -> None:
    """OpenProject computes totalSums over the whole filtered result set even
    without groupBy -- confirmed live against a real instance. Only `groups`
    depends on group_by being set; `total_sums` does not."""
    api = _FakeWorkPackageApi(raw_groups=None, raw_total_sums={"estimatedTime": "P2D"})
    service, _ = _service(api, settings=dataclasses.replace(make_settings(), read_projects=("*",)))

    result = await service.list(include_sums=True)

    assert result.groups is None
    assert result.total_sums == {"estimatedTime": "P2D"}


@pytest.mark.asyncio
async def test_list_include_sums_defaults_to_none_when_not_requested() -> None:
    service, api = _service()

    result = await service.list(group_by="status")

    assert result.groups is None
    assert result.total_sums is None
    assert api.list_calls[0]["include_sums"] is False


@pytest.mark.asyncio
async def test_search_include_sums_short_circuits_under_restricted_scope_without_project() -> None:
    """Regression guard for the scope-leak this feature could otherwise
    introduce: search() with no explicit project and a restricted
    OPENPROJECT_READ_PROJECTS never achieves total_is_scope_safe, so
    include_sums must never reach the adapter -- OpenProject's own groups/
    totalSums would otherwise be computed over every project the search
    matched, not just the caller's allowed set."""
    raw_groups = [{"value": "New", "count": 3, "sums": {}}]
    api = _FakeWorkPackageApi(raw_groups=raw_groups, raw_total_sums={"estimatedTime": "P1D"})
    service, _ = _service(api, settings=dataclasses.replace(make_settings(), read_projects=("demo",)))

    result = await service.search(search="foo", group_by="status", include_sums=True)

    assert result.groups is None
    assert result.total_sums is None
    assert api.list_calls[0]["include_sums"] is False


@pytest.mark.asyncio
async def test_search_include_sums_populates_when_explicit_project_given() -> None:
    raw_groups = [{"value": "New", "count": 1, "sums": {}}]
    api = _FakeWorkPackageApi(raw_groups=raw_groups, raw_total_sums={"estimatedTime": "PT1H"})
    service, _ = _service(api, settings=dataclasses.replace(make_settings(), read_projects=("demo",)))

    result = await service.search(search="foo", project="demo", group_by="status", include_sums=True)

    assert result.groups == [WorkPackageGroupSums(value="New", count=1, sums={})]
    assert result.total_sums == {"estimatedTime": "PT1H"}
    assert api.list_calls[0]["include_sums"] is True


@pytest.mark.asyncio
async def test_list_filters_out_disallowed_project_before_normalizing() -> None:
    """A raw element outside the read allowlist must be dropped BEFORE
    normalization (not just masked after) -- proven here by an element whose
    project_id (99) isn't in project_id_to_identifier, so
    work_package_payload_allowed denies it under a restricted, non-wildcard
    scope."""
    allowed = _payload(1, project_href="/api/v3/projects/1")
    disallowed = _payload(2, project_href="/api/v3/projects/99", project_title="Other Project")
    api = _FakeWorkPackageApi(raw_elements=[allowed, disallowed], server_total=2)
    service, _ = _service(
        api,
        settings=dataclasses.replace(make_settings(), read_projects=("demo",)),
        project_id_to_identifier={1: "demo"},
    )

    result = await service.list(limit=10)

    assert result.count == 1
    assert result.results[0].id == 1


@pytest.mark.asyncio
async def test_list_does_not_report_truncated_when_limit_lands_exactly_on_last_allowed_item() -> None:
    """Regression: under a restricted, non-wildcard OPENPROJECT_READ_PROJECTS,
    exactly `limit` allowed items exist and nothing else does. list() always
    adds a server-side project_id filter scoped to the allowed projects (see
    list()'s total_is_scope_safe derivation), so it goes through
    _list_collection_fast_path, not the scanned path -- but that fast path
    still applies the client-side allowlist as a second line of defense, and
    still trims to `limit` rather than trusting the server to have honored
    the requested page size exactly."""
    allowed = [_payload(1, project_href="/api/v3/projects/1"), _payload(2, project_href="/api/v3/projects/1")]
    api = _FakeWorkPackageApi(raw_elements=allowed, server_total=2)
    service, _ = _service(
        api,
        settings=dataclasses.replace(make_settings(), read_projects=("demo",)),
        project_id_to_identifier={1: "demo"},
    )

    result = await service.list(limit=2)

    assert [r.id for r in result.results] == [1, 2]
    assert result.truncated is False
    assert result.next_offset is None
    # The fast path requests exactly `limit` from the server (project_id
    # filter already narrows the query server-side).
    assert api.list_calls[0]["limit"] == 2


@pytest.mark.asyncio
async def test_list_reports_truncated_when_a_further_allowed_item_exists_beyond_limit() -> None:
    """Sibling of the above: a genuine (limit + 1)-th allowed item IS present
    -- truncated must still correctly report True in that case."""
    allowed = [
        _payload(1, project_href="/api/v3/projects/1"),
        _payload(2, project_href="/api/v3/projects/1"),
        _payload(3, project_href="/api/v3/projects/1"),
    ]
    api = _FakeWorkPackageApi(raw_elements=allowed, server_total=3)
    service, _ = _service(
        api,
        settings=dataclasses.replace(make_settings(), read_projects=("demo",)),
        project_id_to_identifier={1: "demo"},
    )

    result = await service.list(limit=2)

    assert [r.id for r in result.results] == [1, 2]
    assert result.truncated is True
    assert result.next_offset == 2


@pytest.mark.asyncio
async def test_get_returns_detail_with_full_text() -> None:
    service, _ = _service()

    detail = await service.get(6)

    assert detail.id == 6


@pytest.mark.asyncio
async def test_get_denies_when_project_not_in_read_allowlist() -> None:
    record = _record(6, payload=_payload(6, project_href="/api/v3/projects/99", project_title="Other Project"))
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = record
    service, _ = _service(
        api,
        settings=dataclasses.replace(make_settings(), read_projects=("demo",)),
        project_id_to_identifier={1: "demo"},
    )

    with pytest.raises(PermissionDeniedError):
        await service.get(6)


@pytest.mark.asyncio
async def test_get_stamps_hidden_description_and_zeroes_truncation_metadata() -> None:
    """A hidden 'description' must also blank description_truncated/
    description_length on the returned detail -- otherwise the true length of
    hidden content would leak through those sibling fields even though
    'description' itself is dropped (the adapter's normalize_* is not
    hidden-field-aware by design; masking is this Service's job)."""
    detail_with_meta = dataclasses.replace(_detail(6), description_truncated=True, description_length=900)
    record = _record(6, detail=detail_with_meta)
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = record
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": ("description",)})
    service, _ = _service(api, settings=settings)

    detail = await service.get(6)

    assert detail.description_truncated is False
    assert detail.description_length is None


@pytest.mark.asyncio
async def test_list_stamps_hidden_description_and_zeroes_summary_metadata() -> None:
    """Same as the detail-level test above, but for WorkPackageSummary's
    has_description field too (a field WorkPackageDetail doesn't carry)."""
    summary_with_meta = _summary(6, description="secret", description_truncated=True, description_length=900)
    payload = _payload(6)
    api = _FakeWorkPackageApi(raw_elements=[payload])
    api._records_by_id[6] = _record(6, summary=summary_with_meta, payload=payload)
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": ("description",)})
    service, _ = _service(api, settings=settings)

    result = await service.list()

    summary = result.results[0]
    assert summary.description_truncated is False
    assert summary.description_length is None
    assert summary.has_description is False


# ---------------------------------------------------------------------------
# custom_fields/custom_comments hide-on-read (key-only match)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_hides_custom_field_matched_by_raw_key() -> None:
    detail_with_cf = dataclasses.replace(
        _detail(6),
        custom_fields={"customField1": "Acme Corp", "customField2": 42},
        custom_comments={"customComment1": "a note", "customComment2": "kept"},
    )
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, detail=detail_with_cf)
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("customField1",))
    service, _ = _service(api, settings=settings)

    detail = await service.get(6)

    assert detail.custom_fields == {"customField2": 42}
    # Hiding customField1 also hides its matching customComment1 counterpart
    # (derived from the removed customField<N> id, not matched directly --
    # customComment<N> keys never match a customField<N> hide pattern).
    assert detail.custom_comments == {"customComment2": "kept"}


@pytest.mark.asyncio
async def test_get_does_not_hide_custom_field_matched_only_by_friendly_name() -> None:
    """Read-side hide-on-read is KEY-ONLY (per the approved strategy) --
    a pattern written as the custom field's friendly name (e.g. "Story
    points") has no effect on custom_fields, unlike the write path's
    ensure_custom_field_writable, which matches both the schema name and the
    key. This is the read/write asymmetry documented in field-hiding.md."""
    detail_with_cf = dataclasses.replace(_detail(6), custom_fields={"customField1": 8})
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, detail=detail_with_cf)
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("Story points",))
    service, _ = _service(api, settings=settings)

    detail = await service.get(6)

    assert detail.custom_fields == {"customField1": 8}


@pytest.mark.asyncio
async def test_get_hide_custom_fields_wildcard_matches_raw_key() -> None:
    detail_with_cf = dataclasses.replace(
        _detail(6), custom_fields={"customField1": "a", "customField2": "b", "customField30": "c"}
    )
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, detail=detail_with_cf)
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("customField*",))
    service, _ = _service(api, settings=settings)

    detail = await service.get(6)

    assert detail.custom_fields is None


@pytest.mark.asyncio
async def test_list_hides_custom_field_matched_by_raw_key_on_summary() -> None:
    summary_with_cf = _summary(6)
    summary_with_cf = dataclasses.replace(summary_with_cf, custom_fields={"customField1": "a", "customField2": "b"})
    payload = _payload(6)
    api = _FakeWorkPackageApi(raw_elements=[payload])
    api._records_by_id[6] = _record(6, summary=summary_with_cf, payload=payload)
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("customField2",))
    service, _ = _service(api, settings=settings)

    result = await service.list()

    assert result.results[0].custom_fields == {"customField1": "a"}


@pytest.mark.asyncio
async def test_get_all_custom_fields_hidden_via_whole_field_hide_resets_truncated_flag() -> None:
    """Hiding the WHOLE custom_fields field (OPENPROJECT_HIDE_WORK_PACKAGE_FIELDS
    =custom_fields) must also reset custom_fields_truncated to False --
    otherwise a truncation flag would leak metadata about hidden data, even
    though custom_fields itself is dropped by apply_hidden_fields. Mirrors
    the existing description_truncated/description_length reset above."""
    detail_with_cf = dataclasses.replace(_detail(6), custom_fields={"customField1": "a"}, custom_fields_truncated=True)
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, detail=detail_with_cf)
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": ("custom_fields",)})
    service, _ = _service(api, settings=settings)

    detail = await service.get(6)

    assert "custom_fields" in detail._hidden_keys  # type: ignore[attr-defined]
    assert detail.custom_fields_truncated is False


@pytest.mark.asyncio
async def test_get_all_custom_comments_hidden_via_whole_field_hide_resets_truncated_flag() -> None:
    detail_with_cc = dataclasses.replace(
        _detail(6), custom_comments={"customComment1": "note"}, custom_comments_truncated=True
    )
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, detail=detail_with_cc)
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": ("custom_comments",)})
    service, _ = _service(api, settings=settings)

    detail = await service.get(6)

    assert "custom_comments" in detail._hidden_keys  # type: ignore[attr-defined]
    assert detail.custom_comments_truncated is False


@pytest.mark.asyncio
async def test_get_hiding_version_also_masks_target_versions() -> None:
    # version/target_versions are a coupled alias pair -- hiding just one of
    # them via OPENPROJECT_HIDE_WORK_PACKAGE_FIELDS must hide both, or the
    # other trivially leaks the "hidden" one back out.
    detail_with_versions = dataclasses.replace(_detail(6), version="1.0", target_versions=["1.0"])
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, detail=detail_with_versions)
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": ("version",)})
    service, _ = _service(api, settings=settings)

    detail = await service.get(6)

    assert detail.version is None
    assert detail.target_versions == []
    assert detail._hidden_keys >= {"version", "target_versions"}  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_get_hiding_target_versions_also_masks_version() -> None:
    detail_with_versions = dataclasses.replace(_detail(6), version="1.0", target_versions=["1.0"])
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, detail=detail_with_versions)
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": ("target_versions",)})
    service, _ = _service(api, settings=settings)

    detail = await service.get(6)

    assert detail.version is None
    assert detail.target_versions == []
    assert detail._hidden_keys >= {"version", "target_versions"}  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_get_partial_key_only_hide_leaves_truncated_flag_as_originally_computed() -> None:
    """When only SOME keys are masked via the key-only custom-field hide
    (not the whole field), custom_fields_truncated is left as originally
    computed (the raw-payload pre-mask truncation signal) -- a documented
    choice, distinct from _filter_hierarchy_allowlist's scope-allowlist
    re-derivation (a different class of leak; see _mask_custom_field_values'
    docstring in _work_package_presentation)."""
    detail_with_cf = dataclasses.replace(
        _detail(6), custom_fields={"customField1": "a", "customField2": "b"}, custom_fields_truncated=True
    )
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, detail=detail_with_cf)
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("customField1",))
    service, _ = _service(api, settings=settings)

    detail = await service.get(6)

    assert detail.custom_fields == {"customField2": "b"}
    assert detail.custom_fields_truncated is True


@pytest.mark.asyncio
async def test_get_no_hide_custom_fields_configured_leaves_dict_identity_unchanged() -> None:
    """No OPENPROJECT_HIDE_CUSTOM_FIELDS configured -> _mask_custom_field_keys (in _work_package_presentation)
    returns the original dict object unchanged (no rebuild), per the
    documented no-op-avoidance in _mask_custom_field_keys."""
    original = {"customField1": "a"}
    detail_with_cf = dataclasses.replace(_detail(6), custom_fields=original)
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, detail=detail_with_cf)
    service, _ = _service(api, settings=make_settings())

    detail = await service.get(6)

    assert detail.custom_fields is original


@pytest.mark.asyncio
async def test_get_field_hidden_by_work_package_scope_not_a_sibling_scope() -> None:
    """Entity-scope regression: hiding 'description' under a DIFFERENT
    entity name ('project') must not mask work_package's description --
    masking must be keyed to the work_package entity specifically."""
    settings = dataclasses.replace(make_settings(), hidden_fields={"project": ("description",)})
    service, _ = _service(settings=settings)

    detail = await service.get(6)

    assert detail.description == "Some description"


@pytest.mark.asyncio
async def test_get_filters_hierarchy_entries_outside_read_allowlist() -> None:
    children = [{"href": "/api/v3/work_packages/10", "title": "In scope", "display_id": None}]
    ancestors = [{"href": "/api/v3/work_packages/20", "title": "Out of scope", "display_id": None}]
    detail = _detail(6, children=children, ancestors=ancestors)
    record = _record(6, detail=detail)
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = record

    async def allowed(href: str, *, context=None) -> bool:
        return href == "/api/v3/work_packages/10"

    service, _ = _service(
        api,
        settings=dataclasses.replace(make_settings(), read_projects=("demo",)),
        work_package_project_allowed=allowed,
    )

    result = await service.get(6)

    assert result.children == children
    assert result.ancestors is None  # the only ancestor entry was filtered out


@pytest.mark.asyncio
async def test_get_filters_hierarchy_deduplicates_an_href_shared_by_children_and_ancestors() -> None:
    """Children and ancestors are combined into ONE
    deduplicated bulk resolution, not resolved separately -- a shared href
    appearing in both arrays (e.g. the same work package genuinely is both a
    sibling reference AND an ancestor in some malformed/edge-case server
    response) must only trigger one resolution, not two."""
    shared_href = "/api/v3/work_packages/10"
    children = [{"href": shared_href, "title": "Shared", "display_id": None}]
    ancestors = [{"href": shared_href, "title": "Shared", "display_id": None}]
    detail = _detail(6, children=children, ancestors=ancestors)
    record = _record(6, detail=detail)
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = record

    calls: list[list[str]] = []

    async def tracking_bulk(hrefs, *, context) -> dict[str, bool | Exception]:
        unique = list(dict.fromkeys(hrefs))
        calls.append(unique)
        outcomes: dict[str, bool | Exception] = {}
        for href in unique:
            outcomes[href] = True
            context.set(href, True)
        return outcomes

    service, _ = _service(
        api,
        settings=dataclasses.replace(make_settings(), read_projects=("demo",)),
        work_package_project_allowed_bulk=tracking_bulk,
    )

    result = await service.get(6)

    assert result.children == children
    assert result.ancestors == ancestors
    # ONE bulk call, for the whole combined+deduplicated href set -- not one
    # call for children and a separate one for ancestors, and the shared
    # href appears only once.
    assert calls == [[shared_href]]


@pytest.mark.asyncio
async def test_get_skips_hierarchy_filtering_under_unrestricted_scope() -> None:
    """Under read_projects=('*',), the hierarchy filter must short-circuit
    without calling work_package_project_allowed at all."""
    ancestors = [{"href": "/api/v3/work_packages/20", "title": "Anywhere", "display_id": None}]
    detail = _detail(6, ancestors=ancestors)
    record = _record(6, detail=detail)
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = record

    calls: list[str] = []

    async def tracking_allowed(href: str, *, context=None) -> bool:
        calls.append(href)
        return True

    service, _ = _service(api, work_package_project_allowed=tracking_allowed)

    result = await service.get(6)

    assert result.ancestors == ancestors
    assert calls == []


@pytest.mark.asyncio
async def test_get_batch_partial_failure() -> None:
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6)
    service, _ = _service(api)

    result = await service.get_batch(ids=[6, 999])

    assert result.total == 2
    assert result.succeeded == 1
    assert result.failed == 1
    ok_item = next(item for item in result.results if item.id == 6)
    assert ok_item.success is True
    failed_item = next(item for item in result.results if item.id == 999)
    assert failed_item.success is False


@pytest.mark.asyncio
async def test_get_batch_exposes_custom_fields_via_same_normalize_path() -> None:
    """Smoke-level regression guard: get_work_packages (batch)
    reuses the same normalize_work_package_detail/stamp_detail
    path as get() -- custom_fields/custom_comments must appear automatically,
    with no batch-specific production code required."""
    detail_with_cf = dataclasses.replace(_detail(6), custom_fields={"customField1": "Acme Corp"})
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, detail=detail_with_cf)
    service, _ = _service(api)

    result = await service.get_batch(ids=[6])

    item = result.results[0]
    assert item.success is True
    assert item.work_package is not None
    assert item.work_package.custom_fields == {"customField1": "Acme Corp"}


@pytest.mark.asyncio
async def test_get_batch_rejects_empty_ids() -> None:
    service, _ = _service()

    with pytest.raises(ValueError):
        await service.get_batch(ids=[])


@pytest.mark.asyncio
async def test_get_batch_rejects_too_many_ids() -> None:
    service, _ = _service()

    with pytest.raises(ValueError):
        await service.get_batch(ids=list(range(101)))


class _ConcurrencyTrackingWorkPackageApi(_FakeWorkPackageApi):
    """Records the observed peak of concurrent in-flight `get()` calls.

    Each call increments a counter, yields control (so overlapping calls
    actually interleave instead of running back-to-back under a single
    event-loop tick), then decrements -- the same shape a real HTTP call's
    await point would produce.
    """

    def __init__(self, *, ids: list[int]) -> None:
        super().__init__()
        self._records_by_id = {i: _record(i) for i in ids}
        self.active = 0
        self.peak_active = 0

    async def get(self, work_package_ref: str, *, text_limit: int | None = None) -> WorkPackageRecord:
        self.active += 1
        self.peak_active = max(self.peak_active, self.active)
        try:
            await asyncio.sleep(0)
            return await super().get(work_package_ref, text_limit=text_limit)
        finally:
            self.active -= 1


@pytest.mark.asyncio
async def test_get_batch_bounds_concurrent_requests_to_the_semaphore_limit() -> None:
    """Regression: get_batch used to fan out asyncio.gather with
    no concurrency cap at all -- up to BATCH_READ_MAX_IDS (100) requests
    could fire simultaneously. The shared, Service-level semaphore must keep
    the observed peak at or below its configured limit."""
    ids = list(range(1, 51))
    api = _ConcurrencyTrackingWorkPackageApi(ids=ids)
    service, _ = _service(api)

    await service.get_batch(ids=ids)

    assert api.peak_active <= 10
    assert api.peak_active > 1, "expected genuine overlap between calls, not accidental serialization"


@pytest.mark.asyncio
async def test_get_batch_hierarchy_filtering_completes_under_a_timeout_while_f6_semaphore_is_saturated() -> None:
    """Structural independence of the batch-read and allowlist semaphores,
    behaviorally proven (not just
    the object-identity assertion in test_architecture_boundaries.py): each
    of get_batch()'s 10 concurrently in-flight get() calls holds a
    `_batch_read_semaphore` permit for its ENTIRE duration, INCLUDING its own
    nested `_filter_hierarchy_allowlist()` call, which needs the SEPARATE
    allowlist semaphore to resolve each work package's ancestor href. If the
    two semaphores were shared, this would deadlock: all 10 permits held by
    the 10 in-flight get() calls, every one of them then blocked waiting for
    an allowlist permit that can only free up once a get() call finishes -- which
    can't happen while it's still waiting. Proven by requiring the whole
    get_batch() (more ids than the semaphore limit, so genuine saturation is
    guaranteed) to complete within a generous timeout."""
    ids = list(range(1, 21))  # double the semaphore limit -- guarantees saturation, not just possible overlap
    ancestor_href = "/api/v3/work_packages/999"

    class _HierarchyApi(_ConcurrencyTrackingWorkPackageApi):
        def __init__(self, *, ids: list[int]) -> None:
            super().__init__(ids=ids)
            self._records_by_id = {
                i: _record(i, detail=_detail(i, ancestors=[{"href": ancestor_href, "title": "Ancestor"}])) for i in ids
            }

    api = _HierarchyApi(ids=ids)
    settings = dataclasses.replace(make_settings(), read_projects=("demo",))

    class _AncestorLookupApi:
        """Minimal real WorkPackageLookupApi fake, used ONLY so this test
        routes through the REAL `WorkPackageResolver.project_links_allowed`
        (and its real, separate `_allowlist_semaphore`) instead of a fake
        bulk callback that never touches the actual F3 semaphore -- a fake
        callback would only prove F6 doesn't deadlock on ITSELF, not that F6
        and the real F3 semaphore are safe together (a fake bulk hook
        would never exercise the real semaphore this test claims to prove
        independence from)."""

        async def get(self, work_package_ref: str) -> dict:
            raise AssertionError("unused")

        async def get_by_href(self, href: str) -> dict:
            await asyncio.sleep(0)  # yields control, same as a real leaf HTTP lookup would
            return {"id": 999, "_links": {"project": {"href": "/api/v3/projects/1", "title": "Demo"}}}

    resolver = WorkPackageResolver(
        api=_AncestorLookupApi(), settings=settings, project_id_to_identifier=PROJECT_ID_TO_IDENTIFIER
    )
    service, _ = _service(
        api,
        settings=settings,
        work_package_project_allowed=resolver.project_link_allowed,
        work_package_project_allowed_bulk=resolver.project_links_allowed,
    )

    result = await asyncio.wait_for(service.get_batch(ids=ids), timeout=5.0)

    assert result.succeeded == len(ids)
    assert api.peak_active <= 10


@pytest.mark.asyncio
async def test_get_batch_semaphore_is_shared_across_concurrent_calls() -> None:
    """The semaphore is a Service-level attribute, not created per get_batch()
    call -- two simultaneous get_batch() calls on the SAME Service instance
    must share one combined cap, not each get their own independent 10."""
    api = _ConcurrencyTrackingWorkPackageApi(ids=list(range(1, 51)))
    service, _ = _service(api)

    await asyncio.gather(
        service.get_batch(ids=list(range(1, 26))),
        service.get_batch(ids=list(range(26, 51))),
    )

    assert api.peak_active <= 10


@pytest.mark.asyncio
async def test_get_batch_releases_permit_after_expected_error() -> None:
    """A permit consumed by a work package that fails with an expected,
    item-local error (OpenProjectError/InvalidInputError) must still be
    released -- otherwise the semaphore would leak capacity on every failed
    item and eventually deadlock the whole batch."""
    api = _FakeWorkPackageApi()
    api._records_by_id = {6: _record(6)}
    service, _ = _service(api)

    # All of these ids are unknown to the fake API and will fail -- if a
    # single permit leaked per failure, batches larger than the semaphore
    # size (10) would hang instead of completing.
    result = await service.get_batch(ids=list(range(100, 115)))

    assert result.failed == 15
    assert result.succeeded == 0


@pytest.mark.asyncio
async def test_get_batch_unexpected_exception_still_propagates_and_aborts_batch() -> None:
    """Pre-existing behavior, unchanged by the new semaphore: fetch_one only
    catches (OpenProjectError, InvalidInputError) -- any OTHER exception
    propagates out of asyncio.gather() and aborts the whole batch rather
    than becoming an item-local failure."""

    class _BoomApi(_FakeWorkPackageApi):
        async def get(self, work_package_ref: str, *, text_limit: int | None = None) -> WorkPackageRecord:
            if work_package_ref == "7":
                raise RuntimeError("boom")
            return await super().get(work_package_ref, text_limit=text_limit)

    api = _BoomApi()
    api._records_by_id = {6: _record(6), 7: _record(7)}
    service, _ = _service(api)

    with pytest.raises(RuntimeError, match="boom"):
        await service.get_batch(ids=[6, 7])


@pytest.mark.asyncio
async def test_get_batch_preserves_input_order_in_results() -> None:
    api = _FakeWorkPackageApi()
    api._records_by_id = {i: _record(i) for i in (3, 1, 2)}
    service, _ = _service(api)

    result = await service.get_batch(ids=[3, 1, 2])

    assert [item.id for item in result.results] == [3, 1, 2]


@pytest.mark.asyncio
async def test_apply_date_filters_rejects_both_on_and_between() -> None:
    service, _ = _service()

    with pytest.raises(InvalidInputError):
        await service.list(created_on="2026-01-01", created_between=["2026-01-01", "2026-01-31"])


@pytest.mark.asyncio
async def test_overdue_only_filters_by_due_date_before_today_and_open_status() -> None:
    service, api = _service()

    await service.list(overdue_only=True)

    filters = api.list_calls[0]["filters"]
    assert {"due_date": {"operator": "<t-", "values": ["1"]}} in filters
    assert {"status_id": {"operator": "o", "values": []}} in filters


@pytest.mark.asyncio
async def test_due_within_days_filters_by_relative_date_range() -> None:
    service, api = _service()

    await service.list(due_within_days=7)

    filters = api.list_calls[0]["filters"]
    assert {"due_date": {"operator": "<t+", "values": ["7"]}} in filters


@pytest.mark.asyncio
async def test_due_within_days_zero_is_a_legal_boundary_value() -> None:
    """due_within_days=0 (due today only) is a legal, non-negative boundary --
    distinct from None (the "no filter" default), which must not raise."""
    service, api = _service()

    await service.list(due_within_days=0)

    filters = api.list_calls[0]["filters"]
    assert {"due_date": {"operator": "<t+", "values": ["0"]}} in filters


@pytest.mark.asyncio
async def test_overdue_only_rejects_combination_with_due_on() -> None:
    service, _ = _service()

    with pytest.raises(InvalidInputError):
        await service.list(overdue_only=True, due_on="2026-01-01")


@pytest.mark.asyncio
async def test_overdue_only_rejects_combination_with_due_within_days() -> None:
    service, _ = _service()

    with pytest.raises(InvalidInputError):
        await service.list(overdue_only=True, due_within_days=3)


@pytest.mark.asyncio
async def test_due_within_days_rejects_combination_with_due_between() -> None:
    service, _ = _service()

    with pytest.raises(InvalidInputError):
        await service.list(due_within_days=3, due_between=["2026-01-01", "2026-01-31"])


@pytest.mark.asyncio
async def test_due_within_days_rejects_negative_value() -> None:
    service, _ = _service()

    with pytest.raises(InvalidInputError):
        await service.list(due_within_days=-1)


@pytest.mark.asyncio
async def test_search_overdue_only_filters_by_due_date_before_today_and_open_status() -> None:
    service, api = _service()

    await service.search(search="foo", overdue_only=True)

    filters = api.list_calls[0]["filters"]
    assert {"due_date": {"operator": "<t-", "values": ["1"]}} in filters
    assert {"status_id": {"operator": "o", "values": []}} in filters


@pytest.mark.asyncio
async def test_list_my_open_uses_current_user_and_open_status_filter() -> None:
    service, api = _service()

    await service.list_my_open()

    filters = api.list_calls[0]["filters"]
    assert {"assigned_to_id": {"operator": "=", "values": ["42"]}} in filters
    assert {"status_id": {"operator": "o", "values": []}} in filters


@pytest.mark.asyncio
async def test_list_collection_defense_in_depth_guard_on_empty_read_scope() -> None:
    """Direct test of the shared `_list_collection` helper's own empty-scope
    guard, independent of its public callers (list/search/list_my_open), so a
    future new caller can't silently bypass it -- re-anchored from
    tests/unit/test_work_package_reads.py's client.py-level equivalent
    (test_list_work_package_collection_defense_in_depth_guard), which called
    the now-deleted private client.py method directly."""

    class _NoRequestApi:
        async def list(self, **kwargs):
            raise AssertionError("no request should ever be issued")

        def to_record(self, payload, *, text_limit):
            raise AssertionError("no record should ever be built")

        async def get(self, work_package_ref, *, text_limit=None):
            raise AssertionError("no request should ever be issued")

    service, _ = _service(_NoRequestApi(), settings=dataclasses.replace(make_settings(), read_projects=()))

    result = await service._list_collection(
        project_id=None, filters=[], offset=1, limit=10, sort_by=None, group_by=None, total_is_scope_safe=False
    )

    assert result.count == 0
    assert result.results == []
    assert result.next_offset is None
    assert result.truncated is False


@pytest.mark.asyncio
async def test_get_stays_masked_under_restricted_scope_even_with_hierarchy_present() -> None:
    """Regression: apply_hidden_fields stamps `_hidden_keys` as a
    dynamic (non-dataclass-field) attribute. dataclasses.replace() -- which
    _filter_hierarchy_allowlist calls whenever read_projects is restricted
    (not "*") -- builds a brand-new instance carrying only the declared
    dataclass fields, silently dropping `_hidden_keys`. Stamping BEFORE
    filtering meant every get() call under a restricted scope returned a
    fully UNMASKED detail, leaking any hidden work_package field regardless
    of whether children/ancestors were even present. This test uses a
    RESTRICTED scope (not "*") specifically because the bug only manifests
    when _filter_hierarchy_allowlist actually calls dataclasses.replace()."""
    ancestors = [{"href": "/api/v3/work_packages/20", "title": "Parent", "display_id": None}]
    detail = _detail(6, ancestors=ancestors)
    record = _record(6, detail=detail)
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = record
    settings = dataclasses.replace(
        make_settings(), read_projects=("demo",), hidden_fields={"work_package": ("description",)}
    )
    service, _ = _service(api, settings=settings, work_package_project_allowed=_all_project_allowed)

    result = await service.get(6)

    # Hidden fields are TAGGED, not nulled (see hidden_fields.apply_hidden_fields's
    # own docstring: the value stays on the dataclass; presentation._to_payload's
    # serialization seam is what actually drops the key from the response).
    # The bug this test guards is `_hidden_keys` going missing entirely --
    # which would make _to_payload treat the field as NOT hidden at all.
    assert getattr(result, "_hidden_keys", frozenset()) == frozenset({"description"})


@pytest.mark.asyncio
async def test_get_hierarchy_truncated_flag_cleared_when_all_visible_entries_filtered_out() -> None:
    """Regression: the Adapter computes
    children_truncated/ancestors_truncated from the RAW, pre-allowlist-filter
    element count. If every entry beyond the raw limit is itself
    out-of-scope, leaving *_truncated True after filtering down to zero
    visible entries discloses the mere existence of hierarchy members the
    caller isn't allowed to see. `_filter_hierarchy_allowlist` must clear the
    flag whenever the allowlist filter actually removed something."""
    ancestors = [{"href": "/api/v3/work_packages/20", "title": "Out of scope", "display_id": None}]
    detail = dataclasses.replace(_detail(6, ancestors=ancestors), ancestors_truncated=True)
    record = _record(6, detail=detail)
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = record
    service, _ = _service(
        api,
        settings=dataclasses.replace(make_settings(), read_projects=("demo",)),
        work_package_project_allowed=_no_project_allowed,
    )

    result = await service.get(6)

    assert result.ancestors is None
    assert result.ancestors_truncated is False


@pytest.mark.asyncio
async def test_get_hierarchy_truncated_flag_preserved_when_nothing_filtered_out() -> None:
    """Counterpart to the test above: when the allowlist filter removes
    NOTHING (every raw entry survives), the truncated flag must stay exactly
    as the Adapter computed it -- proving the fix doesn't just always clear
    the flag, only when filtering actually changed the visible count."""
    ancestors = [{"href": "/api/v3/work_packages/20", "title": "In scope", "display_id": None}]
    detail = dataclasses.replace(_detail(6, ancestors=ancestors), ancestors_truncated=True)
    record = _record(6, detail=detail)
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = record
    service, _ = _service(
        api,
        settings=dataclasses.replace(make_settings(), read_projects=("demo",)),
        work_package_project_allowed=_all_project_allowed,
    )

    result = await service.get(6)

    assert result.ancestors == ancestors
    assert result.ancestors_truncated is True


# ----------------------------------------------------------------------
# create()
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_preview_without_commit_does_not_call_commit_create() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    result = await service.create(project="demo", type="Task", subject="New WP", confirm=False)

    assert result.state == "preview"
    assert result.ready is True
    assert api.commit_create_calls == []
    assert len(api.validate_create_calls) == 1


@pytest.mark.asyncio
async def test_create_commit_calls_commit_create_and_masks_result() -> None:
    api = _FakeWorkPackageApi()
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": ("description",)})
    service, _ = _service(api, settings=settings)

    result = await service.create(project="demo", type="Task", subject="New WP", confirm=True)

    assert result.state == "confirmed"
    assert result.ready is True
    assert len(api.commit_create_calls) == 1
    assert result.result is not None
    # apply_hidden_fields stamps a _hidden_keys marker; it does not blank the
    # field itself -- presentation._to_payload's serialization layer drops the
    # key entirely at the MCP response boundary.
    assert result.result._hidden_keys == frozenset({"description"})


@pytest.mark.asyncio
async def test_create_strips_unrequested_target_versions_on_commit() -> None:
    # Regression: OpenProject's form response echoes an unrequested
    # _links.targetVersions, which the server rejects on commit as a
    # version/targetVersions conflict.
    api = _TargetVersionsEchoingWorkPackageApi()
    service, _ = _service(api)

    preview = await service.create(project="demo", type="Task", subject="New WP", version="1.0", confirm=False)
    assert "targetVersions" in preview.payload["_links"]

    result = await service.create(project="demo", type="Task", subject="New WP", version="1.0", confirm=True)

    assert result.state == "confirmed"
    assert len(api.commit_create_calls) == 1
    committed_payload = api.commit_create_calls[0]
    assert "targetVersions" not in committed_payload["_links"]


@pytest.mark.asyncio
async def test_create_target_versions_restores_echoed_empty_list_on_commit() -> None:
    # Mirror-image regression of the strip test above: OpenProject's form
    # response also echoes a wrong targetVersions when target_versions
    # itself was the field requested -- the caller's actual write must win
    # over the broken echo, not be silently discarded by it.
    api = _TargetVersionsEchoingWorkPackageApi()
    service, _ = _service(api)

    preview = await service.create(
        project="demo", type="Task", subject="New WP", target_versions=["1.0"], confirm=False
    )
    # Proves the fake really does simulate the broken echo.
    assert preview.payload["_links"]["targetVersions"] == []

    result = await service.create(project="demo", type="Task", subject="New WP", target_versions=["1.0"], confirm=True)

    assert result.state == "confirmed"
    assert len(api.commit_create_calls) == 1
    committed_payload = api.commit_create_calls[0]
    assert committed_payload["_links"]["targetVersions"] == [{"href": "/api/v3/versions/4"}]


@pytest.mark.asyncio
async def test_create_rejects_when_write_scope_denies_project() -> None:
    api = _FakeWorkPackageApi()

    async def resolve_project_ref_denied(project_ref, *, write=False, context=None):
        raise PermissionDeniedError("OpenProject writes to this project are disabled by OPENPROJECT_WRITE_PROJECTS.")

    service, _ = _service(api)
    service._resolve_project_ref = resolve_project_ref_denied  # type: ignore[method-assign]

    with pytest.raises(PermissionDeniedError):
        await service.create(project="demo", type="Task", subject="New WP", confirm=False)


@pytest.mark.asyncio
async def test_create_rejects_write_to_hidden_field() -> None:
    api = _FakeWorkPackageApi()
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": ("subject",)})
    service, _ = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden"):
        await service.create(project="demo", type="Task", subject="New WP", confirm=False)


@pytest.mark.asyncio
async def test_create_legacy_version_write_rejected_when_only_target_versions_hidden() -> None:
    # version/target_versions write the same underlying data -- hiding just
    # target_versions must also block a legacy version=... write, not only a
    # target_versions=[...] write, or the coupled-alias write-side gate would
    # be trivially bypassable via the other field's name.
    api = _FakeWorkPackageApi()
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": ("target_versions",)})
    service, _ = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden"):
        await service.create(project="demo", type="Task", subject="New WP", version="1.0", confirm=False)


@pytest.mark.asyncio
async def test_create_legacy_version_clear_rejected_when_only_target_versions_hidden() -> None:
    from openproject_ce_mcp.app.services.work_package_service import CLEAR_VERSION

    api = _FakeWorkPackageApi()
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": ("target_versions",)})
    service, _ = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden"):
        await service.create(project="demo", type="Task", subject="New WP", version=CLEAR_VERSION, confirm=False)


@pytest.mark.asyncio
async def test_create_target_versions_write_rejected_when_only_version_hidden() -> None:
    # The reverse direction: hiding just version must also block a
    # target_versions=[...] write (already covered implicitly by the
    # existing ensure_field_writable("version", ...) call in the
    # target_versions branch, but asserted explicitly here for symmetry).
    api = _FakeWorkPackageApi()
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": ("version",)})
    service, _ = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden"):
        await service.create(project="demo", type="Task", subject="New WP", target_versions=["1.0"], confirm=False)


@pytest.mark.asyncio
async def test_create_reports_validation_errors_as_not_ready() -> None:
    api = _FakeWorkPackageApi()
    api.validation_errors_queue.append({"subject": ValidationFailure("can't be blank")})
    service, _ = _service(api)

    result = await service.create(project="demo", type="Task", subject="New WP", confirm=False)

    assert result.ready is False
    assert result.validation_errors == {"subject": ValidationFailure("can't be blank")}
    assert api.commit_create_calls == []


@pytest.mark.asyncio
async def test_create_custom_field_input_rejected_by_raw_key() -> None:
    api = _FakeWorkPackageApi()
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("Story points",))
    service, _ = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="OPENPROJECT_HIDE_CUSTOM_FIELDS"):
        await service.create(
            project="demo", type="Task", subject="New WP", custom_fields={"Story points": 8}, confirm=False
        )


@pytest.mark.asyncio
async def test_a_write_preview_drops_the_hidden_custom_field_values_the_form_echoes() -> None:
    class _EchoingApi(_FakeWorkPackageApi):
        async def validate_create(self, project_id: str, payload: dict) -> dict:
            form = await super().validate_create(project_id, payload)
            form["_embedded"]["payload"] = {
                **payload,
                "customField2": "SECRET VALUE",
                "customField3": "visible",
                "_links": {**payload.get("_links", {}), "customField2": {"href": "/api/v3/users/9"}},
            }
            return form

    settings = dataclasses.replace(make_settings(), hide_custom_fields=("customField2",))
    service, _ = _service(_EchoingApi(), settings=settings)

    result = await service.create(project="demo", type="Task", subject="New WP", confirm=False)

    assert result.payload["customField3"] == "visible"
    assert "customField2" not in result.payload
    assert "customField2" not in result.payload.get("_links", {})


@pytest.mark.asyncio
async def test_create_custom_field_resolved_via_schema() -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = {
        "customField10": {"name": "Story points", "location": "payload"},
    }
    service, _ = _service(api)

    result = await service.create(
        project="demo", type="Task", subject="New WP", custom_fields={"customField10": 8}, confirm=False
    )

    assert result.ready is True
    assert result.payload["customField10"] == 8
    # A payload-located field is not matched against options, so none are read.
    assert api.field_options_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "expected"),
    [
        ({"name": "Release", "type": "Version", "location": "_links"}, {"customField10": {"href": None}}),
        ({"name": "Release", "type": "[]Version", "location": "_links"}, {"customField10": []}),
        ({"name": "Release", "type": "String", "location": "payload"}, None),
    ],
    ids=["single link", "multi link", "plain"],
)
async def test_create_clears_a_custom_field_with_null_by_its_location_and_arity(field, expected) -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = {"customField10": field}
    service, _ = _service(api)

    result = await service.create(
        project="demo", type="Task", subject="New WP", custom_fields={"customField10": None}, confirm=False
    )

    assert result.payload.get("_links", {}).get("customField10") == (expected or {}).get("customField10")
    assert result.payload.get("customField10", "absent") == (None if expected is None else "absent")


@pytest.mark.asyncio
async def test_create_refuses_custom_fields_when_the_work_package_hide_setting_hides_them() -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = {"customField10": {"name": "Story points", "location": "payload"}}
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": ("custom_fields",)})
    service, _ = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="'custom_fields' is hidden"):
        await service.create(
            project="demo", type="Task", subject="New WP", custom_fields={"customField10": 8}, confirm=False
        )

    assert api.commit_create_calls == []


@pytest.mark.asyncio
async def test_create_custom_field_rejected_after_schema_resolution_by_resolved_name() -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = {
        "customField10": {"name": "Story points", "location": "payload"},
    }
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("Story points",))
    service, _ = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="OPENPROJECT_HIDE_CUSTOM_FIELDS"):
        await service.create(
            project="demo", type="Task", subject="New WP", custom_fields={"customField10": 8}, confirm=False
        )


@pytest.mark.asyncio
async def test_create_assignee_rejects_name_search() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    with pytest.raises(InvalidInputError, match="assignee must be a positive integer user id or 'me'"):
        await service.create(project="demo", type="Task", subject="New WP", assignee="Jane Doe", confirm=False)


@pytest.mark.asyncio
async def test_create_resolves_parent_with_write_true() -> None:
    api = _FakeWorkPackageApi()
    seen_write: list[bool] = []

    async def resolve_work_package_record(ref, *, write=False):
        seen_write.append(write)
        return ResolvedRecord(id=int(ref), payload=_payload(int(ref)))

    service, _ = _service(api, resolve_work_package_record=resolve_work_package_record)

    await service.create(project="demo", type="Task", subject="Child", parent_work_package_id=6, confirm=False)

    assert seen_write == [True]


@pytest.mark.asyncio
async def test_create_denies_write_when_parent_project_not_write_allowed() -> None:
    """The PARENT's own project must be write-authorized too, not
    just the (about-to-be-created child's) `project` argument -- a caller
    with write access to "demo" must not be able to attach a new child under
    a parent work package in "other", which they can only read. Unlike
    `test_create_resolves_parent_with_write_true` above, this uses the REAL
    `WorkPackageResolver.resolve_record` (mirroring `ensure_project_write_link_
    allowed`'s actual enforcement) instead of a fake resolver that always
    succeeds, so the denial actually has to propagate out of create()."""
    api = _FakeWorkPackageApi()
    settings = dataclasses.replace(make_settings(), read_projects=("*",), write_projects=("demo",))

    class _ParentLookupApi:
        async def get(self, work_package_ref: str) -> dict:
            return {
                "id": int(work_package_ref),
                "_links": {"project": {"href": "/api/v3/projects/20", "title": "Other"}},
            }

        async def get_by_href(self, href: str) -> dict:
            raise AssertionError("unused")

    resolver = WorkPackageResolver(
        api=_ParentLookupApi(), settings=settings, project_id_to_identifier=PROJECT_ID_TO_IDENTIFIER
    )
    service, _ = _service(api, settings=settings, resolve_work_package_record=resolver.resolve_record)

    with pytest.raises(PermissionDeniedError, match="OPENPROJECT_WRITE_PROJECTS"):
        await service.create(project="demo", type="Task", subject="Child", parent_work_package_id=6, confirm=True)

    assert api.commit_create_calls == []


@pytest.mark.asyncio
async def test_create_target_versions_resolves_each_ref_once() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)
    resolved_refs: list[str] = []

    async def resolve_version_id(version_ref, *, project=None, context=None):
        resolved_refs.append(version_ref)
        return {"1.0": "10", "2.0": "20"}[version_ref]

    service._resolve_version_id = resolve_version_id  # type: ignore[method-assign]

    result = await service.create(
        project="demo", type="Task", subject="New WP", target_versions=["1.0", "2.0"], confirm=False
    )

    assert resolved_refs == ["1.0", "2.0"]
    assert result.payload["_links"]["targetVersions"] == [
        {"href": "/api/v3/versions/10"},
        {"href": "/api/v3/versions/20"},
    ]


@pytest.mark.asyncio
async def test_create_target_versions_dedupes_repeated_refs() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    result = await service.create(
        project="demo", type="Task", subject="New WP", target_versions=["1.0", "1.0"], confirm=False
    )

    assert result.payload["_links"]["targetVersions"] == [{"href": "/api/v3/versions/4"}]


@pytest.mark.asyncio
async def test_create_target_versions_empty_list_sets_empty_links() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    result = await service.create(project="demo", type="Task", subject="New WP", target_versions=[], confirm=False)

    assert result.payload["_links"]["targetVersions"] == []


@pytest.mark.asyncio
async def test_create_observed_in_versions_resolves_dedupes_and_links() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)
    resolved_refs: list[str] = []

    async def resolve_version_id(version_ref, *, project=None, context=None):
        resolved_refs.append(version_ref)
        return {"1.0": "10", "2.0": "20"}[version_ref]

    service._resolve_version_id = resolve_version_id  # type: ignore[method-assign]

    result = await service.create(
        project="demo", type="Task", subject="New WP", observed_in_versions=["1.0", "2.0", "1.0"], confirm=False
    )

    assert resolved_refs == ["1.0", "2.0"]
    assert result.payload["_links"]["observedInVersions"] == [
        {"href": "/api/v3/versions/10"},
        {"href": "/api/v3/versions/20"},
    ]


@pytest.mark.asyncio
async def test_create_observed_in_versions_empty_list_sets_empty_links() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    result = await service.create(project="demo", type="Task", subject="New WP", observed_in_versions=[], confirm=False)

    assert result.payload["_links"]["observedInVersions"] == []


@pytest.mark.asyncio
async def test_create_observed_in_versions_rejected_when_the_form_does_not_echo_the_attribute() -> None:
    # Servers before 17.9 (or a type without the attribute) drop the unknown
    # link silently; the write must fail instead of confirming a lost value.
    class _DroppingApi(_FakeWorkPackageApi):
        async def validate_create(self, project_id: str, payload: dict) -> dict:
            echoed = {**payload, "_links": {k: v for k, v in payload["_links"].items() if k != "observedInVersions"}}
            return await super().validate_create(project_id, echoed)

    api = _DroppingApi()
    service, _ = _service(api)

    with pytest.raises(InvalidInputError, match="requires OpenProject 17.9"):
        await service.create(project="demo", type="Task", subject="New WP", observed_in_versions=["1.0"], confirm=False)


@pytest.mark.asyncio
async def test_create_observed_in_versions_rejected_when_hidden() -> None:
    settings = dataclasses.replace(make_settings(), hide_work_package_fields=("observed_in_versions",))
    api = _FakeWorkPackageApi()
    service, _ = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="observed_in_versions"):
        await service.create(project="demo", type="Task", subject="New WP", observed_in_versions=["1.0"], confirm=False)


@pytest.mark.asyncio
async def test_list_observed_in_version_filter_resolves_the_version() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    await service.list(observed_in_version="1.0")

    assert {"observed_in_version_id": {"operator": "=", "values": ["4"]}} in api.list_calls[0]["filters"]


@pytest.mark.asyncio
async def test_create_version_and_target_versions_together_rejected() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    with pytest.raises(InvalidInputError, match="cannot both be"):
        await service.create(
            project="demo", type="Task", subject="New WP", version="1.0", target_versions=["2.0"], confirm=False
        )


@pytest.mark.asyncio
async def test_create_target_versions_not_stripped_by_echo_workaround() -> None:
    # The single most important new test: the strip-workaround (triggered by
    # version is not None) exists for a genuinely different bug (an
    # unrequested targetVersions echoed back on a legacy version= write) and
    # must never strip a real target_versions=[...] write. Uses the plain
    # fake (echoes the payload actually sent) rather than
    # _TargetVersionsEchoingWorkPackageApi, which always overwrites
    # targetVersions with [] regardless of what was sent -- that fixture
    # simulates the echo bug itself, not a genuine write's round-trip, so it
    # cannot distinguish "stripped" from "server always returns []" here.
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    result = await service.create(project="demo", type="Task", subject="New WP", target_versions=["1.0"], confirm=True)

    assert result.state == "confirmed"
    committed_payload = api.commit_create_calls[0]
    assert committed_payload["_links"]["targetVersions"] == [{"href": "/api/v3/versions/4"}]


# ----------------------------------------------------------------------
# create_subtask()
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_subtask_derives_project_from_parent_link() -> None:
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, payload=_payload(6, project_href="/api/v3/projects/1", project_title="Demo"))
    service, _ = _service(api)

    result = await service.create_subtask(parent_work_package_id=6, type="Task", subject="Child task", confirm=False)

    assert result.ready is True
    assert [project_id for project_id, _ in api.validate_create_calls] == ["1", "1"]
    assert "parent" not in api.validate_create_calls[0][1]["_links"]
    assert api.validate_create_calls[-1][1]["_links"]["parent"]["href"] == "/api/v3/work_packages/6"


@pytest.mark.asyncio
async def test_create_subtask_strips_unrequested_target_versions_on_commit() -> None:
    api = _TargetVersionsEchoingWorkPackageApi()
    api._records_by_id[6] = _record(6, payload=_payload(6, project_href="/api/v3/projects/1", project_title="Demo"))
    service, _ = _service(api)

    result = await service.create_subtask(
        parent_work_package_id=6, type="Task", subject="Child task", version="1.0", confirm=True
    )

    assert result.state == "confirmed"
    committed_payload = api.commit_create_calls[0]
    assert "targetVersions" not in committed_payload["_links"]


@pytest.mark.asyncio
async def test_create_subtask_target_versions_restores_echoed_empty_list_on_commit() -> None:
    api = _TargetVersionsEchoingWorkPackageApi()
    api._records_by_id[6] = _record(6, payload=_payload(6, project_href="/api/v3/projects/1", project_title="Demo"))
    service, _ = _service(api)

    result = await service.create_subtask(
        parent_work_package_id=6, type="Task", subject="Child task", target_versions=["1.0"], confirm=True
    )

    assert result.state == "confirmed"
    committed_payload = api.commit_create_calls[0]
    assert committed_payload["_links"]["targetVersions"] == [{"href": "/api/v3/versions/4"}]


@pytest.mark.asyncio
async def test_create_subtask_denies_write_when_parent_project_not_write_allowed() -> None:
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, payload=_payload(6, project_href="/api/v3/projects/20", project_title="Other"))
    settings = dataclasses.replace(make_settings(), read_projects=("*",), write_projects=("demo",))
    service, _ = _service(api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.create_subtask(parent_work_package_id=6, type="Task", subject="Child task", confirm=False)


@pytest.mark.asyncio
async def test_create_subtask_missing_project_link_raises() -> None:
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, payload={"id": 6, "subject": "Parent", "_links": {}})
    service, _ = _service(api)

    with pytest.raises(OpenProjectServerError, match="missing a project link"):
        await service.create_subtask(parent_work_package_id=6, type="Task", subject="Child task", confirm=False)


# ----------------------------------------------------------------------
# bulk_create()
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_bulk_create_preview_reports_success_without_committing() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    result = await service.bulk_create(
        items=[
            {"project": "demo", "type": "Task", "subject": "One"},
            {"project": "demo", "type": "Task", "subject": "Two"},
        ],
        confirm=False,
    )

    assert result.total == 2
    assert result.succeeded == 2
    assert result.failed == 0
    assert result.confirmed is False
    assert api.commit_create_calls == []


@pytest.mark.asyncio
async def test_bulk_create_commit_creates_every_item() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    result = await service.bulk_create(
        items=[
            {"project": "demo", "type": "Task", "subject": "One"},
            {"project": "demo", "type": "Task", "subject": "Two"},
        ],
        confirm=True,
    )

    assert result.succeeded == 2
    assert len(api.commit_create_calls) == 2


@pytest.mark.asyncio
async def test_bulk_create_partial_failure_is_isolated_per_item() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    result = await service.bulk_create(
        items=[
            {"project": "demo", "type": "Task", "subject": "Good"},
            {"project": "demo", "type": "Task", "subject": "Bad", "assignee": "Jane Doe"},
        ],
        confirm=False,
    )

    assert result.total == 2
    assert result.succeeded == 1
    assert result.failed == 1
    assert result.items[1].success is False
    assert "assignee" in result.items[1].error


@pytest.mark.asyncio
async def test_bulk_create_sanitizes_error_message_for_unexpected_exception(monkeypatch) -> None:
    """Regression: bulk_create's per-item except Exception is deliberately
    broad (isolating one item's failure must not abort the rest, unlike
    get_batch's asyncio.gather-based fetch_one) -- but an exception outside
    the typed OpenProjectError hierarchy is a real internal bug, and its raw
    str() must not reach the caller verbatim (it could carry an internal
    detail an OpenProjectError's own sanitized message never would)."""
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    async def _raise_unexpected(*args, **kwargs):
        raise KeyError("some/internal/path/detail")

    monkeypatch.setattr(service, "create", _raise_unexpected)

    result = await service.bulk_create(
        items=[{"project": "demo", "type": "Task", "subject": "Anything"}],
        confirm=False,
    )

    assert result.items[0].success is False
    assert "some/internal/path/detail" not in result.items[0].error
    assert result.items[0].error == "Internal error creating this item."


@pytest.mark.asyncio
async def test_bulk_create_shares_resolution_context_across_items_in_same_project() -> None:
    api = _FakeWorkPackageApi()
    project_resolve_calls = 0

    def make_resolve_project_ref():
        async def resolve_project_ref(project_ref, *, write=False, context=None):
            nonlocal project_resolve_calls
            if context is not None:
                cached = context._cache.get((project_ref, write))
                if cached is not None:
                    return cached
            project_resolve_calls += 1
            payload = {"id": 1, "identifier": "demo", "name": "Demo"}
            if context is not None:
                context.seed(project_ref, payload, write=write)
            return payload

        return resolve_project_ref

    service, _ = _service(api)
    service._resolve_project_ref = make_resolve_project_ref()  # type: ignore[method-assign]

    await service.bulk_create(
        items=[
            {"project": "demo", "type": "Task", "subject": "One"},
            {"project": "demo", "type": "Task", "subject": "Two"},
            {"project": "demo", "type": "Task", "subject": "Three"},
        ],
        confirm=False,
    )

    # Only the FIRST item's create() should trigger a real project resolve --
    # the rest hit the shared WorkPackageResolutionContext's cache.
    assert project_resolve_calls == 1


@pytest.mark.asyncio
async def test_bulk_create_passes_the_same_allowed_values_cache_to_every_item() -> None:
    """Every item in one bulk_create batch reads the options of the fields it sets through the SAME
    WorkPackageResolutionContext, so an href resolved for one item is not fetched again for the next."""
    api = _FakeWorkPackageApi()
    api.next_schema = {
        "customField10": {
            "name": "Reviewer",
            "location": "_links",
            "type": "User",
            **_allowed((3, "Ann"), resource="users"),
        },
        "responsible": _allowed((3, "Ann"), resource="users"),
    }
    service, _ = _service(api)

    await service.bulk_create(
        items=[
            {"project": "demo", "type": "Task", "subject": "One", "custom_fields": {"customField10": "Ann"}},
            {"project": "demo", "type": "Task", "subject": "Two", "responsible": "Ann"},
        ],
        confirm=False,
    )

    caches = [cache for _field, cache in api.field_options_calls]
    assert len(caches) == 2
    assert caches[0] is not None
    assert caches[0] is caches[1]


# ----------------------------------------------------------------------
# update()
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_update_preview_without_commit_does_not_call_commit_update() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    result = await service.update(work_package_id=6, subject="Renamed", confirm=False)

    assert result.state == "preview"
    assert api.commit_update_calls == []
    assert len(api.validate_update_calls) == 1


@pytest.mark.asyncio
async def test_update_commit_calls_commit_update() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    result = await service.update(work_package_id=6, subject="Renamed", confirm=True)

    assert result.state == "confirmed"
    assert len(api.commit_update_calls) == 1
    ref, payload = api.commit_update_calls[0]
    assert ref == "6"
    assert payload["subject"] == "Renamed"


@pytest.mark.asyncio
async def test_update_strips_unrequested_target_versions_on_commit() -> None:
    # Regression: OpenProject's form response echoes an unrequested
    # _links.targetVersions, which the server rejects on commit as a
    # version/targetVersions conflict.
    api = _TargetVersionsEchoingWorkPackageApi()
    service, _ = _service(api)

    preview = await service.update(work_package_id=6, version="1.0", confirm=False)
    assert "targetVersions" in preview.payload["_links"]

    result = await service.update(work_package_id=6, version="1.0", confirm=True)

    assert result.state == "confirmed"
    assert len(api.commit_update_calls) == 1
    _, committed_payload = api.commit_update_calls[0]
    assert "targetVersions" not in committed_payload["_links"]


@pytest.mark.asyncio
async def test_update_clear_version_strips_unrequested_target_versions_on_commit() -> None:
    from openproject_ce_mcp.app.services.work_package_service import CLEAR_VERSION

    api = _TargetVersionsEchoingWorkPackageApi()
    service, _ = _service(api)

    result = await service.update(work_package_id=6, version=CLEAR_VERSION, confirm=True)

    assert result.state == "confirmed"
    _, committed_payload = api.commit_update_calls[0]
    assert committed_payload["_links"]["version"]["href"] is None
    assert "targetVersions" not in committed_payload["_links"]


@pytest.mark.asyncio
async def test_update_without_version_intent_leaves_target_versions_untouched() -> None:
    api = _TargetVersionsEchoingWorkPackageApi()
    service, _ = _service(api)

    result = await service.update(work_package_id=6, subject="Renamed", confirm=True)

    assert result.state == "confirmed"
    _, committed_payload = api.commit_update_calls[0]
    assert committed_payload["_links"]["targetVersions"] == []


@pytest.mark.asyncio
async def test_update_rejected_target_versions_conflict_reports_validation_errors() -> None:
    api = _TargetVersionsEchoingWorkPackageApi()
    api.validation_errors_queue.append({"version": ValidationFailure("Version is not assignable.")})
    service, _ = _service(api)

    result = await service.update(work_package_id=6, version="1.0", confirm=True)

    assert result.state == "invalid"
    assert result.ready is False
    assert result.validation_errors == {"version": ValidationFailure("Version is not assignable.")}
    assert "targetVersions" in result.payload["_links"]
    assert api.commit_update_calls == []


@pytest.mark.asyncio
async def test_update_target_versions_clear_via_empty_list() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    result = await service.update(work_package_id=6, target_versions=[], confirm=True)

    assert result.state == "confirmed"
    _, committed_payload = api.commit_update_calls[0]
    assert committed_payload["_links"]["targetVersions"] == []


@pytest.mark.asyncio
async def test_update_target_versions_not_stripped_by_echo_workaround() -> None:
    # See test_create_target_versions_not_stripped_by_echo_workaround for why
    # the plain fake is used here rather than _TargetVersionsEchoingWorkPackageApi.
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    result = await service.update(work_package_id=6, target_versions=["1.0"], confirm=True)

    assert result.state == "confirmed"
    _, committed_payload = api.commit_update_calls[0]
    assert committed_payload["_links"]["targetVersions"] == [{"href": "/api/v3/versions/4"}]


@pytest.mark.asyncio
async def test_update_target_versions_restores_echoed_empty_list_on_commit() -> None:
    # Mirror-image regression of test_update_strips_unrequested_target_versions_on_commit:
    # when target_versions itself is requested, the broken form echo must be
    # overwritten by the caller's actual write, not committed verbatim.
    api = _TargetVersionsEchoingWorkPackageApi()
    service, _ = _service(api)

    preview = await service.update(work_package_id=6, target_versions=["1.0"], confirm=False)
    assert preview.payload["_links"]["targetVersions"] == []

    result = await service.update(work_package_id=6, target_versions=["1.0"], confirm=True)

    assert result.state == "confirmed"
    assert len(api.commit_update_calls) == 1
    _, committed_payload = api.commit_update_calls[0]
    assert committed_payload["_links"]["targetVersions"] == [{"href": "/api/v3/versions/4"}]


@pytest.mark.asyncio
async def test_update_multi_value_target_versions_restores_echoed_empty_list_on_commit() -> None:
    api = _TargetVersionsEchoingWorkPackageApi()
    service, _ = _service(api)
    resolved_refs: list[str] = []

    async def resolve_version_id(version_ref, *, project=None, context=None):
        resolved_refs.append(version_ref)
        return {"1.0": "10", "2.0": "20"}[version_ref]

    service._resolve_version_id = resolve_version_id  # type: ignore[method-assign]

    result = await service.update(work_package_id=6, target_versions=["1.0", "2.0"], confirm=True)

    assert result.state == "confirmed"
    assert resolved_refs == ["1.0", "2.0"]
    _, committed_payload = api.commit_update_calls[0]
    assert committed_payload["_links"]["targetVersions"] == [
        {"href": "/api/v3/versions/10"},
        {"href": "/api/v3/versions/20"},
    ]


@pytest.mark.asyncio
async def test_update_target_versions_clear_via_empty_list_restores_through_echo() -> None:
    # A stale NON-empty echo is deliberately used here (not the default []):
    # if the echo were also [], this test couldn't distinguish "the fix
    # actually restored the requested value" from "the echo happened to
    # already match" -- both the buggy and fixed code would commit [] in
    # that case. A stale non-empty echo makes the repair unambiguous.
    api = _TargetVersionsEchoingWorkPackageApi(echoed_target_versions=[{"href": "/api/v3/versions/99"}])
    service, _ = _service(api)

    result = await service.update(work_package_id=6, target_versions=[], confirm=True)

    assert result.state == "confirmed"
    _, committed_payload = api.commit_update_calls[0]
    assert committed_payload["_links"]["targetVersions"] == []


@pytest.mark.asyncio
async def test_update_target_versions_rejected_never_commits() -> None:
    # Proves the restore logic never even runs on a rejected write --
    # _finalize_write itself never calls the commit closure when
    # validation_errors is non-empty, so this is a confirmation of that
    # existing guarantee for the target_versions direction specifically
    # (test_update_rejected_target_versions_conflict_reports_validation_errors
    # above only covers the strip/version direction).
    api = _TargetVersionsEchoingWorkPackageApi()
    api.validation_errors_queue.append({"targetVersions": ValidationFailure("Version is not assignable.")})
    service, _ = _service(api)

    result = await service.update(work_package_id=6, target_versions=["1.0"], confirm=True)

    assert result.state == "invalid"
    assert result.ready is False
    assert result.payload["_links"]["targetVersions"] == []
    assert api.commit_update_calls == []


@pytest.mark.asyncio
async def test_update_version_and_target_versions_together_rejected() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    with pytest.raises(InvalidInputError, match="cannot both be"):
        await service.update(work_package_id=6, version="1.0", target_versions=["2.0"], confirm=False)


@pytest.mark.asyncio
async def test_update_version_rejected_against_multi_target_version_work_package() -> None:
    # The data-loss guard: a legacy version= write against a work package
    # that already has more than one target version must be rejected, not
    # silently collapsed down to one.
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(
        6,
        payload={
            **_payload(6),
            "_links": {
                **_payload(6)["_links"],
                "targetVersions": [
                    {"href": "/api/v3/versions/10", "title": "1.0"},
                    {"href": "/api/v3/versions/20", "title": "2.0"},
                ],
            },
        },
    )
    service, _ = _service(api)

    with pytest.raises(InvalidInputError, match="multiple target versions"):
        await service.update(work_package_id=6, version="1.0", confirm=False)


@pytest.mark.asyncio
async def test_update_version_clear_rejected_against_multi_target_version_work_package() -> None:
    # CLEAR_VERSION must NOT be excluded from the guard -- clearing to zero via
    # the legacy field is exactly as destructive as collapsing to one.
    from openproject_ce_mcp.app.services.work_package_service import CLEAR_VERSION

    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(
        6,
        payload={
            **_payload(6),
            "_links": {
                **_payload(6)["_links"],
                "targetVersions": [
                    {"href": "/api/v3/versions/10", "title": "1.0"},
                    {"href": "/api/v3/versions/20", "title": "2.0"},
                ],
            },
        },
    )
    service, _ = _service(api)

    with pytest.raises(InvalidInputError, match="multiple target versions"):
        await service.update(work_package_id=6, version=CLEAR_VERSION, confirm=False)


@pytest.mark.asyncio
async def test_update_version_allowed_against_single_target_version_work_package() -> None:
    # Guards against the check being too broad: 0 or 1 existing target
    # versions must not trigger the guard.
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(
        6,
        payload={
            **_payload(6),
            "_links": {
                **_payload(6)["_links"],
                "targetVersions": [{"href": "/api/v3/versions/10", "title": "1.0"}],
            },
        },
    )
    service, _ = _service(api)

    result = await service.update(work_package_id=6, version="2.0", confirm=False)

    assert result.ready is True


@pytest.mark.asyncio
async def test_update_version_allowed_against_no_target_version_work_package() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    result = await service.update(work_package_id=6, version="2.0", confirm=False)

    assert result.ready is True


@pytest.mark.asyncio
async def test_update_target_versions_itself_not_blocked_by_data_loss_guard() -> None:
    # The guard only fires for the legacy version= parameter -- a caller
    # using target_versions explicitly against a multi-version work package
    # must succeed normally.
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(
        6,
        payload={
            **_payload(6),
            "_links": {
                **_payload(6)["_links"],
                "targetVersions": [
                    {"href": "/api/v3/versions/10", "title": "1.0"},
                    {"href": "/api/v3/versions/20", "title": "2.0"},
                ],
            },
        },
    )
    service, _ = _service(api)

    result = await service.update(work_package_id=6, target_versions=["1.0"], confirm=False)

    assert result.ready is True


def test_strip_unrequested_target_versions_does_not_mutate_input() -> None:
    from openproject_ce_mcp.app.services.work_package_service import _strip_unrequested_target_versions

    original_links = {"version": {"href": "/api/v3/versions/11"}, "targetVersions": []}
    payload = {"subject": "WP", "_links": original_links}
    original_payload = {"subject": "WP", "_links": {"version": {"href": "/api/v3/versions/11"}, "targetVersions": []}}

    stripped = _strip_unrequested_target_versions(payload)

    assert "targetVersions" not in stripped["_links"]
    assert stripped is not payload
    assert stripped["_links"] is not original_links
    assert payload == original_payload
    assert payload["_links"] is original_links


def test_restore_requested_target_versions_does_not_mutate_input() -> None:
    from openproject_ce_mcp.app.services.work_package_service import _restore_requested_target_versions

    original_links = {"subject": {"href": None}, "targetVersions": []}
    payload = {"subject": "WP", "_links": original_links}
    original_payload = {"subject": "WP", "_links": {"subject": {"href": None}, "targetVersions": []}}
    requested = [{"href": "/api/v3/versions/10"}]

    restored = _restore_requested_target_versions(payload, requested)

    assert restored["_links"]["targetVersions"] == requested
    assert restored is not payload
    assert restored["_links"] is not original_links
    assert payload == original_payload
    assert payload["_links"] is original_links


def test_restore_requested_target_versions_inserts_links_when_missing() -> None:
    # A missing _links key must NOT be passed through unchanged -- that
    # would silently reproduce the exact write-loss bug this helper exists
    # to prevent.
    from openproject_ce_mcp.app.services.work_package_service import _restore_requested_target_versions

    payload = {"subject": "WP"}
    requested = [{"href": "/api/v3/versions/10"}]

    restored = _restore_requested_target_versions(payload, requested)

    assert restored["_links"]["targetVersions"] == requested
    assert payload == {"subject": "WP"}


def test_restore_requested_target_versions_raises_on_malformed_links() -> None:
    from openproject_ce_mcp.app.errors import OpenProjectServerError
    from openproject_ce_mcp.app.services.work_package_service import _restore_requested_target_versions

    payload = {"subject": "WP", "_links": "not-a-dict"}

    with pytest.raises(OpenProjectServerError, match="malformed"):
        _restore_requested_target_versions(payload, [{"href": "/api/v3/versions/10"}])


@pytest.mark.asyncio
async def test_update_denies_write_when_current_project_not_write_allowed() -> None:
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, payload=_payload(6, project_href="/api/v3/projects/20", project_title="Other"))
    settings = dataclasses.replace(make_settings(), read_projects=("*",), write_projects=("demo",))
    service, _ = _service(api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.update(work_package_id=6, subject="Renamed", confirm=False)


@pytest.mark.asyncio
async def test_update_rejects_write_to_hidden_field() -> None:
    api = _FakeWorkPackageApi()
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": ("subject",)})
    service, _ = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden"):
        await service.update(work_package_id=6, subject="Renamed", confirm=False)


@pytest.mark.asyncio
async def test_update_reports_validation_errors_as_not_ready() -> None:
    api = _FakeWorkPackageApi()
    api.validation_errors_queue.append({"subject": ValidationFailure("is too long")})
    service, _ = _service(api)

    result = await service.update(work_package_id=6, subject="Renamed", confirm=False)

    assert result.ready is False
    assert result.validation_errors == {"subject": ValidationFailure("is too long")}


@pytest.mark.asyncio
async def test_update_resolves_parent_with_write_true_and_clear_parent_passes_through() -> None:
    from openproject_ce_mcp.app.services.work_package_service import CLEAR_PARENT

    api = _FakeWorkPackageApi()
    seen_write: list[bool] = []

    async def resolve_work_package_record(ref, *, write=False):
        seen_write.append(write)
        return ResolvedRecord(id=int(ref), payload=_payload(int(ref)))

    service, _ = _service(api, resolve_work_package_record=resolve_work_package_record)

    await service.update(work_package_id=6, parent_work_package_id=7, confirm=False)
    assert seen_write == [True]

    # CLEAR_PARENT must pass through unresolved -- no resolver call at all.
    seen_write.clear()
    await service.update(work_package_id=6, parent_work_package_id=CLEAR_PARENT, confirm=False)
    assert seen_write == []
    _, payload = api.validate_update_calls[-1]
    assert payload["_links"]["parent"]["href"] is None


@pytest.mark.asyncio
async def test_update_denies_write_when_new_parent_project_not_write_allowed() -> None:
    """Same reasoning as `test_create_denies_write_when_parent_project_not_write_allowed`,
    for reparenting via update(). Uses the REAL `WorkPackageResolver.resolve_record`
    instead of a fake resolver that always succeeds."""
    api = _FakeWorkPackageApi()
    settings = dataclasses.replace(make_settings(), read_projects=("*",), write_projects=("demo",))

    class _NewParentLookupApi:
        async def get(self, work_package_ref: str) -> dict:
            return {
                "id": int(work_package_ref),
                "_links": {"project": {"href": "/api/v3/projects/20", "title": "Other"}},
            }

        async def get_by_href(self, href: str) -> dict:
            raise AssertionError("unused")

    resolver = WorkPackageResolver(
        api=_NewParentLookupApi(), settings=settings, project_id_to_identifier=PROJECT_ID_TO_IDENTIFIER
    )
    service, _ = _service(api, settings=settings, resolve_work_package_record=resolver.resolve_record)

    with pytest.raises(PermissionDeniedError, match="OPENPROJECT_WRITE_PROJECTS"):
        await service.update(work_package_id=6, parent_work_package_id=7, confirm=True)

    assert api.commit_update_calls == []


@pytest.mark.asyncio
async def test_update_missing_project_link_raises() -> None:
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, payload={"id": 6, "subject": "WP", "_links": {}})
    service, _ = _service(api)

    with pytest.raises(OpenProjectServerError, match="missing a project link"):
        await service.update(work_package_id=6, subject="Renamed", confirm=False)


# ----------------------------------------------------------------------
# update() auto-percentage/auto-remaining-time derivation
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_update_autofills_percentage_and_remaining_when_closing_without_estimate() -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = {
        "percentageDone": {"writable": True},
        "remainingTime": {"writable": True},
    }
    status_api = _FakeStatusApi(is_closed=True)
    service, _ = _service(api, status_api=status_api)

    result = await service.update(work_package_id=6, status="Closed", confirm=False)

    assert result.ready is True
    assert len(api.validate_update_calls) == 2  # first probe + re-validate after auto-fill
    _, second_payload = api.validate_update_calls[-1]
    assert second_payload["percentageDone"] == 100
    assert second_payload["remainingTime"] is None  # CLEAR-derived: no existing estimate
    # The auto-derive probe only reads plain writable flags of the schema, never the options of a linked field.
    assert api.field_options_calls == []


@pytest.mark.asyncio
async def test_update_autofills_remaining_as_pt0h_when_estimate_exists() -> None:
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, payload={**_payload(6), "estimatedTime": "PT8H"})
    api.next_schema = {
        "percentageDone": {"writable": True},
        "remainingTime": {"writable": True},
    }
    status_api = _FakeStatusApi(is_closed=True)
    service, _ = _service(api, status_api=status_api)

    await service.update(work_package_id=6, status="Closed", confirm=False)

    _, second_payload = api.validate_update_calls[-1]
    assert second_payload["remainingTime"] == "PT0H"


@pytest.mark.asyncio
async def test_update_skips_autofill_when_schema_not_writable() -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = {
        "percentageDone": {"writable": False},
        "remainingTime": {"writable": False},
    }
    status_api = _FakeStatusApi(is_closed=True)
    service, _ = _service(api, status_api=status_api)

    await service.update(work_package_id=6, status="Closed", confirm=False)

    # No second validate_update call -- nothing actually changed.
    assert len(api.validate_update_calls) == 1


@pytest.mark.asyncio
async def test_update_preserves_explicit_values_on_close() -> None:
    api = _FakeWorkPackageApi()
    status_api = _FakeStatusApi(is_closed=True)
    service, _ = _service(api, status_api=status_api)

    result = await service.update(
        work_package_id=6, status="Closed", percentage_done=42, remaining_time="PT3H", confirm=False
    )

    assert result.ready is True
    # Caller explicitly supplied both -- no auto-derivation lookup needed.
    assert status_api.get_status_calls == []
    assert len(api.validate_update_calls) == 1
    _, payload = api.validate_update_calls[-1]
    assert payload["percentageDone"] == 42
    assert payload["remainingTime"] == "PT3H"


@pytest.mark.asyncio
async def test_update_no_autofill_when_status_not_changing() -> None:
    api = _FakeWorkPackageApi()
    status_api = _FakeStatusApi(is_closed=True)
    service, _ = _service(api, status_api=status_api)

    await service.update(work_package_id=6, subject="Renamed", confirm=False)

    assert status_api.get_status_calls == []
    assert len(api.validate_update_calls) == 1


@pytest.mark.asyncio
async def test_update_read_disabled_but_write_enabled_still_autofills() -> None:
    # update() deliberately has NO access.ensure_read_enabled gate at all
    # (verified against client.py's flat update_work_package, which never
    # called it either) -- an instance can have work-package writes enabled
    # with reads entirely disabled, and this must keep working, INCLUDING the
    # internal auto-derivation status lookup (which also must not go through
    # StatusPriorityTypeService, since that WOULD gate on read-enablement).
    api = _FakeWorkPackageApi()
    api.next_schema = {
        "percentageDone": {"writable": True},
        "remainingTime": {"writable": True},
    }
    status_api = _FakeStatusApi(is_closed=True)
    settings = dataclasses.replace(make_settings(), enable_work_package_read=False)
    service, _ = _service(api, settings=settings, status_api=status_api)

    result = await service.update(work_package_id=6, status="Closed", confirm=False)

    assert result.ready is True
    assert status_api.get_status_calls == [5]


# ----------------------------------------------------------------------
# update() rejected status: offered status values
# ----------------------------------------------------------------------

_TRANSITION_INVALID = "Status is invalid because no valid transition exists from old to new status."
_OFFERED_PREFIX = "Statuses OpenProject offers for this work package (including its current one): "


def _status_schema(*names: str) -> dict:
    return {
        "status": {
            "_embedded": {
                "allowedValues": [
                    {"name": name, "_links": {"self": {"href": f"/api/v3/statuses/{i}", "title": name}}}
                    for i, name in enumerate(names, start=1)
                ]
            }
        }
    }


@pytest.mark.asyncio
async def test_update_rejected_status_names_the_offered_statuses() -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = _status_schema("New", "In progress", "Closed")
    api.validation_errors_queue.append(
        {"status": ValidationFailure(_TRANSITION_INVALID, ("PropertyConstraintViolation",))}
    )
    service, _ = _service(api)

    result = await service.update(work_package_id=6, status="Developed", confirm=False)

    assert result.ready is False
    assert result.validation_errors == {
        "status": ValidationFailure(
            f"{_TRANSITION_INVALID} {_OFFERED_PREFIX}New, In progress, Closed.", ("PropertyConstraintViolation",)
        ),
    }


@pytest.mark.asyncio
async def test_update_confirmed_rejected_status_names_the_offered_statuses_without_committing() -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = _status_schema("New", "Closed")
    api.validation_errors_queue.append({"status": ValidationFailure(_TRANSITION_INVALID)})
    service, _ = _service(api)

    result = await service.update(work_package_id=6, status="Developed", confirm=True)

    assert result.ready is False
    assert result.validation_errors == {
        "status": ValidationFailure(f"{_TRANSITION_INVALID} {_OFFERED_PREFIX}New, Closed.")
    }
    assert api.commit_update_calls == []


@pytest.mark.asyncio
async def test_update_rejected_status_reads_the_revalidated_form_after_auto_derive() -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = {
        "percentageDone": {"writable": True},
        "remainingTime": {"writable": True},
        **_status_schema("New", "In progress"),
    }
    api.validation_errors_queue.extend([{}, {"status": ValidationFailure(_TRANSITION_INVALID)}])
    service, _ = _service(api, status_api=_FakeStatusApi(is_closed=True))

    result = await service.update(work_package_id=6, status="Closed", confirm=False)

    assert len(api.validate_update_calls) == 2
    assert result.validation_errors == {
        "status": ValidationFailure(f"{_TRANSITION_INVALID} {_OFFERED_PREFIX}New, In progress.")
    }


@pytest.mark.asyncio
async def test_update_rejected_status_caps_the_offered_statuses() -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = _status_schema(*(f"S{i}" for i in range(1, 24)))
    api.validation_errors_queue.append({"status": ValidationFailure(_TRANSITION_INVALID)})
    service, _ = _service(api)

    result = await service.update(work_package_id=6, status="Developed", confirm=False)

    shown = ", ".join(f"S{i}" for i in range(1, 21))
    assert result.validation_errors["status"].message == f"{_TRANSITION_INVALID} {_OFFERED_PREFIX}{shown}, … (+3 more)."


@pytest.mark.asyncio
async def test_update_rejected_status_without_embedded_values_keeps_the_message() -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = {"status": {"_links": {"allowedValues": [{"href": "/api/v3/statuses/1"}]}}}
    api.validation_errors_queue.append({"status": ValidationFailure(_TRANSITION_INVALID)})
    service, _ = _service(api)

    result = await service.update(work_package_id=6, status="Developed", confirm=False)

    assert result.validation_errors == {"status": ValidationFailure(_TRANSITION_INVALID)}


@pytest.mark.asyncio
async def test_update_rejected_other_field_gets_no_status_hint() -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = _status_schema("New", "Closed")
    api.validation_errors_queue.append({"subject": ValidationFailure("is too long")})
    service, _ = _service(api)

    result = await service.update(work_package_id=6, status="Closed", confirm=False)

    assert result.validation_errors == {"subject": ValidationFailure("is too long")}


@pytest.mark.asyncio
async def test_update_status_error_without_requested_status_keeps_the_message() -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = _status_schema("New", "Closed")
    api.validation_errors_queue.append({"status": ValidationFailure(_TRANSITION_INVALID)})
    service, _ = _service(api)

    result = await service.update(work_package_id=6, subject="Renamed", confirm=False)

    assert result.validation_errors == {"status": ValidationFailure(_TRANSITION_INVALID)}


@pytest.mark.asyncio
async def test_update_hidden_status_is_rejected_before_the_form_is_queried() -> None:
    settings = dataclasses.replace(make_settings(), hide_work_package_fields=("status",))
    api = _FakeWorkPackageApi()
    api.next_schema = _status_schema("New", "Closed")
    service, _ = _service(api, settings=settings)

    with pytest.raises(InvalidInputError) as excinfo:
        await service.update(work_package_id=6, status="Developed", confirm=False)

    assert "hidden" in str(excinfo.value)
    assert "Closed" not in str(excinfo.value)
    assert api.validate_update_calls == []


@pytest.mark.asyncio
async def test_bulk_update_rejected_status_names_the_offered_statuses() -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = _status_schema("New", "Closed")
    api.validation_errors_queue.append({"status": ValidationFailure(_TRANSITION_INVALID)})
    service, _ = _service(api)

    result = await service.bulk_update(items=[{"work_package_id": 6, "status": "Developed"}], confirm=True)

    assert result.failed == 1
    assert api.commit_update_calls == []
    item = result.items[0]
    assert item.result is not None
    assert item.result.validation_errors == {
        "status": ValidationFailure(f"{_TRANSITION_INVALID} {_OFFERED_PREFIX}New, Closed.")
    }


# ----------------------------------------------------------------------
# bulk_update()
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_bulk_update_item_with_target_versions_reaches_write_payload() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    result = await service.bulk_update(
        items=[{"work_package_id": 6, "target_versions": ["1.0"]}],
        confirm=True,
    )

    assert result.succeeded == 1
    _, committed_payload = api.commit_update_calls[0]
    assert committed_payload["_links"]["targetVersions"] == [{"href": "/api/v3/versions/4"}]


@pytest.mark.asyncio
async def test_bulk_create_item_with_target_versions_reaches_write_payload() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    result = await service.bulk_create(
        items=[{"project": "demo", "type": "Task", "subject": "New WP", "target_versions": ["1.0", "2.0"]}],
        confirm=False,
    )

    assert result.succeeded == 1
    _, payload = api.validate_create_calls[0]
    assert payload["_links"]["targetVersions"] == [{"href": "/api/v3/versions/4"}]


@pytest.mark.asyncio
async def test_bulk_update_commit_updates_every_item() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    result = await service.bulk_update(
        items=[{"work_package_id": 6, "subject": "Renamed"}],
        confirm=True,
    )

    assert result.succeeded == 1
    assert len(api.commit_update_calls) == 1


@pytest.mark.asyncio
async def test_bulk_update_passes_the_same_cache_but_each_item_gets_its_own_form_probe() -> None:
    """Each work package gets its own form probe (validate_update targets that work package), while the
    options of the fields the items set are read through one shared cache."""
    api = _FakeWorkPackageApi()
    api._records_by_id = {6: _record(6), 7: _record(7)}
    api.next_schema = {
        "customField10": {
            "name": "Reviewer",
            "location": "_links",
            "type": "User",
            **_allowed((3, "Ann"), resource="users"),
        },
        "responsible": _allowed((3, "Ann"), resource="users"),
    }
    service, _ = _service(api)

    await service.bulk_update(
        items=[
            {"work_package_id": 6, "custom_fields": {"customField10": "Ann"}},
            {"work_package_id": 7, "responsible": "Ann"},
        ],
        confirm=False,
    )

    assert [ref for ref, _payload in api.validate_update_calls] == ["6", "6", "7", "7"]
    caches = [cache for _field, cache in api.field_options_calls]
    assert len(caches) == 2
    assert caches[0] is not None
    assert caches[0] is caches[1]


@pytest.mark.asyncio
async def test_bulk_update_partial_failure_is_isolated_per_item() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    result = await service.bulk_update(
        items=[
            {"work_package_id": 6, "subject": "Good"},
            {"work_package_id": 999, "subject": "Missing"},
        ],
        confirm=False,
    )

    assert result.total == 2
    assert result.succeeded == 1
    assert result.failed == 1


@pytest.mark.asyncio
async def test_bulk_update_sanitizes_error_message_for_unexpected_exception(monkeypatch) -> None:
    """Regression: see test_bulk_create_sanitizes_error_message_for_unexpected_exception
    -- same fix, same rationale, applied to bulk_update's own item loop."""
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    async def _raise_unexpected(*args, **kwargs):
        raise KeyError("some/internal/path/detail")

    monkeypatch.setattr(service, "update", _raise_unexpected)

    result = await service.bulk_update(
        items=[{"work_package_id": 6, "subject": "Anything"}],
        confirm=False,
    )

    assert result.items[0].success is False
    assert "some/internal/path/detail" not in result.items[0].error
    assert result.items[0].error == "Internal error updating this item."


# ----------------------------------------------------------------------
# delete()
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_delete_preview_without_commit_does_not_call_delete() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    result = await service.delete(work_package_id=6, confirm=False)

    assert result.state == "preview"
    assert result.result is not None
    assert api.delete_calls == []


@pytest.mark.asyncio
async def test_delete_commit_calls_delete_and_returns_no_result() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    result = await service.delete(work_package_id=6, confirm=True)

    assert result.state == "confirmed"
    assert result.result is None
    assert api.delete_calls == ["6"]


@pytest.mark.asyncio
async def test_delete_denies_write_when_project_not_write_allowed() -> None:
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, payload=_payload(6, project_href="/api/v3/projects/20", project_title="Other"))
    settings = dataclasses.replace(make_settings(), read_projects=("*",), write_projects=("demo",))
    service, _ = _service(api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.delete(work_package_id=6, confirm=False)


# ----------------------------------------------------------------------
# add_comment()
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_add_comment_preview_without_commit_does_not_post() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    result = await service.add_comment(work_package_id=6, comment="Hello", confirm=False)

    assert result.state == "preview"
    assert api.post_comment_calls == []


@pytest.mark.asyncio
async def test_add_comment_commit_posts_and_returns_normalized_result() -> None:
    activity_api = _FakeActivityApi()
    api = _FakeWorkPackageApi()
    service, _ = _service(api, activity_api=activity_api)

    result = await service.add_comment(work_package_id=6, comment="Hello", internal=True, notify=True, confirm=True)

    assert result.state == "confirmed"
    assert len(api.post_comment_calls) == 1
    call = api.post_comment_calls[0]
    assert call == {"work_package_ref": "6", "comment": "Hello", "internal": True, "notify": True}
    assert result.result is not None
    assert result.result.comment == "Hello"
    # Aggregated-journal suppression: details are never requested and created_at is
    # always cleared on the echoed result.
    assert activity_api.details_requested == [False]
    assert result.result.details is None
    assert result.result.details_truncated is False
    assert result.result.details_omitted is True
    assert result.result.created_at is None


@pytest.mark.asyncio
async def test_add_comment_rejects_write_to_hidden_comment_field() -> None:
    api = _FakeWorkPackageApi()
    settings = dataclasses.replace(make_settings(), hidden_fields={"activity": ("comment",)})
    service, _ = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden"):
        await service.add_comment(work_package_id=6, comment="Hello", confirm=False)

    # The hidden-field check must run BEFORE any network call -- not just
    # before the write itself.
    assert api.get_calls == []
    assert api.post_comment_calls == []


@pytest.mark.asyncio
async def test_add_comment_masking_is_activity_scoped_not_work_package_scoped() -> None:
    # Entity-scope regression guard: hiding a "work_package"-scope field must
    # NOT affect add_comment()'s "activity"-scope masking, and vice versa --
    # each hidden_fields call passes an explicit entity string, this proves
    # there's no accidental cross-entity leakage.
    activity_api = _FakeActivityApi()
    api = _FakeWorkPackageApi()
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": ("description",)})
    service, _ = _service(api, activity_api=activity_api, settings=settings)

    # Hiding "work_package.description" must not block writing the comment
    # itself (a different entity/field).
    result = await service.add_comment(work_package_id=6, comment="Hello", confirm=False)
    assert result.state == "preview"


@pytest.mark.asyncio
async def test_add_comment_denies_write_when_project_not_write_allowed() -> None:
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, payload=_payload(6, project_href="/api/v3/projects/20", project_title="Other"))
    settings = dataclasses.replace(make_settings(), read_projects=("*",), write_projects=("demo",))
    service, _ = _service(api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.add_comment(work_package_id=6, comment="Hello", confirm=False)


@pytest.mark.asyncio
async def test_add_comment_result_masked_when_comment_hidden_in_output() -> None:
    activity_api = _FakeActivityApi()
    api = _FakeWorkPackageApi()
    settings = dataclasses.replace(make_settings(), hidden_fields={"activity": ("user",)})
    service, _ = _service(api, activity_api=activity_api, settings=settings)

    result = await service.add_comment(work_package_id=6, comment="Hello", confirm=True)

    assert result.result is not None
    assert result.result._hidden_keys == frozenset({"user"})


# ----------------------------------------------------------------------
# The user of a posted comment
# ----------------------------------------------------------------------


class _UserNames:
    def __init__(self, names: dict[int, str | None]) -> None:
        self._names = names
        self.calls: list[list[int]] = []

    async def __call__(self, user_ids):
        ids = list(user_ids)
        self.calls.append(ids)
        return {user_id: self._names.get(user_id) for user_id in ids}


def _service_naming(names: _UserNames, **kwargs):
    activity_api = _FakeActivityApi()
    service, _ = _service(_FakeWorkPackageApi(), activity_api=activity_api, user_names=names, **kwargs)
    return service


@pytest.mark.asyncio
async def test_a_posted_comment_names_its_user_from_the_user_id_of_the_response() -> None:
    names = _UserNames({4: "Jane"})
    service = _service_naming(names)
    result = await _comment_as(service, {"id": 55, "_links": {"user": {"href": "/api/v3/users/4"}}})

    assert result.result is not None and result.result.user == "Jane"
    assert names.calls == [[4]]


@pytest.mark.asyncio
async def test_a_posted_comment_without_a_user_link_asks_for_no_name() -> None:
    names = _UserNames({})
    service = _service_naming(names)

    result = await _comment_as(service, {"id": 55, "_links": {}})

    assert result.result is not None and result.result.user is None
    assert names.calls == []


@pytest.mark.asyncio
async def test_a_posted_comment_asks_for_no_name_when_the_user_is_a_hidden_activity_field() -> None:
    names = _UserNames({4: "Jane"})
    settings = dataclasses.replace(make_settings(), hidden_fields={"activity": ("user",)})
    service = _service_naming(names, settings=settings)

    result = await _comment_as(service, {"id": 55, "_links": {"user": {"href": "/api/v3/users/4"}}})

    assert result.result is not None and result.result.user is None
    assert names.calls == []


@pytest.mark.asyncio
async def test_a_posted_comment_stays_confirmed_without_a_user_when_the_name_cannot_be_read(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class _Failing(_UserNames):
        async def __call__(self, user_ids):
            self.calls.append(list(user_ids))
            raise TransportError("users/4 is unreachable")

    names = _Failing({4: "Jane"})
    service = _service_naming(names)

    with caplog.at_level("WARNING"):
        result = await _comment_as(service, {"id": 55, "_links": {"user": {"href": "/api/v3/users/4"}}})

    assert result.state == "confirmed"
    assert result.result is not None and result.result.comment == "Hello"
    assert result.result.user is None
    assert names.calls == [[4]]
    assert "the comment was saved" in caplog.text


async def _comment_as(service, activity: dict):
    async def post_comment(work_package_ref, *, comment, internal, notify):
        return {**activity, "comment": {"raw": comment}}

    service._api.post_comment = post_comment
    return await service.add_comment(work_package_id=6, comment="Hello", confirm=True)


# ----------------------------------------------------------------------
# No read-enablement gate on any write method (cross-cutting regression
# guard, found during the write-path wiring pass: none of the 5 flat write
# methods (create/create_subtask/update/delete/add_comment) ever called
# _ensure_read_enabled, verified against client.py's originals -- a Service
# method that added one would be a real behavioral regression, since an
# instance can have work-package writes enabled with reads entirely
# disabled).
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_works_with_read_disabled() -> None:
    api = _FakeWorkPackageApi()
    settings = dataclasses.replace(make_settings(), enable_work_package_read=False)
    service, _ = _service(api, settings=settings)

    result = await service.create(project="demo", type="Task", subject="New WP", confirm=False)

    assert result.ready is True


@pytest.mark.asyncio
async def test_create_subtask_works_with_read_disabled() -> None:
    api = _FakeWorkPackageApi()
    settings = dataclasses.replace(make_settings(), enable_work_package_read=False)
    service, _ = _service(api, settings=settings)

    result = await service.create_subtask(parent_work_package_id=6, type="Task", subject="Child", confirm=False)

    assert result.ready is True


@pytest.mark.asyncio
async def test_delete_works_with_read_disabled() -> None:
    api = _FakeWorkPackageApi()
    settings = dataclasses.replace(make_settings(), enable_work_package_read=False)
    service, _ = _service(api, settings=settings)

    result = await service.delete(work_package_id=6, confirm=False)

    assert result.state == "preview"


@pytest.mark.asyncio
async def test_add_comment_works_with_read_disabled() -> None:
    api = _FakeWorkPackageApi()
    settings = dataclasses.replace(make_settings(), enable_work_package_read=False)
    service, _ = _service(api, settings=settings)

    result = await service.add_comment(work_package_id=6, comment="Hello", confirm=False)

    assert result.state == "preview"


# --- custom_field_filters -----------------------------------------
#
# Per-format representative coverage: one entry per CE-realistic custom-field
# format (string, text, link, int, float, date, bool, list, user, version --
# ten total, see docs/filters.md's "Custom-Field Filters" section), verifying
# only that the filter fragment this Service builds is correctly shaped and
# reaches the fake API's `filters` list unchanged -- per-field operator/format
# legality is intentionally NOT locally validated (see the module docstring of
# work_package_service.py) so these tests do not (and cannot) exercise format-specific rejection; they
# only confirm the key-normalization/filter-append plumbing is correct for
# each format's real operator vocabulary.


@pytest.mark.asyncio
@pytest.mark.parametrize("call", ["list", "search"])
async def test_a_custom_field_filter_is_refused_while_the_group_members_are_hidden(call: str) -> None:
    settings = dataclasses.replace(make_settings(), hidden_fields={"group": ("members",)})
    service, api = _service(settings=settings)
    arguments: dict[str, Any] = {"custom_field_filters": {"cf_3": {"operator": "=", "values": ["me"]}}}
    if call == "search":
        arguments["search"] = "x"

    with pytest.raises(InvalidInputError, match="group field 'members' is hidden"):
        await getattr(service, call)(**arguments)

    assert api.list_calls == []


@pytest.mark.asyncio
async def test_list_custom_field_filters_plain_value_int_format() -> None:
    # "Plain-value" representative per the ticket's acceptance criterion.
    service, api = _service()

    await service.list(custom_field_filters={"cf_12": {"operator": "=", "values": ["42"]}})

    assert {"cf_12": {"operator": "=", "values": ["42"]}} in api.list_calls[0]["filters"]


@pytest.mark.asyncio
async def test_list_custom_field_filters_link_based_user_format_with_me() -> None:
    # "Link-based" representative per the ticket's acceptance criterion --
    # user-format CFs accept the literal "me" value, resolved server-side.
    service, api = _service()

    await service.list(project="demo", custom_field_filters={"cf_3": {"operator": "=", "values": ["me"]}})

    assert {"cf_3": {"operator": "=", "values": ["me"]}} in api.list_calls[0]["filters"]


@pytest.mark.asyncio
async def test_list_custom_field_filters_string_format() -> None:
    service, api = _service()
    await service.list(custom_field_filters={"cf_1": {"operator": "~", "values": ["Acme"]}})
    assert {"cf_1": {"operator": "~", "values": ["Acme"]}} in api.list_calls[0]["filters"]


@pytest.mark.asyncio
async def test_list_custom_field_filters_text_format() -> None:
    service, api = _service()
    await service.list(custom_field_filters={"cf_2": {"operator": "!~", "values": ["draft"]}})
    assert {"cf_2": {"operator": "!~", "values": ["draft"]}} in api.list_calls[0]["filters"]


@pytest.mark.asyncio
async def test_list_custom_field_filters_link_format() -> None:
    # link-format CFs have no dedicated filter strategy server-side and fall
    # through to plain :string (verified against custom_field_filter.rb /
    # custom_fields/base.rb's `type` case, both lacking a "link" branch).
    service, api = _service()
    await service.list(custom_field_filters={"cf_4": {"operator": "=", "values": ["https://example.com"]}})
    assert {"cf_4": {"operator": "=", "values": ["https://example.com"]}} in api.list_calls[0]["filters"]


@pytest.mark.asyncio
async def test_list_custom_field_filters_float_format() -> None:
    service, api = _service()
    await service.list(custom_field_filters={"cf_5": {"operator": ">=", "values": ["3.14"]}})
    assert {"cf_5": {"operator": ">=", "values": ["3.14"]}} in api.list_calls[0]["filters"]


@pytest.mark.asyncio
async def test_list_custom_field_filters_date_format() -> None:
    service, api = _service()
    await service.list(custom_field_filters={"cf_6": {"operator": "=d", "values": ["2026-01-01"]}})
    assert {"cf_6": {"operator": "=d", "values": ["2026-01-01"]}} in api.list_calls[0]["filters"]


@pytest.mark.asyncio
async def test_list_custom_field_filters_bool_format() -> None:
    # Bool CF values are the literal wire strings "t"/"f", not JSON true/false.
    service, api = _service()
    await service.list(custom_field_filters={"cf_7": {"operator": "=", "values": ["t"]}})
    assert {"cf_7": {"operator": "=", "values": ["t"]}} in api.list_calls[0]["filters"]


@pytest.mark.asyncio
async def test_list_custom_field_filters_list_format_contains_all() -> None:
    # "&=" (EqualsAll / contains-all) is a CF-only operator with no built-in
    # :list_optional equivalent -- confirming it passes through untouched.
    service, api = _service()
    await service.list(project="demo", custom_field_filters={"cf_8": {"operator": "&=", "values": ["1", "2"]}})
    assert {"cf_8": {"operator": "&=", "values": ["1", "2"]}} in api.list_calls[0]["filters"]


@pytest.mark.asyncio
async def test_list_custom_field_filters_version_format() -> None:
    service, api = _service()
    await service.list(project="demo", custom_field_filters={"cf_9": {"operator": "=", "values": ["10"]}})
    assert {"cf_9": {"operator": "=", "values": ["10"]}} in api.list_calls[0]["filters"]


@pytest.mark.asyncio
async def test_list_custom_field_filters_normalizes_customfield_key() -> None:
    service, api = _service()
    await service.list(custom_field_filters={"customField12": {"operator": "=", "values": ["42"]}})
    assert {"cf_12": {"operator": "=", "values": ["42"]}} in api.list_calls[0]["filters"]


@pytest.mark.asyncio
async def test_search_custom_field_filters_plain_value_representative() -> None:
    service, api = _service()

    await service.search(search="foo", custom_field_filters={"cf_12": {"operator": "=", "values": ["42"]}})

    assert {"cf_12": {"operator": "=", "values": ["42"]}} in api.list_calls[0]["filters"]


@pytest.mark.asyncio
async def test_list_custom_field_filters_none_or_empty_appends_nothing() -> None:
    service, api = _service()

    await service.list(custom_field_filters=None)
    filters_a = api.list_calls[0]["filters"]

    await service.list(custom_field_filters={})
    filters_b = api.list_calls[1]["filters"]

    assert not any(key.startswith("cf_") for f in filters_a for key in f)
    assert not any(key.startswith("cf_") for f in filters_b for key in f)


@pytest.mark.asyncio
async def test_list_custom_field_filters_rejects_hidden_field_by_cf_key() -> None:
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("cf_12",))
    service, api = _service(settings=settings)

    with pytest.raises(InvalidInputError, match="hidden"):
        await service.list(custom_field_filters={"cf_12": {"operator": "=", "values": ["42"]}})

    # Rejected before any request reaches the fake API.
    assert api.list_calls == []


@pytest.mark.asyncio
async def test_list_custom_field_filters_rejects_hidden_field_by_customfield_key() -> None:
    # A hide pattern configured using the customField<N> spelling must also
    # reject a cf_<N>-keyed filter for the same field -- both canonical
    # spellings of the field's own key are checked explicitly (see
    # append_custom_field_filters's docstring), since normalize_hide_token
    # does not itself translate between the two forms.
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("customField12",))
    service, api = _service(settings=settings)

    with pytest.raises(InvalidInputError, match="hidden"):
        await service.list(custom_field_filters={"cf_12": {"operator": "=", "values": ["42"]}})

    assert api.list_calls == []


@pytest.mark.asyncio
async def test_search_custom_field_filters_rejects_hidden_field() -> None:
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("cf_12",))
    service, api = _service(settings=settings)

    with pytest.raises(InvalidInputError, match="hidden"):
        await service.search(search="foo", custom_field_filters={"cf_12": {"operator": "=", "values": ["42"]}})

    assert api.list_calls == []


@pytest.mark.asyncio
async def test_list_custom_field_filters_wildcard_hide_pattern_matches() -> None:
    settings = dataclasses.replace(make_settings(), hide_custom_fields=("cf_1*",))
    service, api = _service(settings=settings)

    with pytest.raises(InvalidInputError, match="hidden"):
        await service.list(custom_field_filters={"cf_12": {"operator": "=", "values": ["42"]}})

    assert api.list_calls == []


@pytest.mark.asyncio
async def test_list_custom_field_filters_rejects_invalid_key_shape_at_service_layer() -> None:
    # Defense-in-depth: a direct OpenProjectClient/Service caller bypassing
    # tools_validation.py's _validate_custom_field_filters must still get a
    # clean InvalidInputError, not a malformed filter silently sent upstream.
    service, api = _service()

    with pytest.raises(InvalidInputError, match="must be of the form"):
        await service.list(custom_field_filters={"story_points": {"operator": "=", "values": ["1"]}})

    assert api.list_calls == []


@pytest.mark.asyncio
async def test_list_custom_field_filters_rejects_non_dict_spec_at_service_layer() -> None:
    # Regression guard: a direct caller passing a malformed (non-dict) spec
    # must get a clean InvalidInputError, not an unhandled AttributeError
    # from spec.get(...) on a None/non-dict value.
    service, api = _service()

    with pytest.raises(InvalidInputError, match="must be an object"):
        await service.list(custom_field_filters={"cf_1": None})  # type: ignore[dict-item]

    assert api.list_calls == []


@pytest.mark.asyncio
async def test_list_no_regression_to_built_in_filters_alongside_custom_field_filters() -> None:
    service, api = _service()

    await service.list(
        status="Open status ref",
        custom_field_filters={"cf_12": {"operator": "=", "values": ["42"]}},
    )

    filters = api.list_calls[0]["filters"]
    assert {"status_id": {"operator": "=", "values": ["5"]}} in filters
    assert {"cf_12": {"operator": "=", "values": ["42"]}} in filters


@pytest.mark.parametrize(
    "project_href", ["https://evil.example.com/api/v3/projects/6", "/api/v3/users/6", "/api/v3/projects/6/versions"]
)
@pytest.mark.asyncio
async def test_create_subtask_and_update_deny_a_project_link_that_is_no_project_link_of_this_instance(
    project_href: str,
) -> None:
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, payload=_payload(6, project_href=project_href, project_title="Demo"))
    service, _ = _service(api)

    with pytest.raises(PermissionDeniedError):
        await service.create_subtask(parent_work_package_id=6, type="Task", subject="Child task", confirm=False)
    with pytest.raises(PermissionDeniedError):
        await service.update(work_package_id=6, subject="Renamed", confirm=False)


@pytest.mark.asyncio
async def test_update_reports_a_project_link_under_another_root_path() -> None:
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, payload=_payload(6, project_href="/openproject/api/v3/projects/6"))
    service, _ = _service(api)

    with pytest.raises(ProjectLinkPrefixError, match="/openproject/api/v3/"):
        await service.update(work_package_id=6, subject="Renamed", confirm=False)


def _allowed(*options: tuple[int, str], resource: str) -> dict:
    return {
        "_embedded": {
            "allowedValues": [
                {"_links": {"self": {"href": f"/api/v3/{resource}/{option_id}", "title": title}}}
                for option_id, title in options
            ]
        }
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "link_key", "resource"),
    [
        ("priority", "priority", "priorities"),
        ("category", "category", "categories"),
        ("project_phase", "projectPhase", "project_phases"),
        ("responsible", "responsible", "users"),
    ],
)
async def test_create_matches_a_digit_built_in_value_by_id_only(field: str, link_key: str, resource: str) -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = {link_key: _allowed((3, "7"), (7, "Seven"), resource=resource)}
    service, _ = _service(api)

    await service.create(project="demo", type="Task", subject="X", confirm=False, **{field: "7"})

    _project, payload = api.validate_create_calls[-1]
    assert payload["_links"][link_key] == {"href": f"/api/v3/{resource}/7"}


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["²", "٣"])
async def test_create_matches_a_non_ascii_digit_built_in_value_by_title(name: str) -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = {"priority": _allowed((2, "Low"), (3, "High"), (9, name), resource="priorities")}
    service, _ = _service(api)

    await service.create(project="demo", type="Task", subject="X", priority=name, confirm=False)

    _project, payload = api.validate_create_calls[-1]
    assert payload["_links"]["priority"] == {"href": "/api/v3/priorities/9"}


@pytest.mark.asyncio
async def test_create_matches_a_digit_custom_field_option_by_title_when_no_option_has_that_id() -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = {
        "customField10": {
            "name": "Story points",
            "location": "_links",
            **_allowed((101, "3"), (102, "5"), (103, "8"), resource="custom_options"),
        }
    }
    service, _ = _service(api)

    await service.create(project="demo", type="Task", subject="X", custom_fields={"customField10": "5"}, confirm=False)

    _project, payload = api.validate_create_calls[-1]
    assert payload["_links"]["customField10"] == {"href": "/api/v3/custom_options/102"}


@pytest.mark.asyncio
async def test_create_matches_a_digit_custom_field_option_by_title_before_a_later_option_with_that_id() -> None:
    # Option ids are global, so the option titled "8" can have id 5.
    api = _FakeWorkPackageApi()
    api.next_schema = {
        "customField10": {
            "name": "Story points",
            "location": "_links",
            **_allowed((4, "5"), (5, "8"), resource="custom_options"),
        }
    }
    service, _ = _service(api)

    await service.create(project="demo", type="Task", subject="X", custom_fields={"customField10": "5"}, confirm=False)

    _project, payload = api.validate_create_calls[-1]
    assert payload["_links"]["customField10"] == {"href": "/api/v3/custom_options/4"}


def _restricted(api, *, allowed_hrefs: set[str], bulk_calls: list | None = None):
    async def allowed(href: str, *, context=None) -> bool:
        return href in allowed_hrefs

    bulk = _bulk_from_single(allowed)

    async def recording_bulk(hrefs, *, context):
        if bulk_calls is not None:
            bulk_calls.append(list(hrefs))
        return await bulk(hrefs, context=context)

    return _service(
        api,
        settings=dataclasses.replace(make_settings(), read_projects=("demo",)),
        project_id_to_identifier=PROJECT_ID_TO_IDENTIFIER,
        work_package_project_allowed=allowed,
        work_package_project_allowed_bulk=recording_bulk,
    )[0]


@pytest.mark.asyncio
async def test_get_leaves_out_a_parent_the_read_scope_does_not_cover() -> None:
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, detail=_detail(6, parent_id=20, parent_display_id="OTHER-1"))
    service = _restricted(api, allowed_hrefs=set())

    result = await service.get(6)

    assert (result.parent_id, result.parent_display_id) == (None, None)


@pytest.mark.asyncio
async def test_get_keeps_a_parent_the_read_scope_covers() -> None:
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, detail=_detail(6, parent_id=20, parent_display_id="DEMO-1"))
    service = _restricted(api, allowed_hrefs={"/api/v3/work_packages/20"})

    result = await service.get(6)

    assert (result.parent_id, result.parent_display_id) == (20, "DEMO-1")


@pytest.mark.asyncio
async def test_get_checks_a_parent_that_is_also_an_ancestor_once() -> None:
    ancestors = [{"href": "/api/v3/work_packages/20", "title": "Parent", "display_id": None}]
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, detail=_detail(6, ancestors=ancestors, parent_id=20))
    calls: list[list[str]] = []
    service = _restricted(api, allowed_hrefs={"/api/v3/work_packages/20"}, bulk_calls=calls)

    await service.get(6)

    assert calls == [["/api/v3/work_packages/20", "/api/v3/work_packages/20"]]


@pytest.mark.asyncio
async def test_get_keeps_the_parent_under_every_project_without_a_lookup() -> None:
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, detail=_detail(6, parent_id=20, parent_display_id="OTHER-1"))
    calls: list[list[str]] = []
    service = _service(api)[0]
    service._work_package_project_allowed_bulk = lambda hrefs, *, context: calls.append(list(hrefs))  # type: ignore[assignment]

    result = await service.get(6)

    assert (result.parent_id, result.parent_display_id) == (20, "OTHER-1")
    assert calls == []


def _rows_with_parents(parents: dict[int, int | None]) -> _FakeWorkPackageApi:
    api = _FakeWorkPackageApi(raw_elements=[_payload(wp_id) for wp_id in parents], server_total=len(parents))
    for wp_id, parent in parents.items():
        api._records_by_id[wp_id] = _record(
            wp_id,
            summary=_summary(wp_id, parent_id=parent, parent_display_id=None if parent is None else f"P-{parent}"),
        )
    return api


@pytest.mark.asyncio
@pytest.mark.parametrize("scope_safe_project", [None, "demo"])
async def test_list_rows_leave_out_parents_the_read_scope_does_not_cover(scope_safe_project) -> None:
    api = _rows_with_parents({1: 20, 2: 21, 3: None, 4: 20})
    calls: list[list[str]] = []
    service = _restricted(api, allowed_hrefs={"/api/v3/work_packages/21"}, bulk_calls=calls)

    result = await service.list(project=scope_safe_project, limit=10)

    assert {row.id: (row.parent_id, row.parent_display_id) for row in result.results} == {
        1: (None, None),
        2: (21, "P-21"),
        3: (None, None),
        4: (None, None),
    }
    assert len(calls) == 1
    assert sorted(set(calls[0])) == ["/api/v3/work_packages/20", "/api/v3/work_packages/21"]


@pytest.mark.asyncio
async def test_scanned_list_rows_leave_out_parents_the_read_scope_does_not_cover() -> None:
    api = _rows_with_parents({1: 20, 2: 21})
    service = _restricted(api, allowed_hrefs={"/api/v3/work_packages/21"})

    result = await service.list_my_open(limit=10)

    assert {row.id: row.parent_id for row in result.results} == {1: None, 2: 21}


@pytest.mark.asyncio
async def test_list_rows_keep_their_hidden_field_stamp_after_the_parent_is_left_out() -> None:
    api = _rows_with_parents({1: 20})
    service = _service(
        api,
        settings=dataclasses.replace(
            make_settings(), read_projects=("demo",), hidden_fields={"work_package": ("subject",)}
        ),
        project_id_to_identifier=PROJECT_ID_TO_IDENTIFIER,
        work_package_project_allowed_bulk=_bulk_from_single(_no_project_allowed),
    )[0]

    result = await service.list(limit=10)

    assert result.results[0].parent_id is None
    assert result.results[0]._hidden_keys == frozenset({"subject"})


@pytest.mark.asyncio
async def test_delete_preview_leaves_out_hierarchy_and_parent_the_read_scope_does_not_cover() -> None:
    children = [{"href": "/api/v3/work_packages/10", "title": "Foreign child", "display_id": "OTHER-4"}]
    ancestors = [{"href": "/api/v3/work_packages/20", "title": "Foreign parent", "display_id": "OTHER-1"}]
    detail = _detail(6, children=children, ancestors=ancestors, parent_id=20, parent_display_id="OTHER-1")
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, detail=detail)
    service = _restricted(api, allowed_hrefs=set())

    result = await service.delete(work_package_id=6)

    assert result.state == "preview"
    assert result.result is not None
    assert (result.result.children, result.result.ancestors) == (None, None)
    assert (result.result.parent_id, result.result.parent_display_id) == (None, None)


@pytest.mark.asyncio
async def test_list_drops_groups_and_sums_when_a_returned_row_had_to_be_left_out() -> None:
    """OpenProject computed them over the rows it returned, including the one the allowlist dropped."""
    foreign = _payload(2, project_href="/api/v3/projects/20", project_title="Other")
    api = _FakeWorkPackageApi(
        raw_elements=[_payload(1), foreign],
        raw_groups=[{"value": "New", "count": 2, "sums": {"estimatedTime": "P2D"}}],
        raw_total_sums={"estimatedTime": "P2D"},
    )
    service, _ = _service(
        api,
        settings=dataclasses.replace(make_settings(), read_projects=("demo",)),
        project_id_to_identifier={1: "demo", 20: "other"},
        readable_projects=_ReadableIds({1}),
    )

    result = await service.list(project="demo", group_by="status", include_sums=True, limit=10)

    assert [row.id for row in result.results] == [1]
    assert result.total == 1
    assert (result.groups, result.total_sums) == (None, None)


@pytest.mark.asyncio
async def test_list_still_points_to_the_next_page_when_a_full_server_page_lost_a_row_to_the_allowlist() -> None:
    """The server filter did not hold for one row; the page was full, so there may be more pages. The
    hint comes from the raw page: the rows left after the allowlist can never exceed the limit."""
    foreign = _payload(2, project_href="/api/v3/projects/20", project_title="Other")
    api = _FakeWorkPackageApi(raw_elements=[_payload(1), foreign], server_total=50)
    service, _ = _service(
        api,
        settings=dataclasses.replace(make_settings(), read_projects=("demo",)),
        project_id_to_identifier={1: "demo", 20: "other"},
        readable_projects=_ReadableIds({1}),
    )

    result = await service.list(project="demo", limit=2)

    assert [row.id for row in result.results] == [1]
    assert result.total == 1
    assert (result.truncated, result.next_offset) == (True, 2)


@pytest.mark.asyncio
async def test_list_reports_no_next_page_when_the_page_that_lost_a_row_was_not_full() -> None:
    foreign = _payload(2, project_href="/api/v3/projects/20", project_title="Other")
    api = _FakeWorkPackageApi(raw_elements=[_payload(1), foreign], server_total=2)
    service, _ = _service(
        api,
        settings=dataclasses.replace(make_settings(), read_projects=("demo",)),
        project_id_to_identifier={1: "demo", 20: "other"},
        readable_projects=_ReadableIds({1}),
    )

    result = await service.list(project="demo", limit=10)

    assert (result.truncated, result.next_offset) == (False, None)


@pytest.mark.asyncio
async def test_list_rows_do_not_look_up_a_parent_that_is_a_row_of_the_same_page() -> None:
    api = _rows_with_parents({1: 2, 2: 20})
    looked_up: list[str] = []

    async def lookup(href: str, *, context=None) -> bool:
        looked_up.append(href)
        return False

    service = _service(
        api,
        settings=dataclasses.replace(make_settings(), read_projects=("demo",)),
        project_id_to_identifier=PROJECT_ID_TO_IDENTIFIER,
        work_package_project_allowed=lookup,
        work_package_project_allowed_bulk=_bulk_from_single(lookup),
    )[0]

    result = await service.list(limit=10)

    assert {row.id: row.parent_id for row in result.results} == {1: 2, 2: None}
    assert looked_up == ["/api/v3/work_packages/20"]


_HIDDEN_VERSION = ScopedReference("version", 7)
_HIDDEN_SPRINT = ScopedReference("sprint", 3)


async def _only_visible(references):
    return {reference: reference not in {_HIDDEN_VERSION, _HIDDEN_SPRINT} for reference in references}


def _service_holding_hidden_assignments(settings=None):
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(
        6,
        references={
            "target_versions": frozenset({_HIDDEN_VERSION, ScopedReference("version", 8)}),
            "version": frozenset({_HIDDEN_VERSION}),
            "sprint": frozenset({_HIDDEN_SPRINT}),
        },
    )
    restricted = dataclasses.replace(make_settings(), read_projects=("demo",), write_projects=("demo",))
    service, _ = _service(api, settings=settings or restricted, references_allowed=_only_visible)
    return service, api


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change", [{"target_versions": ["Own"]}, {"target_versions": []}, {"version": "Own"}, {"version": CLEAR_VERSION}]
)
async def test_update_refuses_a_change_of_the_version_that_would_remove_a_hidden_assignment(change) -> None:
    service, api = _service_holding_hidden_assignments()

    with pytest.raises(InvalidInputError, match=r"has 1 version or sprint assignment\(s\)"):
        await service.update(work_package_id=6, confirm=True, **change)

    assert api.validate_update_calls == [] and api.commit_update_calls == []


@pytest.mark.asyncio
async def test_update_refuses_a_change_of_the_sprint_that_would_remove_a_hidden_assignment() -> None:
    service, api = _service_holding_hidden_assignments()

    with pytest.raises(InvalidInputError, match=r"has 1 version or sprint assignment\(s\)"):
        await service.update(work_package_id=6, sprint="Sprint 1", confirm=True)

    assert api.commit_update_calls == []


@pytest.mark.asyncio
async def test_the_refusal_names_a_count_and_no_version() -> None:
    service, _ = _service_holding_hidden_assignments()

    with pytest.raises(InvalidInputError) as raised:
        await service.update(work_package_id=6, target_versions=["Own"])

    assert "7" not in str(raised.value) and "Own" not in str(raised.value)


@pytest.mark.asyncio
async def test_update_of_other_fields_goes_ahead_while_the_work_package_holds_hidden_assignments() -> None:
    service, api = _service_holding_hidden_assignments()

    result = await service.update(work_package_id=6, subject="New", confirm=True)

    assert result.ready and api.commit_update_calls


@pytest.mark.asyncio
async def test_update_goes_ahead_under_a_wildcard_scope_where_nothing_is_hidden() -> None:
    settings = dataclasses.replace(make_settings(), read_projects=("*",), write_projects=("*",))
    service, api = _service_holding_hidden_assignments(settings)

    result = await service.update(work_package_id=6, target_versions=["Own"], confirm=True)

    assert result.ready and api.commit_update_calls


@pytest.mark.asyncio
async def test_bulk_update_reports_the_refusal_for_the_item_and_updates_the_others() -> None:
    service, api = _service_holding_hidden_assignments()
    api._records_by_id[7] = _record(7)

    result = await service.bulk_update(
        items=[
            {"work_package_id": 6, "target_versions": ["Own"]},
            {"work_package_id": 7, "target_versions": ["Own"]},
        ],
        confirm=True,
    )

    assert [(item.success, item.error is not None) for item in result.items] == [(False, True), (True, False)]
    assert "assignment(s)" in (result.items[0].error or "")
    assert [ref for ref, _ in api.commit_update_calls] == ["7"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("hidden", "call"),
    [
        ("version", {"group_by": "version", "include_sums": True}),
        ("target_versions", {"group_by": "version", "include_sums": True}),
        ("status", {"group_by": "status"}),
        ("assignee", {"sort_by": [SortCriterion(field="assigned_to", direction="asc")]}),
        ("due_date", {"due_between": ["2026-01-01", "2026-12-31"]}),
        ("status", {"open_only": True}),
        ("assignee", {"assignee_me": True}),
    ],
)
async def test_list_refuses_to_query_by_a_hidden_field(hidden: str, call: dict) -> None:
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": (hidden,)})
    service, api = _service(settings=settings)

    with pytest.raises(InvalidInputError, match="is hidden by OPENPROJECT_HIDE_WORK_PACKAGE_FIELDS"):
        await service.list(**call)

    assert api.list_calls == []


@pytest.mark.asyncio
async def test_search_refuses_to_query_by_a_hidden_field() -> None:
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": ("priority",)})
    service, api = _service(settings=settings)

    with pytest.raises(InvalidInputError, match="'priority' is hidden"):
        await service.search(search="x", priority="High")

    assert api.list_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("hidden", ["assignee", "status"])
async def test_list_my_open_is_refused_while_the_assignee_or_the_status_is_hidden(hidden: str) -> None:
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": (hidden,)})
    service, api = _service(settings=settings)

    with pytest.raises(InvalidInputError, match=f"'{hidden}' is hidden"):
        await service.list_my_open()

    assert api.list_calls == []


@pytest.mark.asyncio
async def test_list_queries_by_a_field_that_is_not_hidden_while_another_one_is() -> None:
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": ("description",)})
    service, api = _service(settings=settings)

    await service.list(group_by="status", sort_by=[SortCriterion(field="priority", direction="desc")], open_only=True)

    assert len(api.list_calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("hidden", ["version", "target_versions"])
@pytest.mark.parametrize("column", ["version", "target_versions"])
async def test_the_two_names_of_the_version_column_close_together(hidden: str, column: str) -> None:
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": (hidden,)})
    service, _ = _service(settings=settings)

    with pytest.raises(InvalidInputError, match="cannot be used to group"):
        await service.list(group_by=column)


@pytest.mark.asyncio
async def test_a_filter_set_to_zero_is_still_a_filter_on_the_hidden_field() -> None:
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": ("due_date",)})
    service, _ = _service(settings=settings)

    with pytest.raises(InvalidInputError, match="'due_date' is hidden"):
        await service.list(due_within_days=0)


@pytest.mark.asyncio
async def test_list_leaves_the_sums_of_a_hidden_field_out_of_the_totals_and_the_groups() -> None:
    raw_groups = [{"value": "New", "count": 3, "sums": {"estimatedTime": "P1D", "storyPoints": 5}}]
    api = _FakeWorkPackageApi(
        raw_groups=raw_groups, raw_total_sums={"estimatedTime": "P2D", "storyPoints": 9, "remainingTime": "PT1H"}
    )
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": ("estimated_time",)})
    service, _ = _service(api, settings=settings)

    result = await service.list(group_by="status", include_sums=True)

    assert result.total_sums == {"storyPoints": 9, "remainingTime": "PT1H"}
    assert [g.sums for g in result.groups or []] == [{"storyPoints": 5}]


_FILTER_SAMPLES: dict[str, object] = {
    "project": "demo",
    "search": "needle",
    "custom_field_filters": {"cf_1": {"operator": "=", "values": ["a"]}},
    "type": "Task",
    "version": "v1",
    "version_status": "open",
    "observed_in_version": "v1",
    "open_only": True,
    "assignee_me": True,
    "assignee": "me",
    "status": "New",
    "priority": "High",
    "created_on": "2026-01-01",
    "created_between": ["2026-01-01", "2026-02-01"],
    "updated_on": "2026-01-01",
    "updated_between": ["2026-01-01", "2026-02-01"],
    "due_on": "2026-01-01",
    "due_between": ["2026-01-01", "2026-02-01"],
    "overdue_only": True,
    "due_within_days": 3,
}


def _filter_cases() -> list[tuple[str, str, str]]:
    cases = []
    for method in ("list", "search"):
        accepted = inspect.signature(getattr(WorkPackageService, method)).parameters
        for parameter, fields in FILTER_RESULT_FIELDS.items():
            if parameter in accepted:
                cases.extend((method, parameter, field) for field in fields)
    return cases


@pytest.mark.asyncio
@pytest.mark.parametrize(("method", "parameter", "field"), _filter_cases())
async def test_a_filter_on_a_hidden_field_is_refused_by_the_list_and_search_tools(
    method: str, parameter: str, field: str
) -> None:
    api = _FakeWorkPackageApi()
    settings = dataclasses.replace(make_settings(), read_projects=("*",), hidden_fields={"work_package": (field,)})
    service, _ = _service(api, settings=settings)
    arguments: dict[str, object] = {parameter: _FILTER_SAMPLES[parameter]}
    if method == "search":
        arguments.setdefault("search", "needle")

    with pytest.raises(InvalidInputError, match="cannot be used to filter"):
        await getattr(service, method)(**arguments)

    assert api.list_calls == []


class _MultipleVersionsWorkPackageApi(_FakeWorkPackageApi):
    """An instance that allows several versions per work package: the form leaves the single
    `version` field out of its schema and drops a `_links.version` it was sent, so only
    `targetVersions` can assign a version."""

    def __init__(self) -> None:
        super().__init__()
        self.next_schema = {"targetVersions": {"writable": True}}

    async def validate_create(self, project_id: str, payload: dict) -> dict:
        return self._without_version(await super().validate_create(project_id, payload))

    async def validate_update(self, work_package_ref: str, payload: dict) -> dict:
        return self._without_version(await super().validate_update(work_package_ref, payload))

    @staticmethod
    def _without_version(form: dict) -> dict:
        payload = form["_embedded"]["payload"]
        links = {key: value for key, value in payload.get("_links", {}).items() if key != "version"}
        form["_embedded"]["payload"] = {**payload, "_links": links}
        return form


_VERSION_LINK = {"href": "/api/v3/versions/4"}


@pytest.mark.asyncio
async def test_create_assigns_a_version_through_target_versions_when_the_form_has_no_version_field() -> None:
    api = _MultipleVersionsWorkPackageApi()
    service, _ = _service(api)

    result = await service.create(project="demo", type="Task", subject="New WP", version="1.0", confirm=True)

    assert result.state == "confirmed"
    committed = api.commit_create_calls[0]["_links"]
    assert committed["targetVersions"] == [_VERSION_LINK]
    assert "version" not in committed
    assert [call[1]["_links"].get("targetVersions") for call in api.validate_create_calls] == [None, [_VERSION_LINK]]


@pytest.mark.asyncio
async def test_create_previews_the_target_versions_the_version_becomes() -> None:
    api = _MultipleVersionsWorkPackageApi()
    service, _ = _service(api)

    preview = await service.create(project="demo", type="Task", subject="New WP", version="1.0", confirm=False)

    assert preview.payload["_links"]["targetVersions"] == [_VERSION_LINK]
    assert api.commit_create_calls == []


@pytest.mark.asyncio
async def test_create_subtask_assigns_a_version_through_target_versions_when_the_form_has_no_version_field() -> None:
    api = _MultipleVersionsWorkPackageApi()
    api._records_by_id[6] = _record(6, payload=_payload(6, project_href="/api/v3/projects/1", project_title="Demo"))
    service, _ = _service(api)

    await service.create_subtask(
        parent_work_package_id=6, type="Task", subject="Child task", version="1.0", confirm=True
    )

    committed = api.commit_create_calls[0]["_links"]
    assert committed["targetVersions"] == [_VERSION_LINK]
    assert "version" not in committed


@pytest.mark.asyncio
async def test_update_assigns_a_version_through_target_versions_when_the_form_has_no_version_field() -> None:
    api = _MultipleVersionsWorkPackageApi()
    service, _ = _service(api)

    result = await service.update(work_package_id=6, version="1.0", confirm=True)

    assert result.state == "confirmed"
    committed = api.commit_update_calls[0][1]["_links"]
    assert committed["targetVersions"] == [_VERSION_LINK]
    assert "version" not in committed


@pytest.mark.asyncio
async def test_update_clears_the_version_through_target_versions_when_the_form_has_no_version_field() -> None:
    api = _MultipleVersionsWorkPackageApi()
    service, _ = _service(api)

    await service.update(work_package_id=6, version=CLEAR_VERSION, confirm=True)

    committed = api.commit_update_calls[0][1]["_links"]
    assert committed["targetVersions"] == []
    assert "version" not in committed


@pytest.mark.asyncio
async def test_a_form_with_a_version_field_keeps_the_version_link() -> None:
    api = _TargetVersionsEchoingWorkPackageApi()
    api.next_schema = {"version": {"writable": True}, "targetVersions": {"writable": True}}
    service, _ = _service(api)

    await service.create(project="demo", type="Task", subject="New WP", version="1.0", confirm=True)

    committed = api.commit_create_calls[0]["_links"]
    assert committed["version"] == _VERSION_LINK
    assert "targetVersions" not in committed
    assert len(api.validate_create_calls) == 1


# ----------------------------------------------------------------------
# rejected version: offered version values
# ----------------------------------------------------------------------

_VERSION_REJECTED = "Version is not set to one of the allowed values."
_VERSIONS_OFFERED = "Versions OpenProject offers for this work package: "
_VERSIONS_NOTE = " A closed or locked version cannot be assigned."
_VERSION_REQUESTS = [
    pytest.param("version", {"version": "Closed one"}, id="version"),
    pytest.param("targetVersions", {"target_versions": ["Closed one"]}, id="target_versions"),
]


def _versions_schema(field: str, *versions: tuple[int, str]) -> dict:
    return {
        field: {
            "_embedded": {
                "allowedValues": [
                    {"name": name, "_links": {"self": {"href": f"/api/v3/versions/{version_id}", "title": name}}}
                    for version_id, name in versions
                ]
            }
        }
    }


def test_with_offered_version_values_names_the_offered_versions_of_each_rejected_field() -> None:
    schema = {**_versions_schema("version", (1, "1.0"), (2, "2.0")), **_versions_schema("targetVersions", (3, "3.0"))}

    constraint = ("PropertyConstraintViolation",)
    errors = {
        "version": ValidationFailure("a", constraint),
        "targetVersions": ValidationFailure("b", constraint),
        "subject": ValidationFailure("c", constraint),
    }

    enriched = with_offered_version_values(errors, schema)

    assert enriched == {
        "version": ValidationFailure(f"a {_VERSIONS_OFFERED}1.0, 2.0.{_VERSIONS_NOTE}", constraint),
        "targetVersions": ValidationFailure(f"b {_VERSIONS_OFFERED}3.0.{_VERSIONS_NOTE}", constraint),
        "subject": ValidationFailure("c", constraint),
    }


def test_with_offered_version_values_caps_the_list() -> None:
    schema = _versions_schema("version", *((i, f"V{i}") for i in range(1, 24)))

    enriched = with_offered_version_values({"version": ValidationFailure("a")}, schema)

    shown = ", ".join(f"V{i}" for i in range(1, 21))
    assert enriched == {"version": ValidationFailure(f"a {_VERSIONS_OFFERED}{shown}, … (+3 more).{_VERSIONS_NOTE}")}


@pytest.mark.parametrize(
    ("errors", "schema"),
    [
        ({"subject": ValidationFailure("x")}, _versions_schema("version", (1, "1.0"))),
        ({"version": ValidationFailure("x")}, {}),
        (
            {"version": ValidationFailure("x")},
            {"version": {"_links": {"allowedValues": [{"href": "/api/v3/versions/1"}]}}},
        ),
        ({"version": ValidationFailure("x")}, _versions_schema("version")),
    ],
    ids=["no-version-error", "no-schema-field", "no-embedded-values", "empty-values"],
)
def test_with_offered_version_values_leaves_the_errors_alone_without_offered_values(errors, schema) -> None:
    assert with_offered_version_values(errors, schema) == errors


@pytest.mark.asyncio
@pytest.mark.parametrize(("field", "request_args"), _VERSION_REQUESTS)
async def test_create_rejected_version_names_the_offered_versions(field, request_args) -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = _versions_schema(field, (1, "1.0"), (2, "2.0"))
    api.validation_errors_queue.append({field: ValidationFailure(_VERSION_REJECTED)})
    service, _ = _service(api)

    result = await service.create(project="demo", type="Task", subject="New", confirm=False, **request_args)

    assert result.validation_errors == {
        field: ValidationFailure(f"{_VERSION_REJECTED} {_VERSIONS_OFFERED}1.0, 2.0.{_VERSIONS_NOTE}")
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(("field", "request_args"), _VERSION_REQUESTS)
async def test_create_subtask_rejected_version_names_the_offered_versions(field, request_args) -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = _versions_schema(field, (1, "1.0"))
    api.validation_errors_queue.extend([{field: ValidationFailure(_VERSION_REJECTED)}] * 2)
    service, _ = _service(api)

    result = await service.create_subtask(
        parent_work_package_id=6, type="Task", subject="Child", confirm=False, **request_args
    )

    assert result.validation_errors == {
        field: ValidationFailure(f"{_VERSION_REJECTED} {_VERSIONS_OFFERED}1.0.{_VERSIONS_NOTE}")
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(("field", "request_args"), _VERSION_REQUESTS)
async def test_update_rejected_version_names_the_offered_versions(field, request_args) -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = _versions_schema(field, (1, "1.0"), (2, "2.0"))
    api.validation_errors_queue.append({field: ValidationFailure(_VERSION_REJECTED)})
    service, _ = _service(api)

    result = await service.update(work_package_id=6, confirm=True, **request_args)

    assert result.ready is False
    assert result.validation_errors == {
        field: ValidationFailure(f"{_VERSION_REJECTED} {_VERSIONS_OFFERED}1.0, 2.0.{_VERSIONS_NOTE}")
    }
    assert api.commit_update_calls == []


@pytest.mark.asyncio
async def test_bulk_update_rejected_version_names_the_offered_versions() -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = _versions_schema("targetVersions", (1, "1.0"))
    api.validation_errors_queue.append({"targetVersions": ValidationFailure(_VERSION_REJECTED)})
    service, _ = _service(api)

    result = await service.bulk_update(items=[{"work_package_id": 6, "target_versions": ["Closed one"]}], confirm=True)

    assert result.failed == 1
    item = result.items[0]
    assert item.result is not None
    assert item.result.validation_errors == {
        "targetVersions": ValidationFailure(f"{_VERSION_REJECTED} {_VERSIONS_OFFERED}1.0.{_VERSIONS_NOTE}"),
    }


@pytest.mark.asyncio
async def test_bulk_create_rejected_version_names_the_offered_versions() -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = _versions_schema("targetVersions", (1, "1.0"))
    api.validation_errors_queue.append({"targetVersions": ValidationFailure(_VERSION_REJECTED)})
    service, _ = _service(api)

    result = await service.bulk_create(
        items=[{"project": "demo", "type": "Task", "subject": "New", "target_versions": ["Closed one"]}], confirm=True
    )

    assert result.failed == 1
    item = result.items[0]
    assert item.result is not None
    assert item.result.validation_errors == {
        "targetVersions": ValidationFailure(f"{_VERSION_REJECTED} {_VERSIONS_OFFERED}1.0.{_VERSIONS_NOTE}"),
    }


@pytest.mark.asyncio
async def test_update_rejected_version_names_only_versions_the_read_scope_covers() -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = _versions_schema("targetVersions", (7, "Secret"), (8, "Own"))
    api.validation_errors_queue.append({"targetVersions": ValidationFailure(_VERSION_REJECTED)})
    restricted = dataclasses.replace(make_settings(), read_projects=("demo",), write_projects=("demo",))
    service, _ = _service(api, settings=restricted, references_allowed=_only_visible)

    result = await service.update(work_package_id=6, target_versions=["Own"], confirm=False)

    assert result.validation_errors == {
        "targetVersions": ValidationFailure(f"{_VERSION_REJECTED} {_VERSIONS_OFFERED}Own.{_VERSIONS_NOTE}"),
    }


@pytest.mark.asyncio
async def test_update_version_error_without_a_requested_version_keeps_the_message() -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = _versions_schema("targetVersions", (1, "1.0"))
    api.validation_errors_queue.append({"targetVersions": ValidationFailure(_VERSION_REJECTED)})
    service, _ = _service(api)

    result = await service.update(work_package_id=6, subject="Renamed", confirm=False)

    assert result.validation_errors == {"targetVersions": ValidationFailure(_VERSION_REJECTED)}


@pytest.mark.asyncio
async def test_update_rejected_version_does_not_name_an_offered_value_that_is_not_a_version_link() -> None:
    api = _FakeWorkPackageApi()
    schema = _versions_schema("targetVersions", (8, "Own"))
    schema["targetVersions"]["_embedded"]["allowedValues"].append(
        {"name": "Odd", "_links": {"self": {"href": "/api/v3/elsewhere/1", "title": "Odd"}}}
    )
    api.next_schema = schema
    api.validation_errors_queue.append({"targetVersions": ValidationFailure(_VERSION_REJECTED)})
    restricted = dataclasses.replace(make_settings(), read_projects=("demo",), write_projects=("demo",))
    service, _ = _service(api, settings=restricted, references_allowed=_only_visible)

    result = await service.update(work_package_id=6, target_versions=["Own"], confirm=False)

    assert result.validation_errors == {
        "targetVersions": ValidationFailure(f"{_VERSION_REJECTED} {_VERSIONS_OFFERED}Own.{_VERSIONS_NOTE}"),
    }


@pytest.mark.asyncio
async def test_update_rejected_version_offering_only_non_version_links_keeps_the_message() -> None:
    api = _FakeWorkPackageApi()
    schema = _versions_schema("targetVersions")
    schema["targetVersions"]["_embedded"]["allowedValues"].append(
        {"name": "Odd", "_links": {"self": {"href": "/api/v3/elsewhere/1", "title": "Odd"}}}
    )
    api.next_schema = schema
    api.validation_errors_queue.append({"targetVersions": ValidationFailure(_VERSION_REJECTED)})
    restricted = dataclasses.replace(make_settings(), read_projects=("demo",), write_projects=("demo",))
    service, _ = _service(api, settings=restricted, references_allowed=_only_visible)

    result = await service.update(work_package_id=6, target_versions=["Own"], confirm=False)

    assert result.validation_errors == {"targetVersions": ValidationFailure(_VERSION_REJECTED)}


# ----------------------------------------------------------------------
# get(include_allowed_statuses=True)
# ----------------------------------------------------------------------


def _record_with_lock_version(wp_id: int = 6, lock_version: int = 3) -> WorkPackageRecord:
    return _record(wp_id, payload={**_payload(wp_id), "lockVersion": lock_version})


def _api_with_statuses(*names: str, wp_id: int = 6) -> _FakeWorkPackageApi:
    api = _FakeWorkPackageApi()
    api._records_by_id[wp_id] = _record_with_lock_version(wp_id)
    api.next_schema = _status_schema(*names)
    return api


@pytest.mark.asyncio
async def test_get_with_allowed_statuses_returns_the_offered_statuses_in_form_order() -> None:
    api = _api_with_statuses("New", "In progress", "Closed")
    service, _ = _service(api)

    detail = await service.get(6, include_allowed_statuses=True)

    assert detail.allowed_statuses == [
        OptionValue(id=1, title="New", href="/api/v3/statuses/1"),
        OptionValue(id=2, title="In progress", href="/api/v3/statuses/2"),
        OptionValue(id=3, title="Closed", href="/api/v3/statuses/3"),
    ]


@pytest.mark.asyncio
async def test_get_with_allowed_statuses_returns_a_list_of_one_for_an_editor_without_a_transition() -> None:
    api = _api_with_statuses("New")
    service, _ = _service(api)

    detail = await service.get(6, include_allowed_statuses=True)

    assert detail.allowed_statuses == [OptionValue(id=1, title="New", href="/api/v3/statuses/1")]


class _ResolvesAnyReferenceApi(_FakeWorkPackageApi):
    async def get(self, work_package_ref: str, *, text_limit: int | None = None) -> WorkPackageRecord:
        self.get_calls.append(work_package_ref)
        return self._records_by_id[6]


@pytest.mark.asyncio
async def test_get_with_allowed_statuses_posts_the_form_once_with_the_numeric_id_and_the_lock_version() -> None:
    api = _ResolvesAnyReferenceApi()
    api._records_by_id[6] = _record_with_lock_version()
    api.next_schema = _status_schema("New", "Closed")
    service, _ = _service(api)

    await service.get("OPM-12", include_allowed_statuses=True)

    assert api.validate_update_calls == [("6", {"lockVersion": 3})]


@pytest.mark.asyncio
async def test_get_with_allowed_statuses_sends_no_lock_version_the_work_package_does_not_carry() -> None:
    api = _api_with_statuses("New")
    api._records_by_id[6] = _record(6)
    service, _ = _service(api)

    await service.get(6, include_allowed_statuses=True)

    assert api.validate_update_calls == [("6", {})]


@pytest.mark.asyncio
@pytest.mark.parametrize("text_limit", [None, 10])
async def test_get_without_the_flag_makes_no_form_request(text_limit: int | None) -> None:
    api = _api_with_statuses("New", "Closed")
    service, _ = _service(api)

    detail = await service.get(6, text_limit=text_limit)

    assert detail.allowed_statuses is None
    assert api.validate_update_calls == []


@pytest.mark.asyncio
async def test_get_with_allowed_statuses_is_not_shortened_by_the_text_limit() -> None:
    api = _api_with_statuses("New", "In progress", "Closed")
    service, _ = _service(api)

    detail = await service.get(6, text_limit=1, include_allowed_statuses=True)

    assert detail.allowed_statuses is not None
    assert [option.title for option in detail.allowed_statuses] == ["New", "In progress", "Closed"]


@pytest.mark.asyncio
async def test_get_batch_makes_no_form_request() -> None:
    api = _api_with_statuses("New", "Closed")
    service, _ = _service(api)

    result = await service.get_batch(ids=[6])

    assert result.succeeded == 1
    assert api.validate_update_calls == []


@pytest.mark.asyncio
async def test_get_with_allowed_statuses_refuses_a_work_package_outside_the_read_scope_before_the_form() -> None:
    api = _api_with_statuses("New")
    api._records_by_id[6] = _record(
        6, payload={**_payload(6, project_href="/api/v3/projects/99", project_title="Other Project"), "lockVersion": 3}
    )
    service, _ = _service(
        api,
        settings=dataclasses.replace(make_settings(), read_projects=("demo",)),
        project_id_to_identifier={1: "demo"},
    )

    with pytest.raises(PermissionDeniedError):
        await service.get(6, include_allowed_statuses=True)


@pytest.mark.asyncio
@pytest.mark.parametrize(("field", "key"), [("start_date", "startDate"), ("due_date", "dueDate")])
async def test_update_clears_a_date_in_the_form_request_and_in_the_commit(field: str, key: str) -> None:
    from openproject_ce_mcp.app.services.work_package_service import CLEAR

    service, api = _service()

    result = await service.update(work_package_id=6, **{field: CLEAR}, subject="Renamed", confirm=True)

    assert result.state == "confirmed"
    assert api.validate_update_calls[0][1][key] is None and key in api.validate_update_calls[0][1]
    assert api.commit_update_calls[0][1][key] is None
    assert api.commit_update_calls[0][1]["subject"] == "Renamed"
    other = "dueDate" if key == "startDate" else "startDate"
    assert other not in api.commit_update_calls[0][1]


@pytest.mark.asyncio
async def test_update_with_both_dates_cleared_previews_both_nulls() -> None:
    from openproject_ce_mcp.app.services.work_package_service import CLEAR

    service, api = _service()

    result = await service.update(work_package_id=6, start_date=CLEAR, due_date=CLEAR, confirm=False)

    assert result.state == "preview"
    assert result.payload["startDate"] is None and result.payload["dueDate"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("field", "hidden"), [("start_date", "start_date"), ("due_date", "due_date")])
async def test_update_refuses_to_clear_a_hidden_date_before_any_form_call(field: str, hidden: str) -> None:
    from openproject_ce_mcp.app.services.work_package_service import CLEAR

    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": (hidden,)})
    service, api = _service(settings=settings)

    with pytest.raises(InvalidInputError, match=f"'{hidden}' is hidden"):
        await service.update(work_package_id=6, **{field: CLEAR}, confirm=False)

    assert api.validate_update_calls == []


@pytest.mark.asyncio
async def test_get_with_allowed_statuses_needs_neither_the_write_flag_nor_a_write_project() -> None:
    api = _api_with_statuses("New", "Closed")
    settings = dataclasses.replace(
        make_settings(), read_projects=("demo",), write_projects=(), enable_work_package_write=False
    )
    service, _ = _service(api, settings=settings, project_id_to_identifier={1: "demo"})

    detail = await service.get(6, include_allowed_statuses=True)

    assert detail.allowed_statuses == [
        OptionValue(id=1, title="New", href="/api/v3/statuses/1"),
        OptionValue(id=2, title="Closed", href="/api/v3/statuses/2"),
    ]


@pytest.mark.asyncio
async def test_get_with_allowed_statuses_reports_a_scope_denial_before_a_hidden_status() -> None:
    api = _api_with_statuses("New")
    api._records_by_id[6] = _record(
        6, payload={**_payload(6, project_href="/api/v3/projects/99", project_title="Other Project"), "lockVersion": 3}
    )
    settings = dataclasses.replace(
        make_settings(), read_projects=("demo",), hidden_fields={"work_package": ("status",)}
    )
    service, _ = _service(api, settings=settings, project_id_to_identifier={1: "demo"})

    with pytest.raises(PermissionDeniedError):
        await service.get(6, include_allowed_statuses=True)


@pytest.mark.asyncio
async def test_get_with_allowed_statuses_refuses_when_status_is_hidden_before_the_form() -> None:
    api = _api_with_statuses("New", "Closed")
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": ("status",)})
    service, _ = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="OPENPROJECT_HIDE_WORK_PACKAGE_FIELDS"):
        await service.get(6, include_allowed_statuses=True)

    assert api.validate_update_calls == []


@pytest.mark.asyncio
async def test_get_with_allowed_statuses_names_the_missing_edit_right_when_the_form_is_refused() -> None:
    api = _api_with_statuses("New")

    async def refuse(work_package_ref: str, payload: dict) -> dict:
        raise OpenProjectPermissionDeniedError("You are not authorized to access this resource.")

    api.validate_update = refuse  # type: ignore[method-assign]
    service, _ = _service(api)

    with pytest.raises(OpenProjectPermissionDeniedError, match="may not edit work package 6"):
        await service.get(6, include_allowed_statuses=True)


@pytest.mark.asyncio
async def test_get_with_allowed_statuses_lets_a_missing_form_route_surface_as_not_found() -> None:
    api = _api_with_statuses("New")

    async def missing(work_package_ref: str, payload: dict) -> dict:
        raise NotFoundError("OpenProject resource was not found.")

    api.validate_update = missing  # type: ignore[method-assign]
    service, _ = _service(api)

    with pytest.raises(NotFoundError):
        await service.get(6, include_allowed_statuses=True)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "schema",
    [
        pytest.param({}, id="no-status-field"),
        pytest.param({"status": {}}, id="no-allowed-values"),
        pytest.param({"status": {"_embedded": {"allowedValues": "New"}}}, id="allowed-values-not-a-list"),
    ],
)
async def test_get_with_allowed_statuses_fails_loudly_on_a_form_without_status_options(schema: dict) -> None:
    api = _api_with_statuses("New")
    api.next_schema = schema
    service, _ = _service(api)

    with pytest.raises(OpenProjectServerError, match="status"):
        await service.get(6, include_allowed_statuses=True)


@pytest.mark.asyncio
async def test_bulk_update_item_carries_the_422_header_in_its_error(monkeypatch) -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    async def _rejected(*args, **kwargs):
        raise_for_status(
            422,
            {
                "errorIdentifier": "urn:openproject-org:api:v3:errors:PropertyConstraintViolation",
                "message": "Thema muss ausgefüllt werden.",
                "_embedded": {"details": {"attribute": "subject"}},
            },
            redact_server_text=False,
        )

    monkeypatch.setattr(service, "update", _rejected)

    result = await service.bulk_update(items=[{"work_package_id": 6, "subject": ""}], confirm=True)

    assert result.items[0].error == "PropertyConstraintViolation (subject): Thema muss ausgefüllt werden."


@pytest.mark.asyncio
async def test_a_preview_of_a_clear_the_form_does_not_apply_keeps_the_date_visible() -> None:
    """The commit is the form's echo, so a date the server keeps (a work package that follows a predecessor) stays in
    the preview payload: the caller sees what will be sent, whatever it asked for."""
    from openproject_ce_mcp.app.services.work_package_service import CLEAR

    class _KeepsTheDate(_FakeWorkPackageApi):
        async def validate_update(self, work_package_ref: str, payload: dict) -> dict:
            form = await super().validate_update(work_package_ref, payload)
            form["_embedded"]["payload"] = {**payload, "startDate": "2026-12-14"}
            return form

    service, _ = _service(_KeepsTheDate())

    result = await service.update(work_package_id=6, start_date=CLEAR, confirm=False)

    assert result.payload["startDate"] == "2026-12-14"


# ----------------------------------------------------------------------
# A write reads the linked options of the fields it sets, nothing else
# ----------------------------------------------------------------------

_SEAM_BASE_URL = "https://op.example.com"


def _user_option(user_id: int, name: str) -> dict:
    return {"name": name, "_links": {"self": {"href": f"/api/v3/users/{user_id}", "title": name}}}


def _linked_user_field(name: str, filters: str, *, location: str = "_links") -> dict:
    return {
        "name": name,
        "type": "User",
        "location": location,
        "writable": True,
        "_links": {"allowedValues": {"href": f"/api/v3/principals?filters={filters}"}},
    }


class _RealSeam:
    """The service over the real HTTP adapter on a mock transport, with a request log."""

    def __init__(self, schema: dict, *, collections: dict[str, list[dict]]) -> None:
        self.requests: list[str] = []
        self._schema = schema
        self._collections = collections
        self.client = httpx.AsyncClient(
            base_url=f"{_SEAM_BASE_URL}/api/v3/",
            transport=httpx.MockTransport(self._handle),
            follow_redirects=True,
        )
        self.api = HttpxWorkPackageApi(HttpxTransport(self.client, redact_server_text=False), base_url=_SEAM_BASE_URL)

    async def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(f"{request.method} {request.url.path}?{request.url.query.decode()}")
        if request.method == "POST":
            body = {
                "_embedded": {
                    "payload": json.loads(request.content or b"{}"),
                    "validationErrors": {},
                    "schema": self._schema,
                }
            }
            return httpx.Response(200, json=body, request=request)
        if request.url.path != "/api/v3/principals":
            record = {
                "id": 6,
                "subject": "Demo WP",
                "lockVersion": 1,
                "_links": {"project": {"href": "/api/v3/projects/1"}},
            }
            return httpx.Response(200, json=record, request=request)
        key = request.url.params["filters"]
        elements = self._collections.get(key, [])
        offset, size = int(request.url.params["offset"]), int(request.url.params["pageSize"])
        page = elements[(offset - 1) * size : offset * size]
        return httpx.Response(200, json={"total": len(elements), "_embedded": {"elements": page}}, request=request)

    def reads(self) -> list[str]:
        """The option collections that were read, not the record."""
        return [request for request in self.requests if request.startswith("GET /api/v3/principals")]


def _unrelated_candidates(count: int) -> list[dict]:
    return [_user_option(1000 + n, f"Candidate {n}") for n in range(count)]


def _big_form_schema() -> dict:
    return {
        "responsible": _linked_user_field("Accountable", "responsible"),
        "assignee": _linked_user_field("Assignee", "assignee"),
        "parent": _linked_user_field("Parent", "parent"),
        "project": _linked_user_field("Project", "project"),
        "customField10": _linked_user_field("Reviewer", "reviewer"),
        "customField11": _linked_user_field("Approver", "approver"),
    }


def _big_form_collections() -> dict[str, list[dict]]:
    return {
        "responsible": [_user_option(3, "Ann")],
        "reviewer": [_user_option(4, "Bob")],
        "assignee": _unrelated_candidates(250),
        "parent": _unrelated_candidates(250),
        "project": _unrelated_candidates(250),
        "approver": _unrelated_candidates(250),
    }


@pytest.mark.asyncio
async def test_an_update_reads_only_the_options_of_the_fields_it_sets() -> None:
    seam = _RealSeam(_big_form_schema(), collections=_big_form_collections())
    service, _ = _service(seam.api)

    result = await service.update(
        work_package_id=6, responsible="Ann", custom_fields={"Reviewer": "Bob"}, confirm=False
    )

    assert result.ready is True
    assert result.payload["_links"]["responsible"] == {"href": "/api/v3/users/3"}
    assert result.payload["_links"]["customField10"] == {"href": "/api/v3/users/4"}
    assert seam.requests == [
        "GET /api/v3/work_packages/6?",
        "POST /api/v3/work_packages/6/form?",
        "GET /api/v3/principals?filters=responsible&offset=1&pageSize=100",
        "GET /api/v3/principals?filters=reviewer&offset=1&pageSize=100",
        "POST /api/v3/work_packages/6/form?",
    ]
    await seam.client.aclose()


@pytest.mark.asyncio
async def test_an_update_that_sets_no_linked_field_reads_no_option_collection() -> None:
    seam = _RealSeam(_big_form_schema(), collections=_big_form_collections())
    service, _ = _service(seam.api)

    await service.update(work_package_id=6, subject="Renamed", confirm=False)

    assert seam.reads() == []
    await seam.client.aclose()


@pytest.mark.asyncio
async def test_a_field_that_is_set_but_not_in_the_form_keeps_its_own_error() -> None:
    seam = _RealSeam({"assignee": _linked_user_field("Assignee", "assignee")}, collections={})
    service, _ = _service(seam.api)

    with pytest.raises(InvalidInputError, match="does not expose"):
        await service.update(work_package_id=6, responsible="Ann", confirm=False)

    assert seam.reads() == []
    await seam.client.aclose()


@pytest.mark.asyncio
async def test_a_failing_option_read_of_a_field_that_is_not_set_does_not_fail_the_write() -> None:
    schema = _big_form_schema()
    schema["parent"]["_links"]["allowedValues"]["href"] = "https://evil.example/api/v3/principals?filters=parent"
    seam = _RealSeam(schema, collections=_big_form_collections())
    service, _ = _service(seam.api)

    result = await service.update(work_package_id=6, responsible="Ann", confirm=False)

    assert result.ready is True
    await seam.client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("argument", "schema_key", "hidden"),
    [
        ("responsible", "responsible", "responsible"),
        ("priority", "priority", "priority"),
        ("category", "category", "category"),
        ("project_phase", "projectPhase", "project_phase"),
    ],
)
async def test_a_hidden_built_in_is_refused_before_any_option_read_and_before_a_custom_field_error(
    argument: str, schema_key: str, hidden: str
) -> None:
    seam = _RealSeam(
        {schema_key: _linked_user_field("Field", "wanted")}, collections={"wanted": [_user_option(3, "Ann")]}
    )
    settings = dataclasses.replace(make_settings(), hidden_fields={"work_package": (hidden,)})
    service, _ = _service(seam.api, settings=settings)

    with pytest.raises(InvalidInputError, match=f"'{hidden}' is hidden"):
        await service.update(
            work_package_id=6, confirm=False, custom_fields={"No such field": "x"}, **{argument: "Ann"}
        )

    assert seam.reads() == []
    await seam.client.aclose()


@pytest.mark.asyncio
async def test_the_option_read_of_a_field_that_is_set_still_refuses_a_foreign_host() -> None:
    schema = _big_form_schema()
    schema["responsible"]["_links"]["allowedValues"]["href"] = "https://evil.example/api/v3/principals?filters=x"
    seam = _RealSeam(schema, collections=_big_form_collections())
    service, _ = _service(seam.api)

    with pytest.raises(OpenProjectServerError, match="unexpected link host"):
        await service.update(work_package_id=6, responsible="Ann", confirm=False)

    assert seam.reads() == []
    await seam.client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("argument", "schema_key"),
    [
        ("responsible", "responsible"),
        ("priority", "priority"),
        ("category", "category"),
        ("project_phase", "projectPhase"),
    ],
)
async def test_every_built_in_option_field_is_matched_against_the_options_it_links(
    argument: str, schema_key: str
) -> None:
    seam = _RealSeam(
        {schema_key: _linked_user_field("Field", "wanted")}, collections={"wanted": [_user_option(3, "Ann")]}
    )
    service, _ = _service(seam.api)

    result = await service.update(work_package_id=6, confirm=False, **{argument: "Ann"})

    assert result.payload["_links"][schema_key] == {"href": "/api/v3/users/3"}
    assert [read.split("&")[0] for read in seam.reads()] == ["GET /api/v3/principals?filters=wanted"]
    await seam.client.aclose()


# ----------------------------------------------------------------------
# Write keys: a hidden owner refuses a key before anything that only serves that key
# ----------------------------------------------------------------------

# (parameter, value, field whose hide owns the key). A create always names a type and a subject.
_PLAIN_KEYS: list[tuple[str, Any, str]] = [
    ("description", "Text", "description"),
    ("start_date", "2026-01-01", "start_date"),
    ("due_date", "2026-01-02", "due_date"),
    ("estimated_time", "PT8H", "estimated_time"),
    ("remaining_time", "PT4H", "remaining_time"),
    ("duration", "P1D", "duration"),
    ("version", "1.0", "version"),
    ("target_versions", ["1.0"], "target_versions"),
    ("assignee", 5, "assignee"),
    ("project_phase", "Initiation", "project_phase"),
    ("responsible", 5, "responsible"),
    ("priority", "High", "priority"),
    ("category", "Dev", "category"),
]
_CREATE_ONLY_KEYS: list[tuple[str, Any, str]] = [("subject", "Other", "subject"), ("type", "Bug", "type")]
_UPDATE_ONLY_KEYS: list[tuple[str, Any, str]] = [
    ("subject", "Other", "subject"),
    ("type", "Bug", "type"),
    ("sprint", "Sprint 1", "sprint"),
    ("status", "Closed", "status"),
    ("percentage_done", 20, "percentage_done"),
]


def _nothing_was_sent(api: _FakeWorkPackageApi) -> None:
    assert api.validate_create_calls == []
    assert api.validate_update_calls == []
    assert api.commit_create_calls == []
    assert api.commit_update_calls == []
    assert api.field_options_calls == []


def _hiding(*fields: str, entity: str = "work_package"):
    return dataclasses.replace(make_settings(), hidden_fields={entity: fields})


@pytest.mark.asyncio
@pytest.mark.parametrize(("parameter", "value", "field"), [*_PLAIN_KEYS, *_CREATE_ONLY_KEYS])
async def test_create_refuses_a_hidden_owner_before_any_request(parameter: str, value: Any, field: str) -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api, settings=_hiding(field))
    arguments = {"project": "demo", "type": "Task", "subject": "New WP", parameter: value}

    with pytest.raises(InvalidInputError, match=f"'{parameter}' is hidden by OPENPROJECT_HIDE_WORK_PACKAGE_FIELDS"):
        await service.create(**arguments, confirm=False)

    _nothing_was_sent(api)
    assert api.get_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("parameter", "value", "field"), [*_PLAIN_KEYS, *_UPDATE_ONLY_KEYS])
async def test_update_refuses_a_hidden_owner_after_the_target_is_read_and_before_any_form(
    parameter: str, value: Any, field: str
) -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api, settings=_hiding(field))

    with pytest.raises(InvalidInputError, match=f"'{parameter}' is hidden by OPENPROJECT_HIDE_WORK_PACKAGE_FIELDS"):
        await service.update(work_package_id=6, **{parameter: value}, confirm=False)

    _nothing_was_sent(api)
    assert api.get_calls == ["6"]


@pytest.mark.asyncio
async def test_a_cleared_value_is_a_named_key_too() -> None:
    from openproject_ce_mcp.app.services.work_package_service import CLEAR

    api = _FakeWorkPackageApi()
    service, _ = _service(api, settings=_hiding("responsible", "start_date"))

    for parameter in ("responsible", "start_date"):
        with pytest.raises(InvalidInputError, match=f"'{parameter}' is hidden"):
            await service.update(work_package_id=6, **{parameter: CLEAR}, confirm=False)

    _nothing_was_sent(api)


@pytest.mark.asyncio
async def test_an_unrelated_hide_refuses_nothing_and_a_hidden_field_that_is_not_named_is_not_a_write() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api, settings=_hiding("assignee", "priority", "parent_id", "project"))

    result = await service.update(work_package_id=6, subject="Renamed", confirm=False)

    assert result.ready is True
    assert len(api.validate_update_calls) >= 1


@pytest.mark.asyncio
async def test_update_checks_the_write_scope_of_the_target_before_the_hide() -> None:
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(6, payload=_payload(6, project_href="/api/v3/projects/20", project_title="Other"))
    settings = dataclasses.replace(
        _hiding("subject"), read_projects=("*",), write_projects=("demo",), hidden_fields={"work_package": ("subject",)}
    )
    service, _ = _service(api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.update(work_package_id=6, subject="Renamed", confirm=False)

    _nothing_was_sent(api)


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["parent_id", "parent_display_id", "parent"])
async def test_a_parent_is_refused_under_each_owner_and_under_the_old_name_before_the_parent_is_fetched(
    field: str,
) -> None:
    fetched: list[object] = []

    async def record_fetch(ref, *, write=False):
        fetched.append(ref)
        return ResolvedRecord(id=int(ref), payload=_payload(int(ref)))

    for operation, arguments in (
        ("create", {"project": "demo", "type": "Task", "subject": "New WP", "parent_work_package_id": 7}),
        ("update", {"work_package_id": 6, "parent_work_package_id": 7}),
    ):
        api = _FakeWorkPackageApi()
        service, _ = _service(api, settings=_hiding(field), resolve_work_package_record=record_fetch)

        with pytest.raises(InvalidInputError, match="'parent_work_package_id' is hidden"):
            await getattr(service, operation)(**arguments, confirm=False)

        assert fetched == []
        _nothing_was_sent(api)
        assert api.get_calls == []


@pytest.mark.asyncio
async def test_a_refusal_names_the_parameter_the_caller_used_for_the_parent() -> None:
    from openproject_ce_mcp.app.services.work_package_service import CLEAR_PARENT

    service, _ = _service(settings=_hiding("parent_id"))

    with pytest.raises(InvalidInputError, match="'parent' is hidden"):
        await service.update(
            work_package_id=6, parent_work_package_id=CLEAR_PARENT, parent_param="parent", confirm=False
        )
    with pytest.raises(InvalidInputError, match="'parent' is hidden"):
        await service.create(
            project="demo", type="Task", subject="S", parent_work_package_id=7, parent_param="parent", confirm=False
        )
    with pytest.raises(InvalidInputError, match="'parent_work_package_id' is hidden"):
        await service.create_subtask(parent_work_package_id=6, type="Task", subject="S", confirm=False)


@pytest.mark.asyncio
async def test_create_refuses_a_hidden_project_after_the_scope_read_and_before_the_form() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api, settings=_hiding("project"))
    resolved: list[tuple[str, bool]] = []

    async def resolve(project_ref, *, write=False, context=None):
        resolved.append((project_ref, write))
        return {"id": 1, "identifier": "demo", "name": "Demo"}

    service._resolve_project_ref = resolve  # type: ignore[method-assign]

    with pytest.raises(InvalidInputError, match="'project' is hidden by OPENPROJECT_HIDE_WORK_PACKAGE_FIELDS"):
        await service.create(project="demo", type="Task", subject="New WP", confirm=False)

    assert resolved == [("demo", True)]
    _nothing_was_sent(api)


@pytest.mark.asyncio
async def test_a_subtask_refuses_a_hidden_project_after_the_parent_is_read_and_before_the_form() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api, settings=_hiding("project"))

    # The subtask lands in the project of its parent: the derived project key refuses, named by the parent parameter.
    with pytest.raises(InvalidInputError, match="'parent_work_package_id' is hidden"):
        await service.create_subtask(parent_work_package_id=6, type="Task", subject="Child", confirm=False)

    assert api.get_calls == ["6"]
    _nothing_was_sent(api)


@pytest.mark.asyncio
async def test_a_bulk_refuses_per_item_and_the_next_item_still_runs() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api, settings=_hiding("description"))

    result = await service.bulk_create(
        items=[
            {"project": "demo", "type": "Task", "subject": "A", "description": "named"},
            {"project": "demo", "type": "Task", "subject": "B"},
        ],
        confirm=False,
    )

    assert [(item.success, item.error is None) for item in result.items] == [(False, False), (True, True)]
    assert "'description' is hidden" in (result.items[0].error or "")
    result = await service.bulk_update(
        items=[
            {"work_package_id": 6, "description": "named"},
            {"work_package_id": 6, "subject": "B"},
        ],
        confirm=False,
    )
    assert [item.success for item in result.items] == [False, True]


@pytest.mark.asyncio
async def test_a_bulk_item_names_the_parent_key_it_used() -> None:
    service, _ = _service(settings=_hiding("parent_id"))

    result = await service.bulk_create(
        items=[
            {"project": "demo", "type": "Task", "subject": "A", "parent_work_package_id": 7},
            {"project": "demo", "type": "Task", "subject": "B", "parent_work_package_id": 7, "parent_param": "parent"},
        ],
        confirm=False,
    )

    assert [item.error and item.error.split("'")[1] for item in result.items] == [
        "parent_work_package_id",
        "parent",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(("hidden", "named"), [("version", "target_versions"), ("target_versions", "version")])
async def test_the_coupled_version_pair_refuses_under_either_name(hidden: str, named: str) -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api, settings=_hiding(hidden))
    value: Any = ["1.0"] if named == "target_versions" else "1.0"

    with pytest.raises(InvalidInputError, match=f"'{named}' is hidden"):
        await service.update(work_package_id=6, **{named: value}, confirm=False)

    assert api.validate_update_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("hidden", ["version", "target_versions"])
async def test_a_hidden_version_field_refuses_before_the_count_of_target_versions_is_named(hidden: str) -> None:
    api = _FakeWorkPackageApi()
    api._records_by_id[6] = _record(
        6,
        payload={
            **_payload(6),
            "_links": {
                **_payload(6)["_links"],
                "targetVersions": [
                    {"href": "/api/v3/versions/10", "title": "1.0"},
                    {"href": "/api/v3/versions/20", "title": "2.0"},
                ],
            },
        },
    )
    service, _ = _service(api, settings=_hiding(hidden))

    with pytest.raises(InvalidInputError, match="is hidden"):
        await service.update(work_package_id=6, version="1.0", confirm=False)

    assert api.validate_update_calls == []


@pytest.mark.asyncio
async def test_a_closing_update_skips_a_hidden_derived_value_and_still_sends_the_other() -> None:
    api = _FakeWorkPackageApi()
    api.next_schema = {"percentageDone": {"writable": True}, "remainingTime": {"writable": True}}
    service, _ = _service(api, status_api=_FakeStatusApi(is_closed=True), settings=_hiding("percentage_done"))

    result = await service.update(work_package_id=6, status="Closed", confirm=False)

    assert result.ready is True
    sent = api.validate_update_calls[-1][1]
    assert "percentageDone" not in sent
    assert "remainingTime" in sent


@pytest.mark.asyncio
async def test_a_comment_refuses_a_hidden_comment_before_any_read() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api, settings=_hiding("comment", entity="activity"))

    with pytest.raises(InvalidInputError, match="'comment' is hidden"):
        await service.add_comment(work_package_id=6, comment="Hello", confirm=False)

    assert api.get_calls == []
    assert api.post_comment_calls == []


@pytest.mark.asyncio
async def test_a_comment_sends_internal_only_when_it_is_named() -> None:
    api = _FakeWorkPackageApi()
    service, _ = _service(api)

    preview = await service.add_comment(work_package_id=6, comment="Hello", confirm=False)
    await service.add_comment(work_package_id=6, comment="Hello", confirm=True)
    named = await service.add_comment(work_package_id=6, comment="Hello", internal=False, confirm=False)
    await service.add_comment(work_package_id=6, comment="Hello", internal=True, confirm=True)

    assert preview.payload == {"comment": {"raw": "Hello"}, "notify": False}
    assert named.payload == {"comment": {"raw": "Hello"}, "internal": False, "notify": False}
    assert [call["internal"] for call in api.post_comment_calls] == [None, True]
