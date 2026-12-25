"""Application Service for the User Working Hours domain.

Depends on the `UserWorkingHoursApi` Protocol, never `HttpxUserWorkingHoursApi`
concretely (enforced by the architecture-boundary test). Same scope
(`"user_schedule"`), same no-Resolver/no-Policy shape as
`UserNonWorkingTimeService` -- see that Service's docstring for the shared
rationale.

Unlike `UserNonWorkingTimeService`, `get()`/`update()`/`delete()` use a REAL
single-resource GET (`GET users/{user_ref}/working_hours/{id}` exists here,
verified against source) rather than a list-scan -- this is `BoardService`'s
"delete fetches its own record via a real single-resource GET" pattern (per
this ticket's own instructions), not `WikiPageLinkService`'s workaround
(which only exists because `wiki_page_links` has NO single-resource GET at
all).

`list_for_user` paginates client-side via `pagination.paginate_client`, same
`UnpaginatedCollection` precedent as `UserNonWorkingTimeService`/`RoleService`.

`create()` normalizes every unset weekday-hours param to `0.0` before
building the payload (rather than omitting it, as every other optional field
in this codebase does). OpenProject's `UserWorkingHours` model requires
`presence: true` on all 7 weekday columns with no DB default, but a POST
that omits any of them crashes the SERVER with a raw 500 (`undefined method
'/' for nil` -- the presence/numericality validator itself calls the
model's own `#{day}_hours` getter, which divides the still-nil minutes
column) instead of a clean 422; found live, verified against a real 17.7.1
instance and against `app/models/user_working_hours.rb`'s source. Sending
all 7 fields (including
0 for a non-working day) always succeeds. `update()` is NOT given the same
treatment -- a PATCH targets an existing record whose 7 columns are already
non-null from `create()`, so a partial payload never re-introduces a nil
column, and defaulting unset days to 0.0 there would silently wipe the rest
of an existing weekly schedule instead of leaving it untouched.
"""

from __future__ import annotations

from typing import Any

from ...config import Settings
from ...models import UserWorkingHoursListResult, UserWorkingHoursSummary, UserWorkingHoursWriteResult
from ..pagination import effective_limit as _effective_limit
from ..pagination import paginate_client
from ..policies import access, filter_policy, hidden_fields
from ..ports.user_working_hours_api import UserWorkingHoursApi, UserWorkingHoursRecord
from ..version_gate import call_version_gated
from ._error_masking import redacted_server_errors
from ._payload_masking import stamped_results
from ._write_outcome import _finalize_write, _WriteOutcome

_WRITABLE_FIELDS: tuple[tuple[str, str], ...] = (
    ("valid_from", "validFrom"),
    ("monday_hours", "mondayHours"),
    ("tuesday_hours", "tuesdayHours"),
    ("wednesday_hours", "wednesdayHours"),
    ("thursday_hours", "thursdayHours"),
    ("friday_hours", "fridayHours"),
    ("saturday_hours", "saturdayHours"),
    ("sunday_hours", "sundayHours"),
    ("availability_factor", "availabilityFactor"),
)


