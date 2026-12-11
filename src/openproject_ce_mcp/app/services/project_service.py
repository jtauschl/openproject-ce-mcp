"""Application Services for the Projects domain.

Depends on the ProjectApi Protocol, never HttpxProjectApi concretely (enforced by
the architecture-boundary test). Two classes in one file (ProjectService and
ProjectAdminService), sharing the same ProjectApi/ProjectResolver dependencies --
splitting into a second file would mostly relocate, not reduce, complexity.

get_my_project_access and get_project_work_package_context are NOT here: they
combine Projects with the Memberships/Work-Package-schema domains, and a
Service must not depend on another Service. They stay as top-level
orchestration that calls into ProjectService/ProjectResolver for the project-
identity part only.

`_WriteOutcome`/`_finalize_write` are shared via `app/services/_write_outcome.py`
(unified once a 3rd domain needed the identical state machine).
"""

from __future__ import annotations

import functools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import unquote

from ... import project_columns
from ...config import Settings
from ...models import (
    FavoriteWriteResult,
    ProjectAdminContext,
    ProjectConfiguration,
    ProjectCopyResult,
    ProjectDetail,
    ProjectFieldSchema,
    ProjectListResult,
    ProjectPhase,
    ProjectPhaseDefinition,
    ProjectPhaseDefinitionListResult,
    ProjectRef,
    ProjectSummary,
    ProjectWriteResult,
    ResolvedParentProject,
    SortCriterion,
)
from ..api_href import api_href as _api_href
from ..errors import InvalidInputError
from ..link_titles import without_foreign_capable_titles
from ..offered_values import offered_clause
from ..pagination import clamp_limit
from ..policies import access, hidden_fields, project_query_policy
from ..policies import project_policy as project_policy_module
from ..policies import scope as scope_policy
from ..policies.custom_field_keys import is_custom_comment_key, is_typed_custom_comment_key
from ..policies.scope import ensure_project_link_allowed, payload_allowed
from ..ports.project_api import ProjectApi, ProjectRecord
from ..ports.project_resolution import AllowedValuesMemo
from ..ports.scoped_reference import ScopedReferencesAllowedBulkCheck
from ..resolvers.project_query import fetch_project_records, project_payload_name
from ..resolvers.project_resolver import ProjectResolver
from ..resource_href import ResourceLinks
from ..version_gate import call_query_version_gated, call_version_gated
from . import _stored_text_edit
from ._custom_field_filters import append_custom_field_filters
from ._custom_field_masking import mask_custom_field_values
from ._custom_field_writes import apply_custom_fields, ensure_custom_fields_input_writable
from ._error_masking import redacted_server_errors, redacted_validation_errors
from ._payload_masking import record_payload, shown_payload, stamped_results
from ._project_presentation import hidden_references_replaced, present_detail, present_summaries
from ._write_outcome import _finalize_write, _WriteOutcome

SUBJECT_LIMIT = 255


# Duplicated from httpx_project_api.py's helpers of the same name (a
# deliberate duplication) -- Services must not import Adapters. These are
# generic string/href utilities, not HAL->model mapping (which stays adapter-
# only), needed here for job-status-URL parsing (copy()), status-href
# matching (_resolve_status_href), and name trimming (set_favorite()).
#
# id_from_href is NOT duplicated here -- it lives in app/policies/scope.py
# (imported above) instead, shared by this module, scope.py's own internal
# use, and file_link_service.py.
def _trim_text(value: Any, *, limit: int) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    if not text:
        return None
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _slug_from_href(href: str | None) -> str | None:
    if not href:
        return None
    parts = href.rstrip("/").split("/")
    try:
        slug = parts[-1]
        return unquote(slug) or None
    except IndexError:
        return None


# "Clear this field" sentinel for `parent` (unassign via _links.parent =
# {"href": null}), distinguishing it from `None` ("leave unchanged"). Lives
# here (not client.py's own CLEAR) because Services must not import from
# client.py; client.py's create_project/update_project/copy_project wrappers
# translate their own CLEAR into this one at the call boundary.
CLEAR_PARENT = object()


