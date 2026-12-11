from __future__ import annotations

import dataclasses

import pytest
from _client_test_helpers import make_settings

from openproject_ce_mcp.app.errors import InvalidInputError, NotFoundError, PermissionDeniedError
from openproject_ce_mcp.app.form_result import ValidationFailure
from openproject_ce_mcp.app.ports.user_api import UserFormResult, UserRecord
from openproject_ce_mcp.app.services.user_service import UserService
from openproject_ce_mcp.models import UserDetail, UserSummary
from openproject_ce_mcp.presentation import _to_payload

BASE_URL = "https://op.example.com"


def _summary(user_id: int = 5, *, login: str = "ada", name: str = "Ada Lovelace") -> UserSummary:
    return UserSummary(
        id=user_id,
        name=name,
        login=login,
        email=f"{login}@example.com",
        status="active",
        admin=False,
        locked=False,
        avatar_url=None,
        created_at="2026-01-01T00:00:00Z",
        updated_at="2026-06-01T00:00:00Z",
        firstname="Ada",
        lastname="Lovelace",
    )


def _detail(user_id: int = 5, **kwargs: object) -> UserDetail:
    summary = _summary(user_id, **kwargs)  # type: ignore[arg-type]
    return UserDetail(
        id=summary.id,
        name=summary.name,
        login=summary.login,
        email=summary.email,
        status=summary.status,
        admin=summary.admin,
        locked=summary.locked,
        avatar_url=summary.avatar_url,
        created_at=summary.created_at,
        updated_at=summary.updated_at,
        language="en",
        identity_url=None,
        auth_source=None,
        firstname=summary.firstname,
        lastname=summary.lastname,
    )


def _record(**kwargs: object) -> UserRecord:
    detail = _detail(**kwargs)  # type: ignore[arg-type]
    return UserRecord(summary=_summary(**kwargs), to_detail=lambda: detail)  # type: ignore[arg-type]


class _FakeUserApi:
    def __init__(self, records: list[UserRecord] | None = None) -> None:
        self._records = {r.summary.id: r for r in (records or [_record()])}
        self.list_users_calls: list[tuple[int, int]] = []
        self.get_user_calls: list[str] = []
        self.create_form_calls: list[dict] = []
        self.update_form_calls: list[tuple[int, dict]] = []
        self.commit_create_calls: list[dict] = []
        self.commit_update_calls: list[tuple[int, dict]] = []
        self.commit_delete_calls: list[int] = []
        self.commit_lock_calls: list[int] = []
        self.commit_unlock_calls: list[int] = []
        self.validation_errors: dict[str, ValidationFailure] = {}

    async def list_users(self, *, offset: int, page_size: int) -> tuple[list[UserRecord], int]:
        self.list_users_calls.append((offset, page_size))
        # A single-page fake is sufficient for most of these Service-level
        # tests -- scan_records_and_paginate's own multi-page scanning
        # behavior is covered by test_app_pagination.py and _PagedFakeUserApi
        # below.
        if offset > 1:
            return [], len(self._records)
        records = list(self._records.values())
        return records, len(records)

    async def get_user(self, user_ref: str) -> UserRecord:
        self.get_user_calls.append(user_ref)
        for record in self._records.values():
            if str(record.summary.id) == user_ref or record.summary.login == user_ref:
                return record
        raise AssertionError(f"no fake record for user_ref {user_ref}")

    async def create_form(self, payload: dict) -> UserFormResult:
        self.create_form_calls.append(payload)
        # Real OpenProject never echoes `password` back in the form response
        # (a security precaution) -- mirroring that here is what makes
        # test_create_restores_password_into_the_commit_payload below able to
        # actually catch a regression of the commit_payload_override fix; a
        # fake that echoed password back verbatim would pass even if
        # UserService.create() went back to committing form.payload as-is.
        echoed = {k: v for k, v in payload.items() if k != "password"}
        return UserFormResult(payload=echoed, validation_errors=self.validation_errors)

    async def update_form(self, user_id: int, payload: dict) -> UserFormResult:
        self.update_form_calls.append((user_id, payload))
        return UserFormResult(payload=payload, validation_errors=self.validation_errors)

    async def commit_create(self, payload: dict) -> UserDetail:
        self.commit_create_calls.append(payload)
        return _detail(user_id=42)

    async def commit_update(self, user_id: int, payload: dict) -> UserDetail:
        self.commit_update_calls.append((user_id, payload))
        return _detail(user_id=user_id)

    async def commit_delete(self, user_id: int) -> None:
        self.commit_delete_calls.append(user_id)

    async def commit_lock(self, user_id: int) -> UserDetail:
        self.commit_lock_calls.append(user_id)
        return _detail(user_id=user_id)

    async def commit_unlock(self, user_id: int) -> UserDetail:
        self.commit_unlock_calls.append(user_id)
        return _detail(user_id=user_id)


