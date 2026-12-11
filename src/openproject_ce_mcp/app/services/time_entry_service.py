"""Application Service for the Time Entries domain.

Depends on `TimeEntryApi`, `ProjectApi` (for the activity-fallback project
walk), `WorkPackageLookupApi`, `ProjectRefResolver`, `ProjectIdResolver` and
`PrincipalRefResolver` -- NOT
`WorkPackageProjectAllowedBulkCheck` (unlike Relations): no Time Entries path
dereferences an already-known work-package link the way Relations' from/to
sides do. `list_all` and `create` fetch the work package themselves via
`WorkPackageLookupApi.get(...)` and check its OWN `_links.project` directly,
the same pattern `get`/`update`/`delete` use on the time entry's own project
link.

Uses the shared `app/services/_write_outcome.py` state machine (`_finalize_write`),
same as `GridService` -- both go through a `<domain>/form` endpoint with an
identical rejected/preview/committed shape. `_to_write_result` below mirrors
`GridService`'s identical mapper.

Read/write scope reuses `"work_package"` (not a dedicated `"time_entry"`
scope).

`_stamp`/`_stamp_activity` apply hidden-field masking AFTER the adapter's
pure `normalize_time_entry_raw`/`normalize_time_entry_activity_raw`
extraction. `_stamp`'s `comment` handling nulls
`comment`/`comment_truncated`/`comment_length` together when hidden (not
just `comment`) -- leaving truncation metadata visible would indirectly
leak information about a field the caller isn't supposed to see at all.

The `log_own_time`-vs-`log_time` permission-gating asymmetry (GitHub issue
#10): OpenProject's `TimeEntries::CreateContract#allowed_to_log_own?` can
only validate `log_own_time` against a concrete WorkPackage/Meeting entity --
a project-only link falls through to requiring `log_time` instead, silently
denying a caller who only has `log_own_time` but is entitled to log time on
that specific work package. `_resolve_activity_id` threads `work_package_id`
through to `TimeEntryApi.fetch_activities_for_entity`, which sends the
`entity` link (not `project`) whenever a work package is already known --
this ordering must survive byte-for-byte; see that adapter's implementation.

`list_all` filters by the user's id: `PrincipalRefResolver` turns "me", an id or an exact name into
one, and an entry matches by the id in its user link, never by a display name two users can share.
"""

from __future__ import annotations

import dataclasses
import math
import re
from collections.abc import Mapping
from typing import Any

from ...config import Settings
from ...models import (
    ResolvedWorkPackage,
    TimeEntryActivityListResult,
    TimeEntryActivitySummary,
    TimeEntryListResult,
    TimeEntrySummary,
    TimeEntryWriteResult,
)
from ...work_package_reference import is_numeric_ref
from ..api_href import api_href as _api_href
from ..errors import InvalidInputError, NotFoundError, OpenProjectServerError, PermissionDeniedError
from ..offered_values import candidates_clause, offered_clause
from ..pagination import collection_exhausted, effective_limit, fetch_bounded_and_paginate
from ..policies import access, filter_policy, hidden_fields, work_package_target_policy
from ..policies import scope as scope_policy
from ..ports.principal_ref import PrincipalRefResolver
from ..ports.project_api import ProjectApi
from ..ports.project_ref import ProjectIdResolver, ProjectRefResolver
from ..ports.time_entry_api import TimeEntryApi
from ..ports.work_package_lookup_api import WorkPackageLookupApi
from ..ports.work_package_ref import WorkPackageRecordResolver, work_package_ref
from ..resolvers.project_query import fetch_project_page
from ._error_masking import redacted_server_errors
from ._payload_masking import record_payload, stamped_results
from ._work_package_target import check_target
from ._write_outcome import _finalize_write
from .project_scoped_list import SUBJECT_LIMIT
from .project_scoped_list import trim_text as _trim_text

_FALLBACK_ERRORS = (NotFoundError, PermissionDeniedError, OpenProjectServerError)