@stamped_results
@redacted_server_errors("user_working_hours")
class UserWorkingHoursService:
    def __init__(self, *, api: UserWorkingHoursApi, settings: Settings) -> None:
        self._api = api
        self._settings = settings

    def _stamp(self, record: UserWorkingHoursRecord) -> UserWorkingHoursSummary:
        return hidden_fields.apply_hidden_fields("user_working_hours", record.summary, settings=self._settings)

    def _guard_write_keys(
        self,
        *,
        valid_from: str | None,
        monday_hours: float | None,
        tuesday_hours: float | None,
        wednesday_hours: float | None,
        thursday_hours: float | None,
        friday_hours: float | None,
        saturday_hours: float | None,
        sunday_hours: float | None,
        availability_factor: int | None,
        fills_defaults: bool,
    ) -> None:
        """Refuses a write that sends a key whose owner is hidden. A create sends every weekday, a named value as the
        caller's and an unnamed one as the constant 0.0, so a hidden weekday refuses it either way."""
        if valid_from is not None:
            hidden_fields.ensure_payload_key_writable("user_working_hours", "validFrom", settings=self._settings)
        if monday_hours is not None:
            hidden_fields.ensure_payload_key_writable(
                "user_working_hours", "mondayHours", send="caller", settings=self._settings
            )
        elif fills_defaults:
            hidden_fields.ensure_payload_key_writable(
                "user_working_hours", "mondayHours", send="constant", settings=self._settings
            )
        if tuesday_hours is not None:
            hidden_fields.ensure_payload_key_writable(
                "user_working_hours", "tuesdayHours", send="caller", settings=self._settings
            )
        elif fills_defaults:
            hidden_fields.ensure_payload_key_writable(
                "user_working_hours", "tuesdayHours", send="constant", settings=self._settings
            )
        if wednesday_hours is not None:
            hidden_fields.ensure_payload_key_writable(
                "user_working_hours", "wednesdayHours", send="caller", settings=self._settings
            )
        elif fills_defaults:
            hidden_fields.ensure_payload_key_writable(
                "user_working_hours", "wednesdayHours", send="constant", settings=self._settings
            )
        if thursday_hours is not None:
            hidden_fields.ensure_payload_key_writable(
                "user_working_hours", "thursdayHours", send="caller", settings=self._settings
            )
        elif fills_defaults:
            hidden_fields.ensure_payload_key_writable(
                "user_working_hours", "thursdayHours", send="constant", settings=self._settings
            )
        if friday_hours is not None:
            hidden_fields.ensure_payload_key_writable(
                "user_working_hours", "fridayHours", send="caller", settings=self._settings
            )
        elif fills_defaults:
            hidden_fields.ensure_payload_key_writable(
                "user_working_hours", "fridayHours", send="constant", settings=self._settings
            )
        if saturday_hours is not None:
            hidden_fields.ensure_payload_key_writable(
                "user_working_hours", "saturdayHours", send="caller", settings=self._settings
            )
        elif fills_defaults:
            hidden_fields.ensure_payload_key_writable(
                "user_working_hours", "saturdayHours", send="constant", settings=self._settings
            )
        if sunday_hours is not None:
            hidden_fields.ensure_payload_key_writable(
                "user_working_hours", "sundayHours", send="caller", settings=self._settings
            )
        elif fills_defaults:
            hidden_fields.ensure_payload_key_writable(
                "user_working_hours", "sundayHours", send="constant", settings=self._settings
            )
        if availability_factor is not None:
            hidden_fields.ensure_payload_key_writable(
                "user_working_hours", "availabilityFactor", settings=self._settings
            )

    async def list_for_user(
        self, user_ref: str, *, offset: int = 1, limit: int | None = None
    ) -> UserWorkingHoursListResult:
        access.ensure_read_enabled("user_schedule", settings=self._settings)
        filter_policy.ensure_filter_allowed("list_user_working_hours", settings=self._settings, user_ref=user_ref)
        effective_limit = _effective_limit(limit, settings=self._settings)
        # NB: the server ignores offset/pageSize here and always returns the
        # full collection -- fetch everything once (bounded by max_results,
        # not effective_limit) and slice locally instead of trusting a
        # server-side page that never actually happens. See
        # RoleService.list_roles for the identical precedent.
        records, _server_total = await call_version_gated(
            lambda: self._api.list_for_user(user_ref, offset=1, page_size=self._settings.max_results),
            feature="User working hours",
            floor="17.3",
        )
        all_results = [self._stamp(record) for record in records]
        page, total, next_offset, truncated = paginate_client(offset=offset, limit=effective_limit, results=all_results)
        return UserWorkingHoursListResult(
            offset=offset,
            limit=effective_limit,
            total=total,
            count=len(page),
            next_offset=next_offset,
            truncated=truncated,
            results=page,
        )

    async def get(self, user_ref: str, working_hours_id: int) -> UserWorkingHoursSummary:
        access.ensure_read_enabled("user_schedule", settings=self._settings)
        filter_policy.ensure_filter_allowed("get_user_working_hours", settings=self._settings, user_ref=user_ref)
        record = await call_version_gated(
            lambda: self._api.get(user_ref, working_hours_id), feature="User working hours", floor="17.3"
        )
        return self._stamp(record)

    async def create(
        self,
        user_ref: str,
        *,
        valid_from: str,
        monday_hours: float | None = None,
        tuesday_hours: float | None = None,
        wednesday_hours: float | None = None,
        thursday_hours: float | None = None,
        friday_hours: float | None = None,
        saturday_hours: float | None = None,
        sunday_hours: float | None = None,
        availability_factor: int | None = None,
        confirm: bool = False,
    ) -> UserWorkingHoursWriteResult:
        access.ensure_read_enabled("user_schedule", settings=self._settings)
        filter_policy.ensure_filter_allowed("create_user_working_hours", settings=self._settings, user_ref=user_ref)
        hidden_fields.ensure_payload_key_writable(
            "user_working_hours", "path.user", send="caller", settings=self._settings
        )
        self._guard_write_keys(
            valid_from=valid_from,
            monday_hours=monday_hours,
            tuesday_hours=tuesday_hours,
            wednesday_hours=wednesday_hours,
            thursday_hours=thursday_hours,
            friday_hours=friday_hours,
            saturday_hours=saturday_hours,
            sunday_hours=sunday_hours,
            availability_factor=availability_factor,
            fills_defaults=True,
        )
        # Every weekday-hours column is presence:true with no DB default on
        # OpenProject's side; a create() that omits any of them crashes the
        # server with a raw 500 instead of a clean 422 (see this Service's
        # own docstring). Normalize unset days to 0.0 here -- before the
        # preview payload is built -- so preview and the actual write always
        # agree on what will be sent.
        monday_hours = 0.0 if monday_hours is None else monday_hours
        tuesday_hours = 0.0 if tuesday_hours is None else tuesday_hours
        wednesday_hours = 0.0 if wednesday_hours is None else wednesday_hours
        thursday_hours = 0.0 if thursday_hours is None else thursday_hours
        friday_hours = 0.0 if friday_hours is None else friday_hours
        saturday_hours = 0.0 if saturday_hours is None else saturday_hours
        sunday_hours = 0.0 if sunday_hours is None else sunday_hours
        supplied = {
            "monday_hours": monday_hours,
            "tuesday_hours": tuesday_hours,
            "wednesday_hours": wednesday_hours,
            "thursday_hours": thursday_hours,
            "friday_hours": friday_hours,
            "saturday_hours": saturday_hours,
            "sunday_hours": sunday_hours,
            "availability_factor": availability_factor,
        }
        payload: dict[str, object] = {"validFrom": valid_from}
        for field_name, wire_key in _WRITABLE_FIELDS[1:]:
            value = supplied[field_name]
            if value is not None:
                payload[wire_key] = value

        async def _commit(p: dict[str, Any]) -> UserWorkingHoursSummary:
            record = await call_version_gated(
                lambda: self._api.create(
                    user_ref,
                    valid_from=valid_from,
                    monday_hours=monday_hours,
                    tuesday_hours=tuesday_hours,
                    wednesday_hours=wednesday_hours,
                    thursday_hours=thursday_hours,
                    friday_hours=friday_hours,
                    saturday_hours=saturday_hours,
                    sunday_hours=sunday_hours,
                    availability_factor=availability_factor,
                ),
                feature="User working hours",
                floor="17.3",
            )
            return self._stamp(record)

        outcome = await _finalize_write(
            entity="user_working_hours",
            settings=self._settings,
            confirm=confirm,
            payload=payload,
            validation_errors={},
            identity={"working_hours_id": None, "user_id": None},
            ensure_write_enabled=lambda: access.ensure_write_enabled("user_schedule", settings=self._settings),
            commit=_commit,
            committed_identity=lambda d: {"working_hours_id": d.id, "user_id": d.user_id},
            rejected_message="",
            preview_message=(
                "OpenProject is ready to create this working-hours schedule. Ask for confirmation, "
                "then call again with confirm=true."
            ),
            success_message="Working-hours schedule created successfully.",
        )
        return self._to_write_result("create", outcome)

    async def update(
        self,
        user_ref: str,
        working_hours_id: int,
        *,
        valid_from: str | None = None,
        monday_hours: float | None = None,
        tuesday_hours: float | None = None,
        wednesday_hours: float | None = None,
        thursday_hours: float | None = None,
        friday_hours: float | None = None,
        saturday_hours: float | None = None,
        sunday_hours: float | None = None,
        availability_factor: int | None = None,
        confirm: bool = False,
    ) -> UserWorkingHoursWriteResult:
        access.ensure_read_enabled("user_schedule", settings=self._settings)
        filter_policy.ensure_filter_allowed("update_user_working_hours", settings=self._settings, user_ref=user_ref)
        current = await call_version_gated(
            lambda: self._api.get(user_ref, working_hours_id), feature="User working hours", floor="17.3"
        )
        supplied = {
            "valid_from": valid_from,
            "monday_hours": monday_hours,
            "tuesday_hours": tuesday_hours,
            "wednesday_hours": wednesday_hours,
            "thursday_hours": thursday_hours,
            "friday_hours": friday_hours,
            "saturday_hours": saturday_hours,
            "sunday_hours": sunday_hours,
            "availability_factor": availability_factor,
        }
        self._guard_write_keys(
            valid_from=valid_from,
            monday_hours=monday_hours,
            tuesday_hours=tuesday_hours,
            wednesday_hours=wednesday_hours,
            thursday_hours=thursday_hours,
            friday_hours=friday_hours,
            saturday_hours=saturday_hours,
            sunday_hours=sunday_hours,
            availability_factor=availability_factor,
            fills_defaults=False,
        )
        payload: dict[str, object] = {}
        for field_name, wire_key in _WRITABLE_FIELDS:
            value = supplied[field_name]
            if value is not None:
                payload[wire_key] = value

        async def _commit(p: dict[str, Any]) -> UserWorkingHoursSummary:
            hidden_fields.guard_built_payload(
                "user_working_hours", p, sends=dict.fromkeys(p, "caller"), settings=self._settings
            )
            record = await call_version_gated(
                lambda: self._api.update(user_ref, working_hours_id, payload=p),
                feature="User working hours",
                floor="17.3",
            )
            return self._stamp(record)

        outcome = await _finalize_write(
            entity="user_working_hours",
            settings=self._settings,
            confirm=confirm,
            payload=payload,
            validation_errors={},
            identity={"working_hours_id": working_hours_id, "user_id": current.summary.user_id},
            ensure_write_enabled=lambda: access.ensure_write_enabled("user_schedule", settings=self._settings),
            commit=_commit,
            committed_identity=lambda d: {"working_hours_id": d.id, "user_id": d.user_id},
            rejected_message="",
            preview_message="Ask for confirmation, then call again with confirm=true to write it.",
            success_message="Working-hours schedule updated successfully.",
        )
        return self._to_write_result("update", outcome)

    async def delete(
        self, user_ref: str, working_hours_id: int, *, confirm: bool = False
    ) -> UserWorkingHoursWriteResult:
        access.ensure_read_enabled("user_schedule", settings=self._settings)
        filter_policy.ensure_filter_allowed("delete_user_working_hours", settings=self._settings, user_ref=user_ref)
        current = await call_version_gated(
            lambda: self._api.get(user_ref, working_hours_id), feature="User working hours", floor="17.3"
        )
        payload = {"id": working_hours_id}

        async def _commit(p: dict[str, Any]) -> UserWorkingHoursSummary:
            await call_version_gated(
                lambda: self._api.delete(user_ref, working_hours_id), feature="User working hours", floor="17.3"
            )
            return self._stamp(current)

        outcome = await _finalize_write(
            entity="user_working_hours",
            settings=self._settings,
            confirm=confirm,
            payload=payload,
            validation_errors={},
            identity={"working_hours_id": working_hours_id, "user_id": current.summary.user_id},
            ensure_write_enabled=lambda: access.ensure_write_enabled("user_schedule", settings=self._settings),
            commit=_commit,
            committed_identity=lambda d: {"working_hours_id": working_hours_id, "user_id": current.summary.user_id},
            rejected_message="",
            preview_message="Ask for confirmation, then call again with confirm=true to delete it.",
            success_message="Working-hours schedule deleted successfully.",
            preview_detail=self._stamp(current),
        )
        return self._to_write_result("delete", outcome)

    def _to_write_result(
        self, action: str, outcome: _WriteOutcome[UserWorkingHoursSummary | None]
    ) -> UserWorkingHoursWriteResult:
        return UserWorkingHoursWriteResult(
            action=action,
            state=outcome.state,
            ready=outcome.ready,
            message=outcome.message,
            payload=outcome.payload,
            validation_errors=outcome.validation_errors,
            result=outcome.detail,
            **outcome.identity,
        )
