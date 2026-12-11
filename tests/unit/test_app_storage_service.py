from __future__ import annotations

import dataclasses

import pytest
from _client_test_helpers import make_settings

from openproject_ce_mcp.app.errors import InvalidInputError, PermissionDeniedError
from openproject_ce_mcp.app.ports.storage_api import StorageRecord
from openproject_ce_mcp.app.services.storage_service import StorageService
from openproject_ce_mcp.models import StorageDetail, StorageSummary
from openproject_ce_mcp.presentation import _to_payload


def _summary(
    storage_id: int = 3,
    *,
    name: str = "Seed Nextcloud Storage",
    provider_type: str = "Nextcloud",
    host: str | None = "http://nextcloud.example.com/",
    configured: bool = False,
    has_application_password: bool | None = False,
    forbidden_file_name_characters: str | None = '<>:"\\/|?*',
    tenant_id: str | None = None,
    drive_id: str | None = None,
) -> StorageSummary:
    return StorageSummary(
        id=storage_id,
        name=name,
        provider_type=provider_type,
        host=host,
        configured=configured,
        created_at="2026-01-01T00:00:00Z",
        updated_at="2026-06-01T00:00:00Z",
        has_application_password=has_application_password,
        forbidden_file_name_characters=forbidden_file_name_characters,
        tenant_id=tenant_id,
        drive_id=drive_id,
    )


def _detail(
    storage_id: int = 3, *, authorization_state: str | None = "not_connected", **kwargs: object
) -> StorageDetail:
    summary = _summary(storage_id, **kwargs)  # type: ignore[arg-type]
    return StorageDetail(
        id=summary.id,
        name=summary.name,
        provider_type=summary.provider_type,
        host=summary.host,
        configured=summary.configured,
        authorization_state=authorization_state,
        authentication_method="two_way_oauth2" if summary.provider_type == "Nextcloud" else None,
        created_at=summary.created_at,
        updated_at=summary.updated_at,
        has_application_password=summary.has_application_password,
        forbidden_file_name_characters=summary.forbidden_file_name_characters,
        tenant_id=summary.tenant_id,
        drive_id=summary.drive_id,
    )


def _record(**kwargs: object) -> StorageRecord:
    detail = _detail(**kwargs)  # type: ignore[arg-type]
    return StorageRecord(summary=_summary(**kwargs), to_detail=lambda: detail)  # type: ignore[arg-type]


class _FakeStorageApi:
    def __init__(self, records: list[StorageRecord] | None = None) -> None:
        self._records = {r.summary.id: r for r in (records or [_record()])}
        self.list_all_calls: list[tuple[int, int]] = []
        self.get_calls: list[int] = []
        self.commit_create_calls: list[dict] = []
        self.commit_update_calls: list[tuple[int, dict]] = []
        self.commit_delete_calls: list[int] = []
        self.create_result: StorageDetail | None = None
        self.create_error: Exception | None = None

    async def list_all(self, *, offset: int, page_size: int) -> tuple[list[StorageRecord], int]:
        self.list_all_calls.append((offset, page_size))
        records = list(self._records.values())
        return records, len(records)

    async def get(self, storage_id: int) -> StorageRecord:
        self.get_calls.append(storage_id)
        record = self._records.get(storage_id)
        if record is None:
            raise AssertionError(f"no fake record for storage_id {storage_id}")
        return record

    async def commit_create(self, payload: dict) -> StorageDetail:
        self.commit_create_calls.append(payload)
        if self.create_error is not None:
            raise self.create_error
        return self.create_result or _detail(storage_id=42)

    async def commit_update(self, storage_id: int, payload: dict) -> StorageDetail:
        self.commit_update_calls.append((storage_id, payload))
        return _detail(storage_id=storage_id)

    async def commit_delete(self, storage_id: int) -> None:
        self.commit_delete_calls.append(storage_id)


def _admin_settings(**overrides: object):
    return dataclasses.replace(make_settings(), enable_admin_read=True, **overrides)


def _admin_write_settings(**overrides: object):
    return _admin_settings(enable_admin_write=True, **overrides)


def _service(api: _FakeStorageApi | None = None, *, settings=None) -> StorageService:
    return StorageService(api=api or _FakeStorageApi(), settings=settings or _admin_settings())


# --- list_storages -----------------------------------------------------------


@pytest.mark.asyncio
async def test_list_storages_returns_stamped_summaries() -> None:
    api = _FakeStorageApi()
    service = _service(api)

    result = await service.list_storages()

    assert result.count == 1
    assert result.results[0].id == 3
    assert result.results[0].provider_type == "Nextcloud"
    # Fetches everything (bounded by max_results), not effective_limit --
    # storages is an UnpaginatedCollection server-side.
    assert api.list_all_calls == [(1, make_settings().max_results)]


