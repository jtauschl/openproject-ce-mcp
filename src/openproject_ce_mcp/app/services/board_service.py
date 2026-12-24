"""Application Service for the Boards domain.

Depends on the BoardApi Protocol, never HttpxBoardApi concretely (enforced by
the architecture-boundary test). No dedicated BoardResolver: a `board_id` is
always a numeric value already validated by tools_boards.py.

Boards have their own dedicated OPENPROJECT_ENABLE_BOARD_READ/_WRITE flags
(unlike Views/Grids/Categories, which share the generic "project" scope) --
`access.ensure_read_enabled`/`ensure_write_enabled` are called with
scope="board" throughout.

List filtering follows Views'/Documents'/News' shape (ProjectRefResolver +
project_scoped_list.py), not Grids' scope shape: `project: str | None` on
`list`/`create` is a project reference resolved against a real project
payload, while a grid's `scope` is a web path (`/my/page`,
`/projects/<identifier>[/boards]`) that grid_policy parses itself.

List filtering: the `queries` collection is unpaginated, so `list` reads all of it with one call and slices the
filtered result itself. The cheap malformed-link filter alone applies only when `project is None`, no `search`, and
`read_projects` is fully open ("*") -- NOT simply "no allowed_projects filter needed"; an empty `read_projects`
tuple must still filter down to zero results (regression pinned by
`test_list_boards_returns_empty_under_empty_read_projects`).

Write-allowlist ordering: `update()` calls `ensure_board_write_allowed`
before `board_policy.ensure_board_read_allowed`; `delete()` calls them in
the OPPOSITE order. Net-observable behavior is IDENTICAL either way under a
doubly-restrictive scope -- `ensure_board_write_allowed` (=
`scope.ensure_project_write_link_allowed`) performs its own internal
read-check before its write-check, so calling it first (as `update()` does)
still surfaces a READ_PROJECTS error before `update()`'s own separate
read-gate call is ever reached, same as `delete()`'s literal read-then-write
ordering. Pinned by
`test_update_and_delete_raise_the_same_error_when_both_scopes_restrictive`.

A board write is judged on the selection the form echoes, the one the server would store (`stored_query_policy`, the
rule `execute_query` applies when the board runs). The echo, not the caller input, because it carries the server's own
additions (a create without filters stores `status o`) and, on an update, the merge with what is stored. An update
that leaves the stored selection as it was (the same filters with the same values, sort, group-by, project and subproject
expansion) is not judged again: a rename or a column change must not be refused for a selection that was stored before,
and that `execute_query` refuses anyway.

The "global board" rule (an unscoped board write requires BOTH
read_projects and write_projects fully open) has no per-link allowlist
check to delegate to -- there is no link at all for an unscoped board -- so
it lives directly in `create()`, not in board_policy.py.

`_write_outcome.py`'s `_finalize_write` is used for create()/update() (2
write actions sharing the identical form-based preview/commit shape, the
same "2+ actions" threshold Grids/Memberships hit). delete() has no form
step at all, so it stays an inline preview/commit method like
GridService.delete()/MembershipService.delete().
"""

from __future__ import annotations

import builtins
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlparse

from ... import policy_observation
from ...config import Settings
from ...models import BoardDetail, BoardListResult, BoardWriteResult
from ...sort_criteria import parse_sort_criterion
from ..api_href import api_href as _api_href
from ..api_href import sort_by_path
from ..errors import InvalidInputError, ProjectScopeDeniedError
from ..origin import origin_from_url as _origin_from_url
from ..pagination import clamp_limit, paginate_client
from ..policies import access, board_policy, filter_policy, hidden_fields, stored_query_policy
from ..policies import scope as scope_policy
from ..ports.board_api import BoardApi
from ..ports.project_ref import ProjectRefResolver
from ..stored_query import stored_values_of
from ._error_masking import redacted_server_errors
from ._payload_masking import record_payload, stamped_results
from ._write_outcome import _finalize_write, _WriteOutcome
from .project_scoped_list import record_in_project, resolve_project_filter_id


