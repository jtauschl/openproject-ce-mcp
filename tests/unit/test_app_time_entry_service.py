from __future__ import annotations

import dataclasses

import pytest
from _client_test_helpers import make_settings

from openproject_ce_mcp.app.adapters._text import lookup_name
from openproject_ce_mcp.app.adapters.httpx_time_entry_api import normalize_time_entry_activity_raw
from openproject_ce_mcp.app.errors import InvalidInputError, PermissionDeniedError
from openproject_ce_mcp.app.form_result import ValidationFailure
from openproject_ce_mcp.app.ports.time_entry_api import TimeEntryActivityRecord, TimeEntryFormResult, TimeEntryRecord
from openproject_ce_mcp.app.ports.user_api import UserRecord
from openproject_ce_mcp.app.services.time_entry_service import TimeEntryService
from openproject_ce_mcp.models import CurrentUser, TimeEntryActivitySummary, TimeEntrySummary, UserSummary

PROJECT_ID_TO_IDENTIFIER = {1: "demo", 20: "other"}


def _summary(
    time_entry_id: int = 7,
    *,
    project: str | None = "Demo",
    entity_type: str | None = "WorkPackage",
    entity_id: int | None = 42,
    user: str | None = "Admin",
    activity: str | None = "Development",
    hours: str | None = "PT1H",
    spent_on: str | None = "2026-03-20",
    comment: str | None = None,
) -> TimeEntrySummary:
    return TimeEntrySummary(
        id=time_entry_id,
        project=project,
        entity_type=entity_type,
        entity_id=entity_id,
        entity_name="Task",
        user=user,
        activity=activity,
        hours=hours,
        spent_on=spent_on,
        start_time=None,
        end_time=None,
        ongoing=False,
        comment=comment,
        created_at=None,
        updated_at=None,
    )


def _activity_summary(activity_id: int = 1, *, name: str = "Development") -> TimeEntryActivitySummary:
    return TimeEntryActivitySummary(
        id=activity_id,
        name=name,
        position=1,
        is_default=True,
        projects=["Demo"],
    )


class _FakeTimeEntryApi:
    def __init__(
        self,
        records: list[TimeEntrySummary] | None = None,
        *,
        time_entry_id: int = 7,
        project_link: dict | None = None,
        activities: list[TimeEntryActivitySummary] | None = None,
        fetch_activities_result: dict | None = None,
        form_payload_overrides: dict | None = None,
        user_ids: list[int] | None = None,
    ) -> None:
        self._list_summaries = records if records is not None else [_summary()]
        self._user_ids = user_ids
        self._project_link = project_link or {"href": "/api/v3/projects/1", "title": "Demo"}
        self._by_id = {time_entry_id: self._list_summaries[0]} if len(self._list_summaries) == 1 else None
        self._activities = activities if activities is not None else [_activity_summary()]
        self._fetch_activities_result = fetch_activities_result
        self._form_payload_overrides = form_payload_overrides or {}
        self.fetch_page_calls: list[tuple[int, int]] = []
        self.fetch_page_by_href_calls: list[tuple[str, int, int]] = []
        self.get_raw_calls: list[int] = []
        self.validate_create_calls: list[dict] = []
        self.validate_update_calls: list[tuple[int, dict]] = []
        self.create_calls: list[dict] = []
        self.update_calls: list[tuple[int, dict]] = []
        self.delete_calls: list[int] = []
        self.fetch_activities_for_entity_calls: list[tuple[int, int | None]] = []

    def to_record(self, payload: dict, *, text_limit: int | None) -> TimeEntryRecord:
        return TimeEntryRecord(summary=lambda: payload["__summary__"])

    def to_activity_record(self, payload: dict) -> TimeEntryActivityRecord:
        return TimeEntryActivityRecord(summary=payload["__summary__"], lookup_name=payload["__summary__"].name)

    def project_link_title_and_id(self, link):
        if not isinstance(link, dict):
            return None, None
        href = link.get("href")
        project_id = int(href.rstrip("/").split("/")[-1]) if href else None
        return link.get("title"), project_id

    def parse_form_result(self, form: dict) -> TimeEntryFormResult:
        embedded = form.get("_embedded", {})
        return TimeEntryFormResult(
            payload=embedded.get("payload", {}), validation_errors=embedded.get("validationErrors", {})
        )

    async def fetch_page(self, *, offset: int, page_size: int) -> dict:
        self.fetch_page_calls.append((offset, page_size))
        elements = self._elements()
        return {"total": len(elements), "_embedded": {"elements": elements}}

    def _elements(self) -> list[dict]:
        return [
            {
                "id": i,
                "__summary__": s,
                "_links": {
                    "project": self._project_link,
                    "user": {"href": f"/api/v3/users/{self._user_ids[i] if self._user_ids else 9}"},
                },
            }
            for i, s in enumerate(self._list_summaries)
        ]

    async def fetch_page_by_href(self, href: str, *, offset: int, page_size: int) -> dict:
        self.fetch_page_by_href_calls.append((href, offset, page_size))
        elements = self._elements()
        return {"total": len(elements), "_embedded": {"elements": elements}}

    async def get_raw(self, time_entry_id: int) -> dict:
        self.get_raw_calls.append(time_entry_id)
        assert self._by_id is not None, "get_raw() needs a single-record fake"
        return {"__summary__": self._by_id[time_entry_id], "_links": {"project": self._project_link}}

    async def validate_create(self, payload: dict) -> dict:
        self.validate_create_calls.append(payload)
        canonical = {**payload, **self._form_payload_overrides}
        return {"_embedded": {"payload": canonical, "validationErrors": {}}}

    async def validate_update(self, time_entry_id: int, payload: dict) -> dict:
        self.validate_update_calls.append((time_entry_id, payload))
        canonical = {**payload, **self._form_payload_overrides}
        return {"_embedded": {"payload": canonical, "validationErrors": {}}}

    async def create(self, payload: dict) -> TimeEntryRecord:
        self.create_calls.append(payload)
        return TimeEntryRecord(summary=lambda: _summary(650))

    async def update(self, time_entry_id: int, payload: dict) -> TimeEntryRecord:
        self.update_calls.append((time_entry_id, payload))
        assert self._by_id is not None
        return TimeEntryRecord(summary=lambda: self._by_id[time_entry_id])

    async def delete(self, time_entry_id: int) -> None:
        self.delete_calls.append(time_entry_id)

    async def fetch_activities(self) -> dict | None:
        return self._fetch_activities_result

    async def fetch_activities_for_entity(self, *, project_id: int, work_package_id: int | None) -> dict:
        self.fetch_activities_for_entity_calls.append((project_id, work_package_id))
        allowed = [{"__summary__": a} for a in self._activities]
        return {"_embedded": {"schema": {"activity": {"_embedded": {"allowedValues": allowed}}}}}