def _admin_settings(**overrides: object):
    # admin read/write both default False (config.py) -- unlike most other
    # scopes, so every positive-path test needs enable_admin_read=True
    # explicitly, not just make_settings()'s permissive project scope.
    return dataclasses.replace(make_settings(), enable_admin_read=True, **overrides)


def _service(api: _FakeUserApi | None = None, *, settings=None) -> UserService:
    return UserService(api=api or _FakeUserApi(), settings=settings or _admin_settings())


def _admin_write_settings(**overrides: object):
    return _admin_settings(enable_admin_write=True, **overrides)


# --- list_users --------------------------------------------------------------


@pytest.mark.asyncio
async def test_list_users_returns_stamped_summaries() -> None:
    api = _FakeUserApi()
    service = _service(api)

    result = await service.list_users()

    assert result.count == 1
    assert result.results[0].id == 5
    assert result.results[0].login == "ada"
    assert api.list_users_calls == [(1, make_settings().default_page_size)]


@pytest.mark.asyncio
async def test_list_users_checks_read_enabled() -> None:
    settings = dataclasses.replace(make_settings(), enable_admin_read=False)
    api = _FakeUserApi()
    service = _service(api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.list_users()

    assert api.list_users_calls == []


@pytest.mark.asyncio
async def test_list_users_applies_hidden_field_masking() -> None:
    settings = _admin_settings(hidden_fields={"user": ("email",)})
    api = _FakeUserApi()
    service = _service(api, settings=settings)

    result = await service.list_users()
    user = result.results[0]

    assert user._hidden_keys == frozenset({"email"})
    serialized = _to_payload(user)
    assert "email" not in serialized
    assert serialized["id"] == 5


@pytest.mark.asyncio
@pytest.mark.parametrize("hidden", ["status", "locked"])
async def test_hiding_either_lock_state_name_hides_both(hidden: str) -> None:
    # `locked` is derived from `status`: hiding one name must not leak it back under the other.
    service = _service(_FakeUserApi(), settings=_admin_settings(hidden_fields={"user": (hidden,)}))

    listed = (await service.list_users()).results[0]
    detail = await service.get_user("5")

    for user in (listed, detail):
        assert user._hidden_keys == frozenset({"status", "locked"})
        serialized = _to_payload(user)
        assert "status" not in serialized
        assert "locked" not in serialized
        assert serialized["id"] == 5


@pytest.mark.asyncio
@pytest.mark.parametrize("hidden", ["status", "locked"])
async def test_a_write_result_hides_both_lock_state_names(hidden: str) -> None:
    settings = dataclasses.replace(_admin_write_settings(), hidden_fields={"user": (hidden,)})
    service = _service(_FakeUserApi(), settings=settings)

    result = await service.delete(5, confirm=False)

    assert result.result._hidden_keys == frozenset({"status", "locked"})


@pytest.mark.asyncio
async def test_list_users_hidden_by_user_scope_not_group_or_user_preferences_scope() -> None:
    """Regression test for the entity="user" vs a same-named neighbor
    hide-field bug class, a pattern that has recurred across
    Role/Document/News/Actions & Capabilities. "group" and
    "user_preferences" are the two most plausible same-named-neighbor mixups
    for "user" -- both touch user-owned data, and "user_preferences" is a
    similarly-named entity string.
    """
    settings_group_hidden = _admin_settings(hidden_fields={"group": ("login",)})
    result_group_hidden = await _service(settings=settings_group_hidden).list_users()
    assert getattr(result_group_hidden.results[0], "_hidden_keys", frozenset()) == frozenset()

    settings_user_preferences_hidden = _admin_settings(hidden_fields={"user_preferences": ("login",)})
    result_user_preferences_hidden = await _service(settings=settings_user_preferences_hidden).list_users()
    assert getattr(result_user_preferences_hidden.results[0], "_hidden_keys", frozenset()) == frozenset()

    settings_user_hidden = _admin_settings(hidden_fields={"user": ("login",)})
    result_user_hidden = await _service(settings=settings_user_hidden).list_users()
    assert getattr(result_user_hidden.results[0], "_hidden_keys", frozenset()) == {"login"}


@pytest.mark.asyncio
async def test_list_users_search_overfetches_and_filters_then_paginates() -> None:
    records = [
        _record(user_id=1, login="alice", name="Alice"),
        _record(user_id=2, login="bob", name="Bob"),
        _record(user_id=3, login="alison", name="Alison"),
    ]
    api = _FakeUserApi(records)
    service = _service(api)

    result = await service.list_users(search="ali", limit=1, offset=2)

    # 2 survivors match "ali" (alice, alison); page 2 with limit=1 is the 2nd survivor.
    # total is a lower bound (len(results) on this page), not an exact count
    # of the full search-filtered collection -- this reflects a deliberate
    # total-contract change.
    assert result.total == 1
    assert result.count == 1
    assert result.results[0].login == "alison"
    assert api.list_users_calls == [(1, make_settings().max_page_size)]


@pytest.mark.asyncio
async def test_list_users_search_matches_login_and_email_case_insensitively() -> None:
    records = [_record(user_id=1, login="ADA", name="Someone Else")]
    api = _FakeUserApi(records)
    service = _service(api)

    result = await service.list_users(search="ada")

    assert result.count == 1


class _PagedFakeUserApi:
    """Unlike _FakeUserApi (single-page, offset-blind), this simulates a
    real multi-page server for exact-limit/truncation regression tests."""

    def __init__(self, pages: dict[int, list[UserRecord]]) -> None:
        self._pages = pages
        self.offsets_requested: list[int] = []

    async def list_users(self, *, offset: int, page_size: int) -> tuple[list[UserRecord], int]:
        self.offsets_requested.append(offset)
        records = self._pages.get(offset, [])
        return records, len(records)

    async def get_user(self, user_ref: str) -> UserRecord:
        raise NotImplementedError

    async def create_form(self, payload: dict) -> UserFormResult:
        raise NotImplementedError

    async def update_form(self, user_id: int, payload: dict) -> UserFormResult:
        raise NotImplementedError

    async def commit_create(self, payload: dict) -> UserDetail:
        raise NotImplementedError

    async def commit_update(self, user_id: int, payload: dict) -> UserDetail:
        raise NotImplementedError

    async def commit_delete(self, user_id: int) -> None:
        raise NotImplementedError

    async def commit_lock(self, user_id: int) -> UserDetail:
        raise NotImplementedError

    async def commit_unlock(self, user_id: int) -> UserDetail:
        raise NotImplementedError


@pytest.mark.asyncio
async def test_list_users_search_not_truncated_when_exactly_limit_matches_exist() -> None:
    """Regression: a naive scan implementation can set
    truncated=True as soon as `limit` matches are collected, without
    checking whether a matching user actually exists beyond that window."""
    api = _PagedFakeUserApi({1: [_record(user_id=1, login="alice")]})
    service = _service(api)

    result = await service.list_users(search="ali", limit=1)

    assert api.offsets_requested == [1], f"expected only one (short) page, got {api.offsets_requested}"
    assert [u.id for u in result.results] == [1]
    assert result.truncated is False
    assert result.next_offset is None


# --- get_user ------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_user_returns_stamped_detail() -> None:
    api = _FakeUserApi()
    service = _service(api)

    detail = await service.get_user("5")

    assert detail.id == 5
    assert detail.login == "ada"
    assert api.get_user_calls == ["5"]


@pytest.mark.asyncio
async def test_get_user_checks_read_enabled() -> None:
    settings = dataclasses.replace(make_settings(), enable_admin_read=False)
    api = _FakeUserApi()
    service = _service(api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.get_user("5")

    assert api.get_user_calls == []


# --- create ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_returns_preview_without_committing() -> None:
    api = _FakeUserApi()
    service = _service(api)

    result = await service.create(login="ada", email="ada@example.com", firstname="Ada", lastname="Lovelace")

    assert result.state == "preview"
    assert result.result is None
    assert api.commit_create_calls == []


@pytest.mark.asyncio
async def test_create_rejects_when_validation_errors_present() -> None:
    api = _FakeUserApi()
    api.validation_errors = {"email": ValidationFailure("is invalid")}
    service = _service(api)

    result = await service.create(login="ada", email="bad", firstname="Ada", lastname="Lovelace")

    assert result.ready is False
    assert result.validation_errors == {"email": ValidationFailure("is invalid")}
    assert api.commit_create_calls == []


@pytest.mark.asyncio
async def test_create_commits_when_confirmed_and_admin_write_enabled() -> None:
    api = _FakeUserApi()
    service = _service(api, settings=_admin_write_settings())

    result = await service.create(
        login="ada", email="ada@example.com", firstname="Ada", lastname="Lovelace", confirm=True
    )

    assert result.state == "confirmed"
    assert result.user_id == 42
    assert api.commit_create_calls == [
        {
            "login": "ada",
            "email": "ada@example.com",
            "firstName": "Ada",
            "lastName": "Lovelace",
        }
    ]


@pytest.mark.asyncio
async def test_create_restores_password_into_the_commit_payload() -> None:
    # Regression: OpenProject's users/form response never echoes `password`
    # back (see _FakeUserApi.create_form's own comment on this). An earlier
    # version of create() committed form.payload verbatim, silently dropping
    # password even though the original request (including it) had passed
    # validation -- the real write then failed server-side with "Password
    # can't be blank." despite the preview reporting ready=True. This test
    # would NOT catch that regression without create_form's fake also
    # dropping password from its echoed payload, same as the real server.
    api = _FakeUserApi()
    service = _service(api, settings=_admin_write_settings())

    result = await service.create(
        login="ada",
        email="ada@example.com",
        firstname="Ada",
        lastname="Lovelace",
        password="Aa1!secret",
        confirm=True,
    )

    assert result.state == "confirmed"
    assert api.commit_create_calls == [
        {
            "login": "ada",
            "email": "ada@example.com",
            "firstName": "Ada",
            "lastName": "Lovelace",
            "password": "Aa1!secret",
        }
    ]


@pytest.mark.asyncio
async def test_create_confirm_denied_without_admin_write_enabled() -> None:
    api = _FakeUserApi()
    service = _service(api)  # admin_write defaults False

    with pytest.raises(PermissionDeniedError):
        await service.create(login="ada", email="ada@example.com", firstname="Ada", lastname="Lovelace", confirm=True)

    assert api.commit_create_calls == []


@pytest.mark.asyncio
async def test_create_rejects_when_a_written_field_is_hidden() -> None:
    settings = dataclasses.replace(_admin_write_settings(), hidden_fields={"user": ("email",)})
    api = _FakeUserApi()
    service = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden by"):
        await service.create(login="ada", email="ada@example.com", firstname="Ada", lastname="Lovelace", confirm=True)

    assert api.create_form_calls == []
    assert api.commit_create_calls == []


@pytest.mark.asyncio
async def test_create_rejects_when_optional_language_field_is_hidden() -> None:
    settings = dataclasses.replace(_admin_write_settings(), hidden_fields={"user": ("language",)})
    api = _FakeUserApi()
    service = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden by"):
        await service.create(
            login="ada", email="ada@example.com", firstname="Ada", lastname="Lovelace", language="en", confirm=True
        )

    assert api.commit_create_calls == []


# --- update ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_update_commits_when_confirmed() -> None:
    api = _FakeUserApi()
    service = _service(api, settings=_admin_write_settings())

    result = await service.update(user_id=5, login="ada2", confirm=True)

    assert result.state == "confirmed"
    assert result.user_id == 5
    assert api.commit_update_calls == [(5, {"login": "ada2"})]


@pytest.mark.asyncio
async def test_update_confirm_denied_without_admin_write_enabled() -> None:
    api = _FakeUserApi()
    service = _service(api)

    with pytest.raises(PermissionDeniedError):
        await service.update(user_id=5, login="ada2", confirm=True)

    assert api.commit_update_calls == []


@pytest.mark.asyncio
async def test_update_rejects_when_the_only_field_being_written_is_hidden() -> None:
    settings = dataclasses.replace(_admin_write_settings(), hidden_fields={"user": ("login",)})
    api = _FakeUserApi()
    service = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden by"):
        await service.update(user_id=5, login="ada2", confirm=True)

    assert api.update_form_calls == []
    assert api.commit_update_calls == []


@pytest.mark.asyncio
async def test_update_does_not_check_fields_the_caller_did_not_set() -> None:
    # A field hidden in config but NOT part of this update call must not
    # block it -- only fields actually present in the call are checked.
    settings = dataclasses.replace(_admin_write_settings(), hidden_fields={"user": ("email",)})
    api = _FakeUserApi()
    service = _service(api, settings=settings)

    result = await service.update(user_id=5, login="ada2", confirm=True)

    assert result.state == "confirmed"
    assert api.commit_update_calls == [(5, {"login": "ada2"})]


# --- delete ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_delete_denies_target_outside_admin_write_and_never_calls_commit() -> None:
    api = _FakeUserApi()
    service = _service(api)  # admin_write defaults False

    with pytest.raises(PermissionDeniedError):
        await service.delete(5, confirm=True)

    assert api.commit_delete_calls == []


@pytest.mark.asyncio
async def test_delete_preview_shows_the_user_and_does_not_call_commit() -> None:
    api = _FakeUserApi([_record(user_id=5, login="ada", name="Ada Lovelace")])
    service = _service(api, settings=_admin_write_settings())

    result = await service.delete(5, confirm=False)

    assert result.state == "preview"
    assert result.result is not None
    assert (result.result.id, result.result.login, result.result.name) == (5, "ada", "Ada Lovelace")
    assert api.get_user_calls == ["5"]
    assert api.commit_delete_calls == []


@pytest.mark.asyncio
async def test_delete_preview_hides_configured_user_fields() -> None:
    settings = dataclasses.replace(_admin_write_settings(), hidden_fields={"user": ("email",)})
    api = _FakeUserApi([_record(user_id=5)])
    service = _service(api, settings=settings)

    result = await service.delete(5, confirm=False)

    assert result.result is not None
    assert result.result.id == 5
    assert result.result._hidden_keys == frozenset({"email"})


@pytest.mark.asyncio
async def test_delete_preview_keeps_the_caller_id_in_its_payload_when_another_field_is_hidden() -> None:
    settings = dataclasses.replace(_admin_write_settings(), hidden_fields={"user": ("email",)})
    service = _service(_FakeUserApi([_record(user_id=5)]), settings=settings)

    result = await service.delete(5, confirm=False)

    assert result.payload == {"id": 5}


class _MissingUserApi(_FakeUserApi):
    async def get_user(self, user_ref: str) -> UserRecord:
        self.get_user_calls.append(user_ref)
        raise NotFoundError(f"User {user_ref} not found.")


@pytest.mark.asyncio
async def test_delete_preview_of_an_unknown_user_is_not_found() -> None:
    api = _MissingUserApi()
    service = _service(api, settings=_admin_write_settings())

    with pytest.raises(NotFoundError):
        await service.delete(99, confirm=False)

    assert api.commit_delete_calls == []


@pytest.mark.asyncio
async def test_delete_preview_reads_nothing_without_admin_write() -> None:
    api = _FakeUserApi([_record(user_id=5)])
    service = _service(api)

    with pytest.raises(PermissionDeniedError):
        await service.delete(5, confirm=False)

    assert api.get_user_calls == []


@pytest.mark.asyncio
async def test_delete_commits_when_confirmed() -> None:
    api = _FakeUserApi()
    service = _service(api, settings=_admin_write_settings())

    result = await service.delete(5, confirm=True)

    assert result.state == "confirmed"
    assert result.user_id == 5
    assert api.commit_delete_calls == [5]
    assert result.message == (
        "User deletion accepted: OpenProject blocks the account at once and deletes the user in a background job."
    )


# --- lock/unlock ---------------------------------------------------------


@pytest.mark.asyncio
async def test_lock_denies_without_admin_write_and_never_calls_commit() -> None:
    api = _FakeUserApi()
    service = _service(api)

    with pytest.raises(PermissionDeniedError):
        await service.lock(5, confirm=True)

    assert api.commit_lock_calls == []


@pytest.mark.asyncio
async def test_lock_preview_does_not_call_commit() -> None:
    api = _FakeUserApi()
    service = _service(api, settings=_admin_write_settings())

    result = await service.lock(5, confirm=False)

    assert result.action == "lock"
    assert result.state == "preview"
    assert result.result is not None and result.result.id == 5
    assert api.get_user_calls == ["5"]
    assert api.commit_lock_calls == []


@pytest.mark.asyncio
async def test_lock_commits_when_confirmed() -> None:
    api = _FakeUserApi()
    service = _service(api, settings=_admin_write_settings())

    result = await service.lock(5, confirm=True)

    assert result.state == "confirmed"
    assert result.result is not None
    assert api.commit_lock_calls == [5]


@pytest.mark.asyncio
async def test_lock_rejects_when_locked_field_is_hidden() -> None:
    settings = dataclasses.replace(_admin_write_settings(), hidden_fields={"user": ("locked",)})
    api = _FakeUserApi()
    service = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden by"):
        await service.lock(5, confirm=True)

    assert api.commit_lock_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["lock", "unlock"])
async def test_lock_and_unlock_reject_when_status_is_hidden(action: str) -> None:
    settings = dataclasses.replace(_admin_write_settings(), hidden_fields={"user": ("status",)})
    api = _FakeUserApi()
    service = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden by"):
        await getattr(service, action)(5, confirm=True)

    assert api.commit_lock_calls == []
    assert api.commit_unlock_calls == []


@pytest.mark.asyncio
async def test_create_rejects_a_named_status_when_locked_is_hidden_because_it_writes_the_status() -> None:
    settings = dataclasses.replace(_admin_write_settings(), hidden_fields={"user": ("locked",)})
    api = _FakeUserApi()
    service = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="'status' is hidden"):
        await service.create(
            login="ada",
            email="ada@example.com",
            firstname="Ada",
            lastname="Lovelace",
            status="invited",
            confirm=True,
        )

    assert api.create_form_calls == []
    assert api.commit_create_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["status", "locked", "admin"])
