from __future__ import annotations

import dataclasses

import pytest
from _client_test_helpers import make_settings

from openproject_ce_mcp.app.errors import InvalidInputError, PermissionDeniedError
from openproject_ce_mcp.app.ports.user_working_hours_api import UserWorkingHoursRecord
from openproject_ce_mcp.app.services.user_working_hours_service import UserWorkingHoursService
from openproject_ce_mcp.models import UserWorkingHoursSummary
from openproject_ce_mcp.presentation import _to_payload


def _summary(record_id: int = 5, *, user_id: int | None = 3, valid_from: str = "2026-08-01") -> UserWorkingHoursSummary:
    return UserWorkingHoursSummary(
        id=record_id,
        user_id=user_id,
        user_name="Alice",
        valid_from=valid_from,
        monday_hours=8.0,
        tuesday_hours=8.0,
        wednesday_hours=8.0,
        thursday_hours=8.0,
        friday_hours=4.0,
        saturday_hours=None,
        sunday_hours=None,
        availability_factor=100,
    )


def _schedule_settings(**overrides):
    return dataclasses.replace(
        make_settings(), enable_user_schedule_read=True, enable_user_schedule_write=True, **overrides
    )


class _FakeUserWorkingHoursApi:
    def __init__(self, *, records: list[UserWorkingHoursRecord] | None = None) -> None:
        self._records = records if records is not None else [UserWorkingHoursRecord(summary=_summary())]
        self.list_calls: list[tuple[str, int, int]] = []
        self.get_calls: list[tuple[str, int]] = []
        self.create_calls: list[tuple] = []
        self.update_calls: list[tuple[str, int, dict]] = []
        self.delete_calls: list[tuple[str, int]] = []

    async def list_for_user(self, user_ref, *, offset, page_size):
        self.list_calls.append((user_ref, offset, page_size))
        return list(self._records), len(self._records)

    async def get(self, user_ref, working_hours_id):
        self.get_calls.append((user_ref, working_hours_id))
        for record in self._records:
            if record.summary.id == working_hours_id:
                return record
        return UserWorkingHoursRecord(summary=_summary(record_id=working_hours_id))

    async def create(self, user_ref, *, valid_from, **kwargs):
        self.create_calls.append((user_ref, valid_from, kwargs))
        return UserWorkingHoursRecord(summary=_summary(record_id=9, user_id=3, valid_from=valid_from))

    async def update(self, user_ref, working_hours_id, *, payload):
        self.update_calls.append((user_ref, working_hours_id, payload))
        return UserWorkingHoursRecord(summary=_summary(record_id=working_hours_id))

    async def delete(self, user_ref, working_hours_id):
        self.delete_calls.append((user_ref, working_hours_id))


def _service(api: _FakeUserWorkingHoursApi | None = None, *, settings=None) -> UserWorkingHoursService:
    return UserWorkingHoursService(api=api or _FakeUserWorkingHoursApi(), settings=settings or _schedule_settings())


# ── list_for_user ────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_list_for_user_returns_stamped_summaries() -> None:
    api = _FakeUserWorkingHoursApi()
    service = _service(api)

    result = await service.list_for_user("me")

    assert result.count == 1
    assert result.results[0].id == 5
    assert api.list_calls == [("me", 1, make_settings().max_results)]