class _FakeProjectApi:
    """Only used via fetch_project_page -- fetch_project_page itself calls
    api.list(...), so this fake models THAT contract, not TimeEntryApi's."""

    def __init__(self, projects: list[tuple[int, str]] | None = None, *, list_raises: Exception | None = None) -> None:
        self._projects = projects if projects is not None else [(1, "Demo")]
        self._list_raises = list_raises

    async def list(self, *, server_offset: int, server_page_size: int, search, text_limit=None, **_):
        from _project_record_helpers import project_record

        from openproject_ce_mcp.app.ports.project_api import ProjectPage
        from openproject_ce_mcp.models import ProjectSummary

        if self._list_raises is not None:
            raise self._list_raises
        if server_offset > 1:
            return ProjectPage(records=[])
        records = [
            project_record(
                ProjectSummary(
                    id=pid,
                    name=name,
                    identifier=f"proj-{pid}",
                    active=True,
                    description=None,
                ),
                payload={"id": pid, "name": name, "_links": {"self": {"href": f"/api/v3/projects/{pid}"}}},
            )
            for pid, name in self._projects
        ]
        return ProjectPage(records=records, server_total=len(records), exhausted=True)


class _FakeUserApi:
    def __init__(self, *, user_id: int = 9, name: str = "Numeric User") -> None:
        self.get_user_calls: list[str] = []
        self._user_id = user_id
        self._name = name

    async def get_user(self, user_ref: str) -> UserRecord:
        self.get_user_calls.append(user_ref)
        summary = UserSummary(
            id=self._user_id,
            name=self._name,
            login="numeric",
            email=None,
            status=None,
            admin=False,
            locked=False,
            avatar_url=None,
            created_at=None,
            updated_at=None,
        )
        return UserRecord(summary=summary, to_detail=lambda: (_ for _ in ()).throw(AssertionError("unused")))


class _FakeWorkPackageLookupApi:
    def __init__(
        self, project_link: dict | None = None, *, work_package_id: int = 42, time_entries_href: str | None = None
    ) -> None:
        self._project_link = project_link or {"href": "/api/v3/projects/1", "title": "Demo"}
        self._work_package_id = work_package_id
        self._time_entries_href = time_entries_href
        self.get_calls: list[str] = []

    async def get(self, work_package_ref: str) -> dict:
        self.get_calls.append(work_package_ref)
        links = {"project": self._project_link}
        if self._time_entries_href is not None:
            links["timeEntries"] = {"href": self._time_entries_href}
        return {"id": self._work_package_id, "_links": links}

    async def get_by_href(self, href: str) -> dict:
        return {"_links": {"project": self._project_link}}


def _resolve_project_ref_ok(project_id: int = 1, name: str = "Demo"):
    calls: list[tuple[str, bool]] = []

    async def resolve(project_ref: str, *, write: bool = False) -> dict:
        calls.append((project_ref, write))
        return {"id": project_id, "name": name}

    resolve.calls = calls  # type: ignore[attr-defined]
    return resolve


def _resolve_project_id_ok(project_id: str = "1"):
    async def resolve(project_ref: str, *, write: bool = False) -> str:
        return project_id

    return resolve


def _resolve_principal_id_ok(user_id: str = "9"):
    calls: list[str] = []

    async def resolve(principal_ref: str) -> str:
        calls.append(principal_ref)
        return user_id

    resolve.calls = calls  # type: ignore[attr-defined]
    return resolve


def _get_current_user_ok(name: str = "Current User"):
    async def get() -> CurrentUser:
        return CurrentUser(id=1, name=name, login="me")

    return get


async def _unexpected_work_package_resolution(*_args: object, **_kwargs: object) -> object:
    raise AssertionError("the work package resolver is only used to resolve an expectation")


def _service(
    *,
    api: _FakeTimeEntryApi | None = None,
    project_api: _FakeProjectApi | None = None,
    work_package_lookup_api: _FakeWorkPackageLookupApi | None = None,
    settings=None,
    resolve_project_ref=None,
    resolve_project_id=None,
    resolve_principal_id=None,
    resolve_work_package_record=None,
) -> TimeEntryService:
    return TimeEntryService(
        api=api or _FakeTimeEntryApi(),
        project_api=project_api or _FakeProjectApi(),
        work_package_lookup_api=work_package_lookup_api or _FakeWorkPackageLookupApi(),
        settings=settings or make_settings(),
        project_id_to_identifier=PROJECT_ID_TO_IDENTIFIER,
        resolve_project_ref=resolve_project_ref or _resolve_project_ref_ok(),
        resolve_project_id=resolve_project_id or _resolve_project_id_ok(),
        resolve_principal_id=resolve_principal_id or _resolve_principal_id_ok(),
        resolve_work_package_record=resolve_work_package_record or _unexpected_work_package_resolution,
        api_prefix="/api/v3/",
    )


# --- list_activities --------------------------------------------------------


@pytest.mark.asyncio
async def test_list_activities_returns_global_endpoint_result_when_non_empty() -> None:
    api = _FakeTimeEntryApi(
        fetch_activities_result={"_embedded": {"elements": [{"__summary__": _activity_summary(1)}]}}
    )
    service = _service(api=api)

    result = await service.list_activities()

    assert result.count == 1
    assert result.results[0].id == 1
    assert api.fetch_activities_for_entity_calls == []