async def test_create_without_status_and_admin_sends_neither_and_passes_a_hidden_owner(field: str) -> None:
    # OpenProject's own defaults (an active account, not an administrator) apply to an omitted value, so the tool
    # sends neither key and a hide of their owners does not refuse the create.
    settings = dataclasses.replace(_admin_write_settings(), hidden_fields={"user": (field,)})
    api = _FakeUserApi()
    service = _service(api, settings=settings)

    result = await service.create(
        login="ada", email="ada@example.com", firstname="Ada", lastname="Lovelace", confirm=False
    )

    assert result.ready is True
    assert api.create_form_calls == [
        {"login": "ada", "email": "ada@example.com", "firstName": "Ada", "lastName": "Lovelace"}
    ]


class _EchoingUserApi(_FakeUserApi):
    """The form answer of OpenProject: every attribute the caller may write, sent or not."""

    async def update_form(self, user_id: int, payload: dict) -> UserFormResult:
        self.update_form_calls.append((user_id, payload))
        echoed = {**payload, "login": "ada", "email": "ada@example.com", "status": "locked", "language": "en"}
        return UserFormResult(payload=echoed, validation_errors=self.validation_errors)


@pytest.mark.asyncio
@pytest.mark.parametrize("hidden", ["status", "locked"])
@pytest.mark.parametrize("rejected", [False, True])
async def test_update_leaves_out_the_status_the_form_echoes_when_status_or_locked_is_hidden(
    hidden: str, rejected: bool
) -> None:
    api = _EchoingUserApi()
    if rejected:
        api.validation_errors = {"firstName": ValidationFailure("is too long")}
    settings = dataclasses.replace(_admin_write_settings(), hidden_fields={"user": (hidden,)})

    result = await _service(api, settings=settings).update(user_id=5, firstname="Ada", confirm=False)

    shown = _to_payload(result)["payload"]
    assert "status" not in shown
    assert shown["login"] == "ada" and shown["firstName"] == "Ada"


