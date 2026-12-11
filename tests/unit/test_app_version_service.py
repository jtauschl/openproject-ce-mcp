from __future__ import annotations

import dataclasses

import pytest
from _client_test_helpers import make_settings

from openproject_ce_mcp.app.errors import InvalidInputError, PermissionDeniedError
from openproject_ce_mcp.app.form_result import ValidationFailure
from openproject_ce_mcp.app.ports.project_api import ProjectPage
from openproject_ce_mcp.app.ports.version_api import VersionFormResult, VersionPage, VersionRecord
from openproject_ce_mcp.app.services.version_service import VersionService
from openproject_ce_mcp.models import VersionDetail, VersionSummary


def _summary(version_id: int = 8, name: str = "Release 1") -> VersionSummary:
    return VersionSummary(
        id=version_id,
        name=name,
        status="open",
        sharing=None,
        start_date=None,
        end_date=None,
        defining_project="Demo",
        description=None,
    )


def _detail(version_id: int = 8, name: str = "Release 1") -> VersionDetail:
    s = _summary(version_id, name)
    return VersionDetail(
        id=s.id,
        name=s.name,
        status=s.status,
        sharing=s.sharing,
        start_date=s.start_date,
        end_date=s.end_date,
        defining_project=s.defining_project,
        description=s.description,
    )


class _FakeVersionApi:
    def __init__(self, records: list[VersionRecord] | None = None) -> None:
        self._records = records or []
        self.validation_errors: dict[str, str] = {}
        self.commit_calls: list[dict] = []
        self.delete_calls: list[int] = []

    async def list_for_project(
        self, project_id: int, *, offset: int, page_size: int, text_limit: int | None = None
    ) -> VersionPage:
        return VersionPage(records=self._records, server_total=len(self._records))

    async def list_global(self, *, offset: int, page_size: int, text_limit: int | None = None) -> VersionPage:
        return VersionPage(records=self._records, server_total=None)

    async def get(self, version_id: int, *, text_limit: int | None = None) -> VersionRecord:
        link = {"href": "/api/v3/projects/6", "title": "Demo"}
        summary = _summary(version_id)
        return VersionRecord(summary=summary, defining_project_link=link, lookup_name=summary.name, payload={})

    async def create_form(self, payload: dict) -> VersionFormResult:
        return VersionFormResult(payload=payload, validation_errors=self.validation_errors)

    async def update_form(self, version_id: int, payload: dict) -> VersionFormResult:
        return VersionFormResult(payload=payload, validation_errors=self.validation_errors)

    async def commit_create(self, payload: dict) -> VersionDetail:
        self.commit_calls.append(payload)
        return _detail(name=payload.get("name", "Release 1"))

    async def commit_update(self, version_id: int, payload: dict) -> VersionDetail:
        self.commit_calls.append(payload)
        return _detail(version_id, name=payload.get("name", "Release 1"))

    async def delete(self, version_id: int) -> None:
        self.delete_calls.append(version_id)


class _FakeProjectApi:
    async def list_for_version(self, version_id: int, **kwargs: object) -> ProjectPage:
        return ProjectPage(records=[], server_total=0, exhausted=True)


async def _resolve_project_ref(project_ref: str, *, write: bool = False, context=None) -> dict:
    return {"id": 6, "identifier": "demo", "name": "Demo"}


def _service(
    api: _FakeVersionApi | None = None, *, settings=None, resolve_project_ref=_resolve_project_ref
) -> VersionService:
    return VersionService(
        api=api or _FakeVersionApi(),
        settings=settings or make_settings(),
        project_id_to_identifier={6: "demo"},
        resolve_project_ref=resolve_project_ref,
        api_prefix="api/v3/",
        project_api=_FakeProjectApi(),
    )