@dataclass(frozen=True)
class _ProjectWritePayload:
    payload: dict[str, Any]
    parent_target: ResolvedParentProject | None


def _without_uncovered_parents(
    value: ProjectSummary, *, settings: Settings, project_id_to_identifier: Mapping[int, str]
) -> ProjectSummary:
    # A readable project can sit below parents the read allowlist does not cover; their names
    # and display ids must not reach the result through the parent link or the ancestor chain.
    def covered(project_id: int | None) -> bool:
        if scope_policy.scope_allows_all(settings.read_projects):
            return True
        return project_id is not None and scope_policy.project_known_by_id_allowed(
            project_id, settings=settings, project_id_to_identifier=project_id_to_identifier
        )

    if value.parent_id is not None and not covered(value.parent_id):
        value = replace(value, parent_id=None, parent_name=None)
    if isinstance(value, ProjectDetail) and value.ancestors:
        kept = [entry for entry in value.ancestors if covered(scope_policy.id_from_href(entry.get("href")))]
        # The cap flag stays only when nothing was left out, as for the work package hierarchy: a
        # flag kept after dropping entries would show that more ancestors exist.
        value = replace(
            value,
            ancestors=kept or None,
            ancestors_truncated=value.ancestors_truncated and len(kept) == len(value.ancestors),
        )
    return value


def _stamp_project(value: Any, *, settings: Settings, project_id_to_identifier: Mapping[int, str]) -> Any:
    # The adapter computes description_truncated/description_length AND
    # status_explanation_truncated/status_explanation_length before hidden-field
    # masking exists (masking is a Service concern) --
    # apply_hidden_fields only drops the field key itself, so without this, a
    # hidden field's length/truncation state would still leak through its
    # sibling metadata fields. Zero both pairs out here, mirroring
    # VersionService._stamp. Shared by ProjectService AND ProjectAdminService
    # (the embedded ProjectSummary in ProjectAdminContext.project needs the
    # identical treatment, not just a bare apply_hidden_fields call).
    if isinstance(value, ProjectSummary):
        value = _without_uncovered_parents(value, settings=settings, project_id_to_identifier=project_id_to_identifier)
        value = mask_custom_field_values(value, entity="project", settings=settings)
        if hidden_fields.field_hidden("project", "description", settings=settings):
            value = replace(value, description_truncated=False, description_length=None)
        if hidden_fields.field_hidden("project", "status_explanation", settings=settings):
            value = replace(value, status_explanation_truncated=False, status_explanation_length=None)
    return hidden_fields.apply_hidden_fields("project", value, settings=settings)