@pytest.mark.asyncio
async def test_a_confirmed_update_still_commits_the_status_the_form_echoed() -> None:
    api = _EchoingUserApi()
    settings = dataclasses.replace(_admin_write_settings(), hidden_fields={"user": ("locked",)})

    await _service(api, settings=settings).update(user_id=5, firstname="Ada", confirm=True)

    assert api.commit_update_calls[0][1]["status"] == "locked"


@pytest.mark.asyncio
async def test_unlock_rejects_when_locked_field_is_hidden() -> None:
    settings = dataclasses.replace(_admin_write_settings(), hidden_fields={"user": ("locked",)})
    api = _FakeUserApi()
    service = _service(api, settings=settings)

    with pytest.raises(InvalidInputError, match="hidden by"):
        await service.unlock(5, confirm=True)

    assert api.commit_unlock_calls == []


@pytest.mark.asyncio
async def test_unlock_denies_without_admin_write_and_never_calls_commit() -> None:
    api = _FakeUserApi()
    service = _service(api)

    with pytest.raises(PermissionDeniedError):
        await service.unlock(5, confirm=True)

    assert api.commit_unlock_calls == []


@pytest.mark.asyncio
async def test_unlock_preview_names_the_user_and_commits_nothing() -> None:
    api = _FakeUserApi()
    service = _service(api, settings=_admin_write_settings())

    result = await service.unlock(5, confirm=False)

    assert result.state == "preview"
    assert result.result is not None and result.result.id == 5
    assert api.get_user_calls == ["5"]
    assert api.commit_unlock_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["lock", "unlock"])
