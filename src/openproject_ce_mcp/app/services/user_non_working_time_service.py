"""Application Service for the User Non-Working Times domain.

Depends on the `UserNonWorkingTimeApi` Protocol, never `HttpxUserNonWorkingTimeApi`
concretely (enforced by the architecture-boundary test). No Resolver -- this
domain has no project concept at all (route-level auth only, see the Port's
docstring). No dedicated `<domain>_policy.py`: the authorization decision is
"pass user_ref through and let OpenProject's own route gate answer" -- there
is no client-side allowlist to enforce beyond this MCP's own
`OPENPROJECT_ENABLE_USER_SCHEDULE_READ`/`_WRITE` surface-exposure flags.

Read/write scope is the dedicated `"user_schedule"` scope (own
`OPENPROJECT_ENABLE_USER_SCHEDULE_READ`/`_WRITE` flags) -- not `"personal"`
(current-user-only, no user_id param anywhere in that scope's tools) and not
`"admin"` (instance-wide user/group management; would incorrectly block a
non-admin caller from viewing/editing their OWN schedule, which OpenProject
itself always permits). See config.py's `_READ_SCOPE_SETTINGS`/
`_WRITE_SCOPE_SETTINGS` for the wiring.

`list_for_user` paginates CLIENT-side via `pagination.paginate_client`,
matching RoleService's exact precedent: the collection is
`UnpaginatedCollection` server-side (verified against source), so
`_api.list_for_user` is always called with `offset=1,
page_size=settings.max_results` (fetch the whole requested year) and the
result is sliced locally.

`update()`/`delete()` call OpenProject's PATCH/DELETE directly, with NO prior
list scan. An earlier version of this Service pre-fetched the record via
`list_for_user` to obtain its `user_id` and to turn a bad id into a clean
`NotFoundError` -- but that scan defaults to filtering by the CURRENT
calendar year server-side (verified against source: `non_working_times_by_
user_api.rb`'s `get` route, `year = params[:year] || Date.current.year`),
NOT "every year", so it 404'd on a genuinely existing record whenever its
date range fell in a different year (found live against a real 17.7.1
instance). OpenProject's PATCH/DELETE routes never needed that scan in the
first place: both scope directly by `.visible(current_user).for_user(@user).
find(non_working_time_id)` (`route_param :non_working_time_id`'s
`after_validation` block) with no year filter at all, and the transport's
own `raise_for_status` already turns a raw 404 into this MCP's
`NotFoundError`. `update()` reads the confirmed record's `user_id` back off
PATCH's own response (`_links.user`); `delete()`'s response carries no body,
so its preview reports `user_id=None`, honestly reflecting that this MCP
cannot know it without the round trip this design deliberately avoids.
"""

from __future__ import annotations

from typing import Any

from ...config import Settings
from ...models import UserNonWorkingTimeListResult, UserNonWorkingTimeSummary, UserNonWorkingTimeWriteResult
from ..pagination import effective_limit as _effective_limit
from ..pagination import paginate_client
from ..policies import access, filter_policy, hidden_fields
from ..ports.user_non_working_time_api import UserNonWorkingTimeApi, UserNonWorkingTimeRecord
from ..version_gate import call_version_gated
from ._error_masking import redacted_server_errors
from ._payload_masking import stamped_results
from ._write_outcome import _finalize_write, _WriteOutcome


