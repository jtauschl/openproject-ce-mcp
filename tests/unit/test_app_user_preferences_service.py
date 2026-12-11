"""No write-allowlist-denial test exists here: unlike every project-scoped
domain, User Preferences has no project link and no allowlist concept at all
(self-scoped to the token owner) -- there is nothing for an allowlist to
check. This absence is deliberate, not an oversight."""

from __future__ import annotations

import dataclasses

import pytest
from _client_test_helpers import make_settings

from openproject_ce_mcp.app.errors import InvalidInputError, PermissionDeniedError
from openproject_ce_mcp.app.ports.user_preferences_api import UserPreferencesRecord
from openproject_ce_mcp.app.services.user_preferences_service import UserPreferencesService
from openproject_ce_mcp.models import UserPreferences


def _preferences(**overrides: object) -> UserPreferences:
    defaults: dict[str, object] = {
        "time_zone": "Europe/Berlin",
        "comment_sort_descending": True,
        "warn_on_leaving_unsaved": False,
        "auto_hide_popups": True,
    }
    defaults.update(overrides)
    return UserPreferences(**defaults)  # type: ignore[arg-type]


def _settings(**overrides: object) -> object:
    defaults: dict[str, object] = {"enable_personal_read": True, "enable_personal_write": True}
    defaults.update(overrides)
    return dataclasses.replace(make_settings(), **defaults)


class _FakeUserPreferencesApi:
    def __init__(self, *, record: UserPreferencesRecord | None = None) -> None:
        self._record = record or UserPreferencesRecord(detail=_preferences())
        self.get_calls = 0
        self.commit_update_calls: list[dict] = []

    async def get(self) -> UserPreferencesRecord:
        self.get_calls += 1
        return self._record

    async def commit_update(self, payload: dict) -> UserPreferences:
        self.commit_update_calls.append(payload)
        return _preferences(time_zone=payload.get("timeZone", self._record.detail.time_zone))


def _service(api: _FakeUserPreferencesApi | None = None, *, settings=None) -> UserPreferencesService:
    return UserPreferencesService(api=api or _FakeUserPreferencesApi(), settings=settings or _settings())


@pytest.mark.asyncio
async def test_get_returns_stamped_preferences() -> None:
    api = _FakeUserPreferencesApi()
    service = _service(api)

    result = await service.get()

    assert result.time_zone == "Europe/Berlin"
    assert api.get_calls == 1