@stamped_results
@redacted_server_errors("project")
class ProjectService:
    def __init__(
        self,
        *,
        api: ProjectApi,
        settings: Settings,
        project_id_to_identifier: Mapping[int, str],
        resolver: ProjectResolver,
        references_allowed: ScopedReferencesAllowedBulkCheck,
        api_prefix: str,
    ) -> None:
        self._api = api
        self._settings = settings
        self._project_id_to_identifier = project_id_to_identifier
        self._resolver = resolver
        self._references_allowed = references_allowed
        self._resource_links = ResourceLinks(settings.base_url)
        self._api_prefix = api_prefix

    def _stamp(self, value: Any) -> Any:
        return _stamp_project(value, settings=self._settings, project_id_to_identifier=self._project_id_to_identifier)

    async def list(
        self,
        *,
        search: str | None = None,
        offset: int = 1,
        limit: int | None = None,
        custom_field_filters: dict[str, dict[str, Any]] | None = None,
        sort_by: list[SortCriterion] | None = None,
    ) -> ProjectListResult:
        access.ensure_read_enabled("project", settings=self._settings)
        project_query_policy.ensure_query_allowed(
            settings=self._settings,
            filters=[
                name for name, value in (("search", search), ("custom_field_filters", custom_field_filters)) if value
            ],
            sort_fields=[criterion.field for criterion in sort_by or []],
        )
        filter_fragments: list[dict[str, Any]] = []
        append_custom_field_filters(filter_fragments, custom_field_filters, settings=self._settings)
        effective_limit = clamp_limit(
            limit,
            default_page_size=self._settings.default_page_size,
            max_page_size=self._settings.max_page_size,
            max_results=self._settings.max_results,
        )
        fetch = functools.partial(
            fetch_project_records,
            api=self._api,
            settings=self._settings,
            search=search,
            offset=offset,
            limit=effective_limit,
            text_limit=self._settings.text_limit,
            custom_field_filters=filter_fragments,
            sort_by=sort_by,
        )
        # One hint per newer column, oldest release innermost, so a rejection names every release that
        # could be the cause.
        call = fetch
        for column, floor in project_columns.floors_used(criterion.field for criterion in sort_by or []):
            call = functools.partial(call_query_version_gated, call, feature=f"the {column} column", floor=floor)
        page_records, total, next_offset, truncated = await call()
        summaries = await present_summaries(
            page_records, settings=self._settings, references_allowed=self._references_allowed
        )
        stamped = [self._stamp(item) for item in summaries]
        return ProjectListResult(
            offset=offset,
            limit=effective_limit,
            total=total,
            count=len(stamped),
            next_offset=next_offset,
            truncated=truncated,
            results=stamped,
        )

    async def get(self, project_ref: str, *, text_limit: int | None = None) -> ProjectDetail:
        # Default (text_limit=None) returns the full description/status_explanation
        # uncapped, like get_work_package: opening a single project means you want
        # to read it, so nothing is cut unless the caller asks for a smaller cap.
        access.ensure_read_enabled("project", settings=self._settings)
        record = await self._resolver.resolve_record(project_ref, write=False, text_limit=text_limit)
        return self._stamp(
            await present_detail(record, settings=self._settings, references_allowed=self._references_allowed)
        )

    async def get_configuration(self, project_ref: str) -> ProjectConfiguration:
        access.ensure_read_enabled("project", settings=self._settings)
        record = await self._resolver.resolve_record(project_ref, write=False)
        project = self._stamp(record.summary)
        configuration = await self._api.get_configuration(project.id)
        return hidden_fields.apply_hidden_fields(
            "project_configuration",
            self._normalize_configuration(configuration, project=project),
            settings=self._settings,
        )

    async def list_phase_definitions(self) -> ProjectPhaseDefinitionListResult:
        access.ensure_read_enabled("project", settings=self._settings)
        results = [
            hidden_fields.apply_hidden_fields("project_phase_definition", item, settings=self._settings)
            for item in await self._api.list_phase_definitions()
        ]
        return ProjectPhaseDefinitionListResult(count=len(results), results=results)

    async def get_phase_definition(self, phase_definition_id: int) -> ProjectPhaseDefinition:
        access.ensure_read_enabled("project", settings=self._settings)
        definition = await self._api.get_phase_definition(phase_definition_id)
        return hidden_fields.apply_hidden_fields("project_phase_definition", definition, settings=self._settings)

    async def get_phase(self, phase_id: int) -> ProjectPhase:
        access.ensure_read_enabled("project", settings=self._settings)
        record = await self._api.get_phase(phase_id)
        # Always checked (fail-closed on a missing link too): a phase with no
        # project link must not be readable under a non-wildcard scope, not
        # silently allowed through.
        ensure_project_link_allowed(
            record.project_link, settings=self._settings, project_id_to_identifier=self._project_id_to_identifier
        )
        return hidden_fields.apply_hidden_fields("project_phase", record.phase, settings=self._settings)

    async def create(
        self,
        *,
        name: str,
        identifier: str,
        description: str | None = None,
        public: bool | None = None,
        active: bool | None = None,
        status: str | None = None,
        status_explanation: str | None = None,
        parent: str | object | None = None,
        custom_fields: dict[str, Any] | None = None,
        confirm: bool = False,
    ) -> ProjectWriteResult:
        project_policy_module.ensure_project_create_target_allowed(identifier=identifier, settings=self._settings)
        built = await self._build_write_payload(
            name=name,
            identifier=identifier,
            description=description,
            public=public,
            active=active,
            status=status,
            status_explanation=status_explanation,
            parent=parent,
            custom_fields=custom_fields,
            project_id=None,
        )
        form = await self._api.create_form(built.payload)
        outcome = await _finalize_write(
            confirm=confirm,
            entity="project",
            settings=self._settings,
            payload=form.payload,
            validation_errors=form.validation_errors,
            identity={"project_id": None, "project": None},
            ensure_write_enabled=lambda: access.ensure_write_enabled("project", settings=self._settings),
            commit=self._api.commit_create,
            committed_identity=lambda r: {"project_id": r.summary.id, "project": r.summary.name},
            rejected_message="OpenProject rejected the proposed project changes. Fix the validation errors before confirming.",
            preview_message="OpenProject validated the project. Ask for confirmation, then call again with confirm=true to create it.",
            success_message="Project created successfully.",
        )
        return await self._to_write_result("create", outcome, built.parent_target)

    async def update(
        self,
        *,
        project_ref: str,
        name: str | None = None,
        identifier: str | None = None,
        description: str | None = None,
        description_append: str | None = None,
        description_replace: Mapping[str, str] | None = None,
        public: bool | None = None,
        active: bool | None = None,
        status: str | None = None,
        status_explanation: str | None = None,
        status_explanation_append: str | None = None,
        status_explanation_replace: Mapping[str, str] | None = None,
        parent: str | object | None = None,
        custom_fields: dict[str, Any] | None = None,
        confirm: bool = False,
    ) -> ProjectWriteResult:
        record = await self._resolver.resolve_record(project_ref, write=True)
        project = record.summary
        description, description_sentence = _stored_text_edit.edit_stored_field(
            "project",
            "description",
            "description",
            (record.payload.get("description") or {}).get("raw"),
            description,
            description_append,
            description_replace,
            settings=self._settings,
        )
        status_explanation, status_explanation_sentence = _stored_text_edit.edit_stored_field(
            "project",
            "statusExplanation",
            "status_explanation",
            (record.payload.get("statusExplanation") or {}).get("raw"),
            status_explanation,
            status_explanation_append,
            status_explanation_replace,
            settings=self._settings,
        )
        sentence = _stored_text_edit.joined_sentences(description_sentence, status_explanation_sentence)
        built = await self._build_write_payload(
            name=name,
            identifier=identifier,
            description=description,
            public=public,
            active=active,
            status=status,
            status_explanation=status_explanation,
            parent=parent,
            custom_fields=custom_fields,
            project_id=project.id,
        )
        hidden_replaced = await hidden_references_replaced(
            record, built.payload.get("_links", {}), settings=self._settings, check=self._references_allowed
        )
        if hidden_replaced:
            raise InvalidInputError(
                f"Project {project_ref} has {hidden_replaced} version custom field value(s) in a project "
                "OPENPROJECT_READ_PROJECTS does not cover or the token cannot see, which this change would replace or remove. "
                "Leave the version custom fields unchanged."
            )
        form = await self._api.update_form(project.id, built.payload)
        outcome = await _finalize_write(
            confirm=confirm,
            entity="project",
            settings=self._settings,
            payload=form.payload,
            validation_errors=form.validation_errors,
            identity={"project_id": project.id, "project": project.name},
            ensure_write_enabled=lambda: access.ensure_write_enabled("project", settings=self._settings),
            commit=lambda p: self._api.commit_update(project.id, p),
            committed_identity=lambda r: {"project_id": r.summary.id, "project": r.summary.name},
            rejected_message="OpenProject rejected the proposed project changes. Fix the validation errors before confirming.",
            preview_message=_stored_text_edit.with_sentence(
                "OpenProject validated the project change. Ask for confirmation, then call again with confirm=true to write it.",
                sentence,
            ),
            success_message=_stored_text_edit.with_sentence("Project updated successfully.", sentence),
        )
        return await self._to_write_result("update", outcome, built.parent_target)

    async def delete(self, *, project_ref: str, confirm: bool = False) -> ProjectWriteResult:
        record = await self._resolver.resolve_record(project_ref, write=True)
        project = self._stamp(record.summary)
        payload = record_payload(project, id="id", identifier="identifier", name="name")

        async def _commit(p: dict[str, Any]) -> None:
            await self._api.delete(project.id)

        outcome = await _finalize_write(
            entity="project",
            settings=self._settings,
            confirm=confirm,
            payload=payload,
            record_built_payload=True,
            validation_errors={},
            identity={"project_id": project.id, "project": project.name},
            ensure_write_enabled=lambda: access.ensure_write_enabled("project", settings=self._settings),
            commit=_commit,
            committed_identity=lambda d: {"project_id": project.id, "project": project.name},
            rejected_message="",
            preview_message="OpenProject found the project. Ask for confirmation, then call again with confirm=true to delete it.",
            success_message=(
                "Project deletion scheduled: OpenProject archived the project and deletes it in a background job."
            ),
        )
        return ProjectWriteResult(
            action="delete",
            state=outcome.state,
            ready=outcome.ready,
            message=outcome.message,
            payload=outcome.payload,
            validation_errors=outcome.validation_errors,
            result=outcome.detail,
            **outcome.identity,
        )

    async def copy(
        self,
        *,
        source_project: str,
        name: str,
        identifier: str,
        description: str | None = None,
        public: bool | None = None,
        active: bool | None = None,
        status: str | None = None,
        status_explanation: str | None = None,
        parent: str | object | None = None,
        custom_fields: dict[str, Any] | None = None,
        confirm: bool = False,
    ) -> ProjectCopyResult:
        source_record = await self._resolver.resolve_record(source_project, write=True)
        # Also validate the destination so a copy cannot create a project outside
        # the read/write allowlist (the source being allowed is not sufficient).
        project_policy_module.ensure_project_create_target_allowed(identifier=identifier, settings=self._settings)
        project = source_record.summary
        if any(is_typed_custom_comment_key(key) for key in custom_fields or ()):
            raise InvalidInputError(
                "copy_project cannot set a custom field comment: OpenProject answers a copy request that names one "
                "with HTTP 500."
            )
        built = await self._build_write_payload(
            name=name,
            identifier=identifier,
            description=description,
            public=public,
            active=active,
            status=status,
            status_explanation=status_explanation,
            parent=parent,
            custom_fields=custom_fields,
            project_id=None,
            copy_of=project.id,
        )
        form = await self._api.copy_form(project.id, built.payload)
        # The form echoes a comment key for every commented attribute, and OpenProject answers a copy request
        # that carries one with HTTP 500 (its copy job cannot serialize the comment's numeric key).
        copy_payload = {key: value for key, value in form.payload.items() if not is_custom_comment_key(key)}
        shown = shown_payload(without_foreign_capable_titles(copy_payload), entity="project", settings=self._settings)
        ready = not form.validation_errors
        errors = redacted_validation_errors(form.validation_errors, entity="project", settings=self._settings)
        if not confirm:
            return ProjectCopyResult(
                action="copy",
                state="preview" if ready else "rejected",
                ready=ready,
                message=(
                    "OpenProject validated the project copy. Ask for confirmation, then call again with confirm=true to start the copy job."
                    if ready
                    else "OpenProject rejected the project copy payload. Fix the validation errors and try again."
                ),
                source_project_id=project.id,
                source_project=project.name,
                payload=shown,
                validation_errors=errors,
                job_status_id=None,
                parent_target=built.parent_target,
            )
        if form.validation_errors:
            return ProjectCopyResult(
                action="copy",
                state="invalid",
                ready=False,
                message="OpenProject rejected the project copy payload. Fix the validation errors and try again.",
                source_project_id=project.id,
                source_project=project.name,
                payload=shown,
                validation_errors=errors,
                job_status_id=None,
                parent_target=built.parent_target,
            )
        access.ensure_write_enabled("project", settings=self._settings)
        job_status_url = await self._api.commit_copy(project.id, copy_payload)
        return ProjectCopyResult(
            action="copy",
            state="confirmed",
            ready=True,
            message="Project copy job started successfully.",
            source_project_id=project.id,
            source_project=project.name,
            payload=shown,
            validation_errors={},
            # Job status ids are UUIDs (OpenProject's job_status API route
            # declares job_id as `type: String, desc: "Job UUID"` on every
            # supported version), never a plain integer -- id_from_href's
            # int() parse would always fail here and silently return None.
            # job_status_url itself (from the HTTP redirect Location header) is
            # not exposed in the response: get_job_status already accepts
            # job_status_id, so the URL would be redundant with no independent
            # value, only an extra cost in tokens.
            job_status_id=_slug_from_href(job_status_url),
            parent_target=built.parent_target,
        )

    async def set_favorite(self, project_ref: str, *, favorite: bool, confirm: bool) -> FavoriteWriteResult:
        # Use the workspaces endpoint (the project-favorite path is deprecated).
        payload = await self._resolver.resolve(project_ref, write=True)
        hidden_fields.ensure_payload_key_writable("project", "action.favorite", settings=self._settings)
        project_id = int(payload["id"])
        project_name = _trim_text(payload.get("name"), limit=SUBJECT_LIMIT)
        action = "favorite" if favorite else "unfavorite"
        if not confirm:
            verb = "mark as favorite" if favorite else "remove from favorites"
            return FavoriteWriteResult(
                action=action,
                state="preview",
                ready=True,
                message=f"OpenProject is ready to {verb}. Ask for confirmation, then call again with confirm=true.",
                project_id=project_id,
                project=project_name,
            )
        access.ensure_write_enabled("project", settings=self._settings)
        # The workspaces favorite endpoint exists only from 17.0; on older
        # instances a 404 is translated into a clear version hint. Kept in the
        # Service (not the adapter) -- the adapter stays a dumb HTTP translator.
        await call_version_gated(
            lambda: self._api.set_favorite(project_id, favorite=favorite),
            feature="Project favorites",
            floor="17.0",
        )
        return FavoriteWriteResult(
            action=action,
            state="confirmed",
            ready=True,
            message=f"Project {'added to' if favorite else 'removed from'} favorites.",
            project_id=project_id,
            project=project_name,
        )

    def _guard_write_keys(
        self,
        *,
        name: str | None,
        identifier: str | None,
        description: str | None,
        public: bool | None,
        active: bool | None,
        status: str | None,
        status_explanation: str | None,
        parent: str | object | None,
    ) -> None:
        """Refuses a write that sends a key whose owner is hidden, before the schema probe and before the parent is
        resolved. A cleared parent (a sentinel) is a named key like any other, so `is not None` covers it. The builder
        `_build_write_payload` calls it first, so create, update and copy share one guard."""
        if name is not None:
            hidden_fields.ensure_payload_key_writable("project", "name", settings=self._settings)
        if identifier is not None:
            hidden_fields.ensure_payload_key_writable("project", "identifier", settings=self._settings)
        if description is not None:
            hidden_fields.ensure_payload_key_writable("project", "description", settings=self._settings)
        if public is not None:
            hidden_fields.ensure_payload_key_writable("project", "public", settings=self._settings)
        if active is not None:
            hidden_fields.ensure_payload_key_writable("project", "active", settings=self._settings)
        if status_explanation is not None:
            hidden_fields.ensure_payload_key_writable("project", "statusExplanation", settings=self._settings)
        if status is not None:
            hidden_fields.ensure_payload_key_writable("project", "_links.status", settings=self._settings)
        if parent is not None:
            hidden_fields.ensure_payload_key_writable("project", "_links.parent", settings=self._settings)

    async def _build_write_payload(
        self,
        *,
        name: str | None,
        identifier: str | None,
        description: str | None,
        public: bool | None,
        active: bool | None,
        status: str | None,
        status_explanation: str | None,
        parent: str | object | None,
        custom_fields: dict[str, Any] | None,
        project_id: int | None,
        copy_of: int | None = None,
    ) -> _ProjectWritePayload:
        if custom_fields:
            ensure_custom_fields_input_writable("project", custom_fields, settings=self._settings)
        self._guard_write_keys(
            name=name,
            identifier=identifier,
            description=description,
            public=public,
            active=active,
            status=status,
            status_explanation=status_explanation,
            parent=parent,
        )
        payload: dict[str, Any] = {}
        parent_target: ResolvedParentProject | None = None
        links: dict[str, dict[str, str | None]] = {}
        schema_result = await self._api.get_schema(project_id=project_id, draft_payload=payload)
        schema = schema_result.schema

        if name is not None:
            payload["name"] = name
        if identifier is not None:
            payload["identifier"] = identifier
        if description is not None:
            payload["description"] = {"format": "markdown", "raw": description}
        if public is not None:
            payload["public"] = public
        if active is not None:
            payload["active"] = active
        if status_explanation is not None:
            payload["statusExplanation"] = {"format": "markdown", "raw": status_explanation}
        if status is not None:
            links["status"] = {"href": self._resolve_status_href(schema, status)}
        if parent is CLEAR_PARENT:
            links["parent"] = {"href": None}
        elif parent is not None:
            assert isinstance(parent, str)
            # write=True: reparenting must be authorized on the new parent
            # too, not just on the project being updated -- otherwise a
            # caller with write access to project A could attach it under
            # project B they can only read, the same gap update_board's
            # reparent-target fix already closed for boards.
            parent_record = await self._resolver.resolve_record(parent, write=True)
            parent_summary = parent_record.summary
            links["parent"] = {"href": _api_href(f"projects/{parent_summary.id}", api_prefix=self._api_prefix)}
            parent_target = self._stamp(
                ResolvedParentProject(
                    id=parent_summary.id, identifier=parent_summary.identifier, name=parent_summary.name
                )
            )
        if custom_fields:
            if copy_of is not None:
                # The copy form offers its own options (versions assignable to the new project).
                schema = (await self._api.get_copy_schema(copy_of, draft_payload=payload)).schema
            await apply_custom_fields(
                payload,
                links,
                schema,
                custom_fields,
                subject="project",
                settings=self._settings,
                resource_links=self._resource_links,
                check=self._references_allowed,
                field_options=functools.partial(self._api.field_options, cache=AllowedValuesMemo()),
            )
        if links:
            payload["_links"] = links
        return _ProjectWritePayload(payload=payload, parent_target=parent_target)

    def _resolve_status_href(self, schema: dict[str, Any], raw_value: str) -> str:
        field = schema.get("status")
        if not isinstance(field, dict):
            raise InvalidInputError("OpenProject schema does not expose the project status field.")
        offered: list[str | None] = []
        for item in field.get("_links", {}).get("allowedValues", []):
            if not isinstance(item, dict):
                continue
            href = item.get("href")
            title = _trim_text(item.get("title"), limit=SUBJECT_LIMIT)
            offered.append(title)
            item_id = _slug_from_href(href)
            if (raw_value.casefold() == (title or "").casefold() or raw_value == item_id) and href:
                return href
        raise InvalidInputError(
            f"OpenProject project status '{raw_value}' is not allowed."
            + offered_clause(offered, plural="statuses", sort=False)
        )

    async def _to_write_result(
        self,
        action: str,
        outcome: _WriteOutcome[ProjectRecord],
        parent_target: ResolvedParentProject | None = None,
    ) -> ProjectWriteResult:
        detail = (
            await present_detail(outcome.detail, settings=self._settings, references_allowed=self._references_allowed)
            if outcome.detail
            else None
        )
        return ProjectWriteResult(
            action=action,
            state=outcome.state,
            ready=outcome.ready,
            message=outcome.message,
            payload=outcome.payload,
            validation_errors=outcome.validation_errors,
            result=self._stamp(detail) if detail else None,
            parent_target=parent_target,
            **outcome.identity,
        )

    def _normalize_configuration(self, payload: dict[str, Any], *, project: ProjectSummary) -> ProjectConfiguration:
        return ProjectConfiguration(
            project_id=project.id,
            project_name=project.name,
            maximum_attachment_file_size_bytes=payload.get("maximumAttachmentFileSize"),
            maximum_api_v3_page_size=payload.get("maximumAPIV3PageSize"),
            per_page_options=[int(item) for item in payload.get("perPageOptions", []) if isinstance(item, int)],
            duration_format=_trim_text(payload.get("durationFormat"), limit=SUBJECT_LIMIT),
            hours_per_day=payload.get("hoursPerDay"),
            days_per_month=payload.get("daysPerMonth"),
            active_feature_flags=sorted(
                str(item) for item in payload.get("activeFeatureFlags", []) if str(item).strip()
            ),
            available_features=sorted(str(item) for item in payload.get("availableFeatures", []) if str(item).strip()),
            trialling_features=sorted(str(item) for item in payload.get("triallingFeatures", []) if str(item).strip()),
            enabled_internal_comments=payload.get("enabledInternalComments"),
        )