async def test_a_preview_for_a_user_that_does_not_exist_is_an_error_before_confirm(action: str) -> None:
    class _Missing(_FakeUserApi):
        async def get_user(self, user_ref: str) -> UserRecord:
            raise NotFoundError("OpenProject user was not found.")

    api = _Missing()
    service = _service(api, settings=_admin_write_settings())

    with pytest.raises(NotFoundError):
        await getattr(service, action)(99, confirm=False)

    assert api.commit_lock_calls == [] and api.commit_unlock_calls == []


@pytest.mark.asyncio
async def test_a_disabled_admin_write_never_reads_the_user_for_the_preview() -> None:
    api = _FakeUserApi()
    service = _service(api)

    with pytest.raises(PermissionDeniedError):
        await service.lock(5, confirm=False)

    assert api.get_user_calls == []


@pytest.mark.asyncio
async def test_unlock_commits_when_confirmed() -> None:
    api = _FakeUserApi()
    service = _service(api, settings=_admin_write_settings())

    result = await service.unlock(5, confirm=True)

    assert result.action == "unlock"
    assert result.state == "confirmed"
    assert api.commit_unlock_calls == [5]


@pytest.mark.asyncio
async def test_a_preview_and_a_rejection_hide_the_custom_field_the_form_echoes_and_names() -> None:
    class _EchoingApi(_FakeUserApi):
        async def create_form(self, payload: dict) -> UserFormResult:
            return UserFormResult(
                payload={**payload, "customField4": "SECRET", "customField5": "visible"},
                validation_errors=self.validation_errors,
            )

    api = _EchoingApi()
    service = _service(api, settings=_admin_settings(hide_custom_fields=("customField4",)))

    preview = await service.create(login="ada", email="ada@example.com", firstname="Ada", lastname="Lovelace")
    api.validation_errors = {
        "customField4": ValidationFailure("Secret can't be blank"),
        "email": ValidationFailure("is invalid"),
    }
    rejected = await service.create(login="ada", email="bad", firstname="Ada", lastname="Lovelace")

    assert preview.payload["customField5"] == "visible" and "customField4" not in preview.payload
    assert "customField4" not in rejected.payload
    assert rejected.validation_errors["email"] == ValidationFailure("is invalid")
    assert "Secret" not in rejected.validation_errors["customField4"].message