@pytest.mark.asyncio
async def test_get_checks_read_enabled_before_any_api_call() -> None:
    settings = _settings(enable_personal_read=False)
    api = _FakeUserPreferencesApi()
    service = _service(api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.get()

    assert api.get_calls == 0


@pytest.mark.asyncio
async def test_get_applies_hidden_field_masking() -> None:
    settings = _settings(hidden_fields={"user_preferences": ("time_zone",)})
    api = _FakeUserPreferencesApi()
    service = _service(api, settings=settings)

    result = await service.get()

    assert getattr(result, "_hidden_keys", frozenset()) == {"time_zone"}


@pytest.mark.asyncio
async def test_time_zone_hidden_by_user_preferences_scope_not_user_or_personal_scope() -> None:
    """Regression test for the entity="user_preferences" vs a same-named
    neighbor mixup. Two different namespaces are at play here: "personal" is
    the access-scope string (read/write gating), "user_preferences" is the
    masking-entity string (hidden_fields) -- a copy-paste bug could easily
    conflate them, or reuse "user"'s entity string since both domains touch
    user-owned data.
    """
    settings_user_hidden = _settings(hidden_fields={"user": ("time_zone",)})
    result_user_hidden = await _service(settings=settings_user_hidden).get()
    assert getattr(result_user_hidden, "_hidden_keys", frozenset()) == frozenset()

    settings_personal_hidden = _settings(hidden_fields={"personal": ("time_zone",)})
    result_personal_hidden = await _service(settings=settings_personal_hidden).get()
    assert getattr(result_personal_hidden, "_hidden_keys", frozenset()) == frozenset()

    settings_correctly_hidden = _settings(hidden_fields={"user_preferences": ("time_zone",)})
    result_correctly_hidden = await _service(settings=settings_correctly_hidden).get()
    assert getattr(result_correctly_hidden, "_hidden_keys", frozenset()) == {"time_zone"}


@pytest.mark.asyncio
async def test_update_returns_preview_without_committing_when_not_confirmed() -> None:
    api = _FakeUserPreferencesApi()
    service = _service(api)

    result = await service.update(time_zone="UTC", confirm=False)

    assert result.state == "preview"
    assert result.result is None
    assert result.payload == {"timeZone": "UTC"}
    assert api.commit_update_calls == []


@pytest.mark.asyncio
async def test_update_commits_and_stamps_hidden_fields_when_confirmed() -> None:
    settings = _settings(hidden_fields={"user_preferences": ("time_zone",)})
    api = _FakeUserPreferencesApi()
    service = _service(api, settings=settings)

    result = await service.update(comment_sort_descending=True, confirm=True)

    assert result.state == "confirmed"
    assert api.commit_update_calls == [{"commentSortDescending": True}]
    assert result.result is not None
    assert getattr(result.result, "_hidden_keys", frozenset()) == {"time_zone"}


@pytest.mark.asyncio
async def test_update_checks_write_enabled_even_on_preview_not_only_on_commit() -> None:
    """UserPreferencesService.update()'s gate placement: the write-scope
    check sits at the TOP of update(), before the confirm branch -- so even
    a preview call (confirm=False) is denied without personal-write, unlike
    DocumentService's ordering (gate only inside the confirmed branch). This
    must not be silently normalized to the Document-style ordering.
    """
    settings = _settings(enable_personal_write=False)
    api = _FakeUserPreferencesApi()
    service = _service(api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.update(time_zone="UTC", confirm=False)

    assert api.commit_update_calls == []


@pytest.mark.asyncio
async def test_update_checks_write_enabled_on_commit() -> None:
    settings = _settings(enable_personal_write=False)
    api = _FakeUserPreferencesApi()
    service = _service(api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.update(time_zone="UTC", confirm=True)

    assert api.commit_update_calls == []


@pytest.mark.asyncio
async def test_update_rejects_when_hidden_field_is_being_written() -> None:
    settings = _settings(hidden_fields={"user_preferences": ("time_zone",)})
    api = _FakeUserPreferencesApi()
    service = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden by"):
        await service.update(time_zone="UTC", confirm=True)

    assert api.commit_update_calls == []


@pytest.mark.asyncio
async def test_update_does_not_perform_a_prerequisite_get() -> None:
    """Verbatim port of client.py's original: update_my_preferences PATCHes
    directly with no fetch-current-resource step first, unlike
    DocumentService.update() which must GET to obtain project_link. There is
    no project link to derive here at all.
    """
    api = _FakeUserPreferencesApi()
    service = _service(api)

    await service.update(time_zone="UTC", confirm=True)

    assert api.get_calls == 0


@pytest.mark.asyncio
async def test_update_sends_only_the_four_preference_keys() -> None:
    # update_my_preferences is annotated idempotent because a repeat changes
    # nothing; a notificationSettings key would upsert notification settings on
    # every call and force reclassifying it.
    api = _FakeUserPreferencesApi()

    await _service(api).update(
        time_zone="Europe/Berlin",
        comment_sort_descending=True,
        warn_on_leaving_unsaved=False,
        auto_hide_popups=True,
        confirm=True,
    )

    assert [set(payload) for payload in api.commit_update_calls] == [
        {"timeZone", "commentSortDescending", "warnOnLeavingUnsaved", "autoHidePopups"}
    ]


# ----------------------------------------------------------------------
# Write keys: a hidden owner refuses a key after the capability gate and before anything is sent
# ----------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("parameter", "value"),
    [
        ("time_zone", "Europe/Berlin"),
        ("comment_sort_descending", True),
        ("warn_on_leaving_unsaved", True),
        ("auto_hide_popups", True),
    ],
)
@pytest.mark.parametrize("confirm", [False, True])
async def test_a_preference_write_refuses_a_hidden_owner_before_the_commit(parameter, value, confirm) -> None:
    api = _FakeUserPreferencesApi()
    settings = _settings(hidden_fields={"user_preferences": (parameter,)})
    service = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match=f"'{parameter}' is hidden"):
        await service.update(**{parameter: value}, confirm=confirm)

    assert api.commit_update_calls == []


@pytest.mark.asyncio
async def test_a_preference_write_with_personal_write_off_is_a_permission_error_before_the_hide() -> None:
    settings = _settings(enable_personal_write=False, hidden_fields={"user_preferences": ("time_zone",)})
    service = _service(settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.update(time_zone="Europe/Berlin", confirm=False)


@pytest.mark.asyncio
async def test_an_unrelated_hide_does_not_refuse_a_preference_write() -> None:
    api = _FakeUserPreferencesApi()
    service = _service(api, settings=_settings(hidden_fields={"user_preferences": ("auto_hide_popups",)}))

    await service.update(time_zone="Europe/Berlin", confirm=True)

    assert api.commit_update_calls == [{"timeZone": "Europe/Berlin"}]
