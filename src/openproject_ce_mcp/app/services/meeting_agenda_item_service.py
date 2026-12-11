"""Application Service for the Meeting Agenda Items domain.

Depends on `MeetingAgendaItemApi` (its own domain Port), `MeetingApi` (a
second, cross-domain Port -- the precedent this project already established
for WorkPackageService->ActivityApi/FileLinkService->WorkPackageLookupApi:
an agenda item has no project of its own, only a parent Meeting, so its
allowlist check walks through the parent), and `WorkPackageRecordResolver`
(resolving an optional `work_package_id` write-target reference). Reuses the
`"meeting"` scope, not a dedicated `"meeting_agenda_item"` scope -- all five
sub-resources in this batch share one scope pair.

`get`/`update`/`delete` take a bare `agenda_item_id` (matching the global
`meeting_agenda_items/{id}` route shape) -- each fetches the record first via
`api.get()`, extracts `meeting_id` from the returned summary, then checks the
allowlist against the PARENT MEETING's project (fetched via `meeting_api`).
This is safe fetch-then-check, NOT the Wiki-Page-Links-style two-argument
"verify caller-supplied parent" pattern: OpenProject's own global-namespace
route already does an authoritative
`MeetingAgendaItem.joins(meeting: :project).merge(Meeting.visible).find(id)`
server-side (verified against source), so the fetched `meeting_id` is not a
caller-supplied claim needing independent cross-verification -- there is no
caller-supplied parent id on these bare-id calls at all.

`list_for_meeting`/`list_for_work_package` are UNPAGINATED upstream (verified:
neither underlying route accepts offset/pageSize) -- limit/offset are applied
client-side via `paginate_client`, not `scan_records_and_paginate`/
`paginate_all` (both assume a re-fetchable paged fetcher, which doesn't
exist here).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from typing import Any

from ...config import Settings
from ...models import (
    BulkMeetingAgendaItemRow,
    BulkMeetingAgendaItemWriteResult,
    MeetingAgendaItemListResult,
    MeetingAgendaItemSummary,
    MeetingAgendaItemWriteResult,
    ResolvedWorkPackage,
)
from ..api_href import api_href as _api_href
from ..errors import NotFoundError, OpenProjectError, TransportError
from ..pagination import clamp_limit, paginate_client
from ..policies import access, hidden_fields, work_package_target_policy
from ..policies import scope as scope_policy
from ..ports.meeting_agenda_item_api import MeetingAgendaItemApi, MeetingAgendaItemRecord
from ..ports.meeting_api import MeetingApi
from ..ports.work_package_ref import WorkPackageRecordResolver
from ..version_gate import call_version_gated
from . import _meeting_scope as meeting_scope
from ._bulk_results import bulk_item_result, bulk_summary_message, log_bulk_cancellation
from ._error_masking import redacted_server_error, redacted_server_errors
from ._payload_masking import record_payload, stamped_results
from ._work_package_target import resolved_target
from ._write_outcome import _finalize_write, _WriteOutcome

LOGGER = logging.getLogger(__name__)

_NOT_STORED = "The item was not stored."
_OUTCOME_UNKNOWN = "The outcome is unknown: the item may be stored. List the agenda before retrying."
_CREATE_PREVIEW = (
    "Prepared this meeting agenda item; OpenProject checks it when you confirm. "
    "Ask for confirmation, then call again with confirm=true."
)


def _stored_position(outcome: _WriteOutcome[MeetingAgendaItemSummary]) -> int | None:
    return outcome.detail.position if outcome.detail is not None else None


@stamped_results
@redacted_server_errors("meeting_agenda_item")
class MeetingAgendaItemService:
    def __init__(
        self,
        *,
        api: MeetingAgendaItemApi,
        meeting_api: MeetingApi,
        settings: Settings,
        project_id_to_identifier: Mapping[int, str],
        resolve_work_package_record: WorkPackageRecordResolver,
        api_prefix: str,
    ) -> None:
        self._api = api
        self._meeting_api = meeting_api
        self._settings = settings
        self._project_id_to_identifier = project_id_to_identifier
        self._resolve_work_package_record = resolve_work_package_record
        self._api_prefix = api_prefix

    def _stamp(self, summary: MeetingAgendaItemSummary) -> MeetingAgendaItemSummary:
        return hidden_fields.apply_hidden_fields("meeting_agenda_item", summary, settings=self._settings)

    async def _ensure_meeting_allowed(self, meeting_id: int, *, write: bool) -> None:
        await meeting_scope.ensure_allowed(
            self._meeting_api,
            meeting_id,
            write=write,
            settings=self._settings,
            project_id_to_identifier=self._project_id_to_identifier,
        )

    def _readable_meeting_records(self, records: list[MeetingAgendaItemRecord]) -> list[MeetingAgendaItemRecord]:
        # An item reached through a work package belongs to a meeting that can sit in another
        # project than the work package, so the work package check does not cover it. The
        # response embeds the meeting; an item without its project link is not admitted.
        return [
            record
            for record in records
            if scope_policy.project_link_allowed(
                record.meeting_project_link,
                settings=self._settings,
                project_id_to_identifier=self._project_id_to_identifier,
            )
        ]

    async def list_for_meeting(
        self, meeting_id: int, *, offset: int = 1, limit: int | None = None, text_limit: int | None = None
    ) -> MeetingAgendaItemListResult:
        access.ensure_read_enabled("meeting", settings=self._settings)
        effective_limit = clamp_limit(
            limit,
            default_page_size=self._settings.default_page_size,
            max_page_size=self._settings.max_page_size,
            max_results=self._settings.max_results,
        )
        await self._ensure_meeting_allowed(meeting_id, write=False)
        records = await call_version_gated(
            lambda: self._api.list_for_meeting(meeting_id, text_limit=text_limit),
            feature="Meeting agenda items",
            floor="17.4",
        )
        summaries = [self._stamp(record.summary) for record in records]
        page, total, next_offset, truncated = paginate_client(offset=offset, limit=effective_limit, results=summaries)
        return MeetingAgendaItemListResult(
            offset=offset,
            limit=effective_limit,
            total=total,
            count=len(page),
            next_offset=next_offset,
            truncated=truncated,
            results=page,
        )

    async def list_for_work_package(
        self,
        work_package_id: int | str,
        *,
        offset: int = 1,
        limit: int | None = None,
        text_limit: int | None = None,
    ) -> MeetingAgendaItemListResult:
        access.ensure_read_enabled("meeting", settings=self._settings)
        effective_limit = clamp_limit(
            limit,
            default_page_size=self._settings.default_page_size,
            max_page_size=self._settings.max_page_size,
            max_results=self._settings.max_results,
        )
        resolved_id = (await self._resolve_work_package_record(work_package_id, write=False)).id
        records = await call_version_gated(
            lambda: self._api.list_for_work_package(resolved_id, text_limit=text_limit),
            feature="Work package meeting agenda items",
            floor="17.7",
        )
        readable = self._readable_meeting_records(records)
        summaries = [self._stamp(record.summary) for record in readable]
        page, total, next_offset, truncated = paginate_client(offset=offset, limit=effective_limit, results=summaries)
        return MeetingAgendaItemListResult(
            offset=offset,
            limit=effective_limit,
            total=total,
            count=len(page),
            next_offset=next_offset,
            truncated=truncated,
            results=page,
        )

    async def get(self, agenda_item_id: int) -> MeetingAgendaItemSummary:
        access.ensure_read_enabled("meeting", settings=self._settings)
        record = await call_version_gated(
            lambda: self._api.get(agenda_item_id), feature="Meeting agenda items", floor="17.6"
        )
        meeting_id = record.summary.meeting_id
        if meeting_id is None:
            # meeting_id is a mandatory belongs_to upstream (validates
            # presence: true) and the global route's own join already
            # excludes orphans, so this should be unreachable via the live
            # API -- but a None here must never silently skip the allowlist
            # check (fail closed, not fail open).
            raise NotFoundError(f"OpenProject meeting agenda item {agenda_item_id} has no parent meeting.")
        await self._ensure_meeting_allowed(meeting_id, write=False)
        return self._stamp(record.summary)

    def _guard_write_keys(
        self,
        *,
        meeting_id: int | None,
        title: str | None,
        notes: str | None,
        duration_in_minutes: int | None,
        item_type: str | None,
        work_package_id: int | str | None,
        meeting_section_id: int | None,
        position: int | None,
    ) -> None:
        """Refuse before anything is resolved or read for a key that the caller names while its field is hidden."""
        if title is not None:
            hidden_fields.ensure_payload_key_writable("meeting_agenda_item", "title", settings=self._settings)
        if notes is not None:
            hidden_fields.ensure_payload_key_writable("meeting_agenda_item", "notes", settings=self._settings)
        if duration_in_minutes is not None:
            hidden_fields.ensure_payload_key_writable(
                "meeting_agenda_item", "durationInMinutes", settings=self._settings
            )
        if item_type is not None:
            hidden_fields.ensure_payload_key_writable("meeting_agenda_item", "itemType", settings=self._settings)
        if position is not None:
            hidden_fields.ensure_payload_key_writable("meeting_agenda_item", "position", settings=self._settings)
        if meeting_id is not None:
            hidden_fields.ensure_payload_key_writable("meeting_agenda_item", "_links.meeting", settings=self._settings)
        if work_package_id is not None:
            hidden_fields.ensure_payload_key_writable(
                "meeting_agenda_item", "_links.workPackage", settings=self._settings
            )
        if meeting_section_id is not None:
            hidden_fields.ensure_payload_key_writable("meeting_agenda_item", "_links.section", settings=self._settings)

    def _build_write_payload(
        self,
        *,
        meeting_id: int | None,
        title: str | None,
        notes: str | None,
        duration_in_minutes: int | None,
        item_type: str | None,
        work_package_id: int | None,
        meeting_section_id: int | None,
        position: int | None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        links: dict[str, Any] = {}

        if title is not None:
            payload["title"] = title
        if notes is not None:
            payload["notes"] = {"format": "markdown", "raw": notes}
        if duration_in_minutes is not None:
            payload["durationInMinutes"] = duration_in_minutes
        if item_type is not None:
            payload["itemType"] = item_type
        if position is not None:
            payload["position"] = position

        if meeting_id is not None:
            links["meeting"] = {"href": _api_href(f"meetings/{meeting_id}", api_prefix=self._api_prefix)}
        if work_package_id is not None:
            links["workPackage"] = {"href": _api_href(f"work_packages/{work_package_id}", api_prefix=self._api_prefix)}
        if meeting_section_id is not None:
            links["section"] = {
                "href": _api_href(f"meeting_sections/{meeting_section_id}", api_prefix=self._api_prefix)
            }

        if links:
            payload["_links"] = links
        return payload

    async def _prepare_create(
        self,
        *,
        meeting_id: int,
        title: str,
        notes: str | None,
        duration_in_minutes: int | None,
        item_type: str | None,
        work_package_id: int | str | None,
        meeting_section_id: int | None,
        position: int | None,
        expect_display_id: str | None,
    ) -> tuple[dict[str, Any], ResolvedWorkPackage | None]:
        self._guard_write_keys(
            meeting_id=meeting_id,
            title=title,
            notes=notes,
            duration_in_minutes=duration_in_minutes,
            item_type=item_type,
            work_package_id=work_package_id,
            meeting_section_id=meeting_section_id,
            position=position,
        )
        resolved_work_package_id: int | None = None
        target = None
        if work_package_id is not None:
            # write=True: linking a work package into this agenda item is a
            # write TARGET reference (setting the link), not a read of the
            # work package -- same shape as wiki_page_link_service.create's
            # own work_package_id resolution. A caller with write access to
            # the meeting but only READ access to the work package's project
            # must not be able to link that work package into a meeting they
            # can write to.
            resolved, target = await resolved_target(
                work_package_id,
                resolve=self._resolve_work_package_record,
                settings=self._settings,
                expect_display_id=expect_display_id,
            )
            resolved_work_package_id = resolved.id
        payload = self._build_write_payload(
            meeting_id=meeting_id,
            title=title,
            notes=notes,
            duration_in_minutes=duration_in_minutes,
            item_type=item_type,
            work_package_id=resolved_work_package_id,
            meeting_section_id=meeting_section_id,
            position=position,
        )
        return payload, target

    async def _finalize_create(
        self, *, meeting_id: int, payload: dict[str, Any], target: ResolvedWorkPackage | None, confirm: bool
    ) -> MeetingAgendaItemWriteResult:
        async def _commit(p: dict[str, Any]) -> MeetingAgendaItemSummary:
            hidden_fields.guard_built_payload("meeting_agenda_item", p, settings=self._settings)
            record = await call_version_gated(lambda: self._api.create(p), feature="Meeting agenda items", floor="17.6")
            return self._stamp(record.summary)

        outcome = await _finalize_write(
            entity="meeting_agenda_item",
            settings=self._settings,
            confirm=confirm,
            payload=payload,
            validation_errors={},
            identity={"agenda_item_id": None, "meeting_id": meeting_id},
            ensure_write_enabled=lambda: access.ensure_write_enabled("meeting", settings=self._settings),
            commit=_commit,
            committed_identity=lambda d: {"agenda_item_id": d.id, "meeting_id": d.meeting_id},
            rejected_message="",
            preview_message=_CREATE_PREVIEW,
            success_message="Meeting agenda item created successfully.",
        )
        return self._to_write_result("create", outcome, target=target, position=_stored_position(outcome))

    async def create(
        self,
        *,
        meeting_id: int,
        title: str,
        notes: str | None = None,
        duration_in_minutes: int | None = None,
        item_type: str | None = None,
        work_package_id: int | str | None = None,
        meeting_section_id: int | None = None,
        position: int | None = None,
        expect_display_id: str | None = None,
        confirm: bool = False,
    ) -> MeetingAgendaItemWriteResult:
        work_package_target_policy.ensure_expectation_has_reference(
            expect_display_id, reference_given=work_package_id is not None
        )
        await self._ensure_meeting_allowed(meeting_id, write=True)
        payload, target = await self._prepare_create(
            meeting_id=meeting_id,
            title=title,
            notes=notes,
            duration_in_minutes=duration_in_minutes,
            item_type=item_type,
            work_package_id=work_package_id,
            meeting_section_id=meeting_section_id,
            position=position,
            expect_display_id=expect_display_id,
        )
        return await self._finalize_create(meeting_id=meeting_id, payload=payload, target=target, confirm=confirm)

    async def bulk_create(
        self,
        *,
        meeting_id: int,
        items: list[dict[str, Any]],
        meeting_section_id: int | None = None,
        confirm: bool = False,
    ) -> BulkMeetingAgendaItemWriteResult:
        # The meeting is the same for every item: one check, and a refusal ends the call before any item.
        await self._ensure_meeting_allowed(meeting_id, write=True)
        rows: list[BulkMeetingAgendaItemRow] = []
        try:
            for index, item in enumerate(items):
                sending = False
                item_section_id = item.get("meeting_section_id")
                try:
                    work_package_target_policy.ensure_expectation_has_reference(
                        item.get("expect_display_id"), reference_given=item.get("work_package_id") is not None
                    )
                    payload, target = await self._prepare_create(
                        meeting_id=meeting_id,
                        title=item["title"],
                        notes=item.get("notes"),
                        duration_in_minutes=item.get("duration_in_minutes"),
                        item_type=item.get("item_type"),
                        work_package_id=item.get("work_package_id"),
                        meeting_section_id=meeting_section_id if item_section_id is None else item_section_id,
                        position=item.get("position"),
                        expect_display_id=item.get("expect_display_id"),
                    )
                    sending = confirm
                    result = await self._finalize_create(
                        meeting_id=meeting_id, payload=payload, target=target, confirm=confirm
                    )
                    rows.append(bulk_item_result(BulkMeetingAgendaItemRow, index=index, result=result))
                except Exception as exc:
                    # Broad on purpose: every item's failure stays its own, whatever its type. Only an
                    # OpenProjectError carries a text safe to show; anything else is a defect of ours.
                    rows.append(
                        BulkMeetingAgendaItemRow(
                            index=index, success=False, error=self._bulk_error_text(exc, sending=sending), result=None
                        )
                    )
        except asyncio.CancelledError:
            log_bulk_cancellation(
                LOGGER, "bulk_create_meeting_agenda_items", confirm=confirm, total=len(items), completed=len(rows)
            )
            raise

        succeeded = sum(1 for row in rows if row.success)
        failed = len(rows) - succeeded
        return BulkMeetingAgendaItemWriteResult(
            action="bulk_create",
            confirmed=confirm and failed == 0,
            requires_confirmation=not confirm and failed == 0,
            total=len(items),
            succeeded=succeeded,
            failed=failed,
            message=bulk_summary_message(
                confirm=confirm,
                succeeded=succeeded,
                failed=failed,
                total=len(items),
                noun="agenda items",
                verb="create",
                past_tense="created",
                checked="prepared",
                check_failed="could not be prepared",
                check_note=" OpenProject checks each item when you confirm.",
            ),
            items=rows,
        )

    def _bulk_error_text(self, exc: Exception, *, sending: bool) -> str:
        """The row's error. A transport failure says what is known about the item: before the first byte of the
        POST left (or while only reading) it was not stored; after that it may be."""
        if not isinstance(exc, OpenProjectError):
            return "Internal error creating this item."
        text = str(redacted_server_error(exc, entity="meeting_agenda_item", settings=self._settings))
        if not isinstance(exc, TransportError):
            return text
        return f"{text} {_OUTCOME_UNKNOWN if sending and exc.request_sent else _NOT_STORED}"

    async def update(
        self,
        *,
        agenda_item_id: int,
        title: str | None = None,
        notes: str | None = None,
        duration_in_minutes: int | None = None,
        item_type: str | None = None,
        work_package_id: int | str | None = None,
        meeting_section_id: int | None = None,
        position: int | None = None,
        expect_display_id: str | None = None,
        confirm: bool = False,
    ) -> MeetingAgendaItemWriteResult:
        work_package_target_policy.ensure_expectation_has_reference(
            expect_display_id, reference_given=work_package_id is not None
        )
        current = await call_version_gated(
            lambda: self._api.get(agenda_item_id), feature="Meeting agenda items", floor="17.6"
        )
        meeting_id = current.summary.meeting_id
        if meeting_id is None:
            # See get()'s comment: fail closed rather than silently skip the
            # allowlist check if this were ever None.
            raise NotFoundError(f"OpenProject meeting agenda item {agenda_item_id} has no parent meeting.")
        await self._ensure_meeting_allowed(meeting_id, write=True)
        self._guard_write_keys(
            meeting_id=None,
            title=title,
            notes=notes,
            duration_in_minutes=duration_in_minutes,
            item_type=item_type,
            work_package_id=work_package_id,
            meeting_section_id=meeting_section_id,
            position=position,
        )
        resolved_work_package_id: int | None = None
        target = None
        if work_package_id is not None:
            # write=True: same reasoning as create() above.
            resolved, target = await resolved_target(
                work_package_id,
                resolve=self._resolve_work_package_record,
                settings=self._settings,
                expect_display_id=expect_display_id,
            )
            resolved_work_package_id = resolved.id
        payload = self._build_write_payload(
            meeting_id=None,
            title=title,
            notes=notes,
            duration_in_minutes=duration_in_minutes,
            item_type=item_type,
            work_package_id=resolved_work_package_id,
            meeting_section_id=meeting_section_id,
            position=position,
        )

        async def _commit(p: dict[str, Any]) -> MeetingAgendaItemSummary:
            hidden_fields.guard_built_payload("meeting_agenda_item", p, settings=self._settings)
            record = await call_version_gated(
                lambda: self._api.update(agenda_item_id, p), feature="Meeting agenda items", floor="17.6"
            )
            return self._stamp(record.summary)

        outcome = await _finalize_write(
            entity="meeting_agenda_item",
            settings=self._settings,
            confirm=confirm,
            payload=payload,
            validation_errors={},
            identity={"agenda_item_id": agenda_item_id, "meeting_id": meeting_id},
            ensure_write_enabled=lambda: access.ensure_write_enabled("meeting", settings=self._settings),
            commit=_commit,
            committed_identity=lambda d: {"agenda_item_id": d.id, "meeting_id": d.meeting_id},
            rejected_message="",
            preview_message="Ask for confirmation, then call again with confirm=true to update it.",
            success_message="Meeting agenda item updated successfully.",
        )
        return self._to_write_result("update", outcome, target=target, position=_stored_position(outcome))

    async def delete(self, *, agenda_item_id: int, confirm: bool = False) -> MeetingAgendaItemWriteResult:
        current = await call_version_gated(
            lambda: self._api.get(agenda_item_id), feature="Meeting agenda items", floor="17.6"
        )
        meeting_id = current.summary.meeting_id
        if meeting_id is None:
            # See get()'s comment: fail closed rather than silently skip the
            # allowlist check if this were ever None.
            raise NotFoundError(f"OpenProject meeting agenda item {agenda_item_id} has no parent meeting.")
        await self._ensure_meeting_allowed(meeting_id, write=True)
        item = self._stamp(current.summary)
        payload = record_payload(item, id="id", title="title")

        async def _commit(p: dict[str, Any]) -> MeetingAgendaItemSummary:
            await call_version_gated(
                lambda: self._api.delete(agenda_item_id), feature="Meeting agenda items", floor="17.6"
            )
            return item

        outcome = await _finalize_write(
            entity="meeting_agenda_item",
            settings=self._settings,
            confirm=confirm,
            payload=payload,
            record_built_payload=True,
            validation_errors={},
            identity={"agenda_item_id": item.id, "meeting_id": item.meeting_id},
            ensure_write_enabled=lambda: access.ensure_write_enabled("meeting", settings=self._settings),
            commit=_commit,
            committed_identity=lambda d: {"agenda_item_id": d.id, "meeting_id": d.meeting_id},
            rejected_message="",
            preview_message="OpenProject found the agenda item. Ask for confirmation, then call again with confirm=true to delete it.",
            success_message="Meeting agenda item deleted successfully.",
        )
        return self._to_write_result("delete", outcome, position=item.position)

    def _to_write_result(
        self,
        action: str,
        outcome: _WriteOutcome[MeetingAgendaItemSummary],
        *,
        target: ResolvedWorkPackage | None = None,
        position: int | None = None,
    ) -> MeetingAgendaItemWriteResult:
        return MeetingAgendaItemWriteResult(
            action=action,
            state=outcome.state,
            ready=outcome.ready,
            message=outcome.message,
            payload=outcome.payload,
            validation_errors=outcome.validation_errors,
            result=outcome.detail,
            target=target,
            position=position,
            **outcome.identity,
        )