@pytest.mark.asyncio
async def test_list_masks_hidden_fields_and_reports_clamped_limit() -> None:
    # The limit must be clamped to max_page_size/max_results in the RETURNED
    # envelope, not just for the actual pagination math -- a caller passing
    # limit=10_000 against a small max_page_size must not see limit=10_000 back.
    records = [
        VersionRecord(
            summary=_summary(),
            defining_project_link={"href": "/api/v3/projects/6"},
            lookup_name=_summary().name,
            payload={},
        )
    ]
    settings = dataclasses.replace(
        make_settings(), hidden_fields={"version": ("updated_at",)}, max_page_size=100, max_results=100
    )
    service = _service(_FakeVersionApi(records), settings=settings)

    result = await service.list(project="demo", limit=10_000)

    assert result.limit == 100
    assert result.results[0]._hidden_keys == frozenset({"updated_at"})


@pytest.mark.asyncio
async def test_get_masks_hidden_fields() -> None:
    settings = dataclasses.replace(make_settings(), hidden_fields={"version": ("status",)})
    service = _service(settings=settings)

    detail = await service.get(8)

    assert detail._hidden_keys == frozenset({"status"})


@pytest.mark.asyncio
async def test_get_checks_project_read_allowlist() -> None:
    settings = dataclasses.replace(make_settings(), read_projects=("other",))
    service = _service(settings=settings)

    with pytest.raises(PermissionDeniedError, match="OPENPROJECT_READ_PROJECTS"):
        await service.get(8)