@pytest.mark.asyncio
async def test_list_for_user_checks_read_enabled() -> None:
    settings = dataclasses.replace(_schedule_settings(), enable_user_schedule_read=False)
    api = _FakeUserWorkingHoursApi()
    service = _service(api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.list_for_user("me")

    assert api.list_calls == []


@pytest.mark.asyncio
async def test_list_for_user_paginates_client_side() -> None:
    records = [UserWorkingHoursRecord(summary=_summary(record_id=i)) for i in range(3)]
    api = _FakeUserWorkingHoursApi(records=records)
    service = _service(api)

    result = await service.list_for_user("me", offset=1, limit=1)

    assert result.count == 1
    assert result.total == 3
    assert result.truncated is True


@pytest.mark.asyncio
async def test_list_for_user_applies_hidden_field_masking() -> None:
    settings = dataclasses.replace(_schedule_settings(), hidden_fields={"user_working_hours": ("monday_hours",)})
    service = _service(settings=settings)

    result = await service.list_for_user("me")
    record = result.results[0]

    assert record._hidden_keys == frozenset({"monday_hours"})
    serialized = _to_payload(record)
    assert "monday_hours" not in serialized


# ── get ──────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_get_returns_stamped_summary() -> None:
    api = _FakeUserWorkingHoursApi()
    service = _service(api)

    result = await service.get("me", 5)

    assert result.id == 5
    assert api.get_calls == [("me", 5)]


@pytest.mark.asyncio
async def test_get_checks_read_enabled() -> None:
    settings = dataclasses.replace(_schedule_settings(), enable_user_schedule_read=False)
    api = _FakeUserWorkingHoursApi()
    service = _service(api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.get("me", 5)

    assert api.get_calls == []


# ── create ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_create_preview_does_not_write() -> None:
    api = _FakeUserWorkingHoursApi()
    service = _service(api)

    result = await service.create("me", valid_from="2026-08-01", monday_hours=8.0, confirm=False)

    assert result.state == "preview"
    assert result.result is None
    assert api.create_calls == []
    # Every unset weekday is normalized to 0.0 (not omitted) -- see the
    # Service's own docstring: OpenProject's create route 500s on a payload
    # missing any of the 7 weekday columns, so preview must show exactly
    # what the confirmed write will actually send.
    assert result.payload == {
        "validFrom": "2026-08-01",
        "mondayHours": 8.0,
        "tuesdayHours": 0.0,
        "wednesdayHours": 0.0,
        "thursdayHours": 0.0,
        "fridayHours": 0.0,
        "saturdayHours": 0.0,
        "sundayHours": 0.0,
    }


@pytest.mark.asyncio
async def test_create_preview_with_no_days_specified_defaults_all_to_zero() -> None:
    api = _FakeUserWorkingHoursApi()
    service = _service(api)

    result = await service.create("me", valid_from="2026-08-01", confirm=False)

    assert result.payload == {
        "validFrom": "2026-08-01",
        "mondayHours": 0.0,
        "tuesdayHours": 0.0,
        "wednesdayHours": 0.0,
        "thursdayHours": 0.0,
        "fridayHours": 0.0,
        "saturdayHours": 0.0,
        "sundayHours": 0.0,
    }


@pytest.mark.asyncio
async def test_create_confirmed_sends_all_seven_weekdays_to_the_api() -> None:
    api = _FakeUserWorkingHoursApi()
    service = _service(api)

    await service.create("me", valid_from="2026-08-01", monday_hours=8.0, friday_hours=4.0, confirm=True)

    assert len(api.create_calls) == 1
    _user_ref, _valid_from, kwargs = api.create_calls[0]
    assert kwargs == {
        "monday_hours": 8.0,
        "tuesday_hours": 0.0,
        "wednesday_hours": 0.0,
        "thursday_hours": 0.0,
        "friday_hours": 4.0,
        "saturday_hours": 0.0,
        "sunday_hours": 0.0,
        "availability_factor": None,
    }


@pytest.mark.asyncio
async def test_create_confirmed_writes() -> None:
    api = _FakeUserWorkingHoursApi()
    service = _service(api)

    result = await service.create("me", valid_from="2026-08-01", monday_hours=8.0, confirm=True)

    assert result.state == "confirmed"
    assert result.working_hours_id == 9
    assert len(api.create_calls) == 1


@pytest.mark.asyncio
async def test_create_confirmed_checks_write_enabled() -> None:
    settings = dataclasses.replace(_schedule_settings(), enable_user_schedule_write=False)
    api = _FakeUserWorkingHoursApi()
    service = _service(api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.create("me", valid_from="2026-08-01", confirm=True)

    assert api.create_calls == []


@pytest.mark.asyncio
async def test_create_preview_does_not_require_write_enabled() -> None:
    settings = dataclasses.replace(_schedule_settings(), enable_user_schedule_write=False)
    api = _FakeUserWorkingHoursApi()
    service = _service(api, settings=settings)

    result = await service.create("me", valid_from="2026-08-01", confirm=False)

    assert result.state == "preview"
    assert api.create_calls == []


@pytest.mark.asyncio
async def test_create_denies_hidden_field() -> None:
    settings = dataclasses.replace(_schedule_settings(), hidden_fields={"user_working_hours": ("monday_hours",)})
    api = _FakeUserWorkingHoursApi()
    service = _service(api, settings=settings)

    with pytest.raises(InvalidInputError):
        await service.create("me", valid_from="2026-08-01", monday_hours=8.0, confirm=True)

    assert api.create_calls == []


# ── update ───────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_update_uses_real_single_get_not_a_list_scan() -> None:
    api = _FakeUserWorkingHoursApi()
    service = _service(api)

    result = await service.update("me", 5, monday_hours=6.0, confirm=False)

    assert result.state == "preview"
    assert api.get_calls == [("me", 5)]
    assert api.list_calls == []
    assert result.payload == {"mondayHours": 6.0}


@pytest.mark.asyncio
async def test_update_confirmed_writes() -> None:
    api = _FakeUserWorkingHoursApi()
    service = _service(api)

    result = await service.update("me", 5, monday_hours=6.0, confirm=True)

    assert result.state == "confirmed"
    assert api.update_calls == [("me", 5, {"mondayHours": 6.0})]


# ── delete ───────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_delete_uses_real_single_get_not_a_list_scan() -> None:
    api = _FakeUserWorkingHoursApi()
    service = _service(api)

    result = await service.delete("me", 5, confirm=False)

    assert result.state == "preview"
    assert result.result is not None and result.result.id == 5
    assert api.get_calls == [("me", 5)]
    assert api.list_calls == []
    assert api.delete_calls == []


@pytest.mark.asyncio
async def test_delete_confirmed_deletes() -> None:
    api = _FakeUserWorkingHoursApi()
    service = _service(api)

    result = await service.delete("me", 5, confirm=True)

    assert result.state == "confirmed"
    assert result.result is not None and result.result.id == 5
    assert api.delete_calls == [("me", 5)]


@pytest.mark.asyncio
@pytest.mark.parametrize("confirm", [False, True])
async def test_delete_result_leaves_out_hidden_fields(confirm: bool) -> None:
    settings = dataclasses.replace(_schedule_settings(), hidden_fields={"user_working_hours": ("monday_hours",)})
    service = _service(settings=settings)

    result = await service.delete("me", 5, confirm=confirm)

    assert result.result is not None
    assert result.result._hidden_keys == frozenset({"monday_hours"})
    serialized = _to_payload(result.result)
    assert "monday_hours" not in serialized
    assert serialized["tuesday_hours"] == 8.0


# ----------------------------------------------------------------------
# Write keys: a hidden owner refuses a key before anything is sent; an unnamed weekday is sent as the constant 0.0
# ----------------------------------------------------------------------

_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def _hiding_hours(*fields: str):
    return _schedule_settings(hidden_fields={"user_working_hours": fields})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "label"),
    [
        ("valid_from", "valid_from"),
        ("availability_factor", "availability_factor"),
        ("user_id", "user_ref"),
        ("user_name", "user_ref"),
    ],
)
@pytest.mark.parametrize("confirm", [False, True])
async def test_working_hours_create_refuses_a_hidden_owner_before_the_request(
    field: str, label: str, confirm: bool
) -> None:
    api = _FakeUserWorkingHoursApi()
    service = _service(api, settings=_hiding_hours(field))

    with pytest.raises(InvalidInputError, match=f"'{label}' is hidden"):
        await service.create("me", valid_from="2026-09-01", availability_factor=50, confirm=confirm)

    assert api.create_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("day", _DAYS)
@pytest.mark.parametrize("confirm", [False, True])
async def test_a_hidden_weekday_refuses_a_create_that_names_it_under_its_parameter(day: str, confirm: bool) -> None:
    api = _FakeUserWorkingHoursApi()
    service = _service(api, settings=_hiding_hours(f"{day}_hours"))

    with pytest.raises(InvalidInputError, match=f"'{day}_hours' is hidden"):
        await service.create("me", valid_from="2026-09-01", **{f"{day}_hours": 8.0}, confirm=confirm)

    assert api.create_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("day", _DAYS)
@pytest.mark.parametrize("confirm", [False, True])
async def test_a_hidden_weekday_refuses_a_create_that_leaves_it_out_under_the_default_label(
    day: str, confirm: bool
) -> None:
    api = _FakeUserWorkingHoursApi()
    service = _service(api, settings=_hiding_hours(f"{day}_hours"))

    with pytest.raises(InvalidInputError, match=f"'the default for {day}_hours' is hidden"):
        await service.create("me", valid_from="2026-09-01", confirm=confirm)

    assert api.create_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("day", _DAYS)
async def test_a_hidden_weekday_leaves_an_update_that_does_not_name_it_alone(day: str) -> None:
    api = _FakeUserWorkingHoursApi()
    service = _service(api, settings=_hiding_hours(f"{day}_hours"))

    result = await service.update("me", 5, valid_from="2026-09-01", confirm=True)

    assert result.state == "confirmed"
    assert api.update_calls == [("me", 5, {"validFrom": "2026-09-01"})]


@pytest.mark.asyncio
@pytest.mark.parametrize("day", _DAYS)
@pytest.mark.parametrize("confirm", [False, True])
async def test_a_hidden_weekday_refuses_an_update_that_names_it(day: str, confirm: bool) -> None:
    api = _FakeUserWorkingHoursApi()
    service = _service(api, settings=_hiding_hours(f"{day}_hours"))

    with pytest.raises(InvalidInputError, match=f"'{day}_hours' is hidden"):
        await service.update("me", 5, **{f"{day}_hours": 4.0}, confirm=confirm)

    assert api.update_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["valid_from", "availability_factor"])