@pytest.mark.asyncio
async def test_list_activities_falls_back_to_project_scan_when_global_endpoint_empty() -> None:
    api = _FakeTimeEntryApi(fetch_activities_result=None, activities=[_activity_summary(2, name="Support")])
    project_api = _FakeProjectApi(projects=[(1, "Demo")])
    service = _service(api=api, project_api=project_api)

    result = await service.list_activities()

    assert result.count == 1
    assert result.results[0].id == 2
    assert api.fetch_activities_for_entity_calls == [(1, None)]


@pytest.mark.asyncio
async def test_list_activities_returns_empty_when_project_scan_itself_fails() -> None:
    """Regression: the pre-migration original wrapped the ENTIRE project-scan
    fallback (including the project-listing call itself, not just each
    per-project form request) in a try/except that returns an empty result
    for NotFoundError/PermissionDeniedError/OpenProjectServerError. A prior
    port only guarded the per-project form call, letting a failure from
    listing projects itself propagate instead of degrading gracefully."""
    api = _FakeTimeEntryApi(fetch_activities_result=None)
    project_api = _FakeProjectApi(list_raises=PermissionDeniedError("no access"))
    service = _service(api=api, project_api=project_api)

    result = await service.list_activities()

    assert result.count == 0
    assert result.results == []


# --- list_all -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_list_all_returns_time_entries_under_wide_open_allowlist() -> None:
    api = _FakeTimeEntryApi(records=[_summary(7)])
    settings = dataclasses.replace(make_settings(), read_projects=("*",))
    service = _service(api=api, settings=settings)

    result = await service.list_all()

    assert result.count == 1
    assert result.results[0].id == 7


@pytest.mark.asyncio
async def test_list_all_denies_entries_outside_read_allowlist() -> None:
    api = _FakeTimeEntryApi(records=[_summary(7)], project_link={"href": "/api/v3/projects/2", "title": "Other"})
    settings = dataclasses.replace(make_settings(), read_projects=("demo",))
    service = _service(api=api, settings=settings)

    result = await service.list_all()

    assert result.count == 0


@pytest.mark.asyncio
async def test_list_all_resolves_work_package_id_and_filters_by_entity() -> None:
    """No timeEntries link on the work package (e.g. an older OpenProject) --
    falls back to the global scan with client-side entity filtering."""
    api = _FakeTimeEntryApi(
        records=[
            _summary(1, entity_type="WorkPackage", entity_id=42),
            _summary(2, entity_type="WorkPackage", entity_id=99),
        ]
    )
    settings = dataclasses.replace(make_settings(), read_projects=("*",))
    wp_lookup = _FakeWorkPackageLookupApi(work_package_id=42)
    service = _service(api=api, settings=settings, work_package_lookup_api=wp_lookup)

    result = await service.list_all(work_package_id="PROJ-1")

    assert wp_lookup.get_calls == ["PROJ-1"]
    assert len(api.fetch_page_calls) == 1
    assert api.fetch_page_by_href_calls == []
    assert [r.id for r in result.results] == [1]


@pytest.mark.asyncio
async def test_list_all_follows_time_entries_href_when_work_package_provides_one() -> None:
    """A work package that DOES supply _links.timeEntries.href (OpenProject's
    own pre-built, version-correct filter) is followed directly instead of
    falling back to the global scan."""
    api = _FakeTimeEntryApi(
        records=[
            _summary(1, entity_type="WorkPackage", entity_id=42),
            _summary(2, entity_type="WorkPackage", entity_id=99),
        ]
    )
    settings = dataclasses.replace(make_settings(), read_projects=("*",))
    href = "/api/v3/time_entries?filters=%5B%5D"
    wp_lookup = _FakeWorkPackageLookupApi(work_package_id=42, time_entries_href=href)
    service = _service(api=api, settings=settings, work_package_lookup_api=wp_lookup)

    result = await service.list_all(work_package_id="PROJ-1")

    assert wp_lookup.get_calls == ["PROJ-1"]
    assert api.fetch_page_calls == []
    assert len(api.fetch_page_by_href_calls) == 1
    assert api.fetch_page_by_href_calls[0][0] == href
    # The client-side entity filter still runs as a defensive check even
    # though the server-side link is already scoped to this work package.
    assert [r.id for r in result.results] == [1]


@pytest.mark.asyncio
async def test_list_all_rejects_work_package_outside_read_scope() -> None:
    """list_all fetches the work package payload directly (not via
    WorkPackageIdResolver), so it must apply the read-allowlist check itself."""
    settings = dataclasses.replace(make_settings(), read_projects=("other-project",))
    wp_lookup = _FakeWorkPackageLookupApi(project_link={"href": "/api/v3/projects/1", "title": "Demo"})
    service = _service(settings=settings, work_package_lookup_api=wp_lookup)

    with pytest.raises(PermissionDeniedError):
        await service.list_all(work_package_id="PROJ-1")


@pytest.mark.asyncio
@pytest.mark.parametrize("reference", ["me", "9", "Ada", "²"])
async def test_list_all_filters_by_the_user_id_the_principal_resolver_returns(reference: str) -> None:
    api = _FakeTimeEntryApi(records=[_summary(1, user="Ada"), _summary(2, user="Bob")], user_ids=[9, 3])
    resolve = _resolve_principal_id_ok("9")
    service = _service(api=api, resolve_principal_id=resolve)

    result = await service.list_all(user=reference)

    assert resolve.calls == [reference]  # type: ignore[attr-defined]
    assert [r.id for r in result.results] == [1]


@pytest.mark.asyncio
async def test_list_all_does_not_mix_up_two_users_of_the_same_name() -> None:
    api = _FakeTimeEntryApi(records=[_summary(1, user="Ada"), _summary(2, user="Ada")], user_ids=[5, 6])
    service = _service(api=api, resolve_principal_id=_resolve_principal_id_ok("6"))

    result = await service.list_all(user="6")

    assert [r.id for r in result.results] == [2]


@pytest.mark.asyncio
async def test_list_all_filters_by_spent_on_range() -> None:
    api = _FakeTimeEntryApi(
        records=[
            _summary(1, spent_on="2026-03-01"),
            _summary(2, spent_on="2026-03-15"),
            _summary(3, spent_on="2026-04-01"),
        ]
    )
    settings = dataclasses.replace(make_settings(), read_projects=("*",))
    service = _service(api=api, settings=settings)

    result = await service.list_all(spent_on_from="2026-03-10", spent_on_to="2026-03-31")

    assert [r.id for r in result.results] == [2]