@stamped_results
@redacted_server_errors("board")
class BoardService:
    def __init__(
        self,
        *,
        api: BoardApi,
        settings: Settings,
        project_id_to_identifier: Mapping[int, str],
        resolve_project_ref: ProjectRefResolver,
        api_prefix: str,
        origin: str,
    ) -> None:
        self._api = api
        self._settings = settings
        self._project_id_to_identifier = project_id_to_identifier
        self._resolve_project_ref = resolve_project_ref
        self._api_prefix = api_prefix
        self._origin = origin

    def _stamp(self, value: Any) -> Any:
        stamped = hidden_fields.apply_hidden_fields("board", value, settings=self._settings)
        for board_filter in getattr(stamped, "filters", ()):
            evidence = stored_values_of(board_filter)
            if (
                stored_query_policy.filter_values_withheld(board_filter.key or "", settings=self._settings)
                or (evidence is None and hidden_fields.any_hide_active(self._settings))
                or stored_query_policy.filter_reduction_refusal(
                    board_filter.key or "", evidence, settings=self._settings
                )
                is not None
            ):
                board_filter._hidden_keys = getattr(board_filter, "_hidden_keys", frozenset()) | {"values"}
        return stamped

    def _resolve_query_reference_href(self, reference: str, *, kind: str) -> str:
        normalized = str(reference).strip()
        if not normalized:
            raise InvalidInputError(f"{kind.replace('_', ' ')} values must not be empty.")

        if normalized.startswith("http://") or normalized.startswith("https://"):
            parsed = urlparse(normalized)
            if _origin_from_url(normalized) != self._origin:
                raise InvalidInputError(
                    f"OpenProject {kind.replace('_', ' ')} references must stay on the same origin."
                )
            return parsed.path

        if normalized.startswith("/"):
            return normalized

        if kind == "group_by":
            return _api_href(f"queries/group_bys/{normalized}", api_prefix=self._api_prefix)
        return _api_href(f"queries/columns/{normalized}", api_prefix=self._api_prefix)

    def _sort_by_hrefs(self, sort_by: builtins.list[str] | None) -> builtins.list[str] | None:
        if sort_by is None:
            return None
        hrefs = []
        for i, item in enumerate(sort_by):
            normalized = item.strip()
            if normalized.startswith(("http://", "https://", "/")):
                hrefs.append(self._resolve_query_reference_href(normalized, kind="sort_by"))
                continue
            try:
                criterion = parse_sort_criterion(normalized, label=f"sort_by[{i}]")
            except ValueError as exc:
                raise InvalidInputError(str(exc)) from exc
            hrefs.append(_api_href(sort_by_path(criterion), api_prefix=self._api_prefix))
        return hrefs

    async def list(
        self,
        *,
        project: str | None = None,
        search: str | None = None,
        offset: int = 1,
        limit: int | None = None,
    ) -> BoardListResult:
        access.ensure_read_enabled("board", settings=self._settings)
        filter_policy.ensure_filter_allowed("list_boards", settings=self._settings, project=project, search=search)
        effective_limit = clamp_limit(
            limit,
            default_page_size=self._settings.default_page_size,
            max_page_size=self._settings.max_page_size,
            max_results=self._settings.max_results,
        )
        use_client_side_filtering = (
            project is not None or bool(search) or not scope_policy.scope_allows_all(self._settings.read_projects)
        )
        if use_client_side_filtering:
            # Resolved first: an unknown or out-of-scope project is refused before the collection is read.
            filter_project_id = await resolve_project_filter_id(project, resolve_project_ref=self._resolve_project_ref)
            search_key = search.casefold() if search else None

            def _record_allowed(record: Any) -> bool:
                if not board_policy.board_read_allowed(
                    record.project_link,
                    settings=self._settings,
                    project_id_to_identifier=self._project_id_to_identifier,
                ):
                    return False
                if filter_project_id is not None and not record_in_project(
                    record.project_link, filter_project_id, settings=self._settings
                ):
                    return False
                return search_key is None or search_key in (record.summary.name or "").casefold()

        else:

            def _record_allowed(record: Any) -> bool:
                # A missing or explicitly empty project link is a legitimate global board and the scope is
                # fully open here, but a structurally malformed one never is; this skips the more expensive
                # per-record allowlist matching a wide-open scope does not need.
                return (
                    scope_policy.classify_project_link(record.project_link, settings=self._settings)
                    is not scope_policy.LinkState.MALFORMED
                )

        # OpenProject's `queries` collection is unpaginated in every supported version: one call returns
        # every board whatever `offset` and `pageSize` say, so the filtered result is sliced here.
        allowed = [record for record in await self._api.list_all() if _record_allowed(record)]
        page, total, next_offset, truncated = paginate_client(offset=offset, limit=effective_limit, results=allowed)
        return BoardListResult(
            offset=offset,
            limit=effective_limit,
            total=total,
            count=len(page),
            next_offset=next_offset,
            truncated=truncated,
            results=[self._stamp(record.summary) for record in page],
        )

    async def get(self, board_id: int) -> BoardDetail:
        access.ensure_read_enabled("board", settings=self._settings)
        record = await self._api.get(board_id)
        board_policy.ensure_board_read_allowed(
            record.project_link, settings=self._settings, project_id_to_identifier=self._project_id_to_identifier
        )
        return self._stamp(record.detail)

    async def create(
        self,
        *,
        name: str,
        project: str | None = None,
        public: bool | None = None,
        starred: bool | None = None,
        include_subprojects: bool | None = None,
        show_hierarchies: bool | None = None,
        timeline_visible: bool | None = None,
        group_by: str | None = None,
        columns: builtins.list[str] | None = None,
        sort_by: builtins.list[str] | None = None,
        highlighted_attributes: builtins.list[str] | None = None,
        filters: builtins.list[dict[str, Any]] | None = None,
        confirm: bool = False,
    ) -> BoardWriteResult:
        sort_by_hrefs = self._sort_by_hrefs(sort_by)
        if project is not None:
            await self._resolve_project_ref(project, write=True)
        elif not (
            scope_policy.scope_allows_all(self._settings.read_projects)
            and scope_policy.scope_allows_all(self._settings.write_projects)
        ):
            # No single project targeted -- project_scope stays None (no one
            # project is "the" denial target), but policy_decision must still
            # reflect the real outcome rather than staying at whatever an
            # unrelated earlier check on this call last set it to.
            policy_observation.record_project_scope(None)
            policy_observation.record_policy_decision("project_scope_write_denied")
            raise ProjectScopeDeniedError(
                "Project-scoped board writes require a project unless both OPENPROJECT_READ_PROJECTS and "
                "OPENPROJECT_WRITE_PROJECTS are '*'."
            )

        payload = await self._build_write_payload(
            name=name,
            project=project,
            public=public,
            starred=starred,
            include_subprojects=include_subprojects,
            show_hierarchies=show_hierarchies,
            timeline_visible=timeline_visible,
            group_by=group_by,
            columns=columns,
            sort_by_hrefs=sort_by_hrefs,
            highlighted_attributes=highlighted_attributes,
            filters=filters,
        )
        form = await self._api.create_form(payload)
        stored_query_policy.ensure_stored_query_allowed(form.definition, settings=self._settings)
        identity_project = form.payload.get("_links", {}).get("project", {}).get("title")
        outcome = await _finalize_write(
            confirm=confirm,
            entity="board",
            settings=self._settings,
            payload=form.payload,
            validation_errors=form.validation_errors,
            identity={"board_id": None, "project": identity_project},
            ensure_write_enabled=lambda: access.ensure_write_enabled("board", settings=self._settings),
            commit=self._api.commit_create,
            committed_identity=lambda summary: {"board_id": summary.id, "project": summary.project},
            rejected_message="OpenProject rejected the proposed board changes. Fix the validation errors before confirming.",
            preview_message="OpenProject validated the board. Ask for confirmation, then call again with confirm=true to create it.",
            success_message="Board created successfully.",
        )
        return self._to_write_result("create", outcome)

    async def update(
        self,
        *,
        board_id: int,
        name: str | None = None,
        project: str | None = None,
        public: bool | None = None,
        starred: bool | None = None,
        include_subprojects: bool | None = None,
        show_hierarchies: bool | None = None,
        timeline_visible: bool | None = None,
        group_by: str | None = None,
        columns: builtins.list[str] | None = None,
        sort_by: builtins.list[str] | None = None,
        highlighted_attributes: builtins.list[str] | None = None,
        filters: builtins.list[dict[str, Any]] | None = None,
        confirm: bool = False,
    ) -> BoardWriteResult:
        sort_by_hrefs = self._sort_by_hrefs(sort_by)
        current = await self._api.get(board_id)
        board_policy.ensure_board_write_allowed(
            current.project_link, settings=self._settings, project_id_to_identifier=self._project_id_to_identifier
        )
        board_policy.ensure_board_read_allowed(
            current.project_link, settings=self._settings, project_id_to_identifier=self._project_id_to_identifier
        )
        if project is not None:
            # A project re-parent target is a DIFFERENT project from the one
            # current.project_link was just checked against above -- that
            # check alone would let a caller move a board into a project
            # outside OPENPROJECT_WRITE_PROJECTS, since _build_write_payload's
            # own resolve_project_ref call below only resolves the target
            # (write=False, for href-building), it never authorizes it.
            await self._resolve_project_ref(project, write=True)
        payload = await self._build_write_payload(
            name=name,
            project=project,
            public=public,
            starred=starred,
            include_subprojects=include_subprojects,
            show_hierarchies=show_hierarchies,
            timeline_visible=timeline_visible,
            group_by=group_by,
            columns=columns,
            sort_by_hrefs=sort_by_hrefs,
            highlighted_attributes=highlighted_attributes,
            filters=filters,
        )
        form = await self._api.update_form(board_id, payload)
        if form.definition is None or form.definition != current.definition:
            stored_query_policy.ensure_stored_query_allowed(form.definition, settings=self._settings)
        identity_project = form.payload.get("_links", {}).get("project", {}).get("title") or current.summary.project
        outcome = await _finalize_write(
            confirm=confirm,
            entity="board",
            settings=self._settings,
            payload=form.payload,
            validation_errors=form.validation_errors,
            identity={"board_id": board_id, "project": identity_project},
            ensure_write_enabled=lambda: access.ensure_write_enabled("board", settings=self._settings),
            commit=lambda p: self._api.commit_update(board_id, p),
            committed_identity=lambda summary: {"board_id": summary.id, "project": summary.project},
            rejected_message="OpenProject rejected the proposed board changes. Fix the validation errors before confirming.",
            preview_message="OpenProject validated the board update. Ask for confirmation, then call again with confirm=true to write it.",
            success_message="Board updated successfully.",
        )
        return self._to_write_result("update", outcome)

    async def delete(self, *, board_id: int, confirm: bool = False) -> BoardWriteResult:
        current = await self._api.get(board_id)
        board_policy.ensure_board_read_allowed(
            current.project_link, settings=self._settings, project_id_to_identifier=self._project_id_to_identifier
        )
        board_policy.ensure_board_write_allowed(
            current.project_link, settings=self._settings, project_id_to_identifier=self._project_id_to_identifier
        )
        board = self._stamp(current.detail)
        payload = record_payload(board, id="id", name="name")

        async def _commit(p: dict[str, Any]) -> BoardDetail:
            await self._api.delete(board_id)
            return board

        outcome = await _finalize_write(
            entity="board",
            settings=self._settings,
            confirm=confirm,
            payload=payload,
            record_built_payload=True,
            validation_errors={},
            identity={"board_id": board.id, "project": board.project},
            ensure_write_enabled=lambda: access.ensure_write_enabled("board", settings=self._settings),
            commit=_commit,
            committed_identity=lambda d: {"board_id": d.id, "project": d.project},
            rejected_message="",
            preview_message="OpenProject found the board. Ask for confirmation, then call again with confirm=true to delete it.",
            success_message="Board deleted successfully.",
        )
        return self._to_write_result("delete", outcome)

    def _guard_write_keys(
        self,
        *,
        name: str | None,
        project: str | None,
        public: bool | None,
        starred: bool | None,
        include_subprojects: bool | None,
        show_hierarchies: bool | None,
        timeline_visible: bool | None,
        group_by: str | None,
        columns: builtins.list[str] | None,
        sort_by: builtins.list[str] | None,
        highlighted_attributes: builtins.list[str] | None,
        filters: builtins.list[dict[str, Any]] | None,
    ) -> None:
        """Refuses a write that sends a key whose owner is hidden. Naming `group_by` without `show_hierarchies` also
        sends `showHierarchies` (False), so a hide of `show_hierarchies` refuses it."""
        if name is not None:
            hidden_fields.ensure_payload_key_writable("board", "name", settings=self._settings)
        if public is not None:
            hidden_fields.ensure_payload_key_writable("board", "public", settings=self._settings)
        if starred is not None:
            hidden_fields.ensure_payload_key_writable("board", "starred", settings=self._settings)
        if include_subprojects is not None:
            hidden_fields.ensure_payload_key_writable("board", "includeSubprojects", settings=self._settings)
        if show_hierarchies is not None:
            hidden_fields.ensure_payload_key_writable(
                "board", "showHierarchies", send="caller", settings=self._settings
            )
        elif group_by is not None:
            hidden_fields.ensure_payload_key_writable(
                "board", "showHierarchies", send="derived", settings=self._settings
            )
        if timeline_visible is not None:
            hidden_fields.ensure_payload_key_writable("board", "timelineVisible", settings=self._settings)
        if filters is not None:
            hidden_fields.ensure_payload_key_writable("board", "filters", settings=self._settings)
        if project is not None:
            hidden_fields.ensure_payload_key_writable("board", "_links.project", settings=self._settings)
        if group_by is not None:
            hidden_fields.ensure_payload_key_writable("board", "_links.groupBy", settings=self._settings)
        if columns is not None:
            hidden_fields.ensure_payload_key_writable("board", "_links.columns", settings=self._settings)
        if sort_by is not None:
            hidden_fields.ensure_payload_key_writable("board", "_links.sortBy", settings=self._settings)
        if highlighted_attributes is not None:
            hidden_fields.ensure_payload_key_writable("board", "_links.highlightedAttributes", settings=self._settings)

    async def _build_write_payload(
        self,
        *,
        name: str | None,
        project: str | None,
        public: bool | None,
        starred: bool | None,
        include_subprojects: bool | None,
        show_hierarchies: bool | None,
        timeline_visible: bool | None,
        group_by: str | None,
        columns: builtins.list[str] | None,
        sort_by_hrefs: builtins.list[str] | None,
        highlighted_attributes: builtins.list[str] | None,
        filters: builtins.list[dict[str, Any]] | None,
    ) -> dict[str, Any]:
        self._guard_write_keys(
            name=name,
            project=project,
            public=public,
            starred=starred,
            include_subprojects=include_subprojects,
            show_hierarchies=show_hierarchies,
            timeline_visible=timeline_visible,
            group_by=group_by,
            columns=columns,
            sort_by=sort_by_hrefs,
            highlighted_attributes=highlighted_attributes,
            filters=filters,
        )
        payload: dict[str, Any] = {}
        links: dict[str, Any] = {}

        if name is not None:
            payload["name"] = name
        if public is not None:
            payload["public"] = public
        if starred is not None:
            payload["starred"] = starred
        if include_subprojects is not None:
            payload["includeSubprojects"] = include_subprojects

        effective_show_hierarchies = show_hierarchies
        if group_by is not None and show_hierarchies is None:
            effective_show_hierarchies = False
        if effective_show_hierarchies is not None:
            payload["showHierarchies"] = effective_show_hierarchies

        if timeline_visible is not None:
            payload["timelineVisible"] = timeline_visible
        if filters is not None:
            payload["filters"] = filters

        if project is not None:
            project_payload = await self._resolve_project_ref(project, write=False)
            links["project"] = {"href": _api_href(f"projects/{project_payload['id']}", api_prefix=self._api_prefix)}
        if group_by is not None:
            links["groupBy"] = {"href": self._resolve_query_reference_href(group_by, kind="group_by")}
        if columns is not None:
            links["columns"] = [{"href": self._resolve_query_reference_href(item, kind="column")} for item in columns]
        if sort_by_hrefs is not None:
            links["sortBy"] = [{"href": href} for href in sort_by_hrefs]
        if highlighted_attributes is not None:
            links["highlightedAttributes"] = [
                {"href": self._resolve_query_reference_href(item, kind="column")} for item in highlighted_attributes
            ]

        if links:
            payload["_links"] = links
        return payload

    def _to_write_result(self, action: str, outcome: _WriteOutcome[BoardDetail]) -> BoardWriteResult:
        return BoardWriteResult(
            action=action,
            state=outcome.state,
            ready=outcome.ready,
            message=outcome.message,
            payload=outcome.payload,
            validation_errors=outcome.validation_errors,
            result=self._stamp(outcome.detail) if outcome.detail else None,
            **outcome.identity,
        )