@pytest.mark.parametrize("confirm", [False, True])
async def test_working_hours_update_refuses_a_hidden_owner_after_the_target_read(field: str, confirm: bool) -> None:
    api = _FakeUserWorkingHoursApi()
    service = _service(api, settings=_hiding_hours(field))
    value = "2026-09-01" if field == "valid_from" else 50

    with pytest.raises(InvalidInputError, match=f"'{field}' is hidden"):
        await service.update("me", 5, **{field: value}, confirm=confirm)

    assert api.get_calls == [("me", 5)]
    assert api.update_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["user_id", "user_name"])
async def test_the_path_user_of_a_working_hours_update_never_refuses(field: str) -> None:
    api = _FakeUserWorkingHoursApi()
    service = _service(api, settings=_hiding_hours(field))

    result = await service.update("me", 5, availability_factor=50, confirm=True)

    assert result.state == "confirmed"
    assert api.update_calls == [("me", 5, {"availabilityFactor": 50})]


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["user_id", "valid_from"])
@pytest.mark.parametrize("confirm", [False, True])
async def test_working_hours_create_with_schedule_read_off_is_a_permission_error_before_the_hide(
    field: str, confirm: bool
) -> None:
    api = _FakeUserWorkingHoursApi()
    settings = dataclasses.replace(_hiding_hours(field), enable_user_schedule_read=False)
    service = _service(api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.create("me", valid_from="2026-09-01", confirm=confirm)

    assert api.create_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("confirm", [False, True])
async def test_working_hours_update_with_schedule_read_off_is_a_permission_error_before_the_target_read(
    confirm: bool,
) -> None:
    api = _FakeUserWorkingHoursApi()
    settings = dataclasses.replace(_hiding_hours("valid_from"), enable_user_schedule_read=False)
    service = _service(api, settings=settings)

    with pytest.raises(PermissionDeniedError):
        await service.update("me", 5, valid_from="2026-09-01", confirm=confirm)

    assert api.get_calls == []
    assert api.update_calls == []