@stamped_results
@redacted_server_errors("user_non_working_time")
class UserNonWorkingTimeService:
    def __init__(self, *, api: UserNonWorkingTimeApi, settings: Settings) -> None:
        self._api = api
        self._settings = settings

    def _stamp(self, record: UserNonWorkingTimeRecord) -> UserNonWorkingTimeSummary:
        return hidden_fields.apply_hidden_fields("user_non_working_time", record.summary, settings=self._settings)

    async def list_for_user(
        self, user_ref: str, *, year: int | None = None, offset: int = 1, limit: int | None = None
    ) -> UserNonWorkingTimeListResult:
        access.ensure_read_enabled("user_schedule", settings=self._settings)
        filter_policy.ensure_filter_allowed(
            "list_user_non_working_times", settings=self._settings, user_ref=user_ref, year=year
        )
        effective_limit = _effective_limit(limit, settings=self._settings)
        # NB: the server ignores offset/pageSize here and always returns the
        # full (year-filtered) collection -- fetch everything once (bounded
        # by max_results, not effective_limit) and slice locally instead of
        # trusting a server-side page that never actually happens. See
        # RoleService.list_roles for the identical precedent.
        records, _server_total = await call_version_gated(
            lambda: self._api.list_for_user(user_ref, year=year, offset=1, page_size=self._settings.max_results),
            feature="User non-working times",
            floor="17.3",
        )
        all_results = [self._stamp(record) for record in records]
        page, total, next_offset, truncated = paginate_client(offset=offset, limit=effective_limit, results=all_results)
        return UserNonWorkingTimeListResult(
            offset=offset,
            limit=effective_limit,
            total=total,
            count=len(page),
            next_offset=next_offset,
            truncated=truncated,
            results=page,
        )

    async def create(
        self, user_ref: str, *, start_date: str, end_date: str, confirm: bool = False
    ) -> UserNonWorkingTimeWriteResult:
        access.ensure_read_enabled("user_schedule", settings=self._settings)
        filter_policy.ensure_filter_allowed("create_user_non_working_time", settings=self._settings, user_ref=user_ref)
        hidden_fields.ensure_payload_key_writable(
            "user_non_working_time", "path.user", send="caller", settings=self._settings
        )
        hidden_fields.ensure_payload_key_writable("user_non_working_time", "startDate", settings=self._settings)
        hidden_fields.ensure_payload_key_writable("user_non_working_time", "endDate", settings=self._settings)
        payload = {"startDate": start_date, "endDate": end_date}

        async def _commit(p: dict[str, Any]) -> UserNonWorkingTimeSummary:
            record = await call_version_gated(
                lambda: self._api.create(user_ref, start_date=start_date, end_date=end_date),
                feature="User non-working times",
                floor="17.3",
            )
            return self._stamp(record)

        outcome = await _finalize_write(
            entity="user_non_working_time",
            settings=self._settings,
            confirm=confirm,
            payload=payload,
            validation_errors={},
            identity={"non_working_time_id": None, "user_id": None},
            ensure_write_enabled=lambda: access.ensure_write_enabled("user_schedule", settings=self._settings),
            commit=_commit,
            committed_identity=lambda d: {"non_working_time_id": d.id, "user_id": d.user_id},
            rejected_message="",
            preview_message=(
                "OpenProject is ready to create this non-working time. Ask for confirmation, "
                "then call again with confirm=true."
            ),
            success_message="Non-working time created successfully.",
        )
        return self._to_write_result("create", outcome)

    async def update(
        self,
        user_ref: str,
        non_working_time_id: int,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
        confirm: bool = False,
    ) -> UserNonWorkingTimeWriteResult:
        access.ensure_read_enabled("user_schedule", settings=self._settings)
        filter_policy.ensure_filter_allowed("update_user_non_working_time", settings=self._settings, user_ref=user_ref)
        if start_date is not None:
            hidden_fields.ensure_payload_key_writable("user_non_working_time", "startDate", settings=self._settings)
        if end_date is not None:
            hidden_fields.ensure_payload_key_writable("user_non_working_time", "endDate", settings=self._settings)
        payload: dict[str, object] = {}
        if start_date is not None:
            payload["startDate"] = start_date
        if end_date is not None:
            payload["endDate"] = end_date

        async def _commit(p: dict[str, Any]) -> UserNonWorkingTimeSummary:
            hidden_fields.guard_built_payload("user_non_working_time", p, settings=self._settings)
            record = await call_version_gated(
                lambda: self._api.update(user_ref, non_working_time_id, payload=p),
                feature="User non-working times",
                floor="17.3",
            )
            return self._stamp(record)

        outcome = await _finalize_write(
            entity="user_non_working_time",
            settings=self._settings,
            confirm=confirm,
            payload=payload,
            validation_errors={},
            identity={"non_working_time_id": non_working_time_id, "user_id": None},
            ensure_write_enabled=lambda: access.ensure_write_enabled("user_schedule", settings=self._settings),
            commit=_commit,
            committed_identity=lambda d: {"non_working_time_id": d.id, "user_id": d.user_id},
            rejected_message="",
            preview_message="Ask for confirmation, then call again with confirm=true to write it.",
            success_message="Non-working time updated successfully.",
        )
        return self._to_write_result("update", outcome)

    async def delete(
        self, user_ref: str, non_working_time_id: int, *, confirm: bool = False
    ) -> UserNonWorkingTimeWriteResult:
        access.ensure_read_enabled("user_schedule", settings=self._settings)
        filter_policy.ensure_filter_allowed("delete_user_non_working_time", settings=self._settings, user_ref=user_ref)
        payload = {"id": non_working_time_id}

        async def _commit(p: dict[str, Any]) -> None:
            await call_version_gated(
                lambda: self._api.delete(user_ref, non_working_time_id),
                feature="User non-working times",
                floor="17.3",
            )

        outcome = await _finalize_write(
            entity="user_non_working_time",
            settings=self._settings,
            confirm=confirm,
            payload=payload,
            validation_errors={},
            identity={"non_working_time_id": non_working_time_id, "user_id": None},
            ensure_write_enabled=lambda: access.ensure_write_enabled("user_schedule", settings=self._settings),
            commit=_commit,
            committed_identity=lambda d: {"non_working_time_id": non_working_time_id, "user_id": None},
            rejected_message="",
            preview_message="Ask for confirmation, then call again with confirm=true to delete it.",
            success_message="Non-working time deleted successfully.",
        )
        return self._to_write_result("delete", outcome)

    def _to_write_result(
        self, action: str, outcome: _WriteOutcome[UserNonWorkingTimeSummary | None]
    ) -> UserNonWorkingTimeWriteResult:
        return UserNonWorkingTimeWriteResult(
            action=action,
            state=outcome.state,
            ready=outcome.ready,
            message=outcome.message,
            payload=outcome.payload,
            validation_errors=outcome.validation_errors,
            result=outcome.detail,
            **outcome.identity,
        )