# Same page-count cap shape as _PROJECT_NAME_SEARCH_MAX_PAGES
# (app/resolvers/project_resolver.py) -- bounds the worst case of a
# total_hours request against an unfiltered, huge time entry collection.
_TOTAL_HOURS_MAX_PAGES = 50

# hours is always a duration (H/M/S), never a calendar span (Y/M/W/D) --
# OpenProject's own writer (DateTimeFormatter#format_duration_from_hours)
# builds it via `Duration.new(seconds: hours * 3600).iso8601`, which can
# still choose a `PnD`/`PnW` form for a large-enough value, so all
# designators are parsed for robustness even though D/W/Y/M are rare here.
_ISO8601_DURATION_PARSE_RE = re.compile(
    r"^P(?:(?P<weeks>\d+(?:\.\d+)?)W"
    r"|(?:(?P<years>\d+(?:\.\d+)?)Y)?(?:(?P<months>\d+(?:\.\d+)?)M)?(?:(?P<days>\d+(?:\.\d+)?)D)?"
    r"(?:T(?:(?P<hours>\d+(?:\.\d+)?)H)?(?:(?P<minutes>\d+(?:\.\d+)?)M)?(?:(?P<seconds>\d+(?:\.\d+)?)S)?)?)$"
)
_SECONDS_PER_UNIT = {
    "weeks": 7 * 86400,
    "years": 365 * 86400,
    "months": 30 * 86400,
    "days": 86400,
    "hours": 3600,
    "minutes": 60,
    "seconds": 1,
}


def _duration_to_seconds(value: str) -> float | None:
    match = _ISO8601_DURATION_PARSE_RE.fullmatch(value)
    if match is None:
        return None
    seconds = sum(float(v) * _SECONDS_PER_UNIT[unit] for unit, v in match.groupdict().items() if v is not None)
    return seconds if math.isfinite(seconds) else None


def _seconds_to_duration(total_seconds: float) -> str:
    hours, remainder = divmod(round(total_seconds), 3600)
    minutes, seconds = divmod(remainder, 60)
    parts = [f"{hours}H" if hours else "", f"{minutes}M" if minutes else "", f"{seconds}S" if seconds else ""]
    body = "".join(parts)
    return f"PT{body}" if body else "PT0S"


# The name and the id of the user show the same person: hiding one hides both.
_USER_ALIASES: dict[str, Any] = {"user": None, "user_id": None}