class ProjectAdminService:
    def __init__(
        self,
        *,
        api: ProjectApi,
        settings: Settings,
        project_id_to_identifier: Mapping[int, str],
        resolver: ProjectResolver,
        references_allowed: ScopedReferencesAllowedBulkCheck,
    ) -> None:
        self._api = api
        self._settings = settings
        self._project_id_to_identifier = project_id_to_identifier
        self._resolver = resolver
        self._references_allowed = references_allowed

    def _without_uncovered_options(
        self, fields: Sequence[ProjectFieldSchema], schema: Mapping[str, Any]
    ) -> list[ProjectFieldSchema]:
        # A version-format custom field offers the versions shared into the project, some defined in
        # a project the read scope does not cover.
        uncovered: set[str] = set()
        for entry in schema.values():
            allowed = entry.get("_embedded", {}).get("allowedValues") if isinstance(entry, dict) else None
            for item in allowed if isinstance(allowed, list) else []:
                if isinstance(item, dict) and not scope_policy.defining_project_allowed(
                    item, settings=self._settings, project_id_to_identifier=self._project_id_to_identifier
                ):
                    href = item.get("_links", {}).get("self", {}).get("href")
                    if href:
                        uncovered.add(href)
        return [
            replace(field, allowed_values=[value for value in field.allowed_values if value.href not in uncovered])
            for field in fields
        ]

    async def get_admin_context(self, project_ref: str) -> ProjectAdminContext:
        access.ensure_read_enabled("project", settings=self._settings)
        record = await self._resolver.resolve_record(project_ref, write=False)
        [scoped] = await present_summaries(
            [record], settings=self._settings, references_allowed=self._references_allowed
        )
        project = _stamp_project(
            scoped, settings=self._settings, project_id_to_identifier=self._project_id_to_identifier
        )
        raw_name = project_payload_name(record.payload)
        schema_result = await self._api.get_schema(
            project_id=project.id, draft_payload={} if raw_name is None else {"name": raw_name}
        )
        schema = schema_result.schema
        fields = schema_result.fields
        status_field = next((field for field in fields if field.key == "status"), None)
        available_statuses = status_field.allowed_values if status_field else []
        parent_candidates = await self._api.list_available_parent_projects(project.id, schema=schema)

        def _parent_ref_allowed(ref: ProjectRef) -> bool:
            return payload_allowed(
                lambda: project_policy_module.ensure_project_read_allowed(
                    {"id": ref.id, "identifier": ref.identifier},
                    settings=self._settings,
                )
            )

        # Fail closed: a parent-project candidate outside READ_PROJECTS must not
        # leak its name/identifier through this picklist just because it's a
        # valid parent target.
        # Mask each candidate the same way ProjectSummary.name/identifier are
        # masked -- _stamp_project applies generically to any dataclass via
        # apply_hidden_fields("project", ...), so calling it on ProjectRef too
        # keeps OPENPROJECT_HIDE_PROJECT_FIELDS=name/identifier honored here,
        # not just on get_project/list_projects.
        available_parent_projects = [
            _stamp_project(ref, settings=self._settings, project_id_to_identifier=self._project_id_to_identifier)
            for ref in parent_candidates
            if _parent_ref_allowed(ref)
        ]
        # Non-writable/internal schema entries (id, timestamps, lockVersion, ...)
        # aren't useful to an agent discovering what it can set here.
        writable_fields = hidden_fields.without_hidden_custom_definitions(
            [field for field in self._without_uncovered_options(fields, schema) if field.writable],
            schema,
            entity="project",
            settings=self._settings,
        )
        return hidden_fields.apply_hidden_fields(
            "project_admin_context",
            ProjectAdminContext(
                project=project,
                available_statuses=available_statuses,
                available_parent_projects=available_parent_projects,
                fields=writable_fields,
            ),
            settings=self._settings,
        )