@pytest.mark.asyncio
async def test_get_checks_read_enabled() -> None:
    settings = dataclasses.replace(make_settings(), enable_version_read=False)
    service = _service(settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.get(8)


@pytest.mark.asyncio
async def test_get_status_hidden_by_version_scope_not_project_scope() -> None:
    """Regression test for the entity-scope class of bug found via News'
    hotfix and Documents' equivalent: a field must only be masked by
    its OWN domain's OPENPROJECT_HIDE_<ENTITY>_FIELDS scope, never by a
    same-named field under a different (e.g. project) scope.
    """
    settings_project_hidden = dataclasses.replace(make_settings(), hide_project_fields=("status",))
    service_project_hidden = _service(settings=settings_project_hidden)
    result_project_hidden = await service_project_hidden.get(8)
    assert getattr(result_project_hidden, "_hidden_keys", frozenset()) == frozenset()

    settings_version_hidden = dataclasses.replace(make_settings(), hidden_fields={"version": ("status",)})
    service_version_hidden = _service(settings=settings_version_hidden)
    result_version_hidden = await service_version_hidden.get(8)
    assert getattr(result_version_hidden, "_hidden_keys", frozenset()) == {"status"}


@pytest.mark.asyncio
async def test_create_returns_preview_without_committing() -> None:
    api = _FakeVersionApi()
    service = _service(api)

    result = await service.create(project="demo", name="Release 1", confirm=False)

    assert result.ready is True
    assert result.state == "preview"
    assert api.commit_calls == []


@pytest.mark.asyncio
async def test_create_passes_write_true_to_resolve_project_ref() -> None:
    """create() must ask its injected resolve_project_ref for a WRITE-checked
    resolution (write=True), not a read-only one -- the actual write-
    allowlist enforcement for create() lives inside the real
    _get_project_payload/ProjectResolver.resolve_record (see
    project_resolver.py's `if write: ensure_project_write_allowed(...)`),
    not inside VersionService itself, so this only pins the contract at the
    seam; the enforcement itself is covered by test_project_resolution.py's
    "version-write_denied" policy-matrix case against the real client.
    """
    write_flags: list[bool] = []

    async def resolve_project_ref_tracking_write(project_ref: str, *, write: bool = False, context=None) -> dict:
        write_flags.append(write)
        return await _resolve_project_ref(project_ref, write=write, context=context)

    settings = dataclasses.replace(make_settings(), enable_version_write=True)
    api = _FakeVersionApi()
    service = _service(api, settings=settings, resolve_project_ref=resolve_project_ref_tracking_write)

    await service.create(project="demo", name="Release 1", confirm=True)

    assert write_flags == [True]


@pytest.mark.asyncio
async def test_create_commits_when_confirmed() -> None:
    settings = dataclasses.replace(make_settings(), enable_version_write=True)
    api = _FakeVersionApi()
    service = _service(api, settings=settings)

    result = await service.create(project="demo", name="Release 1", confirm=True)

    assert result.state == "confirmed"
    assert result.result is not None
    assert result.result.name == "Release 1"
    assert len(api.commit_calls) == 1


@pytest.mark.asyncio
async def test_create_builds_defining_project_href_from_this_service_s_own_api_prefix() -> None:
    """Regression test for the _api_href unification: the
    definingProject link's href must use THIS service's own api_prefix, not
    a hardcoded "api/v3/" -- a non-default prefix here would silently pass
    if the prefix argument were ever dropped.
    """
    settings = dataclasses.replace(make_settings(), enable_version_write=True)
    api = _FakeVersionApi()
    service = VersionService(
        api=api,
        settings=settings,
        project_id_to_identifier={6: "demo"},
        resolve_project_ref=_resolve_project_ref,
        api_prefix="custom/v9/",
        project_api=_FakeProjectApi(),
    )

    result = await service.create(project="demo", name="Release 1", confirm=False)

    assert result.payload["_links"]["definingProject"]["href"] == "/custom/v9/projects/6"


@pytest.mark.asyncio
async def test_create_rejects_when_validation_errors_present() -> None:
    api = _FakeVersionApi()
    api.validation_errors = {"name": ValidationFailure("too short")}
    service = _service(api)

    result = await service.create(project="demo", name="x", confirm=True)

    assert result.ready is False
    assert result.state == "invalid"
    assert result.validation_errors == {"name": ValidationFailure("too short")}
    assert api.commit_calls == []


@pytest.mark.asyncio
async def test_create_rejects_when_name_field_is_hidden() -> None:
    settings = dataclasses.replace(make_settings(), enable_version_write=True, hidden_fields={"version": ("name",)})
    api = _FakeVersionApi()
    service = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden by"):
        await service.create(project="demo", name="Release 1", confirm=True)

    assert api.commit_calls == []


@pytest.mark.asyncio
async def test_create_rejects_when_defining_project_field_is_hidden() -> None:
    # project_id is always passed to _build_write_payload from create() (the
    # `project` kwarg is required), so this check fires unconditionally.
    settings = dataclasses.replace(
        make_settings(), enable_version_write=True, hidden_fields={"version": ("defining_project",)}
    )
    api = _FakeVersionApi()
    service = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden by"):
        await service.create(project="demo", name="Release 1", confirm=True)

    assert api.commit_calls == []


@pytest.mark.asyncio
async def test_create_rejects_when_description_field_is_hidden() -> None:
    settings = dataclasses.replace(
        make_settings(), enable_version_write=True, hidden_fields={"version": ("description",)}
    )
    api = _FakeVersionApi()
    service = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden by"):
        await service.create(project="demo", name="Release 1", description="notes", confirm=True)

    assert api.commit_calls == []


@pytest.mark.asyncio
async def test_create_rejects_when_start_date_field_is_hidden() -> None:
    settings = dataclasses.replace(
        make_settings(), enable_version_write=True, hidden_fields={"version": ("start_date",)}
    )
    api = _FakeVersionApi()
    service = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden by"):
        await service.create(project="demo", name="Release 1", start_date="2026-01-01", confirm=True)

    assert api.commit_calls == []


@pytest.mark.asyncio
async def test_create_rejects_when_end_date_field_is_hidden() -> None:
    settings = dataclasses.replace(make_settings(), enable_version_write=True, hidden_fields={"version": ("end_date",)})
    api = _FakeVersionApi()
    service = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden by"):
        await service.create(project="demo", name="Release 1", end_date="2026-06-01", confirm=True)

    assert api.commit_calls == []


@pytest.mark.asyncio
async def test_create_rejects_when_status_field_is_hidden() -> None:
    settings = dataclasses.replace(make_settings(), enable_version_write=True, hidden_fields={"version": ("status",)})
    api = _FakeVersionApi()
    service = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden by"):
        await service.create(project="demo", name="Release 1", status="locked", confirm=True)

    assert api.commit_calls == []


@pytest.mark.asyncio
async def test_create_rejects_when_sharing_field_is_hidden() -> None:
    settings = dataclasses.replace(make_settings(), enable_version_write=True, hidden_fields={"version": ("sharing",)})
    api = _FakeVersionApi()
    service = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden by"):
        await service.create(project="demo", name="Release 1", sharing="tree", confirm=True)

    assert api.commit_calls == []


@pytest.mark.asyncio
async def test_update_rejects_when_a_written_field_is_hidden() -> None:
    # _build_write_payload is shared between create()/update() -- one
    # representative field is enough here since create()'s tests above
    # already exercise every field through the same shared helper.
    settings = dataclasses.replace(make_settings(), enable_version_write=True, hidden_fields={"version": ("name",)})
    api = _FakeVersionApi()
    service = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden by"):
        await service.update(version_id=8, name="Release 1.1", confirm=True)

    assert api.commit_calls == []


@pytest.mark.asyncio
async def test_update_commits_when_confirmed() -> None:
    settings = dataclasses.replace(make_settings(), enable_version_write=True)
    api = _FakeVersionApi()
    service = _service(api, settings=settings)

    result = await service.update(version_id=8, name="Release 1.1", confirm=True)

    assert result.state == "confirmed"
    assert result.result is not None
    assert result.result.name == "Release 1.1"


@pytest.mark.asyncio
async def test_update_checks_project_write_allowlist() -> None:
    settings = dataclasses.replace(make_settings(), read_projects=("*",), write_projects=("other",))
    api = _FakeVersionApi()
    service = _service(api, settings=settings)

    with pytest.raises(PermissionDeniedError, match="OPENPROJECT_WRITE_PROJECTS"):
        await service.update(version_id=8, name="Release 1.1", confirm=False)

    assert api.commit_calls == []


@pytest.mark.asyncio
async def test_delete_returns_preview_then_commits() -> None:
    settings = dataclasses.replace(make_settings(), enable_version_write=True)
    service = _service(settings=settings)

    preview = await service.delete(version_id=8, confirm=False)
    assert preview.ready is True
    assert preview.state == "preview"

    committed = await service.delete(version_id=8, confirm=True)
    assert committed.state == "confirmed"
    assert committed.result is not None
    assert committed.result.id == 8


@pytest.mark.asyncio
async def test_delete_checks_project_write_allowlist() -> None:
    settings = dataclasses.replace(make_settings(), read_projects=("*",), write_projects=("other",))
    api = _FakeVersionApi()
    service = _service(api, settings=settings)

    with pytest.raises(PermissionDeniedError, match="OPENPROJECT_WRITE_PROJECTS"):
        await service.delete(version_id=8, confirm=False)

    assert api.delete_calls == []


@pytest.mark.asyncio
async def test_list_checks_read_enabled() -> None:
    settings = dataclasses.replace(make_settings(), enable_version_read=False)
    service = _service(settings=settings)

    with pytest.raises(PermissionDeniedError, match="OPENPROJECT_ENABLE_VERSION_READ"):
        await service.list()


# ----------------------------------------------------------------------
# Write keys: a hidden owner refuses a key after the project scope check and before the form is requested
# ----------------------------------------------------------------------


class _RecordingVersionApi(_FakeVersionApi):
    def __init__(self) -> None:
        super().__init__()
        self.form_calls: list[dict] = []

    async def create_form(self, payload: dict) -> VersionFormResult:
        self.form_calls.append(payload)
        return await super().create_form(payload)

    async def update_form(self, version_id: int, payload: dict) -> VersionFormResult:
        self.form_calls.append(payload)
        return await super().update_form(version_id, payload)


# (parameter, value, field whose hide owns the key)
_VERSION_KEYS: list[tuple[str, object, str]] = [
    ("name", "Release 2", "name"),
    ("description", "Notes", "description"),
    ("start_date", "2026-12-01", "start_date"),
    ("end_date", "2026-12-31", "end_date"),
    ("status", "closed", "status"),
    ("sharing", "none", "sharing"),
    ("project", "demo", "defining_project"),
]
_VERSION_CREATE_BASE = {"project": "demo", "name": "Release 1"}


def _hiding_version(field: str, **overrides: object):
    return dataclasses.replace(make_settings(), hidden_fields={"version": (field,)}, **overrides)


@pytest.mark.asyncio
@pytest.mark.parametrize(("parameter", "value", "field"), _VERSION_KEYS)
@pytest.mark.parametrize("confirm", [False, True])
async def test_version_create_refuses_a_hidden_owner_before_the_form_is_requested(
    parameter, value, field, confirm
) -> None:
    api = _RecordingVersionApi()
    service = _service(api, settings=_hiding_version(field))

    with pytest.raises(InvalidInputError, match=f"'{parameter}' is hidden"):
        await service.create(**{**_VERSION_CREATE_BASE, parameter: value}, confirm=confirm)

    assert api.form_calls == []
    assert api.commit_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("parameter", "value", "field"), [row for row in _VERSION_KEYS if row[0] != "project"])