@stamped_results
@redacted_server_errors("time_entry")
class TimeEntryService:
    def __init__(
        self,
        *,
        api: TimeEntryApi,
        project_api: ProjectApi,
        work_package_lookup_api: WorkPackageLookupApi,
        settings: Settings,
        project_id_to_identifier: Mapping[int, str],
        resolve_project_ref: ProjectRefResolver,
        resolve_project_id: ProjectIdResolver,
        resolve_principal_id: PrincipalRefResolver,
        resolve_work_package_record: WorkPackageRecordResolver,
        api_prefix: str,
    ) -> None:
        self._api = api
        self._project_api = project_api
        self._work_package_lookup_api = work_package_lookup_api
        self._settings = settings
        self._project_id_to_identifier = project_id_to_identifier
        self._resolve_project_ref = resolve_project_ref
        self._resolve_project_id = resolve_project_id
        self._resolve_principal_id = resolve_principal_id
        self._resolve_work_package_record = resolve_work_package_record
        self._api_prefix = api_prefix

    def _stamp(self, summary: TimeEntrySummary) -> TimeEntrySummary:
        if hidden_fields.field_hidden("time_entry", "comment", settings=self._settings):
            summary = dataclasses.replace(summary, comment=None, comment_truncated=False, comment_length=None)
        return hidden_fields.apply_hidden_fields_with_aliases(
            "time_entry", summary, settings=self._settings, aliases=_USER_ALIASES
        )

    def _stamp_activity(self, summary: TimeEntryActivitySummary) -> TimeEntryActivitySummary:
        return hidden_fields.apply_hidden_fields("time_entry_activity", summary, settings=self._settings)

    def _normalize_activity_elements(self, elements: list[Any]) -> list[TimeEntryActivitySummary]:
        # Built once per list: every activity names every project that enables it.
        ids_by_identifier = {identifier: pid for pid, identifier in self._project_id_to_identifier.items()}
        return [
            self._normalize_activity_element(item, ids_by_identifier) for item in elements if isinstance(item, dict)
        ]

    def _normalize_activity_element(
        self, item: dict[str, Any], ids_by_identifier: Mapping[str, int]
    ) -> TimeEntryActivitySummary:
        # OpenProject lists every project the user sees that enables the activity.
        links = item.get("_links", {})
        projects = links.get("projects")
        if isinstance(projects, list):
            covered = [
                link
                for link in projects
                if isinstance(link, dict)
                and scope_policy.project_named_by_link_allowed(
                    link, settings=self._settings, ids_by_identifier=ids_by_identifier
                )
            ]
            item = {**item, "_links": {**links, "projects": covered}}
        return self._stamp_activity(self._api.to_activity_record(item).summary)

    @staticmethod
    def _activity_elements_of_form(form: dict[str, Any]) -> list[Any]:
        schema = form.get("_embedded", {}).get("schema", {})
        activity_field = schema.get("activity", {})
        return activity_field.get("_embedded", {}).get("allowedValues", [])

    async def list_activities(self) -> TimeEntryActivityListResult:
        elements = await self._activity_elements()
        results = self._normalize_activity_elements(elements)
        return TimeEntryActivityListResult(count=len(results), results=results)

    async def _activity_elements(self) -> list[Any]:
        """The raw activity payloads: the global collection when it lists any, else the allowed values of the first
        project form that does."""
        access.ensure_read_enabled("work_package", settings=self._settings)
        payload = await self._api.fetch_activities()
        if payload is not None:
            elements = payload.get("_embedded", {}).get("elements", [])
            if any(isinstance(item, dict) for item in elements):
                return elements

        try:
            offset = 1
            while True:
                page_results, _total, next_offset, _truncated = await fetch_project_page(
                    api=self._project_api,
                    settings=self._settings,
                    search=None,
                    offset=offset,
                    limit=self._settings.max_page_size,
                )
                for project in page_results:
                    try:
                        form = await self._api.fetch_activities_for_entity(project_id=project.id, work_package_id=None)
                    except _FALLBACK_ERRORS:
                        continue
                    elements = self._activity_elements_of_form(form)
                    if any(isinstance(item, dict) for item in elements):
                        return elements
                if next_offset is None:
                    return []
                offset = next_offset
        except _FALLBACK_ERRORS:
            return []

    async def list_all(
        self,
        *,
        project: str | None = None,
        work_package_id: int | str | None = None,
        user: str | None = None,
        spent_on_from: str | None = None,
        spent_on_to: str | None = None,
        offset: int = 1,
        limit: int | None = None,
        include_total_hours: bool = False,
    ) -> TimeEntryListResult:
        access.ensure_read_enabled("work_package", settings=self._settings)
        filter_policy.ensure_filter_allowed(
            "list_time_entries",
            settings=self._settings,
            project=project,
            work_package_id=work_package_id,
            user=user,
            spent_on_from=spent_on_from,
            spent_on_to=spent_on_to,
        )
        resolved_work_package_id: int | None = None
        time_entries_href: str | None = None
        if work_package_id is not None:
            # Fetched directly (not via WorkPackageIdResolver.resolve_id) so the
            # full payload -- specifically _links.timeEntries.href -- survives;
            # resolve_id() only returns the numeric id. Same allowlist check
            # resolve_id() itself applies internally, so read-scope safety is
            # unchanged. The href is OpenProject's own pre-built, version-correct
            # filter for this work package's time entries (its filter key
            # differs across supported OpenProject versions -- entity_id/
            # entity_type vs. the older work_package_id -- so following the
            # server-supplied link avoids needing to detect that ourselves).
            wp_payload = await self._work_package_lookup_api.get(str(work_package_id))
            wp_project_link = wp_payload.get("_links", {}).get("project")
            scope_policy.ensure_project_link_allowed(
                wp_project_link, settings=self._settings, project_id_to_identifier=self._project_id_to_identifier
            )
            resolved_work_package_id = int(wp_payload["id"])
            time_entries_link = wp_payload.get("_links", {}).get("timeEntries")
            if isinstance(time_entries_link, dict):
                href = time_entries_link.get("href")
                if isinstance(href, str) and href:
                    time_entries_href = href

        filter_project_id: int | None = None
        if project is not None:
            project_payload = await self._resolve_project_ref(project)
            filter_project_id = int(project_payload["id"])

        user_id = int(await self._resolve_principal_id(user)) if user is not None else None

        resolved_limit = effective_limit(limit, settings=self._settings)

        async def item_allowed(item: dict[str, Any]) -> bool:
            allowed = scope_policy.project_link_payload_allowed(
                item,
                link_key="project",
                settings=self._settings,
                project_id_to_identifier=self._project_id_to_identifier,
            )
            if not allowed:
                return False
            if filter_project_id is not None:
                project_link = item.get("_links", {}).get("project")
                linked_id = scope_policy.project_id_from_href(
                    project_link.get("href") if isinstance(project_link, dict) else None, settings=self._settings
                )
                if linked_id != filter_project_id:
                    return False
            # The remaining filters (work_package_id/user/spent_on) run
            # against NORMALIZED fields -- normalize once here rather than
            # rebuilding the comparison against raw payload fields.
            normalized = self._api.to_record(item, text_limit=self._settings.text_limit).summary()
            if resolved_work_package_id is not None and not (
                normalized.entity_type == "WorkPackage" and normalized.entity_id == resolved_work_package_id
            ):
                return False
            if user_id is not None:
                user_link = item.get("_links", {}).get("user")
                if scope_policy.id_from_href(user_link.get("href") if isinstance(user_link, dict) else None) != user_id:
                    return False
            if spent_on_from is not None and (normalized.spent_on is None or normalized.spent_on < spent_on_from):
                return False
            return not (spent_on_to is not None and (normalized.spent_on is None or normalized.spent_on > spent_on_to))

        fetch_page = (
            (lambda o, ps: self._api.fetch_page_by_href(time_entries_href, offset=o, page_size=ps))
            if time_entries_href is not None
            else (lambda o, ps: self._api.fetch_page(offset=o, page_size=ps))
        )
        page, total, next_offset, truncated = await fetch_bounded_and_paginate(
            fetch_page=fetch_page,
            normalize=lambda raw: self._stamp(self._api.to_record(raw, text_limit=self._settings.text_limit).summary()),
            item_allowed=item_allowed,
            server_page_size=self._settings.max_page_size,
            offset=offset,
            limit=resolved_limit,
        )
        total_hours: str | None = None
        total_hours_truncated = False
        if include_total_hours:
            total_hours, total_hours_truncated = await self._sum_hours(fetch_page=fetch_page, item_allowed=item_allowed)
        return TimeEntryListResult(
            offset=offset,
            limit=resolved_limit,
            total=total,
            count=len(page),
            next_offset=next_offset,
            truncated=truncated,
            results=page,
            total_hours=total_hours,
            total_hours_truncated=total_hours_truncated,
        )

    async def _sum_hours(
        self,
        *,
        fetch_page: Any,
        item_allowed: Any,
    ) -> tuple[str | None, bool]:
        """Full page-walk over the same filtered collection `list_all` just
        scanned a bounded window of -- there is no server-side sum for time
        entries (unlike list_work_packages's include_sums), so this is the
        only way to get an accurate total. Capped at
        _TOTAL_HOURS_MAX_PAGES: if the walk is cut off before the collection
        is exhausted, total_hours_truncated=True signals the sum is a
        partial one rather than silently under-reporting it as complete.

        Returns (None, False) if `hours` is hidden via
        OPENPROJECT_HIDE_TIME_ENTRY_FIELDS, matching how
        _sum_attachment_sizes treats a hidden file_size_bytes -- otherwise
        total_hours would leak the true summed duration even though every
        per-row `hours` field is already correctly masked by _stamp.
        """
        if hidden_fields.field_hidden("time_entry", "hours", settings=self._settings):
            return None, False
        total_seconds = 0.0
        walk_offset = 1
        page_size = self._settings.max_page_size
        seen_ids: set[Any] = set()
        fetched = 0
        for _ in range(_TOTAL_HOURS_MAX_PAGES):
            raw_page = await fetch_page(walk_offset, page_size)
            elements = [item for item in raw_page.get("_embedded", {}).get("elements", []) if isinstance(item, dict)]
            if not elements:
                return _seconds_to_duration(total_seconds), False
            new_ids = {item.get("id") for item in elements} - seen_ids
            if not new_ids:
                # Server ignored offset/pageSize and returned the same page again.
                return _seconds_to_duration(total_seconds), True
            seen_ids |= new_ids
            for item in elements:
                if item.get("id") not in new_ids or not await item_allowed(item):
                    continue
                summary = self._api.to_record(item, text_limit=self._settings.text_limit).summary()
                seconds = _duration_to_seconds(summary.hours) if summary.hours else None
                if seconds is not None:
                    total_seconds += seconds
            fetched += len(elements)
            if collection_exhausted(raw_page.get("total"), fetched):
                return _seconds_to_duration(total_seconds), False
            walk_offset += 1
        return _seconds_to_duration(total_seconds), True

    async def get(self, time_entry_id: int, *, text_limit: int | None = None) -> TimeEntrySummary:
        access.ensure_read_enabled("work_package", settings=self._settings)
        raw = await self._api.get_raw(time_entry_id)
        project_link = raw.get("_links", {}).get("project")
        scope_policy.ensure_project_link_allowed(
            project_link, settings=self._settings, project_id_to_identifier=self._project_id_to_identifier
        )
        return self._stamp(self._api.to_record(raw, text_limit=text_limit).summary())

    def _guard_write_keys(
        self,
        *,
        project: str | None,
        work_package_id: int | None,
        user: str | None,
        activity: str | None,
        hours: str | None,
        spent_on: str | None,
        start_time: str | None,
        comment: str | None,
        ongoing: bool | None,
        until: bool,
    ) -> None:
        """Refuses a write that sends a key whose owner is hidden, before any lookup that only serves that key. With
        `until` the hours are computed from the end time and an update sends `ongoing=False` itself, so those two keys
        are guarded under the send that carries them."""
        if hours is not None:
            if until:
                hidden_fields.ensure_payload_key_writable(
                    "time_entry", "hours", send="derived", settings=self._settings
                )
            else:
                hidden_fields.ensure_payload_key_writable("time_entry", "hours", send="caller", settings=self._settings)
        if spent_on is not None:
            hidden_fields.ensure_payload_key_writable("time_entry", "spentOn", settings=self._settings)
        if start_time is not None:
            hidden_fields.ensure_payload_key_writable("time_entry", "startTime", settings=self._settings)
        if comment is not None:
            hidden_fields.ensure_payload_key_writable("time_entry", "comment", settings=self._settings)
        if ongoing is not None:
            if until:
                hidden_fields.ensure_payload_key_writable(
                    "time_entry", "ongoing", send="constant", settings=self._settings
                )
            else:
                hidden_fields.ensure_payload_key_writable(
                    "time_entry", "ongoing", send="caller", settings=self._settings
                )
        if work_package_id is not None:
            hidden_fields.ensure_payload_key_writable("time_entry", "_links.workPackage", settings=self._settings)
        elif project is not None:
            hidden_fields.ensure_payload_key_writable("time_entry", "_links.project", settings=self._settings)
        if user is not None:
            hidden_fields.ensure_payload_key_writable("time_entry", "_links.user", settings=self._settings)
        if activity is not None:
            hidden_fields.ensure_payload_key_writable("time_entry", "_links.activity", settings=self._settings)

    async def _build_write_payload(
        self,
        *,
        project: str | None,
        work_package_id: int | None,
        user: str | None,
        activity: str | None,
        hours: str | None,
        spent_on: str | None,
        start_time: str | None,
        comment: str | None,
        ongoing: bool | None,
        activity_project_id: int | None,
        until: bool,
    ) -> dict[str, Any]:
        self._guard_write_keys(
            project=project,
            work_package_id=work_package_id,
            user=user,
            activity=activity,
            hours=hours,
            spent_on=spent_on,
            start_time=start_time,
            comment=comment,
            ongoing=ongoing,
            until=until,
        )
        payload: dict[str, Any] = {}
        links: dict[str, dict[str, str]] = {}

        if hours is not None:
            payload["hours"] = hours
        if spent_on is not None:
            payload["spentOn"] = spent_on
        # end_time is deliberately never sent: OpenProject's own API schema marks
        # it read-only (schema :end_time, writable: false in
        # time_entry_schema_representer.rb -- it's computed from start_time +
        # hours), and the server representer has no end_time= setter at all, so
        # writing it raises a NoMethodError server-side (GitHub issue #17).
        if start_time is not None:
            payload["startTime"] = start_time
        if comment is not None:
            payload["comment"] = {"format": "markdown", "raw": comment}
        if ongoing is not None:
            payload["ongoing"] = ongoing
        if work_package_id is not None:
            # `workPackage`, not `entity`: both set the same underlying
            # server-side entity attribute on 16.6+ (verified in source: the
            # workPackage setter literally calls the entity setter), but the
            # `entity` link key itself doesn't exist before 16.6 and is
            # silently dropped there -- see httpx_time_entry_api.py's
            # fetch_activities_for_entity for the detail.
            links["workPackage"] = {"href": _api_href(f"work_packages/{work_package_id}", api_prefix=self._api_prefix)}
        elif project is not None:
            project_id = await self._resolve_project_id(project)
            links["project"] = {"href": _api_href(f"projects/{project_id}", api_prefix=self._api_prefix)}
        if user is not None:
            user_id = await self._resolve_principal_id(user)
            links["user"] = {"href": _api_href(f"users/{user_id}", api_prefix=self._api_prefix)}
        if activity is not None:
            activity_id = await self._resolve_activity_id(
                activity, project_id=activity_project_id, work_package_id=work_package_id
            )
            links["activity"] = {
                "href": _api_href(f"time_entries/activities/{activity_id}", api_prefix=self._api_prefix)
            }
        if links:
            payload["_links"] = links
        return payload

    async def _resolve_activity_id(
        self, activity_ref: str, *, project_id: int | None = None, work_package_id: int | None = None
    ) -> str:
        if is_numeric_ref(activity_ref):
            return activity_ref
        if project_id is not None:
            form = await self._api.fetch_activities_for_entity(project_id=project_id, work_package_id=work_package_id)
            elements = self._activity_elements_of_form(form)
        else:
            elements = await self._activity_elements()
        # Matched by the raw name: the display label of a nameless activity must never match.
        activities = self._normalize_activity_elements(elements)
        raw_names = [self._api.to_activity_record(item).lookup_name for item in elements if isinstance(item, dict)]
        matches = [
            item
            for item, raw_name in zip(activities, raw_names, strict=True)
            if raw_name.casefold() == activity_ref.casefold()
        ]
        if not matches:
            raise InvalidInputError(
                f"OpenProject time entry activity '{activity_ref}' was not found."
                + offered_clause((item.name for item in activities), plural="activities")
            )
        if len(matches) > 1:
            raise InvalidInputError(
                f"OpenProject time entry activity '{activity_ref}' is ambiguous. Pass a numeric activity id."
                + candidates_clause((item.id, item.name) for item in matches)
            )
        return str(matches[0].id)

    async def create(
        self,
        *,
        project: str | None = None,
        work_package_id: int | str | None = None,
        user: str | None = None,
        activity: str,
        hours: str,
        spent_on: str,
        start_time: str | None = None,
        comment: str | None = None,
        ongoing: bool | None = None,
        expect_display_id: str | None = None,
        until: bool = False,
        confirm: bool = False,
    ) -> TimeEntryWriteResult:
        if until and ongoing is not None:
            raise ValueError("An until create computes its hours and takes no ongoing value.")
        work_package_target_policy.ensure_expectation_usable(expect_display_id, settings=self._settings)
        work_package_target_policy.ensure_expectation_has_reference(
            expect_display_id, reference_given=work_package_id is not None
        )
        project_name: str | None = None
        activity_project_id: int | None = None
        work_package_numeric_id: int | None = None
        target = None
        if project is not None:
            project_payload = await self._resolve_project_ref(project, write=True)
            project_name = _trim_text(project_payload.get("name"), limit=SUBJECT_LIMIT)
            activity_project_id = int(project_payload["id"])
        if work_package_id is not None:
            work_package_reference = work_package_ref(work_package_id)
            work_package_payload = await self._work_package_lookup_api.get(work_package_reference)
            scope_policy.ensure_project_write_link_allowed(
                work_package_payload.get("_links", {}).get("project"),
                settings=self._settings,
                project_id_to_identifier=self._project_id_to_identifier,
            )
            work_package_numeric_id = int(work_package_payload["id"])
            target = await check_target(
                work_package_reference,
                payload=work_package_payload,
                resolve_expected=lambda expected: self._resolve_work_package_record(expected, write=True),
                settings=self._settings,
                expect_display_id=expect_display_id,
            )
            work_package_project_link = work_package_payload.get("_links", {}).get("project")
            wp_project_title, wp_project_id = self._api.project_link_title_and_id(work_package_project_link)
            if project_name is None:
                project_name = wp_project_title
            if activity_project_id is None:
                activity_project_id = wp_project_id
        payload = await self._build_write_payload(
            project=project,
            work_package_id=work_package_numeric_id,
            user=user,
            activity=activity,
            hours=hours,
            spent_on=spent_on,
            start_time=start_time,
            comment=comment,
            ongoing=ongoing,
            activity_project_id=activity_project_id,
            until=until,
        )
        form = await self._api.validate_create(payload)
        parsed = self._api.parse_form_result(form)
        outcome = await _finalize_write(
            confirm=confirm,
            entity="time_entry",
            settings=self._settings,
            payload=parsed.payload,
            validation_errors=parsed.validation_errors,
            identity={"time_entry_id": None, "project": project_name},
            ensure_write_enabled=lambda: access.ensure_write_enabled("work_package", settings=self._settings),
            commit=self._api.create,
            committed_identity=lambda record: {
                "time_entry_id": record.summary().id,
                "project": record.summary().project,
            },
            rejected_message="OpenProject rejected the proposed time entry. Fix the validation errors before confirming.",
            preview_message="OpenProject validated the time entry. Ask for confirmation, then call again with confirm=true to create it.",
            success_message="Time entry created successfully.",
        )
        return self._to_write_result("create", outcome, target)

    async def update(
        self,
        *,
        time_entry_id: int,
        user: str | None = None,
        activity: str | None = None,
        hours: str | None = None,
        spent_on: str | None = None,
        start_time: str | None = None,
        comment: str | None = None,
        ongoing: bool | None = None,
        until: bool = False,
        confirm: bool = False,
    ) -> TimeEntryWriteResult:
        if until:
            if hours is None or ongoing is not None:
                raise ValueError("An until update computes its hours and sets ongoing itself.")
            ongoing = False
        current = await self._api.get_raw(time_entry_id)
        project_link = current.get("_links", {}).get("project")
        scope_policy.ensure_project_write_link_allowed(
            project_link, settings=self._settings, project_id_to_identifier=self._project_id_to_identifier
        )
        project_name, project_id = self._api.project_link_title_and_id(project_link)
        payload = await self._build_write_payload(
            project=None,
            work_package_id=None,
            user=user,
            activity=activity,
            hours=hours,
            spent_on=spent_on,
            start_time=start_time,
            comment=comment,
            ongoing=ongoing,
            activity_project_id=project_id,
            until=until,
        )
        form = await self._api.validate_update(time_entry_id, payload)
        parsed = self._api.parse_form_result(form)
        outcome = await _finalize_write(
            confirm=confirm,
            entity="time_entry",
            settings=self._settings,
            payload=parsed.payload,
            validation_errors=parsed.validation_errors,
            identity={"time_entry_id": time_entry_id, "project": project_name},
            ensure_write_enabled=lambda: access.ensure_write_enabled("work_package", settings=self._settings),
            commit=lambda p: self._api.update(time_entry_id, p),
            committed_identity=lambda record: {
                "time_entry_id": record.summary().id,
                "project": record.summary().project,
            },
            rejected_message="OpenProject rejected the proposed time entry changes. Fix the validation errors before confirming.",
            preview_message="OpenProject validated the time entry. Ask for confirmation, then call again with confirm=true to update it.",
            success_message="Time entry updated successfully.",
        )
        return self._to_write_result("update", outcome)

    def _to_write_result(
        self, action: str, outcome: Any, target: ResolvedWorkPackage | None = None
    ) -> TimeEntryWriteResult:
        return TimeEntryWriteResult(
            action=action,
            state=outcome.state,
            ready=outcome.ready,
            message=outcome.message,
            payload=outcome.payload,
            validation_errors=outcome.validation_errors,
            result=self._stamp(outcome.detail.summary()) if outcome.detail else None,
            target=target,
            **outcome.identity,
        )

    async def delete(self, *, time_entry_id: int, confirm: bool = False) -> TimeEntryWriteResult:
        current = await self._api.get_raw(time_entry_id)
        project_link = current.get("_links", {}).get("project")
        scope_policy.ensure_project_write_link_allowed(
            project_link, settings=self._settings, project_id_to_identifier=self._project_id_to_identifier
        )
        detail = self._stamp(self._api.to_record(current, text_limit=self._settings.text_limit).summary())
        payload = record_payload(detail, id="id", hours="hours", spentOn="spent_on")

        async def _commit(p: dict[str, Any]) -> None:
            await self._api.delete(time_entry_id)

        outcome = await _finalize_write(
            entity="time_entry",
            settings=self._settings,
            confirm=confirm,
            payload=payload,
            record_built_payload=True,
            validation_errors={},
            identity={"time_entry_id": detail.id, "project": detail.project},
            ensure_write_enabled=lambda: access.ensure_write_enabled("work_package", settings=self._settings),
            commit=_commit,
            committed_identity=lambda d: {"time_entry_id": detail.id, "project": detail.project},
            rejected_message="",
            preview_message="OpenProject found the time entry. Ask for confirmation, then call again with confirm=true to delete it.",
            success_message="Time entry deleted successfully.",
            preview_detail=detail,
        )
        return TimeEntryWriteResult(
            action="delete",
            state=outcome.state,
            ready=outcome.ready,
            message=outcome.message,
            payload=outcome.payload,
            validation_errors=outcome.validation_errors,
            result=outcome.detail,
            **outcome.identity,
        )
