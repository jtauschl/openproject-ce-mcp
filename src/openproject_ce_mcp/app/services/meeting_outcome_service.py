"""Application Service for the Meeting Outcomes domain (OpenProject 17.6+).

Depends on `MeetingOutcomeApi` (its own domain Port), `MeetingAgendaItemApi`
and `MeetingApi` (two cross-domain Port dependencies -- an outcome has no
project of its own, only a grandparent Meeting reached via its parent
Agenda Item). Reuses the `"meeting"` scope.

`get`/`update`/`delete` take a bare `outcome_id` -- OpenProject's own
global-namespace route already does an authoritative
`MeetingOutcome.joins(meeting_agenda_item: { meeting: :project }).merge(
Meeting.visible).find(id)` server-side (verified against source), so the
fetched `meeting_agenda_item_id` is not a caller-supplied claim needing
independent cross-verification -- this resolves the domain's explicit
bypass-check requirement.

`list_for_agenda_item` requires walking agenda_item -> meeting first (the
underlying route needs both ids in its path) -- `_ensure_via_agenda_item`
does this walk once and returns the resolved `meeting_id`, used by both the
allowlist check and the list call's path. UNPAGINATED upstream -- limit/
offset applied client-side via `paginate_client`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ...config import Settings
from ...models import (
    MeetingOutcomeListResult,
    MeetingOutcomeSummary,
    MeetingOutcomeWriteResult,
    ResolvedWorkPackage,
)
from ..api_href import api_href as _api_href
from ..errors import NotFoundError
from ..pagination import clamp_limit, paginate_client
from ..policies import access, hidden_fields, work_package_target_policy
from ..ports.meeting_agenda_item_api import MeetingAgendaItemApi
from ..ports.meeting_api import MeetingApi
from ..ports.meeting_outcome_api import MeetingOutcomeApi
from ..ports.work_package_ref import WorkPackageRecordResolver
from ..version_gate import call_version_gated
from . import _meeting_scope as meeting_scope
from ._error_masking import redacted_server_errors
from ._payload_masking import record_payload, stamped_results
from ._work_package_target import resolved_target
from ._write_outcome import _finalize_write, _WriteOutcome


@stamped_results
@redacted_server_errors("meeting_outcome")
class MeetingOutcomeService:
    def __init__(
        self,
        *,
        api: MeetingOutcomeApi,
        meeting_agenda_item_api: MeetingAgendaItemApi,
        meeting_api: MeetingApi,
        settings: Settings,
        project_id_to_identifier: Mapping[int, str],
        resolve_work_package_record: WorkPackageRecordResolver,
        api_prefix: str,
    ) -> None:
        self._api = api
        self._meeting_agenda_item_api = meeting_agenda_item_api
        self._meeting_api = meeting_api
        self._settings = settings
        self._project_id_to_identifier = project_id_to_identifier
        self._resolve_work_package_record = resolve_work_package_record
        self._api_prefix = api_prefix

    def _stamp(self, summary: MeetingOutcomeSummary) -> MeetingOutcomeSummary:
        return hidden_fields.apply_hidden_fields("meeting_outcome", summary, settings=self._settings)

    async def _ensure_via_agenda_item(self, agenda_item_id: int, *, write: bool) -> int:
        """Fetch agenda item -> extract meeting_id -> fetch meeting -> check
        allowlist against the meeting's project. Returns meeting_id (needed
        by list_for_agenda_item's two-id path)."""
        # Both calls below are the floor of their OWN domain/route, not this
        # Service's own 17.6 floor -- an instance failing on the agenda-item/
        # meeting lookup itself must not get a misleading "Meeting outcomes
        # requires 17.6" hint that names the wrong feature. The agenda-item
        # lookup here uses the top-level `meeting_agenda_items/{id}` route
        # (same one MeetingAgendaItemService.get() uses), which is 17.6+, not
        # the 17.4+ meeting-nested list route.
        agenda_item = await call_version_gated(
            lambda: self._meeting_agenda_item_api.get(agenda_item_id), feature="Meeting agenda items", floor="17.6"
        )
        meeting_id = agenda_item.summary.meeting_id
        if meeting_id is None:
            raise NotFoundError(f"OpenProject meeting agenda item {agenda_item_id} has no parent meeting.")
        await meeting_scope.ensure_allowed(
            self._meeting_api,
            meeting_id,
            write=write,
            settings=self._settings,
            project_id_to_identifier=self._project_id_to_identifier,
        )
        return meeting_id

    async def list_for_agenda_item(
        self, agenda_item_id: int, *, offset: int = 1, limit: int | None = None, text_limit: int | None = None
    ) -> MeetingOutcomeListResult:
        access.ensure_read_enabled("meeting", settings=self._settings)
        effective_limit = clamp_limit(
            limit,
            default_page_size=self._settings.default_page_size,
            max_page_size=self._settings.max_page_size,
            max_results=self._settings.max_results,
        )
        meeting_id = await self._ensure_via_agenda_item(agenda_item_id, write=False)
        records = await call_version_gated(
            lambda: self._api.list_for_agenda_item(meeting_id, agenda_item_id, text_limit=text_limit),
            feature="Meeting outcomes",
            floor="17.6",
        )
        summaries = [self._stamp(record.summary) for record in records]
        page, total, next_offset, truncated = paginate_client(offset=offset, limit=effective_limit, results=summaries)
        return MeetingOutcomeListResult(
            offset=offset,
            limit=effective_limit,
            total=total,
            count=len(page),
            next_offset=next_offset,
            truncated=truncated,
            results=page,
        )

    async def _ensure_outcome_allowed(
        self, outcome_id: int, meeting_agenda_item_id: int | None, *, write: bool
    ) -> None:
        if meeting_agenda_item_id is None:
            # meeting_agenda_item_id is a mandatory belongs_to upstream
            # (validates presence: true) and the global route's own join
            # already excludes orphans, so this should be unreachable via
            # the live API -- but a None here must never silently skip the
            # allowlist check (fail closed, not fail open).
            raise NotFoundError(f"OpenProject meeting outcome {outcome_id} has no parent agenda item.")
        await self._ensure_via_agenda_item(meeting_agenda_item_id, write=write)

    async def get(self, outcome_id: int) -> MeetingOutcomeSummary:
        access.ensure_read_enabled("meeting", settings=self._settings)
        record = await call_version_gated(lambda: self._api.get(outcome_id), feature="Meeting outcomes", floor="17.6")
        await self._ensure_outcome_allowed(outcome_id, record.summary.meeting_agenda_item_id, write=False)
        return self._stamp(record.summary)

    def _guard_write_keys(
        self,
        *,
        agenda_item_id: int | None,
        kind: str | None,
        notes: str | None,
        work_package_id: int | str | None,
    ) -> None:
        """Refuse before anything is resolved or read for a key that the caller names while its field is hidden."""
        if kind is not None:
            hidden_fields.ensure_payload_key_writable("meeting_outcome", "kind", settings=self._settings)
        if notes is not None:
            hidden_fields.ensure_payload_key_writable("meeting_outcome", "notes", settings=self._settings)
        if agenda_item_id is not None:
            hidden_fields.ensure_payload_key_writable("meeting_outcome", "_links.agendaItem", settings=self._settings)
        if work_package_id is not None:
            hidden_fields.ensure_payload_key_writable("meeting_outcome", "_links.workPackage", settings=self._settings)

    def _build_write_payload(
        self,
        *,
        agenda_item_id: int | None,
        kind: str | None,
        notes: str | None,
        work_package_id: int | None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        links: dict[str, Any] = {}

        if kind is not None:
            payload["kind"] = kind
        if notes is not None:
            payload["notes"] = {"format": "markdown", "raw": notes}

        if agenda_item_id is not None:
            links["agendaItem"] = {
                "href": _api_href(f"meeting_agenda_items/{agenda_item_id}", api_prefix=self._api_prefix)
            }
        if work_package_id is not None:
            links["workPackage"] = {"href": _api_href(f"work_packages/{work_package_id}", api_prefix=self._api_prefix)}

        if links:
            payload["_links"] = links
        return payload

    async def create(
        self,
        *,
        agenda_item_id: int,
        kind: str,
        notes: str | None = None,
        work_package_id: int | str | None = None,
        expect_display_id: str | None = None,
        confirm: bool = False,
    ) -> MeetingOutcomeWriteResult:
        work_package_target_policy.ensure_expectation_has_reference(
            expect_display_id, reference_given=work_package_id is not None
        )
        await self._ensure_via_agenda_item(agenda_item_id, write=True)
        self._guard_write_keys(agenda_item_id=agenda_item_id, kind=kind, notes=notes, work_package_id=work_package_id)
        resolved_work_package_id: int | None = None
        target = None
        if work_package_id is not None:
            # write=True: linking a work package into this outcome is a
            # write TARGET reference (setting the link), not a read -- same
            # reasoning as MeetingAgendaItemService's own work_package_id
            # resolution. Without this, a caller with write access to the
            # meeting outcome (via its agenda item/meeting project) could
            # link an arbitrary work package outside OPENPROJECT_WRITE_
            # PROJECTS -- this resolver call was entirely missing before,
            # not just using the wrong write= value.
            resolved, target = await resolved_target(
                work_package_id,
                resolve=self._resolve_work_package_record,
                settings=self._settings,
                expect_display_id=expect_display_id,
            )
            resolved_work_package_id = resolved.id
        payload = self._build_write_payload(
            agenda_item_id=agenda_item_id, kind=kind, notes=notes, work_package_id=resolved_work_package_id
        )

        async def _commit(p: dict[str, Any]) -> MeetingOutcomeSummary:
            hidden_fields.guard_built_payload("meeting_outcome", p, settings=self._settings)
            record = await call_version_gated(lambda: self._api.create(p), feature="Meeting outcomes", floor="17.6")
            return self._stamp(record.summary)

        write_outcome = await _finalize_write(
            entity="meeting_outcome",
            settings=self._settings,
            confirm=confirm,
            payload=payload,
            validation_errors={},
            identity={"outcome_id": None, "meeting_agenda_item_id": agenda_item_id},
            ensure_write_enabled=lambda: access.ensure_write_enabled("meeting", settings=self._settings),
            commit=_commit,
            committed_identity=lambda d: {"outcome_id": d.id, "meeting_agenda_item_id": d.meeting_agenda_item_id},
            rejected_message="",
            preview_message=(
                "OpenProject is ready to create this meeting outcome. Ask for confirmation, "
                "then call again with confirm=true."
            ),
            success_message="Meeting outcome created successfully.",
        )
        return self._to_write_result("create", write_outcome, target=target)

    async def update(
        self,
        *,
        outcome_id: int,
        kind: str | None = None,
        notes: str | None = None,
        work_package_id: int | str | None = None,
        expect_display_id: str | None = None,
        confirm: bool = False,
    ) -> MeetingOutcomeWriteResult:
        work_package_target_policy.ensure_expectation_has_reference(
            expect_display_id, reference_given=work_package_id is not None
        )
        current = await call_version_gated(lambda: self._api.get(outcome_id), feature="Meeting outcomes", floor="17.6")
        agenda_item_id = current.summary.meeting_agenda_item_id
        await self._ensure_outcome_allowed(outcome_id, agenda_item_id, write=True)
        self._guard_write_keys(agenda_item_id=None, kind=kind, notes=notes, work_package_id=work_package_id)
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
            agenda_item_id=None, kind=kind, notes=notes, work_package_id=resolved_work_package_id
        )

        async def _commit(p: dict[str, Any]) -> MeetingOutcomeSummary:
            hidden_fields.guard_built_payload("meeting_outcome", p, settings=self._settings)
            record = await call_version_gated(
                lambda: self._api.update(outcome_id, p), feature="Meeting outcomes", floor="17.6"
            )
            return self._stamp(record.summary)

        write_outcome = await _finalize_write(
            entity="meeting_outcome",
            settings=self._settings,
            confirm=confirm,
            payload=payload,
            validation_errors={},
            identity={"outcome_id": outcome_id, "meeting_agenda_item_id": agenda_item_id},
            ensure_write_enabled=lambda: access.ensure_write_enabled("meeting", settings=self._settings),
            commit=_commit,
            committed_identity=lambda d: {"outcome_id": d.id, "meeting_agenda_item_id": d.meeting_agenda_item_id},
            rejected_message="",
            preview_message="Ask for confirmation, then call again with confirm=true to update it.",
            success_message="Meeting outcome updated successfully.",
        )
        return self._to_write_result("update", write_outcome, target=target)

    async def delete(self, *, outcome_id: int, confirm: bool = False) -> MeetingOutcomeWriteResult:
        current = await call_version_gated(lambda: self._api.get(outcome_id), feature="Meeting outcomes", floor="17.6")
        agenda_item_id = current.summary.meeting_agenda_item_id
        await self._ensure_outcome_allowed(outcome_id, agenda_item_id, write=True)
        outcome_summary = self._stamp(current.summary)
        payload = record_payload(outcome_summary, id="id", kind="kind")

        async def _commit(p: dict[str, Any]) -> MeetingOutcomeSummary:
            await call_version_gated(lambda: self._api.delete(outcome_id), feature="Meeting outcomes", floor="17.6")
            return outcome_summary

        write_outcome = await _finalize_write(
            entity="meeting_outcome",
            settings=self._settings,
            confirm=confirm,
            payload=payload,
            record_built_payload=True,
            validation_errors={},
            identity={
                "outcome_id": outcome_summary.id,
                "meeting_agenda_item_id": outcome_summary.meeting_agenda_item_id,
            },
            ensure_write_enabled=lambda: access.ensure_write_enabled("meeting", settings=self._settings),
            commit=_commit,
            committed_identity=lambda d: {"outcome_id": d.id, "meeting_agenda_item_id": d.meeting_agenda_item_id},
            rejected_message="",
            preview_message="OpenProject found the outcome. Ask for confirmation, then call again with confirm=true to delete it.",
            success_message="Meeting outcome deleted successfully.",
        )
        return self._to_write_result("delete", write_outcome)

    def _to_write_result(
        self,
        action: str,
        outcome: _WriteOutcome[MeetingOutcomeSummary],
        *,
        target: ResolvedWorkPackage | None = None,
    ) -> MeetingOutcomeWriteResult:
        return MeetingOutcomeWriteResult(
            action=action,
            state=outcome.state,
            ready=outcome.ready,
            message=outcome.message,
            payload=outcome.payload,
            validation_errors=outcome.validation_errors,
            result=outcome.detail,
            target=target,
            **outcome.identity,
        )
