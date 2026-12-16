"""Application Service for the Views domain.

Depends on the ViewApi Protocol, never HttpxViewApi concretely (enforced by
the architecture-boundary test). No dedicated ViewResolver: a `view_id` is
always a numeric value already validated by tools_views.py -- there is no
semantic-reference resolution for this domain to warrant a Resolver.

Views shares the "project" read scope with Projects/News/Documents/
Categories -- there is no dedicated OPENPROJECT_ENABLE_VIEW_* flag, so
access.ensure_read_enabled here uses scope="project".

Read-only, no dedicated policy file: unlike Documents/News/Versions, Views
needs no <domain>_payload_allowed wrapper around scope.project_link_payload_allowed
-- there is only ever one link key ("project") to check, and that link is
NULLABLE (a view need not belong to any project; OpenProject's own
QueryRepresenter emits an explicit empty link for a global/unbound view).
Uses `scope.ensure_project_link_allowed_if_present` (the OPTIONAL-project-
link contract), not the required one: a missing/explicitly-empty link is a
documented, legitimate server state here, allowed under a wide-open scope
and denied under a restrictive one, while a structurally malformed link is
always rejected regardless of scope.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ...config import Settings
from ...models import ViewDetail, ViewListResult
from ..pagination import clamp_limit, scan_records_and_paginate
from ..policies import access, filter_policy, hidden_fields
from ..policies import scope as scope_policy
from ..ports.project_ref import ProjectRefResolver
from ..ports.view_api import ViewApi
from ._error_masking import redacted_server_errors
from ._payload_masking import stamped_results
from .project_scoped_list import record_in_project, resolve_project_filter_id


@stamped_results
@redacted_server_errors("view")
class ViewService:
    def __init__(
        self,
        *,
        api: ViewApi,
        settings: Settings,
        project_id_to_identifier: Mapping[int, str],
        resolve_project_ref: ProjectRefResolver,
    ) -> None:
        self._api = api
        self._settings = settings
        self._project_id_to_identifier = project_id_to_identifier
        self._resolve_project_ref = resolve_project_ref

    def _stamp(self, value: Any) -> Any:
        return hidden_fields.apply_hidden_fields("view", value, settings=self._settings)

    def _allowed(self, project_link: dict | None) -> bool:
        return scope_policy.payload_allowed(
            lambda: scope_policy.ensure_project_link_allowed_if_present(
                project_link, settings=self._settings, project_id_to_identifier=self._project_id_to_identifier
            )
        )

    async def list(
        self,
        *,
        project: str | None = None,
        view_type: str | None = None,
        search: str | None = None,
        offset: int = 1,
        limit: int | None = None,
    ) -> ViewListResult:
        access.ensure_read_enabled("project", settings=self._settings)
        filter_policy.ensure_filter_allowed(
            "list_views", settings=self._settings, project=project, type=view_type, search=search
        )
        effective_limit = clamp_limit(
            limit,
            default_page_size=self._settings.default_page_size,
            max_page_size=self._settings.max_page_size,
            max_results=self._settings.max_results,
        )
        filter_project_id = await resolve_project_filter_id(project, resolve_project_ref=self._resolve_project_ref)
        search_key = search.casefold() if search is not None else None

        def _record_allowed(record: Any) -> bool:
            if not self._allowed(record.project_link):
                return False
            if filter_project_id is not None and not record_in_project(
                record.project_link, filter_project_id, settings=self._settings
            ):
                return False
            if view_type is not None and (record.summary.type or "").casefold() != view_type.casefold():
                return False
            return search_key is None or search_key in (record.summary.name or "").casefold()

        # Scan server pages rather than a single fetch capped at
        # settings.max_results, which would silently hide any view beyond
        # that cap once the endpoint's real result count exceeds it.
        raw_items, truncated = await scan_records_and_paginate(
            lambda o, ps: self._api.list_all(offset=o, page_size=ps),
            item_allowed=_record_allowed,
            server_page_size=self._settings.max_page_size,
            offset=offset,
            limit=effective_limit,
            key=lambda r: r.summary.id,
        )
        results = [self._stamp(record.summary) for record in raw_items]
        total = len(results)
        return ViewListResult(
            offset=offset,
            limit=effective_limit,
            total=total,
            count=total,
            next_offset=offset + 1 if truncated else None,
            truncated=truncated,
            results=results,
        )

    async def get(self, view_id: int) -> ViewDetail:
        access.ensure_read_enabled("project", settings=self._settings)
        record = await self._api.get(view_id)
        scope_policy.ensure_project_link_allowed_if_present(
            record.project_link, settings=self._settings, project_id_to_identifier=self._project_id_to_identifier
        )
        return self._stamp(record.detail)
