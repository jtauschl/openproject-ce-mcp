"""Application Service for the Notifications domain.

Depends on the `NotificationApi` Protocol (never `HttpxNotificationApi`
concretely -- enforced by the architecture-boundary test) and on
`WorkPackageProjectAllowedCheck` -- the same seam Reminders' `list_all()`
uses, for the identical reason: `list_all()` fans out across N *different*
work packages (one per notification that has a work-package resource link
but no project link of its own), not a single anchor.

No `to_detail`, no Policy module: `NotificationSummary` is the only
normalized shape this domain has, and `list_all()`'s per-record allowlist
check is a three-way branch that itself does I/O (a conditional work-package
fetch) -- `app/policies/` is documented as pure, no I/O, so this belongs in
the Service, matching Reminders' precedent exactly:

- a project link present -> `scope.project_link_payload_allowed` (no I/O).
- no project link, but a work-package resource link -> resolve via the work
  package itself, using `WorkPackageProjectAllowedCheck` +
  `WorkPackageAllowedContext` (a request-scoped cache avoiding a redundant
  fetch if two notifications happen to reference the same work package).
- neither link present -> genuinely personal/global, passes through
  unchecked.

`_rescan_and_skip`'s restrictive-scope path resolves each server page's
work-package hrefs concurrently via `WorkPackageProjectAllowedBulkCheck`
(`_resolve_page_allowed`) instead of one `WorkPackageProjectAllowedCheck`
call per record -- the skip-counting/`limit + 1`-lookahead consumption logic
itself is unchanged, it just reads pre-resolved `bool | Exception` outcomes.

`mark_read()`/`mark_all_read()` each stay a single flat method (not the
shared `_write_outcome.py` state machine): neither goes through a
`<domain>/form` endpoint, and OpenProject's response carries no body to
report back as `result` -- `_finalize_write` assumes a form-produced
`payload`/`validation_errors` pair this domain's flat, bodyless POST doesn't
have. Both share the identical `NotificationMarkResult` shape, but that
alone is not the criterion the runbook uses (2+ write actions sharing a
`<domain>/form`-shaped result) -- matching Emoji Reactions'/Watchers'
single-flat-method precedent for the same reason.

Read/write scope uses `"personal"` (not `"work_package"` or a dedicated
`"notification"` scope).

Both writes also honor `OPENPROJECT_READ_PROJECTS`, since marking a
notification read is acting on what it is about. Under a restricted scope
`mark_read()` first reads the notification and applies the list path's
decision, except that a notification with neither a project nor a
work-package link is refused rather than passed through: a write must not
inherit the read path's leniency. The check runs before the preview return,
so a preview never promises a write that the confirmed call refuses.
`mark_all_read()` narrows the server-side bulk update to the readable
projects (`ReadableProjects`) instead of listing and marking one by one, so
its cost does not grow with the inbox and the update stays one atomic
request. Under `*` both behave as without an allowlist.

`mark_read()`/`mark_all_read()` both call `access.ensure_write_enabled("personal",
...)` unconditionally, BEFORE the `if not confirm:` preview return -- not gated
inside the confirmed branch like Document's update(). Matches User
Preferences' identical documented choice for the same reason: a caller
without personal-write can't even preview either action, and gating only the
confirmed branch would silently loosen that preview-time behavior.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import NoReturn

from ... import policy_observation
from ...config import Settings
from ...models import (
    NotificationDetail,
    NotificationListResult,
    NotificationMarkResult,
    NotificationSummary,
)
from ..errors import ProjectScopeDeniedError
from ..pagination import effective_limit
from ..policies import access, filter_policy, hidden_fields
from ..policies import scope as scope_policy
from ..ports.notification_api import NotificationApi, NotificationRecord
from ..ports.readable_projects import ReadableProjects
from ..ports.work_package_ref import WorkPackageProjectAllowedBulkCheck
from ..ports.work_package_resolution import WorkPackageAllowedContext
from ._error_masking import redacted_server_errors
from ._payload_masking import stamped_results

_NOTIFICATION_READ_DENIED = "OpenProject access to this notification is disabled by OPENPROJECT_READ_PROJECTS."
_NO_READABLE_PROJECT = (
    "OpenProject access to notifications is disabled by OPENPROJECT_READ_PROJECTS: it covers no readable project."
)


# What a detail value shows, and the hide setting that governs it: a date of the work package, or the note of the
# reminder. A value this table does not know is never passed on.
_DETAIL_HIDE_FIELDS: dict[str, tuple[tuple[str, str], ...]] = {
    "startDate": (("work_package", "start_date"),),
    "dueDate": (("work_package", "due_date"),),
    "date": (("work_package", "start_date"), ("work_package", "due_date")),
    "note": (("reminder", "note"),),
}


@stamped_results
@redacted_server_errors("notification")
class NotificationService:
    def __init__(
        self,
        *,
        api: NotificationApi,
        settings: Settings,
        project_id_to_identifier: Mapping[int, str],
        work_package_project_allowed_bulk: WorkPackageProjectAllowedBulkCheck,
        readable_projects: ReadableProjects,
    ) -> None:
        self._api = api
        self._settings = settings
        self._project_id_to_identifier = project_id_to_identifier
        self._work_package_project_allowed_bulk = work_package_project_allowed_bulk
        self._readable_projects = readable_projects

    async def list_all(
        self, *, unread_only: bool = False, limit: int | None = None, offset: int = 1
    ) -> NotificationListResult:
        access.ensure_read_enabled("personal", settings=self._settings)
        filter_policy.ensure_filter_allowed("list_notifications", settings=self._settings, unread_only=unread_only)
        resolved_limit = effective_limit(limit, settings=self._settings)
        if scope_policy.scope_allows_all(self._settings.read_projects):
            page = await self._api.list_all(unread_only=unread_only, offset=offset, limit=resolved_limit)
            # A missing project_link is fine under a wide-open scope
            # (resolved via the work-package branch or genuinely personal/
            # global, same as the restrictive path), but a structurally
            # malformed one is never legitimate -- filter it out even here,
            # without paying for the more expensive per-record allowlist
            # candidate-matching, which a wide-open scope doesn't need.
            records = [
                record
                for record in page.records
                if scope_policy.classify_project_link(record.project_link, settings=self._settings)
                is not scope_policy.LinkState.MALFORMED
            ]
            total = page.total
            truncated = not page.exhausted
        else:
            records, total, truncated = await self._rescan_and_skip(
                unread_only=unread_only, offset=offset, limit=resolved_limit
            )
        # .summary() is called only AFTER filtering -- "filter raw, normalize
        # survivors" (see NotificationRecord's docstring for why this must
        # stay lazy).
        results = [self._stamp(record.summary()) for record in records]
        return NotificationListResult(
            count=len(results),
            total=total,
            truncated=truncated,
            next_offset=offset + 1 if truncated else None,
            results=results,
        )

    async def _rescan_and_skip(
        self, *, unread_only: bool, offset: int, limit: int
    ) -> tuple[list[NotificationRecord], int, bool]:
        """Re-scan server pages from the start, skipping already-seen allowed
        matches, until `limit + 1` allowed records are collected (or the
        server collection is genuinely exhausted) -- same re-scan-and-skip
        shape as `app/resolvers/project_query.fetch_project_page`, needed for
        the same reason: a restrictive read scope means a server page's
        allowed subset can run dry before the caller's own requested page
        size does, without the server collection itself being exhausted. A
        filtered-empty server page does NOT prove no further allowed
        notifications exist on later pages, so a single page is never treated
        as conclusive.

        Collects one extra (`limit + 1`) allowed record before deciding
        `truncated`, matching every sibling scan helper
        (`fetch_bounded_and_paginate`/`scan_and_paginate`/
        `scan_records_and_paginate`): this confirms a genuine next match
        exists beyond the requested window before `truncated`/`next_offset`
        are set, rather than merely noticing the window filled up -- a
        follow-up call using a falsely promised `next_offset` would silently
        return nothing.

        Per-page allowlist resolution is batched: every raw record's
        candidate work-package href is collected up front and resolved in
        one bulk call via `_work_package_project_allowed_bulk`, instead of
        awaiting a per-record check one record at a time -- the
        skip-counting/limit+1-lookahead consumption loop below is otherwise
        structurally unchanged, it just reads pre-resolved outcomes.
        """
        skip_count = (offset - 1) * limit
        skipped = 0
        results: list[NotificationRecord] = []
        cache = WorkPackageAllowedContext()
        server_offset = 1
        server_page_size = self._settings.max_page_size

        while len(results) <= limit:
            page = await self._api.list_all(unread_only=unread_only, offset=server_offset, limit=server_page_size)
            if not page.records:
                break

            outcomes = await self._resolve_page_allowed(page.records, cache=cache)

            for record, outcome in zip(page.records, outcomes, strict=True):
                if isinstance(outcome, Exception):
                    # Every record reached by this loop iteration -- skip
                    # window or not -- is one the sequential control flow
                    # would genuinely check too (the skip counter only skips
                    # already-confirmed ALLOWED records, it does not skip the
                    # check itself; and the loop only stops once the
                    # (limit+1)-th allowed record is actually found and
                    # appended, via the `break` below -- not merely once
                    # `len(results) == limit`). So a speculative failure here
                    # always raises; only outcomes for records the loop never
                    # reaches at all (a later record on this page, once the
                    # break already fired) are silently discarded, same as
                    # `fetch_bounded_and_paginate`/`scan_and_paginate`.
                    raise outcome
                if not outcome:
                    continue
                if skipped < skip_count:
                    skipped += 1
                    continue
                results.append(record)
                if len(results) > limit:
                    # The (limit + 1)-th allowed record proves at least one
                    # more match exists beyond the requested page -- stop
                    # immediately, without checking the rest of this page or
                    # server exhaustion.
                    break

            if len(results) > limit:
                break
            if page.exhausted:
                break
            server_offset += 1

        truncated = len(results) > limit
        if truncated:
            results = results[:limit]
        return results, len(results), truncated

    async def _resolve_page_allowed(
        self, records: list[NotificationRecord], *, cache: WorkPackageAllowedContext
    ) -> list[bool | Exception]:
        """Page-batching allowlist resolution: collect every record's
        candidate work-package href (records with their own `project_link`,
        or neither kind of link, need no I/O and are resolved synchronously)
        and resolve the rest concurrently in one bulk call, using the same
        three-way branch described in this module's docstring, just
        resolving a whole page's work-package hrefs together instead of one
        record at a time.
        """
        hrefs: list[str] = []
        for record in records:
            if record.project_link is not None:
                continue
            resource_href = _work_package_href(record)
            if resource_href is not None:
                hrefs.append(resource_href)
        bulk_outcomes = await self._work_package_project_allowed_bulk(hrefs, context=cache) if hrefs else {}

        results: list[bool | Exception] = []
        for record in records:
            if record.project_link is not None:
                results.append(
                    scope_policy.project_link_payload_allowed(
                        {"_links": {"project": record.project_link}},
                        link_key="project",
                        settings=self._settings,
                        project_id_to_identifier=self._project_id_to_identifier,
                    )
                )
                continue
            resource_href = _work_package_href(record)
            if resource_href is not None:
                results.append(bulk_outcomes[resource_href])
                continue
            results.append(True)  # no project link and no work-package resource link: genuinely personal/global
        return results

    def _stamp(self, summary: NotificationSummary) -> NotificationSummary:
        return hidden_fields.apply_hidden_fields("notification", summary, settings=self._settings)

    async def _ensure_readable(self, notification_id: int) -> None:
        await self._ensure_record_readable(await self._api.get(notification_id))

    async def _ensure_record_readable(self, record: NotificationRecord) -> None:
        if record.project_link is None and _work_package_href(record) is None:
            _deny_read(_NOTIFICATION_READ_DENIED)
        (outcome,) = await self._resolve_page_allowed([record], cache=WorkPackageAllowedContext())
        if isinstance(outcome, Exception):
            raise outcome
        if not outcome:
            # The project check already recorded project_scope; a work package 404 records nothing.
            policy_observation.record_policy_decision("project_scope_read_denied")
            raise ProjectScopeDeniedError(_NOTIFICATION_READ_DENIED)

    async def get(self, notification_id: int) -> NotificationDetail:
        access.ensure_read_enabled("personal", settings=self._settings)
        record = await self._api.get(notification_id)
        if scope_policy.scope_allows_all(self._settings.read_projects):
            # As on the list path: a missing link is fine under a wide-open scope, a malformed one never is.
            if (
                scope_policy.classify_project_link(record.project_link, settings=self._settings)
                is scope_policy.LinkState.MALFORMED
            ):
                _deny_read(_NOTIFICATION_READ_DENIED)
        else:
            await self._ensure_record_readable(record)
        return self._stamp_detail(record.detail())

    def _stamp_detail(self, detail: NotificationDetail) -> NotificationDetail:
        shown = [
            value
            for value in detail.details
            if (hide_fields := _DETAIL_HIDE_FIELDS.get(value.property)) is not None
            and not any(
                hidden_fields.field_hidden(entity, field_name, settings=self._settings)
                for entity, field_name in hide_fields
            )
        ]
        return hidden_fields.apply_hidden_fields(
            "notification", replace(detail, details=shown), settings=self._settings
        )

    async def mark_read(self, notification_id: int, *, confirm: bool = False) -> NotificationMarkResult:
        return await self._mark(notification_id, read=True, confirm=confirm)

    async def mark_unread(self, notification_id: int, *, confirm: bool = False) -> NotificationMarkResult:
        return await self._mark(notification_id, read=False, confirm=confirm)

    async def mark_all_read(self, *, confirm: bool = False) -> NotificationMarkResult:
        return await self._mark_all(read=True, confirm=confirm)

    async def mark_all_unread(self, *, confirm: bool = False) -> NotificationMarkResult:
        return await self._mark_all(read=False, confirm=confirm)

    async def _mark(self, notification_id: int, *, read: bool, confirm: bool) -> NotificationMarkResult:
        access.ensure_write_enabled("personal", settings=self._settings)
        if not scope_policy.scope_allows_all(self._settings.read_projects):
            await self._ensure_readable(notification_id)
        state = "read" if read else "unread"
        if read:
            hidden_fields.ensure_payload_key_writable("notification", "action.mark_read", settings=self._settings)
        else:
            hidden_fields.ensure_payload_key_writable("notification", "action.mark_unread", settings=self._settings)
        if not confirm:
            # No OpenProject dry-run endpoint exists for this action -- this
            # is a client-side preview only: ready=True means the request is
            # valid and will be sent once confirmed, not that OpenProject has
            # already validated it.
            return NotificationMarkResult(
                action=f"mark_{state}",
                state="preview",
                ready=True,
                message=(f"Ask for confirmation, then call again with confirm=true to mark the notification {state}."),
                notification_id=notification_id,
            )
        await (self._api.mark_read if read else self._api.mark_unread)(notification_id)
        return NotificationMarkResult(
            action=f"mark_{state}",
            state="confirmed",
            ready=True,
            message=f"Notification marked {state}.",
            notification_id=notification_id,
        )

    async def _mark_all(self, *, read: bool, confirm: bool) -> NotificationMarkResult:
        access.ensure_write_enabled("personal", settings=self._settings)
        state = "read" if read else "unread"
        if read:
            hidden_fields.ensure_payload_key_writable("notification", "action.mark_all_read", settings=self._settings)
        else:
            hidden_fields.ensure_payload_key_writable("notification", "action.mark_all_unread", settings=self._settings)
        allows_all = scope_policy.scope_allows_all(self._settings.read_projects)
        covered = "" if allows_all else " about projects OPENPROJECT_READ_PROJECTS covers"
        current = "unread" if read else "read"
        if not confirm:
            return NotificationMarkResult(
                action=f"mark_all_{state}",
                state="preview",
                ready=True,
                message=(
                    f"Marks all currently {current} notifications{covered} {state}. Ask for confirmation, "
                    "then call again with confirm=true to apply it."
                ),
                notification_id=None,
            )
        project_ids: frozenset[int] | None = None
        if not allows_all:
            project_ids = await self._readable_projects.current_readable_project_ids()
            if not project_ids:
                _deny_read(_NO_READABLE_PROJECT)
        await (self._api.mark_all_read if read else self._api.mark_all_unread)(project_ids=project_ids)
        return NotificationMarkResult(
            action=f"mark_all_{state}",
            state="confirmed",
            ready=True,
            message=f"All {current} notifications{covered} marked {state}.",
            notification_id=None,
        )


def _deny_read(message: str) -> NoReturn:
    # No project is in question here (a notification without links, or no
    # readable project at all), so no scope.py check has recorded one.
    policy_observation.record_project_scope(None)
    policy_observation.record_policy_decision("project_scope_read_denied")
    raise ProjectScopeDeniedError(message)


def _work_package_href(record: NotificationRecord) -> str | None:
    href = record.resource_link.get("href") if isinstance(record.resource_link, dict) else None
    return href if isinstance(href, str) and "work_packages/" in href else None