@pytest.mark.parametrize("confirm", [False, True])
async def test_version_update_refuses_a_hidden_owner_before_the_form_is_requested(
    parameter, value, field, confirm
) -> None:
    api = _RecordingVersionApi()
    service = _service(api, settings=_hiding_version(field))

    with pytest.raises(InvalidInputError, match=f"'{parameter}' is hidden"):
        await service.update(version_id=8, **{parameter: value}, confirm=confirm)

    assert api.form_calls == []
    assert api.commit_calls == []


@pytest.mark.asyncio
async def test_a_version_create_in_a_project_outside_the_write_scope_is_a_permission_error_before_the_hide() -> None:
    async def denied(project_ref: str, *, write: bool = False, context=None) -> dict:
        raise PermissionDeniedError("OPENPROJECT_WRITE_PROJECTS does not allow this project.")

    api = _RecordingVersionApi()
    service = _service(api, settings=_hiding_version("name"), resolve_project_ref=denied)

    with pytest.raises(PermissionDeniedError):
        await service.create(**_VERSION_CREATE_BASE, confirm=False)

    assert api.form_calls == []


@pytest.mark.asyncio
async def test_a_version_update_outside_the_write_scope_is_a_permission_error_before_the_hide() -> None:
    api = _RecordingVersionApi()
    service = _service(api, settings=_hiding_version("name", read_projects=("*",), write_projects=("other",)))

    with pytest.raises(PermissionDeniedError, match="OPENPROJECT_WRITE_PROJECTS"):
        await service.update(version_id=8, name="Release 2", confirm=False)

    assert api.form_calls == []


@pytest.mark.asyncio
async def test_an_unrelated_hide_does_not_refuse_a_version_write() -> None:
    api = _RecordingVersionApi()
    service = _service(api, settings=_hiding_version("sharing"))

    await service.create(**_VERSION_CREATE_BASE, confirm=True)
    await service.update(version_id=8, name="Release 2", confirm=True)

    assert [call["name"] for call in api.form_calls] == ["Release 1", "Release 2"]
    assert [call["name"] for call in api.commit_calls] == ["Release 1", "Release 2"]


@pytest.mark.asyncio
@pytest.mark.parametrize("confirm", [False, True])
async def test_version_update_refuses_clearing_a_hidden_description(confirm) -> None:
    api = _RecordingVersionApi()
    service = _service(api, settings=_hiding_version("description"))

    with pytest.raises(InvalidInputError, match="'description' is hidden"):
        await service.update(version_id=8, description="", confirm=confirm)

    assert api.form_calls == []
    assert api.commit_calls == []