# ----------------------------------------------------------------------
# Write keys: a hidden owner refuses a key before the form is requested
# ----------------------------------------------------------------------

_BASE_USER = {"login": "ada", "email": "ada@example.com", "firstname": "Ada", "lastname": "Lovelace"}

# (parameter, value, field whose hide owns the key)
_USER_CREATE_KEYS: list[tuple[str, object, str]] = [
    ("login", "grace", "login"),
    ("email", "grace@example.com", "email"),
    ("firstname", "Grace", "firstname"),
    ("firstname", "Grace", "name"),
    ("lastname", "Hopper", "lastname"),
    ("lastname", "Hopper", "name"),
    ("admin", True, "admin"),
    ("status", "invited", "status"),
    ("status", "invited", "locked"),
    ("language", "de", "language"),
]


def _hiding_user(field: str):
    return dataclasses.replace(_admin_write_settings(), hidden_fields={"user": (field,)})


@pytest.mark.asyncio
@pytest.mark.parametrize(("parameter", "value", "field"), _USER_CREATE_KEYS)
async def test_user_create_refuses_a_hidden_owner_before_the_form(parameter, value, field) -> None:
    api = _FakeUserApi()
    service = _service(api, settings=_hiding_user(field))

    # `name` owns both name parts and a create always names the first name, which is guarded first.
    label = "firstname" if field == "name" else parameter
    with pytest.raises(InvalidInputError, match=f"'{label}' is hidden"):
        await service.create(**{**_BASE_USER, parameter: value}, confirm=False)

    assert api.create_form_calls == []
    assert api.commit_create_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("parameter", "value", "field"), [row for row in _USER_CREATE_KEYS if row[0] not in {"status"}]
)
async def test_user_update_refuses_a_hidden_owner_before_the_form(parameter, value, field) -> None:
    api = _FakeUserApi()
    service = _service(api, settings=_hiding_user(field))

    with pytest.raises(InvalidInputError, match=f"'{parameter}' is hidden"):
        await service.update(user_id=5, **{parameter: value}, confirm=False)

    assert api.update_form_calls == []
    assert api.commit_update_calls == []


