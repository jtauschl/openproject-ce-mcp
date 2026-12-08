"""Application Service for the News domain.

Depends on the NewsApi Protocol, never HttpxNewsApi concretely (enforced by
the architecture-boundary test). No dedicated NewsResolver: like Memberships,
a `news_id` is always a numeric value already validated by the tool layer --
there is no semantic-reference resolution for this domain to warrant a
Resolver in the ADR sense.

News shares the "project" read/write scope with Projects/Documents/Grids --
there is no dedicated OPENPROJECT_ENABLE_NEWS_* flag, so every
access.ensure_read_enabled/ensure_write_enabled call here uses scope="project".

Unlike MembershipService, News has no /form endpoint: create_news/update_news
are hand-rolled POST/PATCH with no server-side validation round-trip, so the
private _WriteOutcome/_preview/_committed/_to_write_result helpers below (a
trimmed, News-local counterpart to membership_service.py's
_finalize_write/_WriteOutcome) have no validation_errors branch -- kept
separate rather than shared/generalized since that branch genuinely doesn't
apply here, and each domain's write-state-machine helper is intentionally
private/domain-local, unified only where the shapes genuinely match.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ...config import Settings
from ...models import NewsDetail, NewsListResult, NewsWriteResult, WriteResultState
from ..pagination import clamp_limit, scan_records_and_paginate
from ..policies import access, filter_policy, hidden_fields
from ..policies import scope as scope_policy
from ..policies.news_policy import news_payload_allowed
from ..ports.news_api import NewsApi
from ..ports.project_ref import ProjectRefResolver
from ._error_masking import redacted_server_errors
from ._payload_masking import record_payload, stamped_results
from .project_scoped_list import SUBJECT_LIMIT, record_in_project, resolve_project_filter_id
from .project_scoped_list import trim_text as _trim_text


@dataclass(frozen=True)
class _WriteOutcome:
    action: str
    state: WriteResultState
    news_id: int | None
    project: str | None
    payload: dict[str, Any]
    result: NewsDetail | None


def _preview(*, action: str, news_id: int | None, project: str | None, payload: dict[str, Any]) -> _WriteOutcome:
    return _WriteOutcome(
        action=action,
        state="preview",
        news_id=news_id,
        project=project,
        payload=payload,
        result=None,
    )


def _committed(*, action: str, payload: dict[str, Any], result: NewsDetail) -> _WriteOutcome:
    return _WriteOutcome(
        action=action,
        state="confirmed",
        news_id=result.id,
        project=result.project,
        payload=payload,
        result=result,
    )


def _delete_outcome(*, state: WriteResultState, payload: dict[str, Any], detail: NewsDetail) -> _WriteOutcome:
    """delete()'s preview AND commit both carry the SAME (already-fetched,
    already-stamped) `detail` as `result` -- unlike create()/update(), whose
    preview has no committed value yet."""
    return _WriteOutcome(
        action="delete",
        state=state,
        news_id=detail.id,
        project=detail.project,
        payload=payload,
        result=detail,
    )


_MESSAGES: dict[str, tuple[str, str]] = {
    "create": (
        "OpenProject is ready to create this news entry. Ask for confirmation, then call again with confirm=true.",
        "News created successfully.",
    ),
    "update": (
        "OpenProject is ready to update this news entry. Ask for confirmation, then call again with confirm=true.",
        "News updated successfully.",
    ),
    "delete": (
        "OpenProject found the news entry. Ask for confirmation, then call again with confirm=true to delete it.",
        "News deleted successfully.",
    ),
}


def _to_write_result(outcome: _WriteOutcome) -> NewsWriteResult:
    preview_message, success_message = _MESSAGES[outcome.action]
    return NewsWriteResult(
        action=outcome.action,
        state=outcome.state,
        ready=True,
        message=success_message if outcome.state == "confirmed" else preview_message,
        news_id=outcome.news_id,
        project=outcome.project,
        payload=outcome.payload,
        validation_errors={},
        result=outcome.result,
    )


@stamped_results
@redacted_server_errors("news")
class NewsService:
    def __init__(
        self,
        *,
        api: NewsApi,
        settings: Settings,
        project_id_to_identifier: Mapping[int, str],
        resolve_project_ref: ProjectRefResolver,
    ) -> None:
        self._api = api
        self._settings = settings
        self._project_id_to_identifier = project_id_to_identifier
        self._resolve_project_ref = resolve_project_ref

    def _stamp(self, value: Any) -> Any:
        return hidden_fields.apply_hidden_fields("news", value, settings=self._settings)

    async def list(
        self,
        *,
        project: str | None = None,
        search: str | None = None,
        offset: int = 1,
        limit: int | None = None,
        text_limit: int | None = None,
    ) -> NewsListResult:
        access.ensure_read_enabled("project", settings=self._settings)
        filter_policy.ensure_filter_allowed("list_news", settings=self._settings, project=project, search=search)
        effective_limit = clamp_limit(
            limit,
            default_page_size=self._settings.default_page_size,
            max_page_size=self._settings.max_page_size,
            max_results=self._settings.max_results,
        )
        filter_project_id = await resolve_project_filter_id(project, resolve_project_ref=self._resolve_project_ref)
        search_key = search.casefold() if search is not None else None

        def _record_allowed(record: Any) -> bool:
            if not news_payload_allowed(
                {"_links": {"project": record.project_link}},
                settings=self._settings,
                project_id_to_identifier=self._project_id_to_identifier,
            ):
                return False
            if filter_project_id is not None and not record_in_project(
                record.project_link, filter_project_id, settings=self._settings
            ):
                return False
            if search_key is not None:
                return (
                    search_key in (record.summary.title or "").casefold()
                    or search_key in (record.summary.summary or "").casefold()
                )
            return True

        # Scan server pages rather than a single fetch capped at
        # settings.max_results, which would silently hide any news item
        # beyond that cap once the endpoint's real result count exceeds it.
        effective_text_limit = text_limit if text_limit is not None else self._settings.text_limit
        raw_items, truncated = await scan_records_and_paginate(
            lambda o, ps: self._api.list_page(offset=o, page_size=ps, text_limit=effective_text_limit),
            item_allowed=_record_allowed,
            server_page_size=self._settings.max_page_size,
            offset=offset,
            limit=effective_limit,
            key=lambda r: r.summary.id,
        )
        results = [self._stamp(record.summary) for record in raw_items]
        total = len(results)
        return NewsListResult(
            offset=offset,
            limit=effective_limit,
            total=total,
            count=total,
            next_offset=offset + 1 if truncated else None,
            truncated=truncated,
            results=results,
        )

    async def get(self, news_id: int, *, text_limit: int | None = None) -> NewsDetail:
        access.ensure_read_enabled("project", settings=self._settings)
        record = await self._api.get(news_id, text_limit=text_limit)
        scope_policy.ensure_project_link_allowed(
            record.project_link, settings=self._settings, project_id_to_identifier=self._project_id_to_identifier
        )
        return self._stamp(record.to_detail())

    def _guard_write_keys(
        self, *, project: str | None, title: str | None, summary: str | None, description: str | None
    ) -> None:
        """Refuses a write that sends a key whose owner is hidden; a create names its project, an update never does."""
        if project is not None:
            hidden_fields.ensure_payload_key_writable("news", "_links.project", settings=self._settings)
        if title is not None:
            hidden_fields.ensure_payload_key_writable("news", "title", settings=self._settings)
        if summary is not None:
            hidden_fields.ensure_payload_key_writable("news", "summary", settings=self._settings)
        if description is not None:
            hidden_fields.ensure_payload_key_writable("news", "description", settings=self._settings)

    async def create(
        self,
        *,
        project: str,
        title: str,
        summary: str | None = None,
        description: str | None = None,
        confirm: bool = False,
    ) -> NewsWriteResult:
        project_payload = await self._resolve_project_ref(project, write=True)
        project_id = str(project_payload["id"])
        self._guard_write_keys(project=project, title=title, summary=summary, description=description)
        payload: dict[str, Any] = {
            "title": title,
            "_links": {"project": {"href": f"/api/v3/projects/{project_id}"}},
        }
        if summary is not None:
            payload["summary"] = summary
        if description is not None:
            payload["description"] = {"format": "markdown", "raw": description}

        if not confirm:
            return _to_write_result(
                _preview(
                    action="create",
                    news_id=None,
                    project=_trim_text(project_payload.get("name"), limit=SUBJECT_LIMIT),
                    payload=payload,
                )
            )

        access.ensure_write_enabled("project", settings=self._settings)
        hidden_fields.guard_built_payload("news", payload, settings=self._settings)
        result = self._stamp(await self._api.commit_create(payload))
        return _to_write_result(_committed(action="create", payload=payload, result=result))

    async def update(
        self,
        *,
        news_id: int,
        title: str | None = None,
        summary: str | None = None,
        description: str | None = None,
        confirm: bool = False,
    ) -> NewsWriteResult:
        current = await self._api.get(news_id)
        scope_policy.ensure_project_write_link_allowed(
            current.project_link, settings=self._settings, project_id_to_identifier=self._project_id_to_identifier
        )
        detail = current.to_detail()
        self._guard_write_keys(project=None, title=title, summary=summary, description=description)
        payload: dict[str, Any] = {}
        if title is not None:
            payload["title"] = title
        if summary is not None:
            payload["summary"] = summary
        if description is not None:
            payload["description"] = {"format": "markdown", "raw": description}

        if not confirm:
            return _to_write_result(
                _preview(action="update", news_id=detail.id, project=detail.project, payload=payload)
            )

        access.ensure_write_enabled("project", settings=self._settings)
        hidden_fields.guard_built_payload("news", payload, settings=self._settings)
        result = self._stamp(await self._api.commit_update(news_id, payload))
        return _to_write_result(_committed(action="update", payload=payload, result=result))

    async def delete(self, *, news_id: int, confirm: bool = False) -> NewsWriteResult:
        current = await self._api.get(news_id)
        scope_policy.ensure_project_write_link_allowed(
            current.project_link, settings=self._settings, project_id_to_identifier=self._project_id_to_identifier
        )
        detail = self._stamp(current.to_detail())
        payload = record_payload(detail, id="id", title="title")

        if not confirm:
            return _to_write_result(_delete_outcome(state="preview", payload=payload, detail=detail))

        access.ensure_write_enabled("project", settings=self._settings)
        await self._api.delete(news_id)
        return _to_write_result(_delete_outcome(state="confirmed", payload=payload, detail=detail))