# --- get ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_returns_time_entry_under_allowed_project() -> None:
    api = _FakeTimeEntryApi(time_entry_id=7)
    settings = dataclasses.replace(make_settings(), read_projects=("*",))
    service = _service(api=api, settings=settings)

    result = await service.get(7)

    assert result.id == 7
    assert api.get_raw_calls == [7]


@pytest.mark.asyncio
async def test_get_denies_time_entry_outside_read_allowlist() -> None:
    api = _FakeTimeEntryApi(time_entry_id=7, project_link={"href": "/api/v3/projects/2", "title": "Other"})
    settings = dataclasses.replace(make_settings(), read_projects=("demo",))
    service = _service(api=api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.get(7)


# --- create -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_previews_without_confirm() -> None:
    api = _FakeTimeEntryApi()
    service = _service(api=api)

    result = await service.create(
        work_package_id=42, activity="Development", hours="PT1H", spent_on="2026-03-20", confirm=False
    )

    assert result.state == "preview"
    assert api.create_calls == []


@pytest.mark.asyncio
async def test_create_commits_when_confirmed() -> None:
    api = _FakeTimeEntryApi()
    service = _service(api=api)

    result = await service.create(
        work_package_id=42, activity="Development", hours="PT1H", spent_on="2026-03-20", confirm=True
    )

    assert result.state == "confirmed"
    assert result.result is not None
    assert result.result.id == 650
    assert len(api.create_calls) == 1


@pytest.mark.asyncio
async def test_create_commits_the_server_canonicalized_form_payload_not_the_local_one() -> None:
    """Regression: OpenProject's own CreateFormAPI can canonicalize/add
    defaults to the locally-built payload (e.g. normalize hours format). The
    commit must send back the form's own _embedded.payload, not silently
    re-send the pre-validation payload the caller originally built."""
    api = _FakeTimeEntryApi(form_payload_overrides={"hours": "PT2H"})
    service = _service(api=api)

    await service.create(work_package_id=42, activity="Development", hours="PT1H", spent_on="2026-03-20", confirm=True)

    assert len(api.create_calls) == 1
    assert api.create_calls[0]["hours"] == "PT2H"


@pytest.mark.asyncio
async def test_update_commits_the_server_canonicalized_form_payload_not_the_local_one() -> None:
    api = _FakeTimeEntryApi(form_payload_overrides={"hours": "PT3H"})
    service = _service(api=api)

    await service.update(time_entry_id=7, hours="PT1H", confirm=True)

    assert len(api.update_calls) == 1
    assert api.update_calls[0][1]["hours"] == "PT3H"


@pytest.mark.asyncio
async def test_create_trims_project_name_from_direct_project_ref() -> None:
    """Regression: the pre-migration original capped a resolved project's
    display name at SUBJECT_LIMIT, matching every other project-name field --
    a prior port returned the raw, untrimmed name instead."""
    api = _FakeTimeEntryApi()
    long_name = "x" * 300
    resolve_project_ref = _resolve_project_ref_ok(name=long_name)
    service = _service(api=api, resolve_project_ref=resolve_project_ref)

    result = await service.create(
        project="demo", activity="Development", hours="PT1H", spent_on="2026-03-20", confirm=True
    )

    assert result.project is not None
    assert len(result.project) <= 255


@pytest.mark.asyncio
async def test_create_uses_entity_link_not_project_link_when_work_package_known() -> None:
    """GitHub issue #10 regression: resolving an activity by name while a
    work package is already known must query with the entity link, not the
    project link, or a log_own_time-only caller is wrongly denied."""
    api = _FakeTimeEntryApi()
    wp_lookup = _FakeWorkPackageLookupApi(project_link={"href": "/api/v3/projects/1", "title": "Demo"})
    service = _service(api=api, work_package_lookup_api=wp_lookup)

    await service.create(work_package_id=42, activity="Development", hours="PT1H", spent_on="2026-03-20", confirm=True)

    assert api.fetch_activities_for_entity_calls == [(1, 42)]


@pytest.mark.asyncio
async def test_create_denies_write_outside_project_allowlist_even_without_confirm() -> None:
    api = _FakeTimeEntryApi()
    wp_lookup = _FakeWorkPackageLookupApi(project_link={"href": "/api/v3/projects/1", "title": "Demo"})
    settings = dataclasses.replace(make_settings(), write_projects=("other",))
    service = _service(api=api, work_package_lookup_api=wp_lookup, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.create(
            work_package_id=42, activity="Development", hours="PT1H", spent_on="2026-03-20", confirm=False
        )


@pytest.mark.asyncio
async def test_create_reports_validation_errors_as_not_ready() -> None:
    class _RejectingApi(_FakeTimeEntryApi):
        async def validate_create(self, payload: dict) -> dict:
            self.validate_create_calls.append(payload)
            return {"_embedded": {"payload": payload, "validationErrors": {"hours": ValidationFailure("invalid")}}}

    api = _RejectingApi()
    service = _service(api=api)

    result = await service.create(
        work_package_id=42, activity="Development", hours="PT1H", spent_on="2026-03-20", confirm=True
    )

    assert result.ready is False
    assert result.validation_errors == {"hours": ValidationFailure("invalid")}
    assert api.create_calls == []


@pytest.mark.asyncio
async def test_create_rejects_hidden_hours_field() -> None:
    api = _FakeTimeEntryApi()
    settings = dataclasses.replace(make_settings(), hidden_fields={"time_entry": ("hours",)})
    service = _service(api=api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden"):
        await service.create(
            work_package_id=42, activity="Development", hours="PT1H", spent_on="2026-03-20", confirm=True
        )


# --- update -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_update_previews_without_confirm() -> None:
    api = _FakeTimeEntryApi(time_entry_id=7)
    service = _service(api=api)

    result = await service.update(time_entry_id=7, hours="PT2H", confirm=False)

    assert result.state == "preview"
    assert api.update_calls == []


@pytest.mark.asyncio
async def test_update_commits_when_confirmed() -> None:
    api = _FakeTimeEntryApi(time_entry_id=7)
    service = _service(api=api)

    result = await service.update(time_entry_id=7, hours="PT2H", confirm=True)

    assert result.result is not None
    assert len(api.update_calls) == 1
    assert api.update_calls[0][0] == 7


@pytest.mark.asyncio
async def test_update_denies_write_outside_project_allowlist_even_without_confirm() -> None:
    api = _FakeTimeEntryApi(time_entry_id=7, project_link={"href": "/api/v3/projects/1", "title": "Demo"})
    settings = dataclasses.replace(make_settings(), write_projects=("other",))
    service = _service(api=api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.update(time_entry_id=7, hours="PT2H", confirm=False)


# --- delete -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_delete_previews_without_confirm() -> None:
    api = _FakeTimeEntryApi(time_entry_id=7)
    service = _service(api=api)

    result = await service.delete(time_entry_id=7, confirm=False)

    assert result.state == "preview"
    assert result.result is not None
    assert api.delete_calls == []


@pytest.mark.asyncio
async def test_delete_commits_when_confirmed() -> None:
    api = _FakeTimeEntryApi(time_entry_id=7)
    service = _service(api=api)

    result = await service.delete(time_entry_id=7, confirm=True)

    assert result.state == "confirmed"
    assert result.result is None
    assert api.delete_calls == [7]


@pytest.mark.asyncio
async def test_delete_denies_write_even_without_confirm() -> None:
    api = _FakeTimeEntryApi(time_entry_id=7, project_link={"href": "/api/v3/projects/1", "title": "Demo"})
    settings = dataclasses.replace(make_settings(), write_projects=("other",))
    service = _service(api=api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.delete(time_entry_id=7, confirm=False)


# --- hidden-field stamping ---------------------------------------------------


@pytest.mark.asyncio
async def test_list_all_hides_comment_and_its_metadata_when_time_entry_comment_hidden() -> None:
    record = _summary(7, comment="secret note")
    api = _FakeTimeEntryApi(records=[record])
    settings = dataclasses.replace(make_settings(), read_projects=("*",), hidden_fields={"time_entry": ("comment",)})
    service = _service(api=api, settings=settings)

    result = await service.list_all()

    entry = result.results[0]
    assert entry.comment is None
    assert entry.comment_truncated is False
    assert entry.comment_length is None


@pytest.mark.asyncio
@pytest.mark.parametrize("hidden", ["user", "user_id"])
async def test_list_all_hides_the_name_and_the_id_of_the_user_together(hidden: str) -> None:
    record = dataclasses.replace(_summary(7), user_id=5)
    api = _FakeTimeEntryApi(records=[record])
    settings = dataclasses.replace(make_settings(), read_projects=("*",), hidden_fields={"time_entry": (hidden,)})
    service = _service(api=api, settings=settings)

    entry = (await service.list_all()).results[0]

    assert (entry.user, entry.user_id) == (None, None)


@pytest.mark.asyncio
async def test_list_all_shows_the_id_of_the_user_beside_the_name() -> None:
    record = dataclasses.replace(_summary(7), user_id=5)
    service = _service(
        api=_FakeTimeEntryApi(records=[record]), settings=dataclasses.replace(make_settings(), read_projects=("*",))
    )

    entry = (await service.list_all()).results[0]

    assert (entry.user, entry.user_id) == ("Admin", 5)


# --- include_total_hours -----------------------------------------------------


class _PaginatingFakeTimeEntryApi(_FakeTimeEntryApi):
    """Unlike the base fake (always returns the same single page), this one
    genuinely paginates its records -- needed to exercise _sum_hours's
    multi-page walk and its cap/truncation behavior."""

    def __init__(self, records: list[TimeEntrySummary]) -> None:
        super().__init__(records=records)

    async def fetch_page(self, *, offset: int, page_size: int) -> dict:
        # Mirrors OpenProject's own server behavior: honors the requested
        # page_size (capped by however many records this fake actually has
        # left), not a fixed page_size of its own -- a fake that ignored the
        # caller's page_size would make the short-page-means-exhausted check
        # in _sum_hours's walk stop too early.
        self.fetch_page_calls.append((offset, page_size))
        start = (offset - 1) * page_size
        page = self._list_summaries[start : start + page_size]
        elements = [
            {"id": start + i, "__summary__": s, "_links": {"project": self._project_link}} for i, s in enumerate(page)
        ]
        return {"_embedded": {"elements": elements}}


@pytest.mark.asyncio
async def test_list_all_omits_total_hours_by_default() -> None:
    api = _FakeTimeEntryApi(records=[_summary(7, hours="PT2H")])
    settings = dataclasses.replace(make_settings(), read_projects=("*",))
    service = _service(api=api, settings=settings)

    result = await service.list_all()

    assert result.total_hours is None
    assert result.total_hours_truncated is False


@pytest.mark.asyncio
async def test_list_all_total_hours_is_none_when_hours_hidden() -> None:
    # Mirrors test_list_for_work_package_total_size_is_none_when_file_size_hidden
    # in test_app_attachment_service.py: a hidden field must not leak
    # indirectly through an aggregate even though every per-row `hours` is
    # correctly masked by _stamp.
    api = _FakeTimeEntryApi(records=[_summary(7, hours="PT2H")])
    settings = dataclasses.replace(make_settings(), read_projects=("*",), hidden_fields={"time_entry": ("hours",)})
    service = _service(api=api, settings=settings)

    result = await service.list_all(include_total_hours=True)

    assert result.total_hours is None
    assert result.total_hours_truncated is False


@pytest.mark.asyncio
async def test_list_all_sums_hours_across_every_page_when_requested() -> None:
    records = [_summary(i, hours=h) for i, h in enumerate(["PT2H", "PT30M", "PT1H15M"])]
    api = _PaginatingFakeTimeEntryApi(records)
    settings = dataclasses.replace(make_settings(), read_projects=("*",), max_page_size=2)
    service = _service(api=api, settings=settings)

    result = await service.list_all(include_total_hours=True)

    assert result.total_hours == "PT3H45M"
    assert result.total_hours_truncated is False


@pytest.mark.asyncio
async def test_list_all_total_hours_skips_entries_outside_read_allowlist() -> None:
    records = [
        _summary(1, hours="PT2H"),
        _summary(2, hours="PT10H"),
    ]
    api = _PaginatingFakeTimeEntryApi(records)
    api._project_link = {"href": "/api/v3/projects/1", "title": "Demo"}
    settings = dataclasses.replace(make_settings(), read_projects=("demo",), max_page_size=2)
    service = _service(api=api, settings=settings)

    result = await service.list_all(include_total_hours=True)

    assert result.total_hours == "PT12H"


@pytest.mark.asyncio
async def test_list_all_total_hours_truncated_when_page_cap_reached() -> None:
    records = [_summary(i, hours="PT1H") for i in range(500)]
    api = _PaginatingFakeTimeEntryApi(records)
    settings = dataclasses.replace(make_settings(), read_projects=("*",), max_page_size=2)
    service = _service(api=api, settings=settings)

    result = await service.list_all(include_total_hours=True)

    assert result.total_hours_truncated is True


class _TwoSameNamedProjectsTimeEntryApi(_FakeTimeEntryApi):
    """Entry 7 belongs to project 1, entry 8 to project 2; both projects are called "Demo"."""

    def __init__(self) -> None:
        super().__init__(records=[_summary(7), _summary(8)])

    async def fetch_page(self, *, offset: int, page_size: int) -> dict:
        self.fetch_page_calls.append((offset, page_size))
        links = [{"href": "/api/v3/projects/1", "title": "Demo"}, {"href": "/api/v3/projects/2", "title": "Demo"}]
        elements = [
            {"id": index, "__summary__": summary, "_links": {"project": link}}
            for index, (summary, link) in enumerate(zip(self._list_summaries, links, strict=True))
        ]
        return {"_embedded": {"elements": elements}}


@pytest.mark.asyncio
async def test_list_all_project_filter_matches_the_project_id_not_its_name() -> None:
    service = _service(
        api=_TwoSameNamedProjectsTimeEntryApi(), resolve_project_ref=_resolve_project_ref_ok(project_id=2)
    )

    result = await service.list_all(project="demo-two")

    assert [entry.id for entry in result.results] == [8]


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["²", "٣"])
async def test_create_reads_a_non_ascii_digit_activity_as_a_name(name: str) -> None:
    api = _FakeTimeEntryApi(activities=[_activity_summary(2, name="Support"), _activity_summary(5, name=name)])
    service = _service(api=api)

    await service.create(work_package_id=42, activity=name, hours="PT1H", spent_on="2026-03-20", confirm=False)

    assert api.validate_create_calls[-1]["_links"]["activity"]["href"] == "/api/v3/time_entries/activities/5"


@pytest.mark.asyncio
async def test_an_unknown_activity_name_is_refused_with_the_allowed_names() -> None:
    api = _FakeTimeEntryApi(activities=[_activity_summary(5, name="Support"), _activity_summary(2, name="development")])
    service = _service(api=api)

    with pytest.raises(InvalidInputError) as raised:
        await service.create(work_package_id=42, activity="Meeting", hours="PT1H", spent_on="2026-03-20", confirm=False)

    assert str(raised.value) == (
        "OpenProject time entry activity 'Meeting' was not found. Allowed activities: development, Support."
    )


@pytest.mark.asyncio
async def test_an_ambiguous_activity_name_names_its_candidates() -> None:
    api = _FakeTimeEntryApi(
        activities=[
            _activity_summary(5, name="Support"),
            _activity_summary(6, name="support"),
            _activity_summary(2, name="Development"),
        ]
    )
    service = _service(api=api)

    with pytest.raises(InvalidInputError) as raised:
        await service.create(work_package_id=42, activity="SUPPORT", hours="PT1H", spent_on="2026-03-20", confirm=False)

    assert str(raised.value) == (
        "OpenProject time entry activity 'SUPPORT' is ambiguous. Pass a numeric activity id. "
        "Matches: 5 (Support), 6 (support)."
    )


@pytest.mark.asyncio
async def test_an_unknown_activity_name_without_any_allowed_activity_has_no_list() -> None:
    service = _service(api=_FakeTimeEntryApi(activities=[]))

    with pytest.raises(InvalidInputError) as raised:
        await service.create(work_package_id=42, activity="Meeting", hours="PT1H", spent_on="2026-03-20", confirm=False)

    assert str(raised.value) == "OpenProject time entry activity 'Meeting' was not found."


class _RealActivityNormalizerApi(_FakeTimeEntryApi):
    def to_activity_record(self, payload: dict) -> TimeEntryActivityRecord:
        return TimeEntryActivityRecord(
            summary=normalize_time_entry_activity_raw(payload), lookup_name=lookup_name(payload)
        )


class _NamelessActivityApi(_RealActivityNormalizerApi):
    """Activity 5 has no name, activity 6 is `Development`, in the form and in the global collection alike."""

    ELEMENTS = [{"id": 5}, {"id": 6, "name": "Development"}]

    def __init__(self) -> None:
        super().__init__(fetch_activities_result={"_embedded": {"elements": self.ELEMENTS}})

    async def fetch_activities_for_entity(self, *, project_id: int, work_package_id: int | None) -> dict:
        self.fetch_activities_for_entity_calls.append((project_id, work_package_id))
        return {"_embedded": {"schema": {"activity": {"_embedded": {"allowedValues": self.ELEMENTS}}}}}


@pytest.mark.asyncio
@pytest.mark.parametrize("project_id", [None, 1], ids=["global collection", "project form"])
async def test_the_label_of_a_nameless_activity_resolves_nothing(project_id: int | None) -> None:
    service = _service(api=_NamelessActivityApi())

    with pytest.raises(InvalidInputError, match="was not found"):
        await service._resolve_activity_id("Unnamed time entry activity", project_id=project_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("project_id", [None, 1], ids=["global collection", "project form"])
async def test_an_activity_with_a_name_still_resolves_by_it(project_id: int | None) -> None:
    service = _service(api=_NamelessActivityApi())

    assert await service._resolve_activity_id("development", project_id=project_id) == "6"


def _activity_with_projects(*projects: tuple[str, str]) -> dict:
    return {
        "id": 3,
        "name": "Development",
        "_links": {"projects": [{"href": f"/api/v3/projects/{ident}", "title": name} for ident, name in projects]},
    }


@pytest.mark.asyncio
async def test_list_activities_names_only_projects_the_read_scope_covers() -> None:
    activity = _activity_with_projects(("demo", "Demo Project"), ("secret-x", "Secret X"))
    api = _RealActivityNormalizerApi(fetch_activities_result={"_embedded": {"elements": [activity]}})
    service = _service(api=api, settings=dataclasses.replace(make_settings(), read_projects=("demo",)))

    result = await service.list_activities()

    assert result.results[0].projects == ["Demo Project"]


@pytest.mark.asyncio
async def test_list_activities_never_covers_a_project_by_its_name() -> None:
    activity = _activity_with_projects(("demo", "Demo Project"), ("secret-x", "Secret X"))
    api = _RealActivityNormalizerApi(fetch_activities_result={"_embedded": {"elements": [activity]}})
    service = _service(
        api=api, settings=dataclasses.replace(make_settings(), read_projects=("Demo Project", "demo-project"))
    )

    result = await service.list_activities()

    assert not result.results[0].projects


@pytest.mark.asyncio
async def test_list_activities_names_every_project_under_every_project_scope() -> None:
    activity = _activity_with_projects(("demo", "Demo Project"), ("secret-x", "Secret X"))
    api = _RealActivityNormalizerApi(fetch_activities_result={"_embedded": {"elements": [activity]}})

    result = await _service(api=api).list_activities()

    assert result.results[0].projects == ["Demo Project", "Secret X"]


@pytest.mark.asyncio
async def test_activities_read_from_a_project_form_name_only_covered_projects_too() -> None:
    api = _RealActivityNormalizerApi()
    activity = _activity_with_projects(("demo", "Demo Project"), ("secret-x", "Secret X"))
    form = {"_embedded": {"schema": {"activity": {"_embedded": {"allowedValues": [activity]}}}}}
    service = _service(api=api, settings=dataclasses.replace(make_settings(), read_projects=("demo",)))

    assert [a.projects for a in service._normalize_activity_elements(service._activity_elements_of_form(form))] == [
        ["Demo Project"]
    ]


@pytest.mark.asyncio
async def test_list_activities_matches_a_numeric_read_scope_through_the_directory_id() -> None:
    activity = _activity_with_projects(("demo", "Demo Project"), ("secret-x", "Secret X"))
    api = _RealActivityNormalizerApi(fetch_activities_result={"_embedded": {"elements": [activity]}})
    service = _service(api=api, settings=dataclasses.replace(make_settings(), read_projects=("1",)))

    result = await service.list_activities()

    assert result.results[0].projects == ["Demo Project"]


@pytest.mark.parametrize(
    ("value", "seconds"),
    [("PT1H30M", 5400.0), ("P1DT2H", 93600.0), ("PT0.5S", 0.5), ("PT" + "9" * 400 + "H", None), ("junk", None)],
)
def test_an_iso_duration_becomes_finite_seconds_or_nothing(value: str, seconds: float | None) -> None:
    from openproject_ce_mcp.app.services.time_entry_service import _duration_to_seconds

    assert _duration_to_seconds(value) == seconds


# ----------------------------------------------------------------------
# Write keys: a hidden owner refuses a key before any lookup that only serves that key
# ----------------------------------------------------------------------

_BASE = {"activity": "Development", "hours": "PT1H", "spent_on": "2026-03-20"}

# (parameter, value, entity, field whose hide owns the key)
_TE_KEYS: list[tuple[str, object, str, str]] = [
    ("hours", "PT2H", "time_entry", "hours"),
    ("spent_on", "2026-03-21", "time_entry", "spent_on"),
    ("start_time", "2026-03-20T09:00:00Z", "time_entry", "start_time"),
    ("comment", "Text", "time_entry", "comment"),
    ("comment", "Text", "activity", "comment"),
    ("ongoing", True, "time_entry", "ongoing"),
    ("user", "5", "time_entry", "user"),
    ("user", "5", "time_entry", "user_id"),
    ("activity", "Support", "time_entry", "activity"),
]


def _hiding_te(field: str, entity: str = "time_entry"):
    return dataclasses.replace(make_settings(), hidden_fields={entity: (field,)})


@pytest.mark.asyncio
@pytest.mark.parametrize(("parameter", "value", "entity", "field"), _TE_KEYS)
async def test_a_time_entry_create_refuses_a_hidden_owner_before_any_lookup(parameter, value, entity, field) -> None:
    api = _FakeTimeEntryApi()
    resolve_project = _resolve_project_ref_ok()
    resolve_user = _resolve_principal_id_ok()
    service = _service(
        api=api,
        settings=_hiding_te(field, entity),
        resolve_project_ref=resolve_project,
        resolve_principal_id=resolve_user,
    )

    with pytest.raises(InvalidInputError, match=f"'{parameter}' is hidden"):
        await service.create(project="demo", **{**_BASE, parameter: value}, confirm=False)

    assert resolve_project.calls == [("demo", True)]
    assert resolve_user.calls == []
    assert api.fetch_activities_for_entity_calls == []
    assert api.validate_create_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("parameter", "value", "entity", "field"), _TE_KEYS)
async def test_a_time_entry_update_refuses_a_hidden_owner_after_the_target_read(
    parameter, value, entity, field
) -> None:
    api = _FakeTimeEntryApi()
    resolve_user = _resolve_principal_id_ok()
    service = _service(api=api, settings=_hiding_te(field, entity), resolve_principal_id=resolve_user)

    with pytest.raises(InvalidInputError, match=f"'{parameter}' is hidden"):
        await service.update(time_entry_id=7, **{parameter: value}, confirm=False)

    assert api.get_raw_calls == [7]
    assert resolve_user.calls == []
    assert api.validate_update_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["entity_type", "entity_id", "entity_name", "entity"])
async def test_a_time_entry_on_a_work_package_refuses_every_name_of_the_entity(field: str) -> None:
    api = _FakeTimeEntryApi()
    lookup = _FakeWorkPackageLookupApi()
    service = _service(api=api, work_package_lookup_api=lookup, settings=_hiding_te(field))

    with pytest.raises(InvalidInputError, match="'work_package_id' is hidden"):
        await service.create(work_package_id=42, **_BASE, confirm=False)

    assert lookup.get_calls == ["42"]
    assert api.fetch_activities_for_entity_calls == []
    assert api.validate_create_calls == []


@pytest.mark.asyncio
async def test_the_project_is_no_key_while_a_work_package_carries_the_entry() -> None:
    api = _FakeTimeEntryApi()
    service = _service(api=api, settings=_hiding_te("project"))

    result = await service.create(project="demo", work_package_id=42, **_BASE, confirm=False)

    assert result.ready is True
    assert api.validate_create_calls != []


@pytest.mark.asyncio
async def test_an_unrelated_hide_does_not_refuse_a_time_entry_write() -> None:
    api = _FakeTimeEntryApi()
    service = _service(api=api, settings=_hiding_te("comment"))

    result = await service.update(time_entry_id=7, hours="PT2H", confirm=False)

    assert result.ready is True
    assert api.validate_update_calls != []


@pytest.mark.asyncio
async def test_a_time_entry_outside_the_write_scope_is_refused_before_the_hide() -> None:
    api = _FakeTimeEntryApi(project_link={"href": "/api/v3/projects/20", "title": "Other"})
    settings = dataclasses.replace(make_settings(), write_projects=("demo",), hidden_fields={"time_entry": ("hours",)})
    service = _service(api=api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.update(time_entry_id=7, hours="PT2H", confirm=False)

    assert api.validate_update_calls == []


# --- the `until` origin: hours computed from an end time, ongoing=False set by the service ----------------------


@pytest.mark.asyncio
async def test_a_hidden_hours_field_refuses_an_until_create_under_the_name_end_time() -> None:
    api = _FakeTimeEntryApi()
    service = _service(api=api, settings=_hiding_te("hours"))

    with pytest.raises(InvalidInputError, match="'end_time' is hidden"):
        await service.create(project="demo", **_BASE, start_time="2026-03-20T09:00:00Z", until=True, confirm=False)

    assert api.validate_create_calls == []


@pytest.mark.asyncio
async def test_a_hidden_hours_field_refuses_an_until_update_under_the_name_end_time() -> None:
    api = _FakeTimeEntryApi()
    service = _service(api=api, settings=_hiding_te("hours"))

    with pytest.raises(InvalidInputError, match="'end_time' is hidden"):
        await service.update(time_entry_id=7, hours="PT1H", start_time="2026-03-20T09:00:00Z", until=True)

    assert api.validate_update_calls == []


@pytest.mark.asyncio
async def test_a_hidden_ongoing_field_refuses_an_until_update_under_the_fixed_label() -> None:
    api = _FakeTimeEntryApi()
    service = _service(api=api, settings=_hiding_te("ongoing"))

    with pytest.raises(InvalidInputError, match="the default for ongoing"):
        await service.update(time_entry_id=7, hours="PT1H", until=True)

    assert api.validate_update_calls == []


@pytest.mark.asyncio
async def test_a_hidden_ongoing_field_leaves_an_until_create_alone() -> None:
    api = _FakeTimeEntryApi()
    service = _service(api=api, settings=_hiding_te("ongoing"))

    result = await service.create(project="demo", **_BASE, until=True, confirm=False)

    assert result.ready is True
    assert "ongoing" not in api.validate_create_calls[0]


@pytest.mark.asyncio
async def test_an_until_update_sends_ongoing_false() -> None:
    api = _FakeTimeEntryApi()
    service = _service(api=api)

    await service.update(time_entry_id=7, hours="PT1H", start_time="2026-03-20T09:00:00Z", until=True, confirm=False)

    assert api.validate_update_calls[0][1]["ongoing"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("arguments", [{"ongoing": True, "hours": "PT1H"}, {"comment": "Text"}])
async def test_an_until_update_refuses_a_caller_ongoing_and_a_missing_hours(arguments: dict) -> None:
    service = _service()

    with pytest.raises(ValueError, match="until update"):
        await service.update(time_entry_id=7, until=True, **arguments)


@pytest.mark.asyncio
async def test_an_until_create_refuses_a_caller_ongoing_before_any_request() -> None:
    api = _FakeTimeEntryApi()
    resolve_project = _resolve_project_ref_ok()
    service = _service(api=api, resolve_project_ref=resolve_project)

    with pytest.raises(ValueError, match="until create"):
        await service.create(project="demo", **_BASE, until=True, ongoing=True, confirm=False)

    assert resolve_project.calls == []
    assert api.validate_create_calls == []


@pytest.mark.asyncio
async def test_a_hidden_end_time_owns_no_key_so_both_until_writes_go_through() -> None:
    api = _FakeTimeEntryApi()
    service = _service(api=api, settings=_hiding_te("end_time"))

    created = await service.create(project="demo", **_BASE, until=True, confirm=False)
    updated = await service.update(time_entry_id=7, hours="PT2H", until=True, confirm=False)

    assert created.ready is True
    assert updated.ready is True
    assert api.validate_create_calls[0]["hours"] == "PT1H"
    assert api.validate_update_calls[0] == (7, {"hours": "PT2H", "ongoing": False})


@pytest.mark.asyncio
async def test_an_activity_only_update_under_a_hidden_project_reads_the_stored_project_for_the_lookup() -> None:
    api = _FakeTimeEntryApi()
    service = _service(api=api, settings=_hiding_te("project"))

    result = await service.update(time_entry_id=7, activity="Development", confirm=False)

    assert result.ready is True
    assert api.get_raw_calls == [7]
    assert api.fetch_activities_for_entity_calls == [(1, None)]
    assert [call[0] for call in api.validate_update_calls] == [7]
    assert list(api.validate_update_calls[0][1]["_links"]) == ["activity"]