@pytest.mark.asyncio
async def test_a_password_has_no_owner_so_a_hidden_field_never_refuses_it() -> None:
    api = _FakeUserApi()
    service = _service(api, settings=_hiding_user("password"))

    result = await service.create(**_BASE_USER, password="Aa1!secret", confirm=False)

    assert result.ready is True
    assert api.create_form_calls[0]["password"] == "Aa1!secret"


@pytest.mark.asyncio
async def test_an_unrelated_hide_does_not_refuse_a_user_write() -> None:
    api = _FakeUserApi()
    service = _service(api, settings=_hiding_user("language"))

    result = await service.update(user_id=5, login="grace", confirm=False)

    assert result.ready is True
    assert api.update_form_calls == [(5, {"login": "grace"})]


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["status", "locked"])
@pytest.mark.parametrize("action", ["lock", "unlock"])
async def test_a_lock_action_refuses_a_hidden_owner_under_its_label_after_the_capability_gate(
    action: str, field: str
) -> None:
    api = _FakeUserApi()
    service = _service(api, settings=_hiding_user(field))

    with pytest.raises(InvalidInputError, match="'locked' is hidden"):
        await getattr(service, action)(5, confirm=False)

    assert api.get_user_calls == []
    assert api.commit_lock_calls == []
    assert api.commit_unlock_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["lock", "unlock"])
async def test_a_lock_action_with_admin_write_off_is_a_permission_error_before_the_hide(action: str) -> None:
    settings = dataclasses.replace(_admin_settings(), hidden_fields={"user": ("locked",)})
    service = _service(settings=settings)

    with pytest.raises(PermissionDeniedError):
        await getattr(service, action)(5, confirm=False)
