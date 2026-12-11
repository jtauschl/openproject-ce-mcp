"""Application Service for the Watchers domain.

Depends on the `WatcherApi` Protocol (never `HttpxWatcherApi` concretely --
enforced by the architecture-boundary test) and on `WorkPackageRecordResolver`.
Unlike File Links (which needs a second Port for `delete()`'s raw-payload
fetch, because the id there is already a concrete int derived from a
container link, not a caller-supplied reference), Watchers' `add`/`remove`
both take a genuine caller-supplied work-package reference that needs
resolving -- a cleaner fit for `WorkPackageRecordResolver(ref, write=True)`:
`resolve_record` already fetches the work package and enforces the WRITE
allowlist against its project link in a single seam call.

No `to_detail`, no Policy module: `list()`'s scoping is entirely delegated to
`WorkPackageRecordResolver` (read-scoped); `add()`/`remove()`'s scoping is
entirely delegated to the same seam (write-scoped). Neither method filters a
list of records against a per-record project-link predicate.

`add()` and `remove()` each stay a single flat method (not the shared
`_write_outcome.py` state machine), modeled on `ProjectService.set_favorite`'s
no-form toggle shape: their preview payloads are NOT symmetric (`add`'s
preview needs a real `WatcherSummary`, fetched via a user lookup; `remove`'s
preview has `result=None`), which the generic `_finalize_write` (always
`detail=None` in preview) doesn't fit.

Read/write scope reuses `"work_package"` (not a dedicated `"watcher"` scope).
"""

from __future__ import annotations

from ...config import Settings
from ...models import WatcherListResult, WatcherSummary, WatcherWriteResult
from ..policies import access, hidden_fields
from ..ports.watcher_api import WatcherApi
from ..ports.work_package_ref import WorkPackageRecordResolver
from ._error_masking import redacted_server_errors
from ._payload_masking import stamped_results
from ._work_package_target import resolved_target


@stamped_results
@redacted_server_errors("watcher")
class WatcherService:
    def __init__(
        self,
        *,
        api: WatcherApi,
        settings: Settings,
        resolve_work_package_record: WorkPackageRecordResolver,
    ) -> None:
        self._api = api
        self._settings = settings
        self._resolve_work_package_record = resolve_work_package_record

    def _stamp(self, summary: WatcherSummary) -> WatcherSummary:
        return hidden_fields.apply_hidden_fields("watcher", summary, settings=self._settings)

    async def list_for_work_package(self, work_package_id: int | str) -> WatcherListResult:
        access.ensure_read_enabled("work_package", settings=self._settings)
        # Resolving the id already confirms the anchor work package itself is
        # allowed against OPENPROJECT_READ_PROJECTS before its watchers are
        # fetched.
        resolved_id = (await self._resolve_work_package_record(work_package_id, write=False)).id
        summaries = await self._api.list_for_work_package(resolved_id)
        results = [self._stamp(summary) for summary in summaries]
        return WatcherListResult(count=len(results), results=results)

    async def add(
        self,
        work_package_id: int | str,
        user_id: int,
        *,
        expect_display_id: str | None = None,
        confirm: bool = False,
    ) -> WatcherWriteResult:
        # write=True enforces OPENPROJECT_WRITE_PROJECTS against the resolved
        # work package's own project, before any preview or mutation -- this
        # check runs unconditionally, even on a confirm=False preview call.
        record, target = await resolved_target(
            work_package_id,
            resolve=self._resolve_work_package_record,
            settings=self._settings,
            expect_display_id=expect_display_id,
        )
        resolved_id = record.id
        hidden_fields.ensure_payload_key_writable("watcher", "_links.user", settings=self._settings)
        if not confirm:
            watcher = self._stamp(await self._api.get_user(user_id))
            return WatcherWriteResult(
                action="add",
                state="preview",
                ready=True,
                message="OpenProject is ready to add the watcher. Ask for confirmation, then call again with confirm=true.",
                work_package_id=resolved_id,
                watcher_user_id=user_id,
                validation_errors={},
                result=watcher,
                target=target,
            )
        access.ensure_write_enabled("work_package", settings=self._settings)
        watcher = self._stamp(await self._api.add(resolved_id, user_id))
        return WatcherWriteResult(
            action="add",
            state="confirmed",
            ready=True,
            message="Watcher added successfully.",
            work_package_id=resolved_id,
            watcher_user_id=user_id,
            validation_errors={},
            result=watcher,
            target=target,
        )

    async def remove(
        self,
        work_package_id: int | str,
        user_id: int,
        *,
        expect_display_id: str | None = None,
        confirm: bool = False,
    ) -> WatcherWriteResult:
        record, target = await resolved_target(
            work_package_id,
            resolve=self._resolve_work_package_record,
            settings=self._settings,
            expect_display_id=expect_display_id,
        )
        resolved_id = record.id
        if not confirm:
            return WatcherWriteResult(
                action="remove",
                state="preview",
                ready=True,
                message="OpenProject is ready to remove the watcher. Ask for confirmation, then call again with confirm=true.",
                work_package_id=resolved_id,
                watcher_user_id=user_id,
                validation_errors={},
                result=None,
                target=target,
            )
        access.ensure_write_enabled("work_package", settings=self._settings)
        await self._api.remove(resolved_id, user_id)
        return WatcherWriteResult(
            action="remove",
            state="confirmed",
            ready=True,
            message="Watcher removed successfully.",
            work_package_id=resolved_id,
            watcher_user_id=user_id,
            validation_errors={},
            result=None,
            target=target,
        )