@pytest.mark.asyncio
async def test_list_storages_paginates_client_side() -> None:
    records = [_record(storage_id=i, name=f"Storage {i}") for i in range(1, 4)]
    api = _FakeStorageApi(records)
    service = _service(api)

    result = await service.list_storages(limit=1, offset=2)

    assert result.total == 3
    assert result.count == 1
    assert result.results[0].id == 2
    assert result.truncated is True
    assert result.next_offset == 3


@pytest.mark.asyncio
async def test_list_storages_checks_read_enabled() -> None:
    settings = dataclasses.replace(make_settings(), enable_admin_read=False)
    api = _FakeStorageApi()
    service = _service(api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.list_storages()

    assert api.list_all_calls == []


@pytest.mark.asyncio
async def test_list_storages_applies_hidden_field_masking() -> None:
    settings = _admin_settings(hidden_fields={"storage": ("host",)})
    api = _FakeStorageApi()
    service = _service(api, settings=settings)

    result = await service.list_storages()
    storage = result.results[0]

    assert storage._hidden_keys == frozenset({"host"})
    serialized = _to_payload(storage)
    assert "host" not in serialized
    assert serialized["id"] == 3


# --- get_storage: provider-polymorphic shape ----------------------------------


@pytest.mark.asyncio
async def test_get_storage_nextcloud_populates_nextcloud_only_fields() -> None:
    api = _FakeStorageApi([_record(provider_type="Nextcloud", has_application_password=True)])
    service = _service(api)

    detail = await service.get_storage(3)

    assert detail.provider_type == "Nextcloud"
    assert detail.has_application_password is True
    assert detail.forbidden_file_name_characters == '<>:"\\/|?*'
    assert detail.tenant_id is None
    assert detail.drive_id is None
    assert detail.authentication_method == "two_way_oauth2"


@pytest.mark.asyncio
async def test_get_storage_one_drive_populates_one_drive_only_fields() -> None:
    api = _FakeStorageApi(
        [
            _record(
                provider_type="OneDrive",
                host=None,
                has_application_password=None,
                forbidden_file_name_characters=None,
                tenant_id="11111111-1111-1111-1111-111111111111",
                drive_id="b!driveid1234567890",
            )
        ]
    )
    service = _service(api)

    detail = await service.get_storage(3)

    assert detail.provider_type == "OneDrive"
    assert detail.tenant_id == "11111111-1111-1111-1111-111111111111"
    assert detail.drive_id == "b!driveid1234567890"
    assert detail.has_application_password is None
    assert detail.forbidden_file_name_characters is None
    # authenticationMethod link is only rendered for Nextcloud.
    assert detail.authentication_method is None


@pytest.mark.asyncio
async def test_get_storage_checks_read_enabled() -> None:
    settings = dataclasses.replace(make_settings(), enable_admin_read=False)
    api = _FakeStorageApi()
    service = _service(api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.get_storage(3)

    assert api.get_calls == []


# --- create --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_returns_preview_without_committing() -> None:
    api = _FakeStorageApi()
    service = _service(api, settings=_admin_write_settings())

    result = await service.create(name="New Storage", provider_type="Nextcloud", host="http://nc.example.com/")

    assert result.state == "preview"
    assert result.result is None
    assert api.commit_create_calls == []


@pytest.mark.asyncio
async def test_create_commits_nextcloud_when_confirmed() -> None:
    api = _FakeStorageApi()
    service = _service(api, settings=_admin_write_settings())

    result = await service.create(
        name="New Storage",
        provider_type="Nextcloud",
        host="http://nc.example.com/",
        authentication_method="two_way_oauth2",
        confirm=True,
    )

    assert result.state == "confirmed"
    # authenticationMethod is a link (link_without_resource on
    # StorageRepresenter in the OpenProject source), never a top-level property -- its
    # setter reads ONLY _links.authenticationMethod.href (a full URN), so it
    # must be nested under _links, not sent as a bare "authentication_method"
    # key (which the real representer silently drops).
    assert api.commit_create_calls == [
        {
            "name": "New Storage",
            "_links": {
                "type": {"href": "urn:openproject-org:api:v3:storages:Nextcloud"},
                "origin": {"href": "http://nc.example.com/"},
                "authenticationMethod": {
                    "href": "urn:openproject-org:api:v3:storages:authenticationMethod:TwoWayOAuth2"
                },
            },
        }
    ]


@pytest.mark.asyncio
async def test_create_commits_one_drive_without_host() -> None:
    """OneDriveContract validates :host, absence: true -- no `origin` link
    must be sent when host is not given."""
    api = _FakeStorageApi()
    service = _service(api, settings=_admin_write_settings())

    result = await service.create(
        name="New OneDrive",
        provider_type="OneDrive",
        tenant_id="11111111-1111-1111-1111-111111111111",
        confirm=True,
    )

    assert result.state == "confirmed"
    sent = api.commit_create_calls[0]
    assert "origin" not in sent["_links"]
    # The representer parses camel-cased names; a snake_case key is dropped without an error.
    assert sent["tenantId"] == "11111111-1111-1111-1111-111111111111"
    assert "tenant_id" not in sent


@pytest.mark.asyncio
async def test_create_sends_drive_id_camel_cased_and_the_preview_keeps_the_argument_names() -> None:
    api = _FakeStorageApi()
    service = _service(api, settings=_admin_write_settings())
    arguments = {
        "name": "New SharePoint",
        "provider_type": "Sharepoint",
        "tenant_id": "11111111-1111-1111-1111-111111111111",
        "drive_id": "b!driveid1234567890",
    }

    preview = await service.create(**arguments, confirm=False)
    confirmed = await service.create(**arguments, confirm=True)

    sent = api.commit_create_calls[0]
    assert sent["driveId"] == "b!driveid1234567890"
    assert "drive_id" not in sent
    assert preview.payload["tenant_id"] == "11111111-1111-1111-1111-111111111111"
    assert preview.payload["drive_id"] == "b!driveid1234567890"
    assert confirmed.payload == preview.payload


@pytest.mark.asyncio
async def test_create_rejects_unknown_provider_type_before_any_api_call() -> None:
    api = _FakeStorageApi()
    service = _service(api, settings=_admin_write_settings())

    with pytest.raises(InvalidInputError, match="provider_type"):
        await service.create(name="X", provider_type="Dropbox", confirm=True)

    assert api.commit_create_calls == []


@pytest.mark.asyncio
async def test_create_rejects_unknown_authentication_method_before_any_api_call() -> None:
    api = _FakeStorageApi()
    service = _service(api, settings=_admin_write_settings())

    with pytest.raises(InvalidInputError, match="authentication_method"):
        await service.create(name="X", provider_type="Nextcloud", authentication_method="password", confirm=True)

    assert api.commit_create_calls == []


@pytest.mark.asyncio
async def test_create_propagates_enterprise_gate_rejection_untouched() -> None:
    """Simulates the 422 Enterprise-gate rejection this MCP relies on
    raise_for_status to translate into a clean InvalidInputError -- this test
    proves the Service does not swallow/rewrap that error."""
    api = _FakeStorageApi()
    api.create_error = InvalidInputError("The request can not be handled due to invalid or missing Enterprise token.")
    service = _service(api, settings=_admin_write_settings())

    with pytest.raises(InvalidInputError, match="Enterprise token"):
        await service.create(
            name="New OneDrive",
            provider_type="OneDrive",
            tenant_id="11111111-1111-1111-1111-111111111111",
            confirm=True,
        )


@pytest.mark.asyncio
async def test_create_confirm_denied_without_admin_write_enabled() -> None:
    api = _FakeStorageApi()
    service = _service(api)  # admin_write defaults False

    with pytest.raises(PermissionDeniedError):
        await service.create(name="X", provider_type="Nextcloud", host="http://nc.example.com/", confirm=True)

    assert api.commit_create_calls == []


@pytest.mark.asyncio
async def test_create_preview_also_denied_without_admin_write_enabled() -> None:
    api = _FakeStorageApi()
    service = _service(api)

    with pytest.raises(PermissionDeniedError):
        await service.create(name="X", provider_type="Nextcloud", host="http://nc.example.com/", confirm=False)

    assert api.commit_create_calls == []


@pytest.mark.asyncio
async def test_create_denies_with_capability_disabled_even_for_invalid_provider_type() -> None:
    """Regression: the write-enabled check must fire before provider_type
    validation, or a caller with admin write disabled gets
    [VALIDATION_FAILED] instead of [CAPABILITY_DISABLED] for an invalid
    provider_type -- the wrong classification, and a real information
    leak about internal validation rules to a caller who isn't even
    authorized to attempt the write in the first place. Must hold at
    confirm=False too, not just confirm=True."""
    api = _FakeStorageApi()
    service = _service(api)  # admin_write defaults False

    with pytest.raises(PermissionDeniedError):
        await service.create(name="X", provider_type="NotAProvider", confirm=False)
    with pytest.raises(PermissionDeniedError):
        await service.create(name="X", provider_type="NotAProvider", confirm=True)

    assert api.commit_create_calls == []


@pytest.mark.asyncio
async def test_create_rejects_when_name_field_is_hidden() -> None:
    settings = dataclasses.replace(_admin_write_settings(), hidden_fields={"storage": ("name",)})
    api = _FakeStorageApi()
    service = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden by"):
        await service.create(name="X", provider_type="Nextcloud", host="http://nc.example.com/", confirm=True)

    assert api.commit_create_calls == []


# --- update ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_update_commits_when_confirmed() -> None:
    api = _FakeStorageApi()
    service = _service(api, settings=_admin_write_settings())

    result = await service.update(storage_id=3, name="Renamed", confirm=True)

    assert result.state == "confirmed"
    assert result.storage_id == 3
    assert api.commit_update_calls == [(3, {"name": "Renamed"})]
    # The confirmed branch never references the fetched detail (its result
    # comes from commit_update), so no prior GET should happen -- only the
    # preview branch (test_update_preview_shows_current_state) needs one.
    assert api.get_calls == []


@pytest.mark.asyncio
async def test_update_preview_shows_current_state() -> None:
    api = _FakeStorageApi()
    service = _service(api, settings=_admin_write_settings())

    result = await service.update(storage_id=3, name="Renamed", confirm=False)

    assert result.state == "preview"
    assert api.get_calls == [3]
    assert api.commit_update_calls == []
    assert result.result is not None
    assert result.result.id == 3


@pytest.mark.asyncio
async def test_update_confirm_denied_without_admin_write_enabled() -> None:
    api = _FakeStorageApi()
    service = _service(api)

    with pytest.raises(PermissionDeniedError):
        await service.update(storage_id=3, name="Renamed", confirm=True)

    assert api.commit_update_calls == []


@pytest.mark.asyncio
async def test_update_preview_also_denied_without_admin_write_enabled() -> None:
    # Same unconditional-check tradeoff as create(): even a pure preview
    # (confirm=False) is rejected before the current-state GET runs.
    api = _FakeStorageApi()
    service = _service(api)

    with pytest.raises(PermissionDeniedError):
        await service.update(storage_id=3, name="Renamed", confirm=False)

    assert api.get_calls == []
    assert api.commit_update_calls == []


@pytest.mark.asyncio
async def test_update_denies_admin_write_before_checking_a_hidden_field() -> None:
    """Regression: update() checked
    hidden_fields.ensure_field_writable BEFORE access.ensure_write_enabled,
    the opposite order from create() (which has this pre-check as its first
    line). A caller without ADMIN_WRITE enabled AND with "name"/"host"
    hidden got InvalidInputError ([VALIDATION_FAILED]) instead of the
    correct PermissionDeniedError ([CAPABILITY_DISABLED]) -- the same bug
    class already fixed in GroupService.create() (5a064bd). Neither
    existing denial test above covers this exact combination on its own:
    test_update_confirm_denied_without_admin_write_enabled has no hidden
    field, test_update_rejects_when_host_field_is_hidden has admin_write
    enabled."""
    settings = dataclasses.replace(make_settings(), hidden_fields={"storage": ("name",)})  # admin_write defaults False
    api = _FakeStorageApi()
    service = _service(api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.update(storage_id=3, name="Renamed", confirm=True)

    assert api.commit_update_calls == []


@pytest.mark.asyncio
async def test_update_rejects_when_host_field_is_hidden() -> None:
    settings = dataclasses.replace(_admin_write_settings(), hidden_fields={"storage": ("host",)})
    api = _FakeStorageApi()
    service = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden by"):
        await service.update(storage_id=3, host="http://other.example.com/", confirm=True)

    assert api.commit_update_calls == []


# --- delete ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_delete_denies_without_admin_write_and_never_calls_commit() -> None:
    api = _FakeStorageApi()
    service = _service(api)  # admin_write defaults False

    with pytest.raises(PermissionDeniedError):
        await service.delete(3, confirm=True)

    assert api.commit_delete_calls == []


@pytest.mark.asyncio
async def test_delete_preview_also_denied_without_admin_write_enabled() -> None:
    # Same unconditional-check tradeoff as create()/update(): even a pure
    # preview (confirm=False) is rejected before the current-state GET runs.
    api = _FakeStorageApi()
    service = _service(api)

    with pytest.raises(PermissionDeniedError):
        await service.delete(3, confirm=False)

    assert api.get_calls == []
    assert api.commit_delete_calls == []


@pytest.mark.asyncio
async def test_delete_preview_shows_current_state_and_does_not_commit() -> None:
    api = _FakeStorageApi()
    service = _service(api, settings=_admin_write_settings())

    result = await service.delete(3, confirm=False)

    assert result.state == "preview"
    assert api.get_calls == [3]
    assert result.result is not None
    assert result.result.id == 3
    assert api.commit_delete_calls == []


@pytest.mark.asyncio
async def test_delete_commits_when_confirmed_with_no_result() -> None:
    api = _FakeStorageApi()
    service = _service(api, settings=_admin_write_settings())

    result = await service.delete(3, confirm=True)

    assert result.state == "confirmed"
    assert result.storage_id == 3
    assert result.result is None
    assert api.commit_delete_calls == [3]
    # The confirmed branch never needs the current detail (commit_delete
    # only needs the id) -- only the preview branch fetches it.
    assert api.get_calls == []


# ----------------------------------------------------------------------
# Write keys: a hidden owner refuses a key after the capability gate and before the value is validated
# ----------------------------------------------------------------------

_BASE_STORAGE = {"name": "Files", "provider_type": "Nextcloud"}

# (parameter, value, field whose hide owns the key)
_STORAGE_KEYS: list[tuple[str, object, str]] = [
    ("name", "Archive", "name"),
    ("provider_type", "OneDrive", "provider_type"),
    ("host", "https://files.example.com/", "host"),
    ("authentication_method", "two_way_oauth2", "authentication_method"),
    ("tenant_id", "tenant", "tenant_id"),
    ("drive_id", "drive", "drive_id"),
]


def _hiding_storage(field: str):
    return dataclasses.replace(_admin_write_settings(), hidden_fields={"storage": (field,)})


@pytest.mark.asyncio
@pytest.mark.parametrize(("parameter", "value", "field"), _STORAGE_KEYS)
@pytest.mark.parametrize("confirm", [False, True])
async def test_storage_create_refuses_a_hidden_owner_before_anything_is_sent(parameter, value, field, confirm) -> None:
    api = _FakeStorageApi()
    service = _service(api, settings=_hiding_storage(field))

    with pytest.raises(InvalidInputError, match=f"'{parameter}' is hidden"):
        await service.create(**{**_BASE_STORAGE, parameter: value}, confirm=confirm)

    assert api.commit_create_calls == []


@pytest.mark.asyncio
async def test_a_hidden_provider_type_refuses_before_the_value_is_validated() -> None:
    service = _service(settings=_hiding_storage("provider_type"))

    with pytest.raises(InvalidInputError, match="'provider_type' is hidden"):
        await service.create(name="Files", provider_type="not-a-provider", confirm=False)


@pytest.mark.asyncio
async def test_a_hidden_authentication_method_refuses_before_the_value_is_validated() -> None:
    service = _service(settings=_hiding_storage("authentication_method"))

    with pytest.raises(InvalidInputError, match="'authentication_method' is hidden"):
        await service.create(
            name="Files", provider_type="Nextcloud", authentication_method="not-a-method", confirm=False
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(("parameter", "value", "field"), [row for row in _STORAGE_KEYS if row[0] in {"name", "host"}])
async def test_storage_update_refuses_a_hidden_owner_before_anything_is_read_or_sent(parameter, value, field) -> None:
    api = _FakeStorageApi()
    service = _service(api, settings=_hiding_storage(field))

    with pytest.raises(InvalidInputError, match=f"'{parameter}' is hidden"):
        await service.update(storage_id=7, **{parameter: value}, confirm=False)

    assert api.get_calls == []
    assert api.commit_update_calls == []


@pytest.mark.asyncio
async def test_a_storage_write_with_admin_write_off_is_a_permission_error_before_the_hide() -> None:
    settings = dataclasses.replace(_admin_settings(), hidden_fields={"storage": ("name",)})
    service = _service(settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.create(**_BASE_STORAGE, confirm=False)
    with pytest.raises(PermissionDeniedError):
        await service.update(storage_id=7, name="Archive", confirm=False)


@pytest.mark.asyncio
async def test_an_unrelated_hide_does_not_refuse_a_storage_update() -> None:
    api = _FakeStorageApi()
    service = _service(api, settings=_hiding_storage("host"))

    await service.update(storage_id=7, name="Archive", confirm=True)

    assert api.commit_update_calls == [(7, {"name": "Archive"})]
