"""Schema-drift gate for the full MCP tool catalog.

Treats the ~196-tool MCP surface as a de facto public API ahead of a future
1.0. Captures name, inputSchema, output structure, read/write classification,
and required capability (env var) for every registered tool, and fails until
the fixture below is deliberately updated to match an intentional change.

This complements, and deliberately does not duplicate, the existing
`tests/test_*_tools_schema_characterization.py` suite (one file per domain,
already exhaustive at 196/196 tools, each asserting a tool's full
description/parameters/output_schema verbatim). That suite exists to freeze
each domain's own contract in place across refactors (e.g. moving a tool
between files); this one exists to make "the whole catalog is one contract"
an explicit, single, versioned artifact with read/write classification and
capability metadata neither that suite nor anything else in this project
currently captures.

Captured from `release/0.5.0` (196 tools) via a live MCPServer built through
`server.create_app()` under maximally-permissive Settings (every scope
enabled, `attachment_root` set) -- the source of truth this test protects.
Do not "fix" this fixture to match a future change without confirming the
new tool-contract shape is actually intended.

Fixture format per tool:
- `description_hash`: sha256 of the tool's full docstring/description, not
  the text itself. Storing ~196 multi-line docstrings verbatim would make
  every prose wording improvement (typo fix, clarity pass) trip this gate --
  noise that trains reviewers to rubber-stamp updates, defeating its purpose.
  Hashing still catches presence/absence and any edit; the actual current
  text stays independently pinned by the per-domain characterization suite,
  so nothing is lost. On a mismatch, the failure message below prints the
  tool's *current* live description so a reviewer can judge substance vs.
  wording before deciding to update the snapshot.
- `input_schema` / `output_schema`: the full JSON Schema dict, or `None`.
  Every tool registers with `structured_output=False` (see
  `tools_runtime.register_selected_tools`'s docstring), so `None` is the
  correct, real behavior, not a gap to paper over.
- `annotations`: the MCP tool annotations (readOnlyHint, destructiveHint,
  idempotentHint, openWorldHint) exactly as a client receives them.
- `classification`: `"read"` or `"write"`, derived from `tools.py`'s
  `READ_TOOLS_BY_SCOPE`/`WRITE_TOOLS_BY_SCOPE`/`PERSONAL_MUTATION_TOOLS`/
  `ATTACHMENT_UPLOAD_TOOLS` -- the same partition `test_tool_groups.py`
  already proves is disjoint and exhaustive.
- `scope`: for container uploads, the alternative write scopes joined with `|`;
  otherwise the internal scope key (`"project"`, `"work_package"`, `"admin"`,
  etc.) those same tables use as their join key.
- `capability_env_vars`: every `OPENPROJECT_ENABLE_*`/`OPENPROJECT_ATTACHMENT_ROOT`
  env var that must be set for this tool to be registered at all (a tuple,
  since `PERSONAL_MUTATION_TOOLS` needs both its read and write flag, and
  uploads additionally need a configured attachment root). Container uploads
  list only the root here because no single write flag is required: any one of
  the paired scopes in `scope` suffices, verified by the registration tests.
- `profiles`: the `OPENPROJECT_TOOL_PROFILE` values under which the tool can be
  registered at all (a second registration gate next to the capability flags).
  Every tool is in `full`; the starter set is also in `core`.

To regenerate after an intentional tool-contract change: build a live
MCPServer via `server.create_app()` under the same maximally-permissive
Settings as `_all_scopes_enabled_settings()` below, call `await
mcp.list_tools()`, and re-derive each tool's entry using this module's own
`_classify()` helper -- there is no separate script or pytest flag for this
(matching this project's existing convention for `test_model_shapes.py`'s
own fixture: hand-regenerate, then let PR diff review confirm the change is
intended before committing the new fixture values).
"""

from __future__ import annotations

import asyncio
import hashlib
from typing import Any

import pytest
from _schema_titles import without_generated_titles
from pydantic import SecretStr

from openproject_ce_mcp import tools
from openproject_ce_mcp.config import READ_SCOPE_ENV_VAR, TOOL_PROFILES, WRITE_GROUP_REQUIREMENTS, Settings
from openproject_ce_mcp.server import create_app

# Mirrors config.py's own OPENPROJECT_ENABLE_<SCOPE>_WRITE naming convention
# (see Settings.from_env/WRITE_GROUP_REQUIREMENTS) -- no public
# WRITE_SCOPE_ENV_VAR export exists to reuse, unlike READ_SCOPE_ENV_VAR.
_ALL_WRITE_SCOPES = frozenset(tools.WRITE_TOOLS_BY_SCOPE) | {"personal"}
_WRITE_SCOPE_ENV_VAR: dict[str, str] = {
    scope: f"OPENPROJECT_ENABLE_{scope.upper()}_WRITE" for scope in _ALL_WRITE_SCOPES
}

# scope -> its paired read env var, per WRITE_GROUP_REQUIREMENTS -- the same
# real invariant Settings.from_env enforces at startup (a write flag on
# without its matching read flag is a ConfigError). Used below so every
# write-scope tool's capability_env_vars records BOTH, not just the write
# flag: if that from_env enforcement were ever weakened/removed,
# enabled_tool_names() would still register the tool with read disabled
# (it only checks write_enabled(scope) itself), a real capability-gate
# regression this schema-drift gate must be able to catch.
_WRITE_SCOPE_PAIRED_READ_ENV_VAR: dict[str, str] = {
    write_key.removesuffix("_write"): read_env_var for write_key, _, _, read_env_var in WRITE_GROUP_REQUIREMENTS
}


def _classify() -> dict[str, tuple[str, str, tuple[str, ...]]]:
    """tool name -> (classification, scope, capability_env_vars), derived
    from tools.py's classification tables -- the same tables
    test_tool_groups.py already proves partition the full tool set with no
    overlaps or gaps.

    `capability_env_vars` also folds in `tools.ADDITIONAL_READ_SCOPES_BY_TOOL`
    for any tool listed there -- a tool's home scope alone understates its
    real registration requirements for these (e.g.
    `get_project_work_package_context`'s home scope is "project", but
    `enabled_tool_names()` additionally requires work_package AND version
    read). Omitting these env vars here would let a real capability-gate
    change to one of these tools drift unnoticed past this schema-drift gate
    -- exactly what this gate exists to catch."""
    classification: dict[str, tuple[str, str, tuple[str, ...]]] = {}
    for scope, names in tools.READ_TOOLS_BY_SCOPE.items():
        for name in names:
            classification[name] = ("read", scope, (READ_SCOPE_ENV_VAR[scope],))
    for scope, names in tools.WRITE_TOOLS_BY_SCOPE.items():
        for name in names:
            classification[name] = (
                "write",
                scope,
                (_WRITE_SCOPE_ENV_VAR[scope], _WRITE_SCOPE_PAIRED_READ_ENV_VAR[scope]),
            )
    for name in tools.PERSONAL_MUTATION_TOOLS:
        classification[name] = (
            "write",
            "personal",
            (READ_SCOPE_ENV_VAR["personal"], _WRITE_SCOPE_ENV_VAR["personal"]),
        )
    for name in tools.WORK_PACKAGE_UPLOAD_TOOLS:
        classification[name] = (
            "write",
            "work_package",
            (
                _WRITE_SCOPE_ENV_VAR["work_package"],
                _WRITE_SCOPE_PAIRED_READ_ENV_VAR["work_package"],
                "OPENPROJECT_ATTACHMENT_ROOT",
            ),
        )
    for name in tools.CONTAINER_UPLOAD_TOOLS:
        classification[name] = (
            "write",
            "|".join(tools.CONTAINER_UPLOAD_WRITE_SCOPES),
            ("OPENPROJECT_ATTACHMENT_ROOT",),
        )
    for name, additional_scopes in tools.ADDITIONAL_READ_SCOPES_BY_TOOL.items():
        kind, scope, env_vars = classification[name]
        additional_env_vars = tuple(READ_SCOPE_ENV_VAR[s] for s in sorted(additional_scopes))
        classification[name] = (kind, scope, tuple(dict.fromkeys(env_vars + additional_env_vars)))
    return classification


def _all_scopes_enabled_settings() -> Settings:
    return Settings(
        base_url="https://op.example.com",
        api_token=SecretStr("token"),
        timeout=12,
        verify_ssl=True,
        default_page_size=20,
        max_page_size=50,
        max_results=100,
        log_level="WARNING",
        read_projects=("*",),
        write_projects=("*",),
        enable_work_package_read=True,
        enable_project_read=True,
        enable_membership_read=True,
        enable_version_read=True,
        enable_board_read=True,
        enable_meeting_read=True,
        enable_personal_read=True,
        enable_admin_read=True,
        enable_user_schedule_read=True,
        enable_work_package_write=True,
        enable_project_write=True,
        enable_membership_write=True,
        enable_version_write=True,
        enable_board_write=True,
        enable_meeting_write=True,
        enable_personal_write=True,
        enable_admin_write=True,
        enable_user_schedule_write=True,
        enable_metadata_tools=True,
        attachment_root="/tmp",
    )


def _live_catalog() -> dict[str, Any]:
    mcp = create_app(_all_scopes_enabled_settings())
    return {t.name: t for t in asyncio.run(mcp.list_tools())}


@pytest.fixture(scope="module")
def live_catalog() -> dict[str, Any]:
    # Built once per test run, not once per parametrized case (196 of them) --
    # constructing a full MCPServer registers every tool with the SDK, which
    # is real work, not free introspection.
    return _live_catalog()


# Captured from `release/0.5.0` (196 tools) via a live MCPServer built through
# server.create_app() under maximally-permissive Settings -- the source of
# truth this test protects. Do not "fix" this fixture to match a future
# change without confirming the new tool-contract shape is actually intended.
TOOL_CONTRACT_SNAPSHOT: dict[str, dict[str, Any]] = {
    "add_work_package_comment": {
        "description_hash": "50ae7163d827a3792c86f0fddde1d1bd805afac1a8bd20ca8a20338a9912bc43",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "comment": {"title": "Comment", "type": "string"},
                "internal": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                    "title": "Internal",
                },
                "notify": {"default": False, "title": "Notify", "type": "boolean"},
                "expect_display_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Display id of the work package you mean, e.g. "PROJ-51"; see the server instructions.',
                    "title": "Expect Display Id",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["work_package_id", "comment"],
            "title": "add_work_package_commentArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full", "core"),
    },
    "bulk_create_meeting_agenda_items": {
        "description_hash": "9511185994a147792f31515a479fa67cc8e9689f9af900cfa44dd471c07d8079",
        "input_schema": {
            "$defs": {
                "BulkCreateMeetingAgendaItem": {
                    "additionalProperties": False,
                    "description": "One agenda item of "
                    "`bulk_create_meeting_agenda_items`; a key "
                    "outside this list is rejected, and so is "
                    "a\n"
                    "value of the wrong JSON type.",
                    "properties": {
                        "title": {"title": "Title", "type": "string"},
                        "notes": {"anyOf": [{"type": "string"}, {"type": "null"}], "title": "Notes"},
                        "duration_in_minutes": {
                            "anyOf": [{"type": "integer"}, {"type": "null"}],
                            "title": "Duration In Minutes",
                        },
                        "item_type": {"anyOf": [{"type": "string"}, {"type": "null"}], "title": "Item Type"},
                        "work_package_id": {
                            "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                            "description": "Work "
                            "package "
                            "id "
                            "(e.g. "
                            "952) or "
                            "display "
                            "id "
                            "(e.g. "
                            '"PROJ-51"), '
                            "not the "
                            "bare "
                            "number "
                            "51.",
                            "title": "Work Package Id",
                        },
                        "meeting_section_id": {
                            "anyOf": [{"type": "integer"}, {"type": "null"}],
                            "title": "Meeting Section Id",
                        },
                        "position": {"anyOf": [{"type": "integer"}, {"type": "null"}], "title": "Position"},
                        "expect_display_id": {
                            "anyOf": [{"type": "string"}, {"type": "null"}],
                            "description": "Display "
                            "id of "
                            "the "
                            "work "
                            "package "
                            "you "
                            "mean, "
                            "e.g. "
                            '"PROJ-51"; '
                            "see "
                            "the "
                            "server "
                            "instructions.",
                            "title": "Expect Display Id",
                        },
                    },
                    "required": ["title"],
                    "title": "BulkCreateMeetingAgendaItem",
                    "type": "object",
                }
            },
            "properties": {
                "meeting_id": {
                    "description": "Meeting id, from list_meetings.",
                    "title": "Meeting Id",
                    "type": "integer",
                },
                "items": {"items": {"$ref": "#/$defs/BulkCreateMeetingAgendaItem"}, "title": "Items", "type": "array"},
                "meeting_section_id": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Section of this meeting for every item that "
                    "names none, from list_meeting_sections; "
                    "default: the last.",
                    "title": "Meeting Section Id",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": (
                        "Fields of each item's `result` to return; a requested unset "
                        "field comes back as null. The item fields index, success come "
                        "back whatever is selected; naming index, success, error "
                        "selects no `result` field; with select, an item that has no "
                        "result shows `result: null`, read `error`; `error` is there "
                        "only when the item failed. Allowed: action, agenda_item_id, "
                        "error, index, meeting_id, message, payload, position, ready, "
                        "result, state, success, target, validation_errors."
                    ),
                    "title": "Select",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview of every item, nothing changes. true: "
                    "attempts every item; get the user's approval of the "
                    "preview first. Failed items are reported per item; items "
                    "already written are not undone.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["meeting_id", "items"],
            "title": "bulk_create_meeting_agenda_itemsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_WRITE", "OPENPROJECT_ENABLE_MEETING_READ"),
        "profiles": ("full",),
    },
    "bulk_create_work_packages": {
        "description_hash": "2c4f85a780705be2415f0a867045e605c716250560df1c12fe5936fcb1b1fe6f",
        "input_schema": {
            "$defs": {
                "BulkCreateWorkPackageItem": {
                    "additionalProperties": False,
                    "description": "One work package of "
                    "`bulk_create_work_packages`; "
                    "a key outside this list "
                    "is rejected, and so is\n"
                    "a value of the wrong "
                    "JSON type (a boolean for "
                    "a subject, a number for "
                    "a description).",
                    "properties": {
                        "project": {
                            "anyOf": [{"type": "integer"}, {"type": "string"}],
                            "description": "Project "
                            "identifier, "
                            "id, "
                            "or "
                            "name; "
                            "a "
                            "unique "
                            "part "
                            "of "
                            "a "
                            "name "
                            "or "
                            "identifier "
                            "also "
                            "matches.",
                            "title": "Project",
                        },
                        "type": {"anyOf": [{"type": "integer"}, {"type": "string"}], "title": "Type"},
                        "subject": {"title": "Subject", "type": "string"},
                        "description": {"anyOf": [{"type": "string"}, {"type": "null"}], "title": "Description"},
                        "version": {
                            "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                            "title": "Version",
                        },
                        "target_versions": {
                            "anyOf": [
                                {"items": {"anyOf": [{"type": "integer"}, {"type": "string"}]}, "type": "array"},
                                {"type": "null"},
                            ],
                            "title": "Target Versions",
                        },
                        "observed_in_versions": {
                            "anyOf": [
                                {"items": {"anyOf": [{"type": "integer"}, {"type": "string"}]}, "type": "array"},
                                {"type": "null"},
                            ],
                            "title": "Observed In Versions",
                        },
                        "project_phase": {
                            "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                            "title": "Project Phase",
                        },
                        "assignee": {
                            "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                            "title": "Assignee",
                        },
                        "responsible": {
                            "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                            "title": "Responsible",
                        },
                        "priority": {
                            "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                            "title": "Priority",
                        },
                        "category": {
                            "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                            "title": "Category",
                        },
                        "custom_fields": {
                            "anyOf": [{"additionalProperties": True, "type": "object"}, {"type": "null"}],
                            "description": "Custom field values by "
                            "customField<N> or "
                            "customComment<N> key or field "
                            "name, at most 50; a key that "
                            "names no custom field is "
                            "refused. Text, number or boolean"
                            " as is; list, user and version "
                            "fields take an option id or "
                            "title (a list for several "
                            "values); null clears.",
                            "title": "Custom Fields",
                        },
                        "parent": {
                            "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                            "title": "Parent",
                        },
                        "parent_work_package_id": {
                            "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                            "description": "Work "
                            "package "
                            "id "
                            "(e.g. "
                            "952) "
                            "or "
                            "display "
                            "id "
                            "(e.g. "
                            '"PROJ-51"), '
                            "not "
                            "the "
                            "bare "
                            "number "
                            "51.",
                            "title": "Parent Work Package Id",
                        },
                        "expect_parent_display_id": {
                            "anyOf": [{"type": "string"}, {"type": "null"}],
                            "description": "Display "
                            "id "
                            "of "
                            "the "
                            "parent "
                            "you "
                            "mean, "
                            "e.g. "
                            '"PROJ-51"; '
                            "see "
                            "the "
                            "server "
                            "instructions.",
                            "title": "Expect Parent Display Id",
                        },
                        "start_date": {"anyOf": [{"type": "string"}, {"type": "null"}], "title": "Start Date"},
                        "due_date": {"anyOf": [{"type": "string"}, {"type": "null"}], "title": "Due Date"},
                        "estimated_time": {"anyOf": [{"type": "string"}, {"type": "null"}], "title": "Estimated Time"},
                        "remaining_time": {"anyOf": [{"type": "string"}, {"type": "null"}], "title": "Remaining Time"},
                        "duration": {"anyOf": [{"type": "string"}, {"type": "null"}], "title": "Duration"},
                    },
                    "required": ["project", "type", "subject"],
                    "title": "BulkCreateWorkPackageItem",
                    "type": "object",
                }
            },
            "properties": {
                "items": {"items": {"$ref": "#/$defs/BulkCreateWorkPackageItem"}, "title": "Items", "type": "array"},
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": (
                        "Fields of each item's `result` to return; a requested unset "
                        "field comes back as null. The item fields index, success come "
                        "back whatever is selected; naming index, success, error "
                        "selects no `result` field; with select, an item that has no "
                        "result shows `result: null`, read `error`; `error` is there "
                        "only when the item failed. Allowed: action, error, index, "
                        "message, payload, project, ready, result, state, success, "
                        "target, validation_errors, work_package_id; result.<field> for "
                        "ancestors, ancestors_truncated, assignee, author, category, "
                        "children, children_truncated, created_at, custom_comments, "
                        "custom_comments_truncated, custom_fields, "
                        "custom_fields_truncated, derived_due_date, "
                        "derived_estimated_time, derived_percentage_done, "
                        "derived_remaining_time, derived_start_date, description, "
                        "description_length, description_truncated, display_id, "
                        "due_date, duration, estimated_time, has_project_attributes, "
                        "id, ignore_non_working_days, lock_version, "
                        "observed_in_versions, parent_display_id, parent_id, "
                        "percentage_done, priority, project, project_phase, "
                        "remaining_time, responsible, schedule_manually, spent_time, "
                        "sprint, start_date, status, subject, target_versions, type, "
                        "updated_at, version."
                    ),
                    "title": "Select",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview of every item, nothing "
                    "changes. true: attempts every item; "
                    "get the user's approval of the "
                    "preview first. Failed items are "
                    "reported per item; items already "
                    "written are not undone.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["items"],
            "title": "bulk_create_work_packagesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full",),
    },
    "bulk_update_work_packages": {
        "description_hash": "c84fc0311282ba5e27b91be16b902fbd42e15169af66851e840d67c755fac50e",
        "input_schema": {
            "$defs": {
                "BulkUpdateWorkPackageItem": {
                    "additionalProperties": False,
                    "description": "One change of "
                    "`bulk_update_work_packages`; "
                    "a key outside this list "
                    "is rejected, and so is "
                    "a\n"
                    "value of the wrong JSON "
                    "type.",
                    "properties": {
                        "work_package_id": {
                            "anyOf": [{"type": "integer"}, {"type": "string"}],
                            "description": "Work "
                            "package "
                            "id "
                            "(e.g. "
                            "952) "
                            "or "
                            "display "
                            "id "
                            "(e.g. "
                            '"PROJ-51"), '
                            "not "
                            "the "
                            "bare "
                            "number "
                            "51.",
                            "title": "Work Package Id",
                        },
                        "subject": {"anyOf": [{"type": "string"}, {"type": "null"}], "title": "Subject"},
                        "description": {"anyOf": [{"type": "string"}, {"type": "null"}], "title": "Description"},
                        "description_append": {
                            "anyOf": [{"type": "string"}, {"type": "null"}],
                            "description": "Paragraph added after the stored text.",
                            "title": "Description Append",
                        },
                        "description_replace": {
                            "anyOf": [{"$ref": "#/$defs/TextReplace"}, {"type": "null"}],
                            "description": "Replaces the one passage old names with new (may be empty).",
                        },
                        "type": {"anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}], "title": "Type"},
                        "version": {
                            "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                            "title": "Version",
                        },
                        "target_versions": {
                            "anyOf": [
                                {"items": {"anyOf": [{"type": "integer"}, {"type": "string"}]}, "type": "array"},
                                {"type": "null"},
                            ],
                            "title": "Target Versions",
                        },
                        "observed_in_versions": {
                            "anyOf": [
                                {"items": {"anyOf": [{"type": "integer"}, {"type": "string"}]}, "type": "array"},
                                {"type": "null"},
                            ],
                            "title": "Observed In Versions",
                        },
                        "sprint": {
                            "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                            "title": "Sprint",
                        },
                        "project_phase": {
                            "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                            "title": "Project Phase",
                        },
                        "status": {
                            "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                            "title": "Status",
                        },
                        "assignee": {
                            "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                            "title": "Assignee",
                        },
                        "responsible": {
                            "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                            "title": "Responsible",
                        },
                        "priority": {
                            "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                            "title": "Priority",
                        },
                        "category": {
                            "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                            "title": "Category",
                        },
                        "custom_fields": {
                            "anyOf": [{"additionalProperties": True, "type": "object"}, {"type": "null"}],
                            "description": "Custom field values by "
                            "customField<N> or "
                            "customComment<N> key or field "
                            "name, at most 50; a key that "
                            "names no custom field is "
                            "refused. Text, number or boolean"
                            " as is; list, user and version "
                            "fields take an option id or "
                            "title (a list for several "
                            "values); null clears.",
                            "title": "Custom Fields",
                        },
                        "parent": {
                            "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                            "title": "Parent",
                        },
                        "parent_work_package_id": {
                            "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                            "description": "Work "
                            "package "
                            "id "
                            "(e.g. "
                            "952) "
                            "or "
                            "display "
                            "id "
                            "(e.g. "
                            '"PROJ-51"), '
                            "not "
                            "the "
                            "bare "
                            "number "
                            "51.",
                            "title": "Parent Work Package Id",
                        },
                        "expect_parent_display_id": {
                            "anyOf": [{"type": "string"}, {"type": "null"}],
                            "description": "Display "
                            "id "
                            "of "
                            "the "
                            "parent "
                            "you "
                            "mean, "
                            "e.g. "
                            '"PROJ-51"; '
                            "see "
                            "the "
                            "server "
                            "instructions.",
                            "title": "Expect Parent Display Id",
                        },
                        "start_date": {"anyOf": [{"type": "string"}, {"type": "null"}], "title": "Start Date"},
                        "due_date": {"anyOf": [{"type": "string"}, {"type": "null"}], "title": "Due Date"},
                        "estimated_time": {"anyOf": [{"type": "string"}, {"type": "null"}], "title": "Estimated Time"},
                        "remaining_time": {"anyOf": [{"type": "string"}, {"type": "null"}], "title": "Remaining Time"},
                        "duration": {"anyOf": [{"type": "string"}, {"type": "null"}], "title": "Duration"},
                        "percentage_done": {
                            "anyOf": [{"type": "integer"}, {"type": "null"}],
                            "title": "Percentage Done",
                        },
                        "expect_display_id": {
                            "anyOf": [{"type": "string"}, {"type": "null"}],
                            "description": "Display "
                            "id "
                            "of "
                            "the "
                            "work "
                            "package "
                            "you "
                            "mean, "
                            "e.g. "
                            '"PROJ-51"; '
                            "see "
                            "the "
                            "server "
                            "instructions.",
                            "title": "Expect Display Id",
                        },
                    },
                    "required": ["work_package_id"],
                    "title": "BulkUpdateWorkPackageItem",
                    "type": "object",
                },
                "TextReplace": {
                    "additionalProperties": False,
                    "properties": {
                        "old": {"title": "Old", "type": "string"},
                        "new": {"title": "New", "type": "string"},
                    },
                    "required": ["old", "new"],
                    "title": "TextReplace",
                    "type": "object",
                },
            },
            "properties": {
                "items": {"items": {"$ref": "#/$defs/BulkUpdateWorkPackageItem"}, "title": "Items", "type": "array"},
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": (
                        "Fields of each item's `result` to return; a requested unset "
                        "field comes back as null. The item fields index, success come "
                        "back whatever is selected; naming index, success, error "
                        "selects no `result` field; with select, an item that has no "
                        "result shows `result: null`, read `error`; `error` is there "
                        "only when the item failed. Allowed: action, error, index, "
                        "message, parent_target, payload, project, ready, result, "
                        "state, success, target, validation_errors, work_package_id; "
                        "result.<field> for ancestors, ancestors_truncated, assignee, "
                        "author, category, children, children_truncated, created_at, "
                        "custom_comments, custom_comments_truncated, custom_fields, "
                        "custom_fields_truncated, derived_due_date, "
                        "derived_estimated_time, derived_percentage_done, "
                        "derived_remaining_time, derived_start_date, description, "
                        "description_length, description_truncated, display_id, "
                        "due_date, duration, estimated_time, has_project_attributes, "
                        "id, ignore_non_working_days, lock_version, "
                        "observed_in_versions, parent_display_id, parent_id, "
                        "percentage_done, priority, project, project_phase, "
                        "remaining_time, responsible, schedule_manually, spent_time, "
                        "sprint, start_date, status, subject, target_versions, type, "
                        "updated_at, version."
                    ),
                    "title": "Select",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview of every item, nothing "
                    "changes. true: attempts every item; "
                    "get the user's approval of the "
                    "preview first. Failed items are "
                    "reported per item; items already "
                    "written are not undone.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["items"],
            "title": "bulk_update_work_packagesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full",),
    },
    "cancel_recurring_meeting_occurrence": {
        "description_hash": "0ccdbfb24bb031aee2f7ce43e91ec6dca6bebb20397d4f7af094c6d88669ac27",
        "input_schema": {
            "properties": {
                "recurring_meeting_id": {
                    "description": "Recurring meeting series id, from list_recurring_meetings.",
                    "title": "Recurring Meeting Id",
                    "type": "integer",
                },
                "start_time": {"title": "Start Time", "type": "string"},
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies "
                    "it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["recurring_meeting_id", "start_time"],
            "title": "cancel_recurring_meeting_occurrenceArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_WRITE", "OPENPROJECT_ENABLE_MEETING_READ"),
        "profiles": ("full",),
    },
    "copy_project": {
        "description_hash": "9fe92654b55a9d428e2706429c5f146f700bdae70694e6972ad11a62bd1f7385",
        "input_schema": {
            "properties": {
                "source_project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": "Project identifier, id, or "
                    "name; a unique part of a name "
                    "or identifier also matches.",
                    "title": "Source Project",
                },
                "name": {"description": "Display name, at most 255 characters.", "title": "Name", "type": "string"},
                "identifier": {
                    "description": 'URL identifier such as "my-proj": letters, digits, ".", "_" and "-".',
                    "title": "Identifier",
                    "type": "string",
                },
                "description": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Markdown text.",
                    "title": "Description",
                },
                "public": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                    "description": "Whether the project is public.",
                    "title": "Public",
                },
                "active": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                    "description": "false means archived.",
                    "title": "Active",
                },
                "status": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Status title, any case, as listed in "
                    "get_project_admin_context's "
                    "available_statuses.",
                    "title": "Status",
                },
                "status_explanation": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Markdown text explaining the status.",
                    "title": "Status Explanation",
                },
                "parent": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Parent project identifier, id, or name; omit for a top-level project.",
                    "title": "Parent",
                },
                "custom_fields": {
                    "anyOf": [{"additionalProperties": True, "type": "object"}, {"type": "null"}],
                    "default": None,
                    "description": "Custom field values by "
                    "customField<N> key or field "
                    "name, at most 50; a key that "
                    "names no custom field is "
                    "refused. Text, number or boolean"
                    " as is; list, user and version "
                    "fields take an option id or "
                    "title (a list for several "
                    "values); null clears.",
                    "title": "Custom Fields",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. "
                    "true: applies it; get the user's "
                    "approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["source_project", "name", "identifier"],
            "title": "copy_projectArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_WRITE", "OPENPROJECT_ENABLE_PROJECT_READ"),
        "profiles": ("full",),
    },
    "create_board": {
        "description_hash": "c2512ecfab3e2c90b747623ba08a8dbcc9dfe6ee9c288fbd58dd78647ae9fbef",
        "input_schema": {
            "properties": {
                "name": {"description": "Board name, at most 255 characters.", "title": "Name", "type": "string"},
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "public": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                    "description": "Visible to other users; false keeps it to its creator.",
                    "title": "Public",
                },
                "starred": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                    "description": "Mark as a favorite query.",
                    "title": "Starred",
                },
                "include_subprojects": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                    "description": "Also show work packages of subprojects.",
                    "title": "Include Subprojects",
                },
                "show_hierarchies": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                    "description": "Show parent/child tree; cannot combine with group_by, so it defaults to false there.",
                    "title": "Show Hierarchies",
                },
                "timeline_visible": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                    "description": "Show the Gantt timeline.",
                    "title": "Timeline Visible",
                },
                "group_by": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Group-by attribute id (e.g. "status") or its /api/v3/queries/group_bys/ href.',
                    "title": "Group By",
                },
                "columns": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": 'Column attribute ids (e.g. "id", "subject") or /api/v3/queries/columns/ hrefs.',
                    "title": "Columns",
                },
                "sort_by": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": 'Sort criteria, each "field:direction" or "field-direction" (e.g. "id:asc"), a bare field (ascending), or a /api/v3/queries/sort_bys/ href; the direction is case-insensitive.',
                    "title": "Sort By",
                },
                "highlighted_attributes": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Column ids or hrefs whose values are highlighted.",
                    "title": "Highlighted Attributes",
                },
                "filters": {
                    "anyOf": [
                        {"items": {"additionalProperties": True, "type": "object"}, "type": "array"},
                        {"type": "null"},
                    ],
                    "default": None,
                    "description": 'OpenProject query filter objects, sent unchanged, e.g. {"_links": {"filter": {"href": "/api/v3/queries/filters/status"}, "operator": {"href": "/api/v3/queries/operators/o"}, "values": []}}.',
                    "title": "Filters",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["name"],
            "title": "create_boardArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "board",
        "capability_env_vars": ("OPENPROJECT_ENABLE_BOARD_WRITE", "OPENPROJECT_ENABLE_BOARD_READ"),
        "profiles": ("full",),
    },
    "create_container_attachment": {
        "description_hash": "6857490e990b3874e64281fa948ba6dc29c0f00ef0f46b398bd37c75f9560b24",
        "input_schema": {
            "properties": {
                "container_type": {
                    "description": "wiki_page, post (forum message), meeting, or activity (a work package comment, by its activity id from list_work_package_activities).",
                    "title": "Container Type",
                    "type": "string",
                },
                "container_id": {
                    "description": "Numeric id of that wiki page, post, meeting or activity.",
                    "title": "Container Id",
                    "type": "integer",
                },
                "file_path": {
                    "description": "Path on the MCP server's machine, inside OPENPROJECT_ATTACHMENT_ROOT; uploaded under its file name.",
                    "title": "File Path",
                    "type": "string",
                },
                "description": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Markdown text stored with the attachment.",
                    "title": "Description",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["container_type", "container_id", "file_path"],
            "title": "create_container_attachmentArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "project|meeting|work_package",
        "capability_env_vars": ("OPENPROJECT_ATTACHMENT_ROOT",),
        "profiles": ("full",),
    },
    "create_grid": {
        "description_hash": "4821d953034eef65d9ac10f2532f658909a6d7ca6a5a47e633e506937e41340c",
        "input_schema": {
            "properties": {
                "name": {"description": "Display name, at most 255 characters.", "title": "Name", "type": "string"},
                "scope": {
                    "description": 'Page path: "/my/page", "/projects/<identifier>" or "/projects/<identifier>/boards", after the instance\'s root path on a subpath install. Any other scope is rejected before a request.',
                    "title": "Scope",
                    "type": "string",
                },
                "row_count": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Positive integer; omitted lets OpenProject choose.",
                    "title": "Row Count",
                },
                "column_count": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Positive integer; omitted lets OpenProject choose.",
                    "title": "Column Count",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["name", "scope"],
            "title": "create_gridArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_WRITE", "OPENPROJECT_ENABLE_PROJECT_READ"),
        "profiles": ("full",),
    },
    "create_group": {
        "description_hash": "4146994f264683e03bcbb31eb3ae2fd5e540a72438b979360f0731c57744d7ac",
        "input_schema": {
            "properties": {
                "name": {"description": "Group display name.", "title": "Name", "type": "string"},
                "user_ids": {
                    "anyOf": [{"items": {"type": "integer"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "User ids to add as initial members; omit for an empty group.",
                    "title": "User Ids",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["name"],
            "title": "create_groupArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "admin",
        "capability_env_vars": ("OPENPROJECT_ENABLE_ADMIN_WRITE", "OPENPROJECT_ENABLE_ADMIN_READ"),
        "profiles": ("full",),
    },
    "create_meeting": {
        "description_hash": "2d3de741b4daf35d14c5b62199041b18b6ced7f9739084a6d6bab30e68a9ea13",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "title": {"title": "Title", "type": "string"},
                "location": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Location"},
                "start_time": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Start Time"},
                "duration": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Duration"},
                "state": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "State"},
                "sharing": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Sharing"},
                "notify": {"anyOf": [{"type": "boolean"}, {"type": "null"}], "default": None, "title": "Notify"},
                "participant_user_refs": {
                    "anyOf": [
                        {"items": {"anyOf": [{"type": "integer"}, {"type": "string"}]}, "type": "array"},
                        {"type": "null"},
                    ],
                    "default": None,
                    "description": "Users to invite (id, login or name). The meeting gets exactly these participants, so name yourself to take part; it cannot be empty. No invitation is sent: a new meeting starts as a draft with notifications off.",
                    "title": "Participant User Refs",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["project", "title"],
            "title": "create_meetingArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_WRITE", "OPENPROJECT_ENABLE_MEETING_READ"),
        "profiles": ("full",),
    },
    "create_meeting_agenda_item": {
        "description_hash": "f0c157116c46891295fef4b79acf45e6eaaa0040a8125bac5547f114cec39180",
        "input_schema": {
            "properties": {
                "meeting_id": {
                    "description": "Meeting id, from list_meetings.",
                    "title": "Meeting Id",
                    "type": "integer",
                },
                "title": {
                    "description": "Item title, at most 255 characters; always required here.",
                    "title": "Title",
                    "type": "string",
                },
                "notes": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Notes in Markdown, at most 50,000 characters.",
                    "title": "Notes",
                },
                "duration_in_minutes": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Planned duration in minutes, 0 to 1440.",
                    "title": "Duration In Minutes",
                },
                "item_type": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": '"simple" (a titled item) or "work_package" (an item for '
                    "the work package given in work_package_id, which it "
                    "then requires).",
                    "title": "Item Type",
                },
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "meeting_section_id": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Section of this meeting to add the item to, "
                    "from list_meeting_sections; default: the last.",
                    "title": "Meeting Section Id",
                },
                "position": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Place in the section, 1 = first; the items from there on "
                    "move down by one. Left out, the item goes last. A place "
                    "beyond the last item stays as given and leaves a gap, so "
                    "positions need not be consecutive.",
                    "title": "Position",
                },
                "expect_display_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Display id of the work package you mean, e.g. "
                    '"PROJ-51"; see the server instructions.',
                    "title": "Expect Display Id",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; "
                    "get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["meeting_id", "title"],
            "title": "create_meeting_agenda_itemArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_WRITE", "OPENPROJECT_ENABLE_MEETING_READ"),
        "profiles": ("full",),
    },
    "create_meeting_outcome": {
        "description_hash": "01267af9b2fe10a92d85dc378d82ed1ae7c35b9f6b0cfd0f57129e986819d620",
        "input_schema": {
            "properties": {
                "agenda_item_id": {"title": "Agenda Item Id", "type": "integer"},
                "kind": {"title": "Kind", "type": "string"},
                "notes": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Notes"},
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "expect_display_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Display id of the work package you mean, e.g. "PROJ-51"; see the server instructions.',
                    "title": "Expect Display Id",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["agenda_item_id", "kind"],
            "title": "create_meeting_outcomeArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_WRITE", "OPENPROJECT_ENABLE_MEETING_READ"),
        "profiles": ("full",),
    },
    "create_meeting_section": {
        "description_hash": "f4e6e950421fee6398eb927bd1b95fad9f3b2ee7d4082f162f66225715f3a77e",
        "input_schema": {
            "properties": {
                "meeting_id": {"title": "Meeting Id", "type": "integer"},
                "title": {"title": "Title", "type": "string"},
                "position": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Place among the meeting's sections, 1 = first; the others shift.",
                    "title": "Position",
                },
                "backlog": {"anyOf": [{"type": "boolean"}, {"type": "null"}], "default": None, "title": "Backlog"},
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; "
                    "get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["meeting_id", "title"],
            "title": "create_meeting_sectionArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_WRITE", "OPENPROJECT_ENABLE_MEETING_READ"),
        "profiles": ("full",),
    },
    "create_membership": {
        "description_hash": "1dd5c92f10af238278434213ee8e978277dc24da5390aa110b932bcc5630c2a3",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "principal": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'User or group: numeric id, exact name (case-insensitive), or "me".',
                    "title": "Principal",
                },
                "roles": {
                    "description": "At least one; role ids or exact role names (case-insensitive), from list_roles.",
                    "items": {"anyOf": [{"type": "integer"}, {"type": "string"}]},
                    "title": "Roles",
                    "type": "array",
                },
                "notification_message": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Markdown text for OpenProject's membership notification.",
                    "title": "Notification Message",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["project", "principal", "roles"],
            "title": "create_membershipArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "membership",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEMBERSHIP_WRITE", "OPENPROJECT_ENABLE_MEMBERSHIP_READ"),
        "profiles": ("full",),
    },
    "create_news": {
        "description_hash": "d25f05285f47058bea5431594b27b8732013a3a31d5f6f392d2107dd4df23c20",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": "Project identifier, id, or name; a "
                    "unique part of a name or identifier "
                    "also matches.",
                    "title": "Project",
                },
                "title": {"description": "At most 255 characters.", "title": "Title", "type": "string"},
                "summary": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Short plain text, at most 255 characters.",
                    "title": "Summary",
                },
                "description": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Full text in Markdown.",
                    "title": "Description",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. "
                    "true: applies it; get the user's "
                    "approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["project", "title"],
            "title": "create_newsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_WRITE", "OPENPROJECT_ENABLE_PROJECT_READ"),
        "profiles": ("full",),
    },
    "create_project": {
        "description_hash": "b072183f1139cd9b222f7f4c76bd9d21772031b99d9b982a45438600d9271866",
        "input_schema": {
            "properties": {
                "name": {"description": "Display name, at most 255 characters.", "title": "Name", "type": "string"},
                "identifier": {
                    "description": 'URL identifier such as "my-proj": letters, digits, ".", "_" and "-".',
                    "title": "Identifier",
                    "type": "string",
                },
                "description": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Markdown text.",
                    "title": "Description",
                },
                "public": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                    "description": "Whether the project is public.",
                    "title": "Public",
                },
                "active": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                    "description": "false means archived.",
                    "title": "Active",
                },
                "status": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Status title, any case, as listed in "
                    "get_project_admin_context's "
                    "available_statuses.",
                    "title": "Status",
                },
                "status_explanation": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Markdown text explaining the status.",
                    "title": "Status Explanation",
                },
                "parent": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Parent project identifier, id, or name; omit for a top-level project.",
                    "title": "Parent",
                },
                "custom_fields": {
                    "anyOf": [{"additionalProperties": True, "type": "object"}, {"type": "null"}],
                    "default": None,
                    "description": "Custom field values by "
                    "customField<N> or "
                    "customComment<N> key or field "
                    "name, at most 50; a key that "
                    "names no custom field is "
                    "refused. Text, number or boolean"
                    " as is; list, user and version "
                    "fields take an option id or "
                    "title (a list for several "
                    "values); null clears.",
                    "title": "Custom Fields",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. "
                    "true: applies it; get the user's "
                    "approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["name", "identifier"],
            "title": "create_projectArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_WRITE", "OPENPROJECT_ENABLE_PROJECT_READ"),
        "profiles": ("full",),
    },
    "create_recurring_meeting": {
        "description_hash": "22537dd9f2afada7eb6945229dac93923dd46414adffd93bb0ec00394f067035",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "title": {"description": "Series title, at most 255 characters.", "title": "Title", "type": "string"},
                "frequency": {
                    "description": '"daily", "working_days", "weekly", and from 17.5 "monthly_day_of_month" or "monthly_nth_weekday".',
                    "title": "Frequency",
                    "type": "string",
                },
                "start_time": {
                    "description": "First occurrence, ISO 8601 date-time with offset; its time of day is the series'.",
                    "title": "Start Time",
                    "type": "string",
                },
                "interval": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": 'Every n-th day, week or month, 1 to 100; "working_days" always uses 1.',
                    "title": "Interval",
                },
                "end_after": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": '"never" (default), "specific_date" (requires end_date) or "iterations" (requires iterations).',
                    "title": "End After",
                },
                "end_date": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Last date (YYYY-MM-DD); required for end_after "specific_date".',
                    "title": "End Date",
                },
                "iterations": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": 'Number of occurrences, 1 to 1000; required for end_after "iterations".',
                    "title": "Iterations",
                },
                "monthly_day": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": 'Day of month, 1 to 31; required for "monthly_day_of_month".',
                    "title": "Monthly Day",
                },
                "monthly_ordinal": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": '"1" to "4", or "-1" for the last; required for "monthly_nth_weekday".',
                    "title": "Monthly Ordinal",
                },
                "monthly_weekday": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Lowercase English weekday, e.g. "monday"; required for "monthly_nth_weekday".',
                    "title": "Monthly Weekday",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["project", "title", "frequency", "start_time"],
            "title": "create_recurring_meetingArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_WRITE", "OPENPROJECT_ENABLE_MEETING_READ"),
        "profiles": ("full",),
    },
    "create_storage": {
        "description_hash": "2d097e983fc0dc089c2def81565876c5dcc822950fdf94fbe211cbb78e7cdb64",
        "input_schema": {
            "properties": {
                "name": {"title": "Name", "type": "string"},
                "provider_type": {"title": "Provider Type", "type": "string"},
                "host": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Host"},
                "authentication_method": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Authentication Method",
                },
                "tenant_id": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Tenant Id"},
                "drive_id": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Drive Id"},
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["name", "provider_type"],
            "title": "create_storageArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "admin",
        "capability_env_vars": ("OPENPROJECT_ENABLE_ADMIN_WRITE", "OPENPROJECT_ENABLE_ADMIN_READ"),
        "profiles": ("full",),
    },
    "create_subtask": {
        "description_hash": "85773c7e56f9e56bf2b842e99b7de8350ab60b9c8c0949d4369bd5c0592bf35f",
        "input_schema": {
            "properties": {
                "parent_work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Parent Work Package Id",
                },
                "type": {"anyOf": [{"type": "integer"}, {"type": "string"}], "title": "Type"},
                "subject": {"title": "Subject", "type": "string"},
                "description": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Description",
                },
                "version": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Version",
                },
                "target_versions": {
                    "anyOf": [
                        {"items": {"anyOf": [{"type": "integer"}, {"type": "string"}]}, "type": "array"},
                        {"type": "null"},
                    ],
                    "default": None,
                    "title": "Target Versions",
                },
                "observed_in_versions": {
                    "anyOf": [
                        {"items": {"anyOf": [{"type": "integer"}, {"type": "string"}]}, "type": "array"},
                        {"type": "null"},
                    ],
                    "default": None,
                    "title": "Observed In Versions",
                },
                "project_phase": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Project Phase",
                },
                "assignee": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Assignee",
                },
                "responsible": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Responsible",
                },
                "priority": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Priority",
                },
                "category": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Category",
                },
                "custom_fields": {
                    "anyOf": [{"additionalProperties": True, "type": "object"}, {"type": "null"}],
                    "default": None,
                    "description": "Custom field values by "
                    "customField<N> or "
                    "customComment<N> key or field "
                    "name, at most 50; a key that "
                    "names no custom field is "
                    "refused. Text, number or boolean"
                    " as is; list, user and version "
                    "fields take an option id or "
                    "title (a list for several "
                    "values); null clears.",
                    "title": "Custom Fields",
                },
                "start_date": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Start Date"},
                "due_date": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Due Date"},
                "expect_parent_display_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Display id of the parent you mean, e.g. "PROJ-51"; see the server instructions.',
                    "title": "Expect Parent Display Id",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. "
                    "true: applies it; get the user's "
                    "approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["parent_work_package_id", "type", "subject"],
            "title": "create_subtaskArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full",),
    },
    "create_time_entry": {
        "description_hash": "1e59c3c5377c9fbc223dbad3ceb293d5a2a11f76b8066f4cd7b2ea650ac8068e",
        "input_schema": {
            "properties": {
                "activity": {"anyOf": [{"type": "integer"}, {"type": "string"}], "title": "Activity"},
                "hours": {"title": "Hours", "type": "string"},
                "spent_on": {"title": "Spent On", "type": "string"},
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Project identifier, id, or name; a "
                    "unique part of a name or identifier "
                    "also matches.",
                    "title": "Project",
                },
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "user": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "User",
                },
                "start_time": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Start Time"},
                "comment": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Comment"},
                "ongoing": {"anyOf": [{"type": "boolean"}, {"type": "null"}], "default": None, "title": "Ongoing"},
                "expect_display_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Display id of the work "
                    "package you mean, e.g. "
                    '"PROJ-51"; see the server '
                    "instructions.",
                    "title": "Expect Display Id",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. "
                    "true: applies it; get the user's "
                    "approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["activity", "hours", "spent_on"],
            "title": "create_time_entryArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full", "core"),
    },
    "create_time_entry_until": {
        "description_hash": "1dd2f986349c092931f616a6684b830618ae6b9ceb552a39f03f029d3ba62d60",
        "input_schema": {
            "properties": {
                "activity": {"anyOf": [{"type": "integer"}, {"type": "string"}], "title": "Activity"},
                "start_time": {"title": "Start Time", "type": "string"},
                "end_time": {"title": "End Time", "type": "string"},
                "spent_on": {"title": "Spent On", "type": "string"},
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "user": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "User",
                },
                "comment": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Comment"},
                "expect_display_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Display id of the work package you mean, e.g. "PROJ-51"; see the server instructions.',
                    "title": "Expect Display Id",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["activity", "start_time", "end_time", "spent_on"],
            "title": "create_time_entry_untilArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full",),
    },
    "create_user": {
        "description_hash": "ac26e75ef2bee65952fc4d04608021e7d0f23a2b29cd2e3de799339e7b77db5e",
        "input_schema": {
            "properties": {
                "login": {"description": "Login name used to sign in.", "title": "Login", "type": "string"},
                "email": {"description": "Email address.", "title": "Email", "type": "string"},
                "firstname": {"description": "Given name.", "title": "Firstname", "type": "string"},
                "lastname": {"description": "Family name.", "title": "Lastname", "type": "string"},
                "password": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Initial password; not sent when omitted.",
                    "title": "Password",
                },
                "admin": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                    "description": "true grants OpenProject administrator rights; sent only when you name it, OpenProject otherwise creates a non-administrator account.",
                    "title": "Admin",
                },
                "status": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Initial account status, checked by OpenProject's user form; sent only when you name it, OpenProject otherwise creates an active account.",
                    "title": "Status",
                },
                "language": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Language code such as "en".',
                    "title": "Language",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["login", "email", "firstname", "lastname"],
            "title": "create_userArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "admin",
        "capability_env_vars": ("OPENPROJECT_ENABLE_ADMIN_WRITE", "OPENPROJECT_ENABLE_ADMIN_READ"),
        "profiles": ("full",),
    },
    "create_user_non_working_time": {
        "description_hash": "198d2432145e1575b5f111c01893dd0ce9ae9277aa9623a8057a927f52a93a3c",
        "input_schema": {
            "properties": {
                "user_ref": {"anyOf": [{"type": "integer"}, {"type": "string"}], "title": "User Ref"},
                "start_date": {"title": "Start Date", "type": "string"},
                "end_date": {"title": "End Date", "type": "string"},
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["user_ref", "start_date", "end_date"],
            "title": "create_user_non_working_timeArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "user_schedule",
        "capability_env_vars": ("OPENPROJECT_ENABLE_USER_SCHEDULE_WRITE", "OPENPROJECT_ENABLE_USER_SCHEDULE_READ"),
        "profiles": ("full",),
    },
    "create_user_working_hours": {
        "description_hash": "abc00b81fa08e25dcd467c9e1925b9c9fb0ac340d6bedcd0d03b8559f9369d85",
        "input_schema": {
            "properties": {
                "user_ref": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": '"me", a numeric user id, or a login (refused while user `login` is hidden).',
                    "title": "User Ref",
                },
                "valid_from": {
                    "description": "Date (YYYY-MM-DD) this schedule version takes effect; unique per user.",
                    "title": "Valid From",
                    "type": "string",
                },
                "monday_hours": {
                    "anyOf": [{"type": "number"}, {"type": "null"}],
                    "default": None,
                    "description": "Hours that day, 0 to 24; omitted means 0 (not a working day). At least one day must be above 0.",
                    "title": "Monday Hours",
                },
                "tuesday_hours": {
                    "anyOf": [{"type": "number"}, {"type": "null"}],
                    "default": None,
                    "description": "Hours that day, 0 to 24; omitted means 0 (not a working day). At least one day must be above 0.",
                    "title": "Tuesday Hours",
                },
                "wednesday_hours": {
                    "anyOf": [{"type": "number"}, {"type": "null"}],
                    "default": None,
                    "description": "Hours that day, 0 to 24; omitted means 0 (not a working day). At least one day must be above 0.",
                    "title": "Wednesday Hours",
                },
                "thursday_hours": {
                    "anyOf": [{"type": "number"}, {"type": "null"}],
                    "default": None,
                    "description": "Hours that day, 0 to 24; omitted means 0 (not a working day). At least one day must be above 0.",
                    "title": "Thursday Hours",
                },
                "friday_hours": {
                    "anyOf": [{"type": "number"}, {"type": "null"}],
                    "default": None,
                    "description": "Hours that day, 0 to 24; omitted means 0 (not a working day). At least one day must be above 0.",
                    "title": "Friday Hours",
                },
                "saturday_hours": {
                    "anyOf": [{"type": "number"}, {"type": "null"}],
                    "default": None,
                    "description": "Hours that day, 0 to 24; omitted means 0 (not a working day). At least one day must be above 0.",
                    "title": "Saturday Hours",
                },
                "sunday_hours": {
                    "anyOf": [{"type": "number"}, {"type": "null"}],
                    "default": None,
                    "description": "Hours that day, 0 to 24; omitted means 0 (not a working day). At least one day must be above 0.",
                    "title": "Sunday Hours",
                },
                "availability_factor": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Percentage of the working time dedicated to project work: pass a whole number 0 to 100.",
                    "title": "Availability Factor",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["user_ref", "valid_from"],
            "title": "create_user_working_hoursArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "user_schedule",
        "capability_env_vars": ("OPENPROJECT_ENABLE_USER_SCHEDULE_WRITE", "OPENPROJECT_ENABLE_USER_SCHEDULE_READ"),
        "profiles": ("full",),
    },
    "create_version": {
        "description_hash": "8f9c786ecb8fcbed5fbe7e4ceddb8e5a0708bc697ff90275950bcfa8d208bad3",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "name": {"description": "Display name, at most 60 characters.", "title": "Name", "type": "string"},
                "description": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Plain text, not Markdown.",
                    "title": "Description",
                },
                "start_date": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "ISO 8601 date (YYYY-MM-DD).",
                    "title": "Start Date",
                },
                "end_date": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "ISO 8601 date (YYYY-MM-DD).",
                    "title": "End Date",
                },
                "status": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'One of "open", "locked", "closed".',
                    "title": "Status",
                },
                "sharing": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'One of "none", "descendants", "hierarchy", "tree".',
                    "title": "Sharing",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["project", "name"],
            "title": "create_versionArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "version",
        "capability_env_vars": ("OPENPROJECT_ENABLE_VERSION_WRITE", "OPENPROJECT_ENABLE_VERSION_READ"),
        "profiles": ("full",),
    },
    "create_work_package": {
        "description_hash": "190ee3e9146ddab43ae87762e87fe3c7609ce2a2486d3f207f5756e90a4406ff",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": "Project identifier, id, or name; a "
                    "unique part of a name or identifier "
                    "also matches.",
                    "title": "Project",
                },
                "type": {"anyOf": [{"type": "integer"}, {"type": "string"}], "title": "Type"},
                "subject": {"title": "Subject", "type": "string"},
                "description": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Description",
                },
                "version": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Version",
                },
                "target_versions": {
                    "anyOf": [
                        {"items": {"anyOf": [{"type": "integer"}, {"type": "string"}]}, "type": "array"},
                        {"type": "null"},
                    ],
                    "default": None,
                    "title": "Target Versions",
                },
                "observed_in_versions": {
                    "anyOf": [
                        {"items": {"anyOf": [{"type": "integer"}, {"type": "string"}]}, "type": "array"},
                        {"type": "null"},
                    ],
                    "default": None,
                    "title": "Observed In Versions",
                },
                "project_phase": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Project Phase",
                },
                "assignee": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Assignee",
                },
                "responsible": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Responsible",
                },
                "priority": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Priority",
                },
                "category": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Category",
                },
                "custom_fields": {
                    "anyOf": [{"additionalProperties": True, "type": "object"}, {"type": "null"}],
                    "default": None,
                    "description": "Custom field values by "
                    "customField<N> or "
                    "customComment<N> key or field "
                    "name, at most 50; a key that "
                    "names no custom field is "
                    "refused. Text, number or boolean"
                    " as is; list, user and version "
                    "fields take an option id or "
                    "title (a list for several "
                    "values); null clears.",
                    "title": "Custom Fields",
                },
                "parent": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Parent work package: id (e.g. 952) or "
                    'display id (e.g. "PROJ-51"), not the '
                    "bare number 51.",
                    "title": "Parent",
                },
                "start_date": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Start Date"},
                "due_date": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Due Date"},
                "estimated_time": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Estimated Time",
                },
                "remaining_time": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Remaining Time",
                },
                "duration": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Duration"},
                "expect_parent_display_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Display id of the parent you mean, e.g. "PROJ-51"; see the server instructions.',
                    "title": "Expect Parent Display Id",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. "
                    "true: applies it; get the user's "
                    "approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["project", "type", "subject"],
            "title": "create_work_packageArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full", "core"),
    },
    "create_work_package_attachment": {
        "description_hash": "de4640bb99bab1efee4498f6bb25b659e2f45c213e37045449ea46acfefc651a",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "file_path": {
                    "description": "Path on the MCP server's machine, inside OPENPROJECT_ATTACHMENT_ROOT; uploaded under its file name.",
                    "title": "File Path",
                    "type": "string",
                },
                "description": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Markdown text stored with the attachment.",
                    "title": "Description",
                },
                "expect_display_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Display id of the work package you mean, e.g. "PROJ-51"; see the server instructions.',
                    "title": "Expect Display Id",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["work_package_id", "file_path"],
            "title": "create_work_package_attachmentArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": (
            "OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE",
            "OPENPROJECT_ENABLE_WORK_PACKAGE_READ",
            "OPENPROJECT_ATTACHMENT_ROOT",
        ),
        "profiles": ("full",),
    },
    "create_work_package_relation": {
        "description_hash": "2cc655331363a0470c2de6dbe1681cff0be448e574354e7c24476c1c3df4af4a",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "related_to_work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Related To Work Package Id",
                },
                "relation_type": {"title": "Relation Type", "type": "string"},
                "description": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Description",
                },
                "lag": {"anyOf": [{"type": "integer"}, {"type": "null"}], "default": None, "title": "Lag"},
                "expect_display_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Display id of the work package you mean, e.g. "PROJ-51"; see the server instructions.',
                    "title": "Expect Display Id",
                },
                "expect_related_display_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Display id of the related work package you mean, e.g. "PROJ-51"; see the server instructions.',
                    "title": "Expect Related Display Id",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["work_package_id", "related_to_work_package_id", "relation_type"],
            "title": "create_work_package_relationArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full", "core"),
    },
    "create_work_package_reminder": {
        "description_hash": "40044c528a4c9e897c0262f45345a7c6b757b793dad9625bac44af1e0b614107",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "remind_at": {"title": "Remind At", "type": "string"},
                "note": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Note"},
                "expect_display_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Display id of the work package you mean, e.g. "PROJ-51"; see the server instructions.',
                    "title": "Expect Display Id",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["work_package_id", "remind_at"],
            "title": "create_work_package_reminderArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full",),
    },
    "create_work_package_wiki_link": {
        "description_hash": "fd79c474c732449c074f41962c6f9a3b3c0383a9898112614511319f9f28860d",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "identifier": {"title": "Identifier", "type": "string"},
                "provider": {"title": "Provider", "type": "string"},
                "expect_display_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Display id of the work package you mean, e.g. "PROJ-51"; see the server instructions.',
                    "title": "Expect Display Id",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["work_package_id", "identifier", "provider"],
            "title": "create_work_package_wiki_linkArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full",),
    },
    "delete_attachment": {
        "description_hash": "f8676df92d3a5f08f5b8e49841c09528ec8c1efeff5b4d8e17765342966fcc61",
        "input_schema": {
            "properties": {
                "attachment_id": {
                    "description": "Attachment id, from list_work_package_attachments.",
                    "title": "Attachment Id",
                    "type": "integer",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["attachment_id"],
            "title": "delete_attachmentArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full",),
    },
    "delete_board": {
        "description_hash": "59e2920be1cf4099b9721f795dada97cd65e9acf03444207ed31249ab4e1c21d",
        "input_schema": {
            "properties": {
                "board_id": {
                    "description": "Board (saved query) id, from list_boards.",
                    "title": "Board Id",
                    "type": "integer",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["board_id"],
            "title": "delete_boardArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "board",
        "capability_env_vars": ("OPENPROJECT_ENABLE_BOARD_WRITE", "OPENPROJECT_ENABLE_BOARD_READ"),
        "profiles": ("full",),
    },
    "delete_file_link": {
        "description_hash": "2c7311fdb11aee22dbc39eba83c01515d097ad110d37914d19bf40973e37410a",
        "input_schema": {
            "properties": {
                "file_link_id": {
                    "description": "File link id, from list_work_package_file_links.",
                    "title": "File Link Id",
                    "type": "integer",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["file_link_id"],
            "title": "delete_file_linkArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full",),
    },
    "delete_grid": {
        "description_hash": "53827227560f5b01a4f5ba5ddc0ec99daa348a7186e6d086e3cebb724bac9b87",
        "input_schema": {
            "properties": {
                "grid_id": {"title": "Grid Id", "type": "integer"},
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["grid_id"],
            "title": "delete_gridArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_WRITE", "OPENPROJECT_ENABLE_PROJECT_READ"),
        "profiles": ("full",),
    },
    "delete_group": {
        "description_hash": "9d4e1e0a1251ba2305c8047caa70831bcdaf10afc4582c59ad9e9e33cae2c465",
        "input_schema": {
            "properties": {
                "group_id": {"description": "Group id, from list_groups.", "title": "Group Id", "type": "integer"},
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["group_id"],
            "title": "delete_groupArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
        "classification": "write",
        "scope": "admin",
        "capability_env_vars": ("OPENPROJECT_ENABLE_ADMIN_WRITE", "OPENPROJECT_ENABLE_ADMIN_READ"),
        "profiles": ("full",),
    },
    "delete_meeting": {
        "description_hash": "d3e37f3f2f2a2b4edf9e7e71c6e06302a3f2b4230cc9dba6fbbb84cc4da23e2b",
        "input_schema": {
            "properties": {
                "meeting_id": {"title": "Meeting Id", "type": "integer"},
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["meeting_id"],
            "title": "delete_meetingArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_WRITE", "OPENPROJECT_ENABLE_MEETING_READ"),
        "profiles": ("full",),
    },
    "delete_meeting_agenda_item": {
        "description_hash": "8077e1be39412c5f9181af0fcda3f1cc89ab782008708a6269a436042f50efa4",
        "input_schema": {
            "properties": {
                "agenda_item_id": {"title": "Agenda Item Id", "type": "integer"},
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; "
                    "get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["agenda_item_id"],
            "title": "delete_meeting_agenda_itemArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_WRITE", "OPENPROJECT_ENABLE_MEETING_READ"),
        "profiles": ("full",),
    },
    "delete_meeting_outcome": {
        "description_hash": "023a659c7b1b48c563cd9b8221ade2488a53f34572ebbf954ebef63f0be2588c",
        "input_schema": {
            "properties": {
                "outcome_id": {"title": "Outcome Id", "type": "integer"},
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["outcome_id"],
            "title": "delete_meeting_outcomeArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_WRITE", "OPENPROJECT_ENABLE_MEETING_READ"),
        "profiles": ("full",),
    },
    "delete_meeting_section": {
        "description_hash": "f32ef57ed876b960911992944d0e0c25e2ed44b37cc5bfe828ac5b4e195a0118",
        "input_schema": {
            "properties": {
                "section_id": {"title": "Section Id", "type": "integer"},
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["section_id"],
            "title": "delete_meeting_sectionArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_WRITE", "OPENPROJECT_ENABLE_MEETING_READ"),
        "profiles": ("full",),
    },
    "delete_membership": {
        "description_hash": "d2fcf53a20f0dc3a3a7cc77ad0432d6b672c3d536ee8aa17733e2c223bca8901",
        "input_schema": {
            "properties": {
                "membership_id": {
                    "description": "Membership id, from list_project_memberships.",
                    "title": "Membership Id",
                    "type": "integer",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["membership_id"],
            "title": "delete_membershipArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "membership",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEMBERSHIP_WRITE", "OPENPROJECT_ENABLE_MEMBERSHIP_READ"),
        "profiles": ("full",),
    },
    "delete_news": {
        "description_hash": "501e7dc00587a2484ed2e0662ca0726589f52795323caa3cb5a13b65aa649410",
        "input_schema": {
            "properties": {
                "news_id": {
                    "description": "Numeric news id, as returned by list_news.",
                    "title": "News Id",
                    "type": "integer",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["news_id"],
            "title": "delete_newsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_WRITE", "OPENPROJECT_ENABLE_PROJECT_READ"),
        "profiles": ("full",),
    },
    "delete_project": {
        "description_hash": "b431f500403a17bd7177d3beed42ba6256453fb18379c8ad9ade6040763f1703",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["project"],
            "title": "delete_projectArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
        "classification": "write",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_WRITE", "OPENPROJECT_ENABLE_PROJECT_READ"),
        "profiles": ("full",),
    },
    "delete_recurring_meeting": {
        "description_hash": "43ae5fd738c956310a114a2262296efe3ed8460cd122d6314557d58fa1b46191",
        "input_schema": {
            "properties": {
                "recurring_meeting_id": {
                    "description": "Recurring meeting series id, from list_recurring_meetings.",
                    "title": "Recurring Meeting Id",
                    "type": "integer",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies "
                    "it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["recurring_meeting_id"],
            "title": "delete_recurring_meetingArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_WRITE", "OPENPROJECT_ENABLE_MEETING_READ"),
        "profiles": ("full",),
    },
    "delete_relation": {
        "description_hash": "7002cd8719c8fad2976753962f9ccee5bcdeb46c356b4a954571b00dcb4fedc7",
        "input_schema": {
            "properties": {
                "relation_id": {
                    "description": "Relation id, from list_work_package_relations.",
                    "title": "Relation Id",
                    "type": "integer",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["relation_id"],
            "title": "delete_relationArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full", "core"),
    },
    "delete_reminder": {
        "description_hash": "e92fa496523082ae9413fdbfb92847a8944d9300e83ec5ff27ec604dbd390e20",
        "input_schema": {
            "properties": {
                "reminder_id": {"title": "Reminder Id", "type": "integer"},
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["reminder_id"],
            "title": "delete_reminderArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full",),
    },
    "delete_storage": {
        "description_hash": "65a0644d72ef4ca8d92bd423a58fc7cb6951f0309cf4c3410fc9014b0416b25c",
        "input_schema": {
            "properties": {
                "storage_id": {"title": "Storage Id", "type": "integer"},
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["storage_id"],
            "title": "delete_storageArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "admin",
        "capability_env_vars": ("OPENPROJECT_ENABLE_ADMIN_WRITE", "OPENPROJECT_ENABLE_ADMIN_READ"),
        "profiles": ("full",),
    },
    "delete_time_entry": {
        "description_hash": "ed7036758fc5671e056d7f15f739fb2c1e38595ada8ca8914c43613d928fe1e5",
        "input_schema": {
            "properties": {
                "time_entry_id": {
                    "description": "Time entry id, from list_time_entries.",
                    "title": "Time Entry Id",
                    "type": "integer",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["time_entry_id"],
            "title": "delete_time_entryArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full",),
    },
    "delete_user": {
        "description_hash": "b89db1dbb1dbca26bde4431b7a9fdc64b5c36245bc56b52b612636b0e1bf528e",
        "input_schema": {
            "properties": {
                "user_id": {"description": "User id, from list_users.", "title": "User Id", "type": "integer"},
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["user_id"],
            "title": "delete_userArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
        "classification": "write",
        "scope": "admin",
        "capability_env_vars": ("OPENPROJECT_ENABLE_ADMIN_WRITE", "OPENPROJECT_ENABLE_ADMIN_READ"),
        "profiles": ("full",),
    },
    "delete_user_non_working_time": {
        "description_hash": "bf3dc886ff9d36757b64bd3bf3b33969b31db31ccc6cee1c18cc97cff9c5188c",
        "input_schema": {
            "properties": {
                "user_ref": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": '"me", a numeric user id, or a login (refused while user `login` is hidden).',
                    "title": "User Ref",
                },
                "non_working_time_id": {"title": "Non Working Time Id", "type": "integer"},
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["user_ref", "non_working_time_id"],
            "title": "delete_user_non_working_timeArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "user_schedule",
        "capability_env_vars": ("OPENPROJECT_ENABLE_USER_SCHEDULE_WRITE", "OPENPROJECT_ENABLE_USER_SCHEDULE_READ"),
        "profiles": ("full",),
    },
    "delete_user_working_hours": {
        "description_hash": "b6038b09ffdb860e0759fef992a15f2e8ae8910d032a2ea23a880151b395a1ec",
        "input_schema": {
            "properties": {
                "user_ref": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": '"me", a numeric user id, or a login (refused while user `login` is hidden).',
                    "title": "User Ref",
                },
                "working_hours_id": {"title": "Working Hours Id", "type": "integer"},
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["user_ref", "working_hours_id"],
            "title": "delete_user_working_hoursArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "user_schedule",
        "capability_env_vars": ("OPENPROJECT_ENABLE_USER_SCHEDULE_WRITE", "OPENPROJECT_ENABLE_USER_SCHEDULE_READ"),
        "profiles": ("full",),
    },
    "delete_version": {
        "description_hash": "5904d06433dfda46bf61e0a624bffe61ee8fc58669ce795e08aac14c24764714",
        "input_schema": {
            "properties": {
                "version_id": {
                    "description": "Numeric version id, as returned by list_versions.",
                    "title": "Version Id",
                    "type": "integer",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["version_id"],
            "title": "delete_versionArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "version",
        "capability_env_vars": ("OPENPROJECT_ENABLE_VERSION_WRITE", "OPENPROJECT_ENABLE_VERSION_READ"),
        "profiles": ("full",),
    },
    "delete_work_package": {
        "description_hash": "78822f98059b1061884cf54727be8e3187915bb5c7c3247214d0b69cc4f251e8",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "expect_display_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Display id of the work package you mean, e.g. "PROJ-51"; see the server instructions.',
                    "title": "Expect Display Id",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["work_package_id"],
            "title": "delete_work_packageArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full",),
    },
    "delete_work_package_wiki_link": {
        "description_hash": "4c7034ea947900890621d65e420199a61f272448049b8b87ddc285d7374a3a5b",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "link_id": {"title": "Link Id", "type": "integer"},
                "expect_display_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Display id of the work package you mean, e.g. "PROJ-51"; see the server instructions.',
                    "title": "Expect Display Id",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["work_package_id", "link_id"],
            "title": "delete_work_package_wiki_linkArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full",),
    },
    "end_recurring_meeting": {
        "description_hash": "1f05e06136bdafce99ec31c2db802e5fc6e205e20d6a1696d7e1281892de11f0",
        "input_schema": {
            "properties": {
                "recurring_meeting_id": {
                    "description": "Recurring meeting series id, from list_recurring_meetings.",
                    "title": "Recurring Meeting Id",
                    "type": "integer",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["recurring_meeting_id"],
            "title": "end_recurring_meetingArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
        "classification": "write",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_WRITE", "OPENPROJECT_ENABLE_MEETING_READ"),
        "profiles": ("full",),
    },
    "execute_query": {
        "description_hash": "681fe17f925256f8b68907be9fa017f07315566cf205939a1266624f3f03a881",
        "input_schema": {
            "properties": {
                "query_id": {"title": "Query Id", "type": "integer"},
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
            },
            "required": ["query_id"],
            "title": "execute_queryArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full",),
    },
    "get_attachment": {
        "description_hash": "e448567d976329d6cef45cc2c20eb0622fc074347a1ffd169aa952894b671921",
        "input_schema": {
            "properties": {"attachment_id": {"title": "Attachment Id", "type": "integer"}},
            "required": ["attachment_id"],
            "title": "get_attachmentArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full",),
    },
    "get_attachment_content": {
        "description_hash": "6bd8084798b292d8f27adf5ea75cdd53e60db4621752dbdd8f897a1488addf1a",
        "input_schema": {
            "properties": {
                "attachment_id": {"title": "Attachment Id", "type": "integer"},
                "max_bytes": {"anyOf": [{"type": "integer"}, {"type": "null"}], "default": None, "title": "Max Bytes"},
            },
            "required": ["attachment_id"],
            "title": "get_attachment_contentArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full",),
    },
    "get_backlog_bucket": {
        "description_hash": "c1ecff80dc1b196716c69a88b94df5d32cc52022840a04c13c862ee973424a6a",
        "input_schema": {
            "properties": {"backlog_bucket_id": {"title": "Backlog Bucket Id", "type": "integer"}},
            "required": ["backlog_bucket_id"],
            "title": "get_backlog_bucketArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "get_board": {
        "description_hash": "8b7cd98378b3aa9594bf452372fe37952094818a4f60d0aa85477a92e75efaa1",
        "input_schema": {
            "properties": {"board_id": {"title": "Board Id", "type": "integer"}},
            "required": ["board_id"],
            "title": "get_boardArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "board",
        "capability_env_vars": ("OPENPROJECT_ENABLE_BOARD_READ",),
        "profiles": ("full",),
    },
    "get_category": {
        "description_hash": "1128af48ee626e33da8c944552d2cd799de3ff429d7921adf6fab3dada683f58",
        "input_schema": {
            "properties": {
                "category_id": {"title": "Category Id", "type": "integer"},
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
            },
            "required": ["category_id"],
            "title": "get_categoryArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "get_cost_entry": {
        "description_hash": "749cffd6107b9b1533c88ebe44be81131840ee3e7804d12a9c7a9e6c6165cd40",
        "input_schema": {
            "properties": {"cost_entry_id": {"title": "Cost Entry Id", "type": "integer"}},
            "required": ["cost_entry_id"],
            "title": "get_cost_entryArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full",),
    },
    "get_cost_type": {
        "description_hash": "f3a38ae34004671a4cc64fe63a7f24ce5e694e9e5402de7fab78acce4ed259d6",
        "input_schema": {
            "properties": {"cost_type_id": {"title": "Cost Type Id", "type": "integer"}},
            "required": ["cost_type_id"],
            "title": "get_cost_typeArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full",),
    },
    "get_current_user": {
        "description_hash": "c1a73f8f9c2ec2aec2123b2bcd5b154f9512175d3eb99eed3dcb773d5319d06d",
        "input_schema": {
            "properties": {},
            "title": "get_current_userArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "membership",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEMBERSHIP_READ",),
        "profiles": ("full", "core"),
    },
    "get_custom_option": {
        "description_hash": "50a1de90f397e56ea8538c7c7959f11ceac43e76860a6fb61364516f69a09c02",
        "input_schema": {
            "properties": {"custom_option_id": {"title": "Custom Option Id", "type": "integer"}},
            "required": ["custom_option_id"],
            "title": "get_custom_optionArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "extended",
        "capability_env_vars": ("OPENPROJECT_ENABLE_EXTENDED_READ",),
        "profiles": ("full",),
    },
    "get_document": {
        "description_hash": "209e79870584c7bbd086a6caa2a124a0503ce9dd54d036afb4b0d703b9a16399",
        "input_schema": {
            "properties": {
                "document_id": {"title": "Document Id", "type": "integer"},
                "text_limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "title": "Text Limit",
                },
            },
            "required": ["document_id"],
            "title": "get_documentArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "get_github_pull_request": {
        "description_hash": "4c032f6acc3f9c725c13cbb34e33b665c6cf082f482a1f3cc73b17e7fb3dbb3b",
        "input_schema": {
            "properties": {"github_pull_request_id": {"title": "Github Pull Request Id", "type": "integer"}},
            "required": ["github_pull_request_id"],
            "title": "get_github_pull_requestArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full",),
    },
    "get_grid": {
        "description_hash": "98b79f4fd0d183a0ac273f077f0829f847996301ea011a0301c91ea363671448",
        "input_schema": {
            "properties": {"grid_id": {"title": "Grid Id", "type": "integer"}},
            "required": ["grid_id"],
            "title": "get_gridArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "get_group": {
        "description_hash": "bdfc1989beefef8bff81a95f2358dfdfe7a14cdf30cf296fab21f12fcd5991a6",
        "input_schema": {
            "properties": {
                "group_id": {"description": "Group id, from list_groups.", "title": "Group Id", "type": "integer"}
            },
            "required": ["group_id"],
            "title": "get_groupArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "admin",
        "capability_env_vars": ("OPENPROJECT_ENABLE_ADMIN_READ",),
        "profiles": ("full",),
    },
    "get_instance_configuration": {
        "description_hash": "3b9f7f3dd0ec5db0936991c5ddc0b0407cc7c49f2de4542f4002b019bb612dec",
        "input_schema": {
            "properties": {},
            "title": "get_instance_configurationArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "get_job_status": {
        "description_hash": "f13794258209f0465cfbb5b1969783822ce338233d35ca9a36216dd5c6fb640e",
        "input_schema": {
            "properties": {"job_status_id": {"title": "Job Status Id", "type": "string"}},
            "required": ["job_status_id"],
            "title": "get_job_statusArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "get_meeting": {
        "description_hash": "015f1831d9e4675f3bb5b1864b2ffaa3e23ca19e0a158019f6df353a32d69bd6",
        "input_schema": {
            "properties": {
                "meeting_id": {
                    "description": "Meeting id, from list_meetings.",
                    "title": "Meeting Id",
                    "type": "integer",
                }
            },
            "required": ["meeting_id"],
            "title": "get_meetingArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_READ",),
        "profiles": ("full",),
    },
    "get_meeting_agenda_item": {
        "description_hash": "95c1791b2bc45bb81b60c996370c3a8219f42f6efdd98e788742ddb72d5e65d3",
        "input_schema": {
            "properties": {
                "agenda_item_id": {
                    "description": "Agenda item id, from list_meeting_agenda_items.",
                    "title": "Agenda Item Id",
                    "type": "integer",
                }
            },
            "required": ["agenda_item_id"],
            "title": "get_meeting_agenda_itemArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_READ",),
        "profiles": ("full",),
    },
    "get_meeting_outcome": {
        "description_hash": "e3ac4e11d315e718e6447a4a0e9a757347194983b6bddc7ae85b485c4444c015",
        "input_schema": {
            "properties": {"outcome_id": {"title": "Outcome Id", "type": "integer"}},
            "required": ["outcome_id"],
            "title": "get_meeting_outcomeArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_READ",),
        "profiles": ("full",),
    },
    "get_meeting_section": {
        "description_hash": "ac79286e62ea2f4c7e6b481d554691603d4157c51db8be53d0b2e4cc50fc666b",
        "input_schema": {
            "properties": {
                "section_id": {
                    "description": "Meeting section id, from list_meeting_sections.",
                    "title": "Section Id",
                    "type": "integer",
                }
            },
            "required": ["section_id"],
            "title": "get_meeting_sectionArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_READ",),
        "profiles": ("full",),
    },
    "get_membership": {
        "description_hash": "aea8940c74c81b706c599cc6ef84c26d7d7cc0a31e237c25495858c3df858a28",
        "input_schema": {
            "properties": {
                "membership_id": {
                    "description": "Membership id, from list_project_memberships.",
                    "title": "Membership Id",
                    "type": "integer",
                }
            },
            "required": ["membership_id"],
            "title": "get_membershipArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "membership",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEMBERSHIP_READ",),
        "profiles": ("full",),
    },
    "get_my_preferences": {
        "description_hash": "b1215c3c2ec9f14d51069b94a949b79082602ab5234c04afeef82579ee8ce68f",
        "input_schema": {
            "properties": {},
            "title": "get_my_preferencesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "personal",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PERSONAL_READ",),
        "profiles": ("full",),
    },
    "get_my_project_access": {
        "description_hash": "562b7637e0a6f0040695a6c911a8e6b7eb2310fc691f7cae4d79e50ef2673649",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                }
            },
            "required": ["project"],
            "title": "get_my_project_accessArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ", "OPENPROJECT_ENABLE_MEMBERSHIP_READ"),
        "profiles": ("full",),
    },
    "get_news": {
        "description_hash": "104a0353e7cec4c307499dbd8b8ff380e2b90e5554ba0a43ab2bc6735b98f5b9",
        "input_schema": {
            "properties": {
                "news_id": {"title": "News Id", "type": "integer"},
                "text_limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "title": "Text Limit",
                },
            },
            "required": ["news_id"],
            "title": "get_newsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "get_notification": {
        "description_hash": "9b2b6b7560292ac64bc06643208e71764a0f66843ea42426fc5c110c57d76a3e",
        "input_schema": {
            "properties": {"notification_id": {"title": "Notification Id", "type": "integer"}},
            "required": ["notification_id"],
            "title": "get_notificationArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "personal",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PERSONAL_READ",),
        "profiles": ("full",),
    },
    "get_post": {
        "description_hash": "ab7a167c534a68ef559ce34c9bac0b44736146b2271ce776ff5463f11ca0d155",
        "input_schema": {
            "properties": {"post_id": {"title": "Post Id", "type": "integer"}},
            "required": ["post_id"],
            "title": "get_postArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "get_project": {
        "description_hash": "c52e3b03c5c4bed78c298176135af84a24c7584a2e8135239ea6829b754062a3",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": "Project identifier, id, or name; a "
                    "unique part of a name or identifier "
                    "also matches.",
                    "title": "Project",
                },
                "text_limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "title": "Text Limit",
                },
            },
            "required": ["project"],
            "title": "get_projectArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full", "core"),
    },
    "get_project_admin_context": {
        "description_hash": "4127a624d6382ea9926c26f672ff2388a778dbacd1a238625e3196d6713b273e",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                }
            },
            "required": ["project"],
            "title": "get_project_admin_contextArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "get_project_configuration": {
        "description_hash": "2b5e46355a383f112c1e9e70fe2219107cd75241b84c2dc3f34cad3f4872602a",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                }
            },
            "required": ["project"],
            "title": "get_project_configurationArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "get_project_phase": {
        "description_hash": "68f4ba688a585f4b6213ec36a1ff826ffb93a6f17bed64113b48549963a1624a",
        "input_schema": {
            "properties": {"phase_id": {"title": "Phase Id", "type": "integer"}},
            "required": ["phase_id"],
            "title": "get_project_phaseArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "get_project_phase_definition": {
        "description_hash": "5bdbfeee2bff1b70d7dd1debe28ddd8735ac11e320dc257e702ad5d09347f952",
        "input_schema": {
            "properties": {"phase_definition_id": {"title": "Phase Definition Id", "type": "integer"}},
            "required": ["phase_definition_id"],
            "title": "get_project_phase_definitionArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "get_project_storage": {
        "description_hash": "74e158d40861000b77d04b06489bfabe5026fadf8f155576894fdebfe0d0ae4c",
        "input_schema": {
            "properties": {"project_storage_id": {"title": "Project Storage Id", "type": "integer"}},
            "required": ["project_storage_id"],
            "title": "get_project_storageArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "get_project_work_package_context": {
        "description_hash": "0246c68852576c4008d6bc3361e8a4474f37427a18854b2f3b6aa910eb7471a5",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "type": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Type",
                },
            },
            "required": ["project"],
            "title": "get_project_work_package_contextArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": (
            "OPENPROJECT_ENABLE_PROJECT_READ",
            "OPENPROJECT_ENABLE_VERSION_READ",
            "OPENPROJECT_ENABLE_WORK_PACKAGE_READ",
        ),
        "profiles": ("full",),
    },
    "get_query_column": {
        "description_hash": "75f7aeaa980c1d6cce94660dda1f2e6a28a51dc3b1b3bd0f1f6ae8a9b1a2f9eb",
        "input_schema": {
            "properties": {"column_id": {"title": "Column Id", "type": "string"}},
            "required": ["column_id"],
            "title": "get_query_columnArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "extended",
        "capability_env_vars": ("OPENPROJECT_ENABLE_EXTENDED_READ", "OPENPROJECT_ENABLE_BOARD_READ"),
        "profiles": ("full",),
    },
    "get_query_filter": {
        "description_hash": "40007813d71eca343b2e6a30d01ca818372f4d641b9d54539e7186322407d789",
        "input_schema": {
            "properties": {
                "filter_id": {
                    "description": 'Filter id, e.g. "status", "assignee" or "subject_or_id".',
                    "title": "Filter Id",
                    "type": "string",
                }
            },
            "required": ["filter_id"],
            "title": "get_query_filterArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "extended",
        "capability_env_vars": ("OPENPROJECT_ENABLE_EXTENDED_READ", "OPENPROJECT_ENABLE_BOARD_READ"),
        "profiles": ("full",),
    },
    "get_query_filter_instance_schema": {
        "description_hash": "e9efb9e06662e89829e624bac1a56b700c7600719b48930be1abd1f81e64b33b",
        "input_schema": {
            "properties": {"schema_id": {"title": "Schema Id", "type": "string"}},
            "required": ["schema_id"],
            "title": "get_query_filter_instance_schemaArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "extended",
        "capability_env_vars": ("OPENPROJECT_ENABLE_EXTENDED_READ", "OPENPROJECT_ENABLE_BOARD_READ"),
        "profiles": ("full",),
    },
    "get_query_operator": {
        "description_hash": "883e2ad6674cec5f62080b9f3c1d4d15fd25a96c35419ec3a761fa7572fcd646",
        "input_schema": {
            "properties": {"operator_id": {"title": "Operator Id", "type": "string"}},
            "required": ["operator_id"],
            "title": "get_query_operatorArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "extended",
        "capability_env_vars": ("OPENPROJECT_ENABLE_EXTENDED_READ", "OPENPROJECT_ENABLE_BOARD_READ"),
        "profiles": ("full",),
    },
    "get_query_sort_by": {
        "description_hash": "34890f309bd974c5ffa71891ff4421223e16fc75ba42cc75bf710da1ef241b85",
        "input_schema": {
            "properties": {
                "sort_by_id": {
                    "description": 'Attribute and direction, e.g. "subject:asc" or "subject-asc", or a bare attribute (ascending); the direction is case-insensitive.',
                    "title": "Sort By Id",
                    "type": "string",
                }
            },
            "required": ["sort_by_id"],
            "title": "get_query_sort_byArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "extended",
        "capability_env_vars": ("OPENPROJECT_ENABLE_EXTENDED_READ", "OPENPROJECT_ENABLE_BOARD_READ"),
        "profiles": ("full",),
    },
    "get_recurring_meeting": {
        "description_hash": "41ebf6423d80b94fd1b95afc3220066057ab9abe6a3aa0a51025fffbd8e9d0ff",
        "input_schema": {
            "properties": {
                "recurring_meeting_id": {
                    "description": "Recurring meeting series id, from list_recurring_meetings.",
                    "title": "Recurring Meeting Id",
                    "type": "integer",
                }
            },
            "required": ["recurring_meeting_id"],
            "title": "get_recurring_meetingArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_READ",),
        "profiles": ("full",),
    },
    "get_sprint": {
        "description_hash": "e1640d0a6930654d30c5ceff50459caab9a81a706df91528e0a987a2bc53dc91",
        "input_schema": {
            "properties": {"sprint_id": {"title": "Sprint Id", "type": "integer"}},
            "required": ["sprint_id"],
            "title": "get_sprintArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "get_storage": {
        "description_hash": "ff666267e5e74a79bbaa2f626e840ecd020d3be88a90e67c274151aeea0a52b2",
        "input_schema": {
            "properties": {"storage_id": {"title": "Storage Id", "type": "integer"}},
            "required": ["storage_id"],
            "title": "get_storageArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "admin",
        "capability_env_vars": ("OPENPROJECT_ENABLE_ADMIN_READ",),
        "profiles": ("full",),
    },
    "get_time_entry": {
        "description_hash": "e1dff5c742ec345617c7cd3f9d6bc1e22ef0ce6b17400ff248ceb83ba27e0aeb",
        "input_schema": {
            "properties": {
                "time_entry_id": {"title": "Time Entry Id", "type": "integer"},
                "text_limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "title": "Text Limit",
                },
            },
            "required": ["time_entry_id"],
            "title": "get_time_entryArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full",),
    },
    "get_user": {
        "description_hash": "0714739e2e9a663cbc9efcbd0ac41b6bdc0107ea3b8f5a38c0ce704231043b48",
        "input_schema": {
            "properties": {"user": {"anyOf": [{"type": "integer"}, {"type": "string"}], "title": "User"}},
            "required": ["user"],
            "title": "get_userArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "admin",
        "capability_env_vars": ("OPENPROJECT_ENABLE_ADMIN_READ",),
        "profiles": ("full",),
    },
    "get_user_working_hours": {
        "description_hash": "7cc2d6b231b73805ce32455b06e3aff39e0d3ce0546ea572c9ae1eb21a7d38f0",
        "input_schema": {
            "properties": {
                "user_ref": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": '"me", a numeric user id, or a login (refused while user `login` is hidden).',
                    "title": "User Ref",
                },
                "working_hours_id": {
                    "description": "Schedule entry id, from list_user_working_hours.",
                    "title": "Working Hours Id",
                    "type": "integer",
                },
            },
            "required": ["user_ref", "working_hours_id"],
            "title": "get_user_working_hoursArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "user_schedule",
        "capability_env_vars": ("OPENPROJECT_ENABLE_USER_SCHEDULE_READ",),
        "profiles": ("full",),
    },
    "get_version": {
        "description_hash": "f0dd1c2577e59b578c83d468a482094b0a22a8ae6953f9d816e482cd37da49dc",
        "input_schema": {
            "properties": {
                "version_id": {"title": "Version Id", "type": "integer"},
                "text_limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "title": "Text Limit",
                },
            },
            "required": ["version_id"],
            "title": "get_versionArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "version",
        "capability_env_vars": ("OPENPROJECT_ENABLE_VERSION_READ",),
        "profiles": ("full",),
    },
    "get_view": {
        "description_hash": "c1e390d2e04874a829bacc2ec4242ce3a8d51fa0e84895db44fc873cdaa63b62",
        "input_schema": {
            "properties": {"view_id": {"title": "View Id", "type": "integer"}},
            "required": ["view_id"],
            "title": "get_viewArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "get_wiki_page": {
        "description_hash": "1d84899bf0b4c4daa585fe174205f57febcd928c9ee9eac3f0f7d57a9b46354b",
        "input_schema": {
            "properties": {"wiki_page_id": {"title": "Wiki Page Id", "type": "integer"}},
            "required": ["wiki_page_id"],
            "title": "get_wiki_pageArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "get_work_package": {
        "description_hash": "6e69ecc94e385b6902ed38e8e4c5711ef3425bd397c21524b2eee3e22c57ae4d",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "text_limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "title": "Text Limit",
                },
                "include_allowed_statuses": {"default": False, "title": "Include Allowed Statuses", "type": "boolean"},
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: allowed_statuses, ancestors, ancestors_truncated, assignee, author, category, children, children_truncated, created_at, custom_comments, custom_comments_truncated, custom_fields, custom_fields_truncated, derived_due_date, derived_estimated_time, derived_percentage_done, derived_remaining_time, derived_start_date, description, description_length, description_truncated, display_id, due_date, duration, estimated_time, has_project_attributes, id, ignore_non_working_days, lock_version, observed_in_versions, parent_display_id, parent_id, percentage_done, priority, project, project_phase, remaining_time, responsible, schedule_manually, spent_time, sprint, start_date, status, subject, target_versions, type, updated_at, version.",
                    "title": "Select",
                },
            },
            "required": ["work_package_id"],
            "title": "get_work_packageArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full", "core"),
    },
    "get_work_package_costs_by_type": {
        "description_hash": "87664c746e28ac08e2de4b587d8d48a1813843a0818bf657478e6b446b74cd5e",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                }
            },
            "required": ["work_package_id"],
            "title": "get_work_package_costs_by_typeArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full",),
    },
    "get_work_packages": {
        "description_hash": "18756448eea77a4587845753d469547c3aa63cc5cbfcb2c83c6a45037492453f",
        "input_schema": {
            "properties": {
                "work_package_ids": {
                    "description": 'Work package ids (e.g. 952) or display ids (e.g. "PROJ-51"), not the bare number 51. Duplicates are dropped.',
                    "items": {"anyOf": [{"type": "integer"}, {"type": "string"}]},
                    "title": "Work Package Ids",
                    "type": "array",
                },
                "text_limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "title": "Text Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": (
                        "Fields of each item's `work_package` to return; a requested "
                        "unset field comes back as null. The item fields id, index, "
                        "success come back whatever is selected (a hide setting can "
                        "still hide `id`); naming index, success, error selects no "
                        "`work_package` field; with select, an item that has no "
                        "work_package shows `work_package: null`, read `error`; `error` "
                        "is there only when the item failed. Allowed: ancestors, "
                        "ancestors_truncated, assignee, author, category, children, "
                        "children_truncated, created_at, custom_comments, "
                        "custom_comments_truncated, custom_fields, "
                        "custom_fields_truncated, derived_due_date, "
                        "derived_estimated_time, derived_percentage_done, "
                        "derived_remaining_time, derived_start_date, description, "
                        "description_length, description_truncated, display_id, "
                        "due_date, duration, error, estimated_time, "
                        "has_project_attributes, id, ignore_non_working_days, index, "
                        "lock_version, observed_in_versions, parent_display_id, "
                        "parent_id, percentage_done, priority, project, project_phase, "
                        "remaining_time, responsible, schedule_manually, spent_time, "
                        "sprint, start_date, status, subject, success, target_versions, "
                        "type, updated_at, version."
                    ),
                    "title": "Select",
                },
            },
            "required": ["work_package_ids"],
            "title": "get_work_packagesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full",),
    },
    "init_recurring_meeting_occurrence": {
        "description_hash": "35dbe2869fd52bcaf3610430a2057310bce8a835babf0b522479c595427a4e3e",
        "input_schema": {
            "properties": {
                "recurring_meeting_id": {
                    "description": "Recurring meeting series id, from list_recurring_meetings.",
                    "title": "Recurring Meeting Id",
                    "type": "integer",
                },
                "start_time": {"title": "Start Time", "type": "string"},
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies "
                    "it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["recurring_meeting_id", "start_time"],
            "title": "init_recurring_meeting_occurrenceArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_WRITE", "OPENPROJECT_ENABLE_MEETING_READ"),
        "profiles": ("full",),
    },
    "list_actions": {
        "description_hash": "583cbc7ef678e8d81c15c596822269446b46492ebbcc91e0d1530c07a3cf1c01",
        "input_schema": {
            "properties": {
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: id, url.",
                    "title": "Select",
                },
            },
            "title": "list_actionsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "membership",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEMBERSHIP_READ",),
        "profiles": ("full",),
    },
    "list_available_assignees": {
        "description_hash": "47dbe31db43ba36d435f77b7ac3f937b8585eff9bfc10ea70e82b2cdf69e9e0d",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: email, id, name, type.",
                    "title": "Select",
                },
            },
            "title": "list_available_assigneesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full", "core"),
    },
    "list_backlog_buckets": {
        "description_hash": "80da7dd69c6ce679dd79811617bcf6dab9c37598e2bc3cda18ddbbc3be69a647",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "search": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Search"},
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: created_at, defining_workspace, defining_workspace_id, id, name, updated_at.",
                    "title": "Select",
                },
            },
            "title": "list_backlog_bucketsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "list_boards": {
        "description_hash": "298884ca353b9855bc7d37a75a8c36aa7fb5d9322bcbc4637a760dd34fa93a99",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "search": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Search"},
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: can_delete, can_update, filter_count, hidden, id, include_subprojects, name, project, project_id, public, show_hierarchies, starred, timeline_visible.",
                    "title": "Select",
                },
            },
            "title": "list_boardsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "board",
        "capability_env_vars": ("OPENPROJECT_ENABLE_BOARD_READ",),
        "profiles": ("full",),
    },
    "list_capabilities": {
        "description_hash": "e94e630ce251e5a750da16cf923eb776b2f314e468022c6a0d615cf8777bc6b0",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "capability_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Capability Id",
                },
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: action_id, context, id, principal_id, principal_name, url.",
                    "title": "Select",
                },
            },
            "title": "list_capabilitiesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "membership",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEMBERSHIP_READ",),
        "profiles": ("full",),
    },
    "list_categories": {
        "description_hash": "ce45548989adb51873190b976cb32f0cbaf893c1640011eface1d53ca1e2779f",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: default_assignee, default_assignee_id, id, name, project, project_id.",
                    "title": "Select",
                },
            },
            "required": ["project"],
            "title": "list_categoriesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "list_container_attachments": {
        "description_hash": "ab96fbeb5bef6121e376ec779d8677dca684aed105ee2007cbdffd5177f57fd3",
        "input_schema": {
            "properties": {
                "container_type": {
                    "description": "wiki_page, post (forum message), meeting, or activity (a work package comment, by its activity id from list_work_package_activities).",
                    "title": "Container Type",
                    "type": "string",
                },
                "container_id": {
                    "description": "Numeric id of that wiki page, post, meeting or activity.",
                    "title": "Container Id",
                    "type": "integer",
                },
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: author, container_id, container_type, content_type, created_at, description, download_url, file_name, file_size_bytes, id, status, title.",
                    "title": "Select",
                },
            },
            "required": ["container_type", "container_id"],
            "title": "list_container_attachmentsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full",),
    },
    "list_documents": {
        "description_hash": "774a0e82746956a8155517de23ce71058727e23cb1c82d8c4c895a7e4f6095bf",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "search": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Search"},
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: can_update, created_at, description, description_length, description_truncated, id, project, project_id, title.",
                    "title": "Select",
                },
                "text_limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "title": "Text Limit",
                },
            },
            "title": "list_documentsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "list_grids": {
        "description_hash": "4e0888ed1db020bcadf123d61b38a92ee34f67b9aa7cc7ee98bd45bbd77108d6",
        "input_schema": {
            "properties": {
                "scope": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Scope"},
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: column_count, created_at, id, row_count, scope, updated_at.",
                    "title": "Select",
                },
            },
            "title": "list_gridsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "list_groups": {
        "description_hash": "927abfd4e85a3e4833cd9de9198eb9ecc4632278e7cae64dec84fb6cb452129d",
        "input_schema": {
            "properties": {
                "search": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Search"},
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: can_delete, can_update, created_at, id, member_count, name, updated_at.",
                    "title": "Select",
                },
            },
            "title": "list_groupsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "admin",
        "capability_env_vars": ("OPENPROJECT_ENABLE_ADMIN_READ",),
        "profiles": ("full",),
    },
    "list_help_texts": {
        "description_hash": "d48bd78c2025efcdc43fa5a8d4b872def52620e42d14884c486f7e9d04e44c8d",
        "input_schema": {
            "properties": {},
            "title": "list_help_textsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "extended",
        "capability_env_vars": ("OPENPROJECT_ENABLE_EXTENDED_READ",),
        "profiles": ("full",),
    },
    "list_meeting_agenda_items": {
        "description_hash": "b271bc6e570f286c4b32926adcb3688dbad7d9d648d27931a001def6c9a0e04f",
        "input_schema": {
            "properties": {
                "meeting_id": {"title": "Meeting Id", "type": "integer"},
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: author, created_at, duration_in_minutes, id, item_type, lock_version, meeting_id, meeting_section_id, notes, notes_length, notes_truncated, outcome_ids, position, presenter, title, updated_at, work_package_id.",
                    "title": "Select",
                },
                "text_limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "title": "Text Limit",
                },
            },
            "required": ["meeting_id"],
            "title": "list_meeting_agenda_itemsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_READ",),
        "profiles": ("full",),
    },
    "list_meeting_outcomes": {
        "description_hash": "9df5d779a4081acc061a6b42323aec1e84eec2b7e26e392ab9ffca87fcffdf3e",
        "input_schema": {
            "properties": {
                "agenda_item_id": {"title": "Agenda Item Id", "type": "integer"},
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: author, created_at, id, kind, meeting_agenda_item_id, notes, notes_length, notes_truncated, updated_at, work_package_id.",
                    "title": "Select",
                },
                "text_limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "title": "Text Limit",
                },
            },
            "required": ["agenda_item_id"],
            "title": "list_meeting_outcomesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_READ",),
        "profiles": ("full",),
    },
    "list_meeting_sections": {
        "description_hash": "96f88fab110cd836687e3de96b7a8ddee8b39616fbde0d9718c55381774cdf39",
        "input_schema": {
            "properties": {
                "meeting_id": {"title": "Meeting Id", "type": "integer"},
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
            },
            "required": ["meeting_id"],
            "title": "list_meeting_sectionsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_READ",),
        "profiles": ("full",),
    },
    "list_meetings": {
        "description_hash": "5e92239a000d4c19609a0157f295bf10472282710ad0e664ca70d452af98cb90",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "title": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Case-insensitive substring of the meeting title; an occurrence of a recurring meeting also matches on its series title. Requires OpenProject 17.9+ (older servers reject the filter).",
                    "title": "Title",
                },
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
            },
            "title": "list_meetingsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_READ",),
        "profiles": ("full",),
    },
    "list_my_open_work_packages": {
        "description_hash": "a076e347ea0649c0dd0420ec39c6e0c417b010afd81b5e063a8e5c9781699153",
        "input_schema": {
            "properties": {
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: assignee, author, category, created_at, custom_comments, custom_comments_truncated, custom_fields, custom_fields_truncated, derived_due_date, derived_estimated_time, derived_percentage_done, derived_remaining_time, derived_start_date, description, description_length, description_truncated, display_id, due_date, duration, estimated_time, has_description, has_project_attributes, id, ignore_non_working_days, observed_in_versions, parent_display_id, parent_id, percentage_done, priority, project, project_phase, remaining_time, responsible, schedule_manually, spent_time, sprint, start_date, status, subject, target_versions, type, updated_at, version.",
                    "title": "Select",
                },
            },
            "title": "list_my_open_work_packagesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full", "core"),
    },
    "list_news": {
        "description_hash": "5cbd9515a23313da8d2d31c3dcdd478ad2fb4bd4580bfee85b0b4b57f33bb94b",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "search": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Search"},
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: author, can_delete, can_update, created_at, description, description_length, description_truncated, id, project, project_id, summary, title.",
                    "title": "Select",
                },
                "text_limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "title": "Text Limit",
                },
            },
            "title": "list_newsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "list_non_working_days": {
        "description_hash": "4b1008ab30a5fa077d68292944e62e79389ef6fd1ca270789d926baa0b599085",
        "input_schema": {
            "properties": {
                "year": {"anyOf": [{"type": "integer"}, {"type": "null"}], "default": None, "title": "Year"}
            },
            "title": "list_non_working_daysArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "extended",
        "capability_env_vars": ("OPENPROJECT_ENABLE_EXTENDED_READ",),
        "profiles": ("full",),
    },
    "list_notifications": {
        "description_hash": "77182b2dfd8ac5a785fabdafc4055cdb3434e858548c1a59624e4ad2db43aa15",
        "input_schema": {
            "properties": {
                "unread_only": {
                    "default": False,
                    "description": "true returns only notifications not yet read.",
                    "title": "Unread Only",
                    "type": "boolean",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: created_at, id, project_id, project_name, read, reason, subject, work_package_id, work_package_subject.",
                    "title": "Select",
                },
            },
            "title": "list_notificationsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "personal",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PERSONAL_READ",),
        "profiles": ("full",),
    },
    "list_principals": {
        "description_hash": "651f68ea16ab4f6e2e07c6d32943fb68600ecd2c61de1657768b71861bccaf2c",
        "input_schema": {
            "properties": {
                "search": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Search"},
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: email, id, name, type.",
                    "title": "Select",
                },
            },
            "title": "list_principalsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "admin",
        "capability_env_vars": ("OPENPROJECT_ENABLE_ADMIN_READ",),
        "profiles": ("full",),
    },
    "list_priorities": {
        "description_hash": "92fe57625e3a219a4a71521af21e7f69214d0afc258c92cf809c9abfa182fe41",
        "input_schema": {
            "properties": {},
            "title": "list_prioritiesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full", "core"),
    },
    "list_project_budgets": {
        "description_hash": "7619cd8f401ea8501564ba3ccb5dc9e1376e5b4256428dbcb903f22369e0a5b7",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": "Project identifier, id, or name; a "
                    "unique part of a name or identifier "
                    "also matches.",
                    "title": "Project",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset "
                    "field comes back as null. Allowed: id, "
                    "project, project_id, subject.",
                    "title": "Select",
                },
            },
            "required": ["project"],
            "title": "list_project_budgetsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "extended",
        "capability_env_vars": ("OPENPROJECT_ENABLE_EXTENDED_READ", "OPENPROJECT_ENABLE_PROJECT_READ"),
        "profiles": ("full",),
    },
    "list_project_memberships": {
        "description_hash": "03acf2c00cb67b969bd6fba378399d6b72fcbdf80692f5b71e447e4af02c490f",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: can_update, can_update_immediately, created_at, id, principal_id, principal_name, project_id, project_name, role_ids, role_names, updated_at.",
                    "title": "Select",
                },
            },
            "required": ["project"],
            "title": "list_project_membershipsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "membership",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEMBERSHIP_READ",),
        "profiles": ("full",),
    },
    "list_project_phase_definitions": {
        "description_hash": "8a77d9f51bb7d155bf73fd6915735e7862914af8330db3365df1d6a5f61b282b",
        "input_schema": {
            "properties": {},
            "title": "list_project_phase_definitionsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "list_project_storages": {
        "description_hash": "3bb89a1dfab508e39842a940e79a9343218f09ec9c9b56bb2cd9fff054c0ce20",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: created_at, id, project, project_folder_mode, project_id, storage_id, storage_name, updated_at.",
                    "title": "Select",
                },
            },
            "title": "list_project_storagesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "list_projects": {
        "description_hash": "bd476f0541b2a51d9060160e53777d64377d8fc4d15ed9693f2d0cc9ac36a78a",
        "input_schema": {
            "properties": {
                "search": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Search"},
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset "
                    "field comes back as null. Allowed: "
                    "active, can_delete, can_update, "
                    "created_at, custom_comments, "
                    "custom_comments_truncated, "
                    "custom_fields, "
                    "custom_fields_truncated, description, "
                    "description_length, "
                    "description_truncated, favorited, id, "
                    "identifier, name, parent_id, "
                    "parent_name, public, status, "
                    "status_explanation, "
                    "status_explanation_length, "
                    "status_explanation_truncated, "
                    "updated_at.",
                    "title": "Select",
                },
                "custom_field_filters": {
                    "anyOf": [
                        {"additionalProperties": {"additionalProperties": True, "type": "object"}, "type": "object"},
                        {"type": "null"},
                    ],
                    "default": None,
                    "description": "Filter by custom field "
                    'values: {"cf_<N>": '
                    '{"operator": "=", '
                    '"values": ["x"]}}, N '
                    "from a customField<N> "
                    "key. The operators a "
                    "field takes depend on "
                    "its format "
                    "(docs/filters.md). At "
                    "most 20 filters, 100 "
                    "values each. A project "
                    "matches only where the "
                    "token may see the field.",
                    "title": "Custom Field Filters",
                },
                "sort_by": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": 'Sort criteria as "field:direction" or '
                    '"field-direction" (e.g. ["name:desc", '
                    '"created_at-asc"]); the direction '
                    "defaults to asc. Fields: created_at, "
                    "id, identifier, latest_activity_at, "
                    "lft, name, project_status, public, "
                    "required_disk_space, typeahead, "
                    "updated_at, a custom field's cf_<id> "
                    "(not a text field), or "
                    "project_phase_<id>. Newer columns "
                    "need an OpenProject release: "
                    "updated_at 16.5+.",
                    "title": "Sort By",
                },
            },
            "title": "list_projectsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full", "core"),
    },
    "list_query_filter_instance_schemas": {
        "description_hash": "9dc8fca94ecfacb7e2268f9cfff99f1380171db467c31be78b5bf379c82b80e5",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                }
            },
            "title": "list_query_filter_instance_schemasArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "extended",
        "capability_env_vars": ("OPENPROJECT_ENABLE_EXTENDED_READ", "OPENPROJECT_ENABLE_BOARD_READ"),
        "profiles": ("full",),
    },
    "list_recurring_meeting_occurrences": {
        "description_hash": "74fdca062099804d413686e36e95a485bd958d073b678449807dfc1807c2adb1",
        "input_schema": {
            "properties": {
                "recurring_meeting_id": {
                    "description": "Recurring meeting series id, from list_recurring_meetings.",
                    "title": "Recurring Meeting Id",
                    "type": "integer",
                },
                "filter": {"default": "upcoming", "title": "Filter", "type": "string"},
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": 'Number of occurrences, only for filter="upcoming" (OpenProject default: 20); the other filters return their full set. Not paged: `limit_reached` says a larger limit may show more.',
                    "title": "Limit",
                },
            },
            "required": ["recurring_meeting_id"],
            "title": "list_recurring_meeting_occurrencesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_READ",),
        "profiles": ("full",),
    },
    "list_recurring_meetings": {
        "description_hash": "b2149f40f2d8ef82d61bf6cdf9f66272a4ece9dcf1c20e8f70d7a7e32203ed04",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
            },
            "title": "list_recurring_meetingsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_READ",),
        "profiles": ("full",),
    },
    "list_relations": {
        "description_hash": "1c9bd6cbb3e316b784fac736f6beaaa18a76dd978aec986964d45419685d16ee",
        "input_schema": {
            "properties": {
                "relation_type": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Relation Type",
                },
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: description, description_length, description_truncated, from_id, from_subject, id, to_id, to_subject, type.",
                    "title": "Select",
                },
            },
            "title": "list_relationsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full",),
    },
    "list_reminders": {
        "description_hash": "c4576b4bf258c054de365e481272ca80e5cc7135d66da9b29acd07f65a6d7b38",
        "input_schema": {
            "properties": {
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: creator, id, note, remind_at, work_package_id.",
                    "title": "Select",
                },
            },
            "title": "list_remindersArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full",),
    },
    "list_roles": {
        "description_hash": "5836cf64fc63bf7bf758542229b17424506569dc8c8df79cd5d60ddea4de3b84",
        "input_schema": {
            "properties": {
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: id, name.",
                    "title": "Select",
                },
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
            },
            "title": "list_rolesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "membership",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEMBERSHIP_READ",),
        "profiles": ("full",),
    },
    "list_sprints": {
        "description_hash": "1cb28d65ce775b809d497fc022b7d0616f61f4091d632814a61d76de6f3638a8",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "search": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Search"},
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: created_at, defining_workspace, defining_workspace_id, finish_date, id, name, start_date, status, updated_at.",
                    "title": "Select",
                },
            },
            "title": "list_sprintsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "list_statuses": {
        "description_hash": "a4c8943bf747179efeaf831d655b92b19568b1ded9a77fe932775a0abcc89cea",
        "input_schema": {
            "properties": {},
            "title": "list_statusesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full", "core"),
    },
    "list_storages": {
        "description_hash": "cd24fbbe06f47fb8aa07cc9561436e08394a8f3cb2f9826cc03be3f920829fb3",
        "input_schema": {
            "properties": {
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: configured, created_at, drive_id, forbidden_file_name_characters, has_application_password, host, id, name, provider_type, tenant_id, updated_at.",
                    "title": "Select",
                },
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
            },
            "title": "list_storagesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "admin",
        "capability_env_vars": ("OPENPROJECT_ENABLE_ADMIN_READ",),
        "profiles": ("full",),
    },
    "list_time_entries": {
        "description_hash": "836fd9077d30358f29098800e09ca720724b27a509d43e2861c22473d69db85b",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Project identifier, id, or name; a unique part of a "
                    "name or identifier also matches.",
                    "title": "Project",
                },
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "user": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "User",
                },
                "spent_on_from": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Spent On From",
                },
                "spent_on_to": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Spent On To",
                },
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as "
                    "null. Allowed: activity, comment, comment_length, "
                    "comment_truncated, created_at, end_time, entity_id, "
                    "entity_name, entity_type, hours, id, ongoing, project, "
                    "spent_on, start_time, updated_at, user, user_id.",
                    "title": "Select",
                },
                "include_total_hours": {"default": False, "title": "Include Total Hours", "type": "boolean"},
            },
            "title": "list_time_entriesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full", "core"),
    },
    "list_time_entry_activities": {
        "description_hash": "cf8cd79ebc065366eb4380be73e79c29e52688cce3c800a7023d0c524680e6fc",
        "input_schema": {
            "properties": {},
            "title": "list_time_entry_activitiesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full",),
    },
    "list_types": {
        "description_hash": "7df6a0130050c0af7f642b0482f45fe27291985c8fa6712f75e9bcfcb2bace36",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                }
            },
            "title": "list_typesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full", "core"),
    },
    "list_user_non_working_times": {
        "description_hash": "7e27d8bfc4aa46519c670e2d00e9819ded034c3b49d3ae4c617114d82842f9ef",
        "input_schema": {
            "properties": {
                "user_ref": {"anyOf": [{"type": "integer"}, {"type": "string"}], "title": "User Ref"},
                "year": {"anyOf": [{"type": "integer"}, {"type": "null"}], "default": None, "title": "Year"},
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
            },
            "required": ["user_ref"],
            "title": "list_user_non_working_timesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "user_schedule",
        "capability_env_vars": ("OPENPROJECT_ENABLE_USER_SCHEDULE_READ",),
        "profiles": ("full",),
    },
    "list_user_working_hours": {
        "description_hash": "8e526dcb08c8ca3f0f2a7eb7e6792bcc28bc78a0ad3067d326c68c919b179c89",
        "input_schema": {
            "properties": {
                "user_ref": {"anyOf": [{"type": "integer"}, {"type": "string"}], "title": "User Ref"},
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
            },
            "required": ["user_ref"],
            "title": "list_user_working_hoursArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "user_schedule",
        "capability_env_vars": ("OPENPROJECT_ENABLE_USER_SCHEDULE_READ",),
        "profiles": ("full",),
    },
    "list_users": {
        "description_hash": "100d69cfdc7ef4362104b2bdfbdae206fb7292776cdba21a539aab197b0bc943",
        "input_schema": {
            "properties": {
                "search": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Search"},
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: admin, avatar_url, created_at, email, firstname, id, lastname, locked, login, name, status, updated_at.",
                    "title": "Select",
                },
            },
            "title": "list_usersArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "admin",
        "capability_env_vars": ("OPENPROJECT_ENABLE_ADMIN_READ",),
        "profiles": ("full",),
    },
    "list_version_projects": {
        "description_hash": "5f0ba56910edc4c707b08c9495460abb117fd4b8b8eafa31adf0754ae284f1a1",
        "input_schema": {
            "properties": {
                "version_id": {"title": "Version Id", "type": "integer"},
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset "
                    "field comes back as null. Allowed: "
                    "active, can_delete, can_update, "
                    "created_at, description, "
                    "description_length, "
                    "description_truncated, favorited, id, "
                    "identifier, name, parent_id, "
                    "parent_name, public, status, "
                    "status_explanation, "
                    "status_explanation_length, "
                    "status_explanation_truncated, "
                    "updated_at.",
                    "title": "Select",
                },
            },
            "required": ["version_id"],
            "title": "list_version_projectsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "extended",
        "capability_env_vars": (
            "OPENPROJECT_ENABLE_EXTENDED_READ",
            "OPENPROJECT_ENABLE_PROJECT_READ",
            "OPENPROJECT_ENABLE_VERSION_READ",
        ),
        "profiles": ("full",),
    },
    "list_versions": {
        "description_hash": "d4397a53e965f20d30178d8e2c3181e20d3ddc78b61a04313c74abb39b30ae87",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "search": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Search"},
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: created_at, defining_project, description, description_length, description_truncated, end_date, id, name, sharing, start_date, status, updated_at.",
                    "title": "Select",
                },
            },
            "title": "list_versionsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "version",
        "capability_env_vars": ("OPENPROJECT_ENABLE_VERSION_READ",),
        "profiles": ("full", "core"),
    },
    "list_views": {
        "description_hash": "af5dbb1727b4b772a4e1fb3d65cfc223f258c59e36d69cfde3eb52b2b8630a20",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "type": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Type"},
                "search": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Search"},
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: created_at, id, name, project, project_id, public, query, query_id, starred, type, updated_at.",
                    "title": "Select",
                },
            },
            "title": "list_viewsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_READ",),
        "profiles": ("full",),
    },
    "list_work_package_activities": {
        "description_hash": "7d1db588d707b85441e594d79bb8dd934620d88981de17284bd047bf675ef945",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "text_limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "title": "Text Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: comment, comment_length, comment_truncated, created_at, details, details_omitted, details_truncated, id, type, user, version.",
                    "title": "Select",
                },
            },
            "required": ["work_package_id"],
            "title": "list_work_package_activitiesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full", "core"),
    },
    "list_work_package_attachments": {
        "description_hash": "08d68cb02bde3d57d99230d81221ba026a3ff6b76dd933c6e0895047a22b7d5b",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: author, container_id, container_type, content_type, created_at, description, download_url, file_name, file_size_bytes, id, status, title.",
                    "title": "Select",
                },
                "include_total_size": {"default": False, "title": "Include Total Size", "type": "boolean"},
                "include_images": {"default": False, "title": "Include Images", "type": "boolean"},
            },
            "required": ["work_package_id"],
            "title": "list_work_package_attachmentsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full",),
    },
    "list_work_package_available_projects": {
        "description_hash": "cd1f42b7f6f0568239819f7ab85ce8c012c4653b2da95c408323fd08a4d8cfb5",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset "
                    "field comes back as null. Allowed: "
                    "active, can_delete, can_update, "
                    "created_at, description, "
                    "description_length, "
                    "description_truncated, favorited, id, "
                    "identifier, name, parent_id, "
                    "parent_name, public, status, "
                    "status_explanation, "
                    "status_explanation_length, "
                    "status_explanation_truncated, "
                    "updated_at.",
                    "title": "Select",
                },
            },
            "required": ["work_package_id"],
            "title": "list_work_package_available_projectsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "extended",
        "capability_env_vars": (
            "OPENPROJECT_ENABLE_EXTENDED_READ",
            "OPENPROJECT_ENABLE_PROJECT_READ",
            "OPENPROJECT_ENABLE_WORK_PACKAGE_READ",
        ),
        "profiles": ("full",),
    },
    "list_work_package_available_relation_candidates": {
        "description_hash": "94979f0df095c922df219dcf8f6e5239dc9d8d08b17fcfb0f05702b6c694bf34",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "query": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Query"},
                "relation_type": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Relation Type",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Maximum number of candidates, capped at OPENPROJECT_MAX_PAGE_SIZE. Not paged.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: display_id, id, project, status, subject, type.",
                    "title": "Select",
                },
            },
            "required": ["work_package_id"],
            "title": "list_work_package_available_relation_candidatesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full",),
    },
    "list_work_package_available_watchers": {
        "description_hash": "7b4dff3f08b75fc44d0ba4b36553514e9b97f3b01b9ed619e53b9765caa0ad10",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset "
                    "field comes back as null. Allowed: id, "
                    "login, name.",
                    "title": "Select",
                },
            },
            "required": ["work_package_id"],
            "title": "list_work_package_available_watchersArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "extended",
        "capability_env_vars": ("OPENPROJECT_ENABLE_EXTENDED_READ", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full",),
    },
    "list_work_package_cost_entries": {
        "description_hash": "6e14401085b21ffc30a06a677ae0440de08694d26eed695a461e9c3823c4598e",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                }
            },
            "required": ["work_package_id"],
            "title": "list_work_package_cost_entriesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full",),
    },
    "list_work_package_file_links": {
        "description_hash": "9dd0362ded4a7beaef41537c2f226a015926273f604bb16d633264ac52fb9592",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: created_at, id, storage_id, storage_name, title, updated_at.",
                    "title": "Select",
                },
            },
            "required": ["work_package_id"],
            "title": "list_work_package_file_linksArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full",),
    },
    "list_work_package_github_pull_requests": {
        "description_hash": "ce29e15a55e0cd36fd2bf814a6c7160862eb7d16430892e7f9164184a0b4a609",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                }
            },
            "required": ["work_package_id"],
            "title": "list_work_package_github_pull_requestsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full",),
    },
    "list_work_package_gitlab_issues": {
        "description_hash": "7411d6201276bb16c1ee9dcd849f81f29725e2545485613c44e43fb0869148f8",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                }
            },
            "required": ["work_package_id"],
            "title": "list_work_package_gitlab_issuesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full",),
    },
    "list_work_package_gitlab_merge_requests": {
        "description_hash": "41b4a96271139c5a857e6946d682e2ad4ec8bdd52da14397ef13476a80f580a4",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                }
            },
            "required": ["work_package_id"],
            "title": "list_work_package_gitlab_merge_requestsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full",),
    },
    "list_work_package_meeting_agenda_items": {
        "description_hash": "bcb30737129fbc130b4e97e0386c59ff5afaf6d64ca75a61559149a4f81fb4a3",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: author, created_at, duration_in_minutes, id, item_type, lock_version, meeting_id, meeting_section_id, notes, notes_length, notes_truncated, outcome_ids, position, presenter, title, updated_at, work_package_id.",
                    "title": "Select",
                },
                "text_limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "title": "Text Limit",
                },
            },
            "required": ["work_package_id"],
            "title": "list_work_package_meeting_agenda_itemsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_READ",),
        "profiles": ("full",),
    },
    "list_work_package_reactions": {
        "description_hash": "aab0e0e4ed8b9a03d96b63493599a759fe3e3520819dea3dad3976045f4ad003",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: count, emoji, reaction, users.",
                    "title": "Select",
                },
            },
            "required": ["work_package_id"],
            "title": "list_work_package_reactionsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full",),
    },
    "list_work_package_relations": {
        "description_hash": "713aa9e942006240b182ec026e242f3963593ecd90311a8510c9caf758368c91",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: description, description_length, description_truncated, from_id, from_subject, id, queried_perspective, to_id, to_subject, type.",
                    "title": "Select",
                },
            },
            "required": ["work_package_id"],
            "title": "list_work_package_relationsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full", "core"),
    },
    "list_work_package_revisions": {
        "description_hash": "0ec6564315b07c808d97130c7a420b1eeb205e43cecfc91421352f3a7b1a2105",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset "
                    "field comes back as null. Allowed: "
                    "author_name, created_at, "
                    "formatted_identifier, id, identifier, "
                    "message, message_length, "
                    "message_truncated, project, "
                    "project_id.",
                    "title": "Select",
                },
            },
            "required": ["work_package_id"],
            "title": "list_work_package_revisionsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "extended",
        "capability_env_vars": ("OPENPROJECT_ENABLE_EXTENDED_READ", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full",),
    },
    "list_work_package_watchers": {
        "description_hash": "4bc53202508a62479d774ccd7ff2087d1b360abd1bc2dc50a36626be944e0701",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: id, login, name.",
                    "title": "Select",
                },
            },
            "required": ["work_package_id"],
            "title": "list_work_package_watchersArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full",),
    },
    "list_work_package_wiki_links": {
        "description_hash": "43771c4dd6ac59625aa4e7e38ecd999bdd3dae1310d9747470c91897e99ab17c",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
            },
            "required": ["work_package_id"],
            "title": "list_work_package_wiki_linksArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full",),
    },
    "list_work_packages": {
        "description_hash": "0864104cff38fdc1b3ca8725aeb158dd953f0eb91816bef4fda6bc6cbfbe66a3",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Project identifier, id, or name; a unique part of a "
                    "name or identifier also matches.",
                    "title": "Project",
                },
                "type": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Type",
                },
                "version": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Version",
                },
                "version_status": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Version Status",
                },
                "observed_in_version": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Observed In Version",
                },
                "open_only": {"default": False, "title": "Open Only", "type": "boolean"},
                "assignee_me": {"default": False, "title": "Assignee Me", "type": "boolean"},
                "assignee": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Assignee",
                },
                "status": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Status",
                },
                "priority": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Priority",
                },
                "created_on": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Created On"},
                "created_between": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "title": "Created Between",
                },
                "updated_on": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Updated On"},
                "updated_between": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "title": "Updated Between",
                },
                "due_on": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Due On"},
                "due_between": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "title": "Due Between",
                },
                "overdue_only": {"default": False, "title": "Overdue Only", "type": "boolean"},
                "due_within_days": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "title": "Due Within Days",
                },
                "sort_by": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": 'Sort criteria as "field:direction" or '
                    '"field-direction" (e.g. ["status:desc", '
                    '"priority-asc"]); the direction defaults to asc. '
                    "Fields: assigned_to, assignee, author, backlog_bucket, "
                    "category, created_at, done_ratio, due_date, duration, "
                    "estimated_hours, estimated_time, id, "
                    "observed_in_versions, percentage_done, position, "
                    "priority, project, project_phase, remaining_hours, "
                    "remaining_time, responsible, sprint, start_date, "
                    "status, story_points, subject, target_versions, type, "
                    "updated_at, version, or a custom field's cf_<id>. "
                    "Newer columns need an OpenProject release: "
                    "project_phase 16.1+, sprint 17.4+, backlog_bucket "
                    "17.6+, target_versions 17.8+, observed_in_versions "
                    "17.9+; target_versions is version under its newer "
                    "name. sprint and backlog_bucket also need the Backlogs "
                    "module in a project where you may view sprints.",
                    "title": "Sort By",
                },
                "group_by": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "One field to group the results by: assigned_to, "
                    "assignee, author, backlog_bucket, category, "
                    "done_ratio, observed_in_versions, percentage_done, "
                    "priority, project, project_phase, responsible, "
                    "sprint, status, target_versions, type, version, or a "
                    "custom field's cf_<id>. Newer columns need an "
                    "OpenProject release: project_phase 16.1+, sprint "
                    "17.4+, backlog_bucket 17.6+, target_versions 17.8+, "
                    "observed_in_versions 17.9+; target_versions is "
                    "version under its newer name. sprint and "
                    "backlog_bucket also need the Backlogs module in a "
                    "project where you may view sprints.",
                    "title": "Group By",
                },
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as "
                    "null. Allowed: assignee, author, category, created_at, "
                    "custom_comments, custom_comments_truncated, "
                    "custom_fields, custom_fields_truncated, "
                    "derived_due_date, derived_estimated_time, "
                    "derived_percentage_done, derived_remaining_time, "
                    "derived_start_date, description, description_length, "
                    "description_truncated, display_id, due_date, duration, "
                    "estimated_time, has_description, "
                    "has_project_attributes, id, ignore_non_working_days, "
                    "observed_in_versions, parent_display_id, parent_id, "
                    "percentage_done, priority, project, project_phase, "
                    "remaining_time, responsible, "
                    "schedule_manually, spent_time, sprint, start_date, "
                    "status, subject, target_versions, type, updated_at, "
                    "version.",
                    "title": "Select",
                },
                "include_sums": {"default": False, "title": "Include Sums", "type": "boolean"},
                "custom_field_filters": {
                    "anyOf": [
                        {"additionalProperties": {"additionalProperties": True, "type": "object"}, "type": "object"},
                        {"type": "null"},
                    ],
                    "default": None,
                    "title": "Custom Field Filters",
                },
            },
            "title": "list_work_packagesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full", "core"),
    },
    "list_working_days": {
        "description_hash": "fb7c43f0bb45e7a7af019b2a233ead159da1d31964ac41105441fc2f667fc9d5",
        "input_schema": {
            "properties": {},
            "title": "list_working_daysArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "extended",
        "capability_env_vars": ("OPENPROJECT_ENABLE_EXTENDED_READ",),
        "profiles": ("full",),
    },
    "mark_notifications_read": {
        "description_hash": "fcbed9d548ef6e8e065a8dc8385f8dab5d11ecbde1bcface61bc66c9bdf081bd",
        "input_schema": {
            "properties": {
                "notification_id": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "title": "Notification Id",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "title": "mark_notifications_readArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
        "classification": "write",
        "scope": "personal",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PERSONAL_READ", "OPENPROJECT_ENABLE_PERSONAL_WRITE"),
        "profiles": ("full",),
    },
    "mark_notifications_unread": {
        "description_hash": "2db5064467f9b345a24b97aacd70a2bf22fe55d4c547d9d557425c8711fa4176",
        "input_schema": {
            "properties": {
                "notification_id": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "title": "Notification Id",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "title": "mark_notifications_unreadArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
        "classification": "write",
        "scope": "personal",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PERSONAL_READ", "OPENPROJECT_ENABLE_PERSONAL_WRITE"),
        "profiles": ("full",),
    },
    "render_text": {
        "description_hash": "9286a4407546667f6471497502abe4031a0922101cfcbe0bda040b4f5def5e07",
        "input_schema": {
            "properties": {
                "text": {"title": "Text", "type": "string"},
                "format": {"default": "markdown", "title": "Format", "type": "string"},
            },
            "required": ["text"],
            "title": "render_textArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "extended",
        "capability_env_vars": ("OPENPROJECT_ENABLE_EXTENDED_READ", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full",),
    },
    "search_work_packages": {
        "description_hash": "707d7ff34cf6b90b834f5d5e857ac82d0f6689c7eb4288e3adbdcce40230cb26",
        "input_schema": {
            "properties": {
                "search": {"title": "Search", "type": "string"},
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "status": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Status",
                },
                "open_only": {"default": False, "title": "Open Only", "type": "boolean"},
                "assignee_me": {"default": False, "title": "Assignee Me", "type": "boolean"},
                "assignee": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Assignee",
                },
                "priority": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Priority",
                },
                "created_on": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Created On"},
                "created_between": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "title": "Created Between",
                },
                "updated_on": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Updated On"},
                "updated_between": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "title": "Updated Between",
                },
                "due_on": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Due On"},
                "due_between": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "title": "Due Between",
                },
                "overdue_only": {"default": False, "title": "Overdue Only", "type": "boolean"},
                "due_within_days": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "title": "Due Within Days",
                },
                "sort_by": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": 'Sort criteria as "field:direction" or "field-direction" (e.g. ["status:desc", "priority-asc"]); the direction defaults to asc. Fields: assigned_to, assignee, author, backlog_bucket, category, created_at, done_ratio, due_date, duration, estimated_hours, estimated_time, id, observed_in_versions, percentage_done, position, priority, project, project_phase, remaining_hours, remaining_time, responsible, sprint, start_date, status, story_points, subject, target_versions, type, updated_at, version, or a custom field\'s cf_<id>. Newer columns need an OpenProject release: project_phase 16.1+, sprint 17.4+, backlog_bucket 17.6+, target_versions 17.8+, observed_in_versions 17.9+; target_versions is version under its newer name. sprint and backlog_bucket also need the Backlogs module in a project where you may view sprints.',
                    "title": "Sort By",
                },
                "group_by": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "One field to group the results by: assigned_to, assignee, author, backlog_bucket, category, done_ratio, observed_in_versions, percentage_done, priority, project, project_phase, responsible, sprint, status, target_versions, type, version, or a custom field's cf_<id>. Newer columns need an OpenProject release: project_phase 16.1+, sprint 17.4+, backlog_bucket 17.6+, target_versions 17.8+, observed_in_versions 17.9+; target_versions is version under its newer name. sprint and backlog_bucket also need the Backlogs module in a project where you may view sprints.",
                    "title": "Group By",
                },
                "offset": {
                    "default": 1,
                    "description": "1-based page number; pass the previous result's next_offset.",
                    "title": "Offset",
                    "type": "integer",
                },
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Page size, capped at OPENPROJECT_MAX_PAGE_SIZE.",
                    "title": "Limit",
                },
                "select": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Fields to return; a requested unset field comes back as null. Allowed: assignee, author, category, created_at, custom_comments, custom_comments_truncated, custom_fields, custom_fields_truncated, derived_due_date, derived_estimated_time, derived_percentage_done, derived_remaining_time, derived_start_date, description, description_length, description_truncated, display_id, due_date, duration, estimated_time, has_description, has_project_attributes, id, ignore_non_working_days, observed_in_versions, parent_display_id, parent_id, percentage_done, priority, project, project_phase, remaining_time, responsible, schedule_manually, spent_time, sprint, start_date, status, subject, target_versions, type, updated_at, version.",
                    "title": "Select",
                },
                "include_sums": {"default": False, "title": "Include Sums", "type": "boolean"},
                "custom_field_filters": {
                    "anyOf": [
                        {"additionalProperties": {"additionalProperties": True, "type": "object"}, "type": "object"},
                        {"type": "null"},
                    ],
                    "default": None,
                    "title": "Custom Field Filters",
                },
            },
            "required": ["search"],
            "title": "search_work_packagesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        "classification": "read",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_READ",),
        "profiles": ("full", "core"),
    },
    "set_project_favorite": {
        "description_hash": "8f722f0a408523681303bcb69f2700f11f0dd6e2084f6097480592571f56ed88",
        "input_schema": {
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "favorite": {
                    "description": "true adds the project to favorites, false removes it.",
                    "title": "Favorite",
                    "type": "boolean",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["project", "favorite"],
            "title": "set_project_favoriteArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_WRITE", "OPENPROJECT_ENABLE_PROJECT_READ"),
        "profiles": ("full",),
    },
    "set_query_starred": {
        "description_hash": "c13dd3d36c8735eb92c82889d1cad5ffba55f54c849b8c2641f88a3e46e531be",
        "input_schema": {
            "properties": {
                "query_id": {"title": "Query Id", "type": "integer"},
                "starred": {"title": "Starred", "type": "boolean"},
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["query_id", "starred"],
            "title": "set_query_starredArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full",),
    },
    "set_user_locked": {
        "description_hash": "39dcf5e492a45b9c3105fd88441222d34fb4e13923ab4182ea3f960422d967c6",
        "input_schema": {
            "properties": {
                "user_id": {"description": "User id, from list_users.", "title": "User Id", "type": "integer"},
                "locked": {
                    "description": "true locks the account, false unlocks it.",
                    "title": "Locked",
                    "type": "boolean",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["user_id", "locked"],
            "title": "set_user_lockedArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "admin",
        "capability_env_vars": ("OPENPROJECT_ENABLE_ADMIN_WRITE", "OPENPROJECT_ENABLE_ADMIN_READ"),
        "profiles": ("full",),
    },
    "set_work_package_watcher": {
        "description_hash": "7157160241601dc005fae2e2858c235b81897b1504620f19ec9d7e6f500b903c",
        "input_schema": {
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "user_id": {"title": "User Id", "type": "integer"},
                "watching": {"title": "Watching", "type": "boolean"},
                "expect_display_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Display id of the work package you mean, e.g. "PROJ-51"; see the server instructions.',
                    "title": "Expect Display Id",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["work_package_id", "user_id", "watching"],
            "title": "set_work_package_watcherArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full",),
    },
    "toggle_activity_emoji_reaction": {
        "description_hash": "4d1a7b58301bfe4c16e61ebf3c9b1eae3a0dfbe01c930deb7e410ef71cd41261",
        "input_schema": {
            "properties": {
                "activity_id": {"title": "Activity Id", "type": "integer"},
                "reaction": {"title": "Reaction", "type": "string"},
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["activity_id", "reaction"],
            "title": "toggle_activity_emoji_reactionArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full",),
    },
    "update_board": {
        "description_hash": "15343d81f767c1028b648ca0472942affb9d608bd1c9391b531bc6d06f4feb51",
        "input_schema": {
            "properties": {
                "board_id": {
                    "description": "Board (saved query) id, from list_boards.",
                    "title": "Board Id",
                    "type": "integer",
                },
                "name": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Board name, at most 255 characters.",
                    "title": "Name",
                },
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Project identifier, id, or name; a unique part of a name or identifier also matches.",
                    "title": "Project",
                },
                "public": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                    "description": "Visible to other users; false keeps it to its creator.",
                    "title": "Public",
                },
                "starred": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                    "description": "Mark as a favorite query.",
                    "title": "Starred",
                },
                "include_subprojects": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                    "description": "Also show work packages of subprojects.",
                    "title": "Include Subprojects",
                },
                "show_hierarchies": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                    "description": "Show parent/child tree; cannot combine with group_by, so it defaults to false there.",
                    "title": "Show Hierarchies",
                },
                "timeline_visible": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                    "description": "Show the Gantt timeline.",
                    "title": "Timeline Visible",
                },
                "group_by": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Group-by attribute id (e.g. "status") or its /api/v3/queries/group_bys/ href.',
                    "title": "Group By",
                },
                "columns": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": 'Column attribute ids (e.g. "id", "subject") or /api/v3/queries/columns/ hrefs.',
                    "title": "Columns",
                },
                "sort_by": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": 'Sort criteria, each "field:direction" or "field-direction" (e.g. "id:asc"), a bare field (ascending), or a /api/v3/queries/sort_bys/ href; the direction is case-insensitive.',
                    "title": "Sort By",
                },
                "highlighted_attributes": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "Column ids or hrefs whose values are highlighted.",
                    "title": "Highlighted Attributes",
                },
                "filters": {
                    "anyOf": [
                        {"items": {"additionalProperties": True, "type": "object"}, "type": "array"},
                        {"type": "null"},
                    ],
                    "default": None,
                    "description": 'OpenProject query filter objects, sent unchanged, e.g. {"_links": {"filter": {"href": "/api/v3/queries/filters/status"}, "operator": {"href": "/api/v3/queries/operators/o"}, "values": []}}.',
                    "title": "Filters",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["board_id"],
            "title": "update_boardArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
        "classification": "write",
        "scope": "board",
        "capability_env_vars": ("OPENPROJECT_ENABLE_BOARD_WRITE", "OPENPROJECT_ENABLE_BOARD_READ"),
        "profiles": ("full",),
    },
    "update_document": {
        "description_hash": "292d8550eef931535a352d0506bd7f6c15ab6851941cc6812c9e6c3c95eb6eb8",
        "input_schema": {
            "$defs": {
                "TextReplace": {
                    "additionalProperties": False,
                    "properties": {
                        "old": {"title": "Old", "type": "string"},
                        "new": {"title": "New", "type": "string"},
                    },
                    "required": ["old", "new"],
                    "title": "TextReplace",
                    "type": "object",
                }
            },
            "properties": {
                "document_id": {
                    "description": "Numeric document id, as returned by list_documents.",
                    "title": "Document Id",
                    "type": "integer",
                },
                "title": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "At most 255 characters.",
                    "title": "Title",
                },
                "description": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Document text; "" clears it.',
                    "title": "Description",
                },
                "description_append": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Paragraph added after the stored text.",
                    "title": "Description Append",
                },
                "description_replace": {
                    "anyOf": [{"$ref": "#/$defs/TextReplace"}, {"type": "null"}],
                    "default": None,
                    "description": "Replaces the one passage old names with new (may be empty).",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["document_id"],
            "title": "update_documentArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_WRITE", "OPENPROJECT_ENABLE_PROJECT_READ"),
        "profiles": ("full",),
    },
    "update_grid": {
        "description_hash": "7b656c513c6195597ab13220529c4da72c2e9920318e380a399fdafaca2dc495",
        "input_schema": {
            "properties": {
                "grid_id": {"description": "Grid id, from list_grids.", "title": "Grid Id", "type": "integer"},
                "name": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "New display name, at most 255 characters.",
                    "title": "Name",
                },
                "row_count": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "New number of rows, a positive integer.",
                    "title": "Row Count",
                },
                "column_count": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "New number of columns, a positive integer.",
                    "title": "Column Count",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["grid_id"],
            "title": "update_gridArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_WRITE", "OPENPROJECT_ENABLE_PROJECT_READ"),
        "profiles": ("full",),
    },
    "update_group": {
        "description_hash": "180729edeae20f198879d96c579627a035f4bf81357c2780640fb6077d9602e0",
        "input_schema": {
            "properties": {
                "group_id": {"description": "Group id, from list_groups.", "title": "Group Id", "type": "integer"},
                "name": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "New group display name; omit to keep it.",
                    "title": "Name",
                },
                "add_user_ids": {
                    "anyOf": [{"items": {"type": "integer"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "User ids to add; other current members stay.",
                    "title": "Add User Ids",
                },
                "remove_user_ids": {
                    "anyOf": [{"items": {"type": "integer"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "description": "User ids to remove; wins over add_user_ids.",
                    "title": "Remove User Ids",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["group_id"],
            "title": "update_groupArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "admin",
        "capability_env_vars": ("OPENPROJECT_ENABLE_ADMIN_WRITE", "OPENPROJECT_ENABLE_ADMIN_READ"),
        "profiles": ("full",),
    },
    "update_meeting": {
        "description_hash": "fb2573d14c7f09c29669e0691c2a404859cde62b2141024115288b6cc0ad1e04",
        "input_schema": {
            "properties": {
                "meeting_id": {
                    "description": "Meeting id, from list_meetings.",
                    "title": "Meeting Id",
                    "type": "integer",
                },
                "title": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Meeting title, at most 255 characters.",
                    "title": "Title",
                },
                "location": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Free-text location or meeting link, at most 255 characters. "" clears it.',
                    "title": "Location",
                },
                "start_time": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "ISO 8601 date-time with offset, e.g. 2026-12-01T09:00:00Z.",
                    "title": "Start Time",
                },
                "duration": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'ISO 8601 duration in hours and minutes, e.g. "PT1H30M".',
                    "title": "Duration",
                },
                "state": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Meeting state as get_meeting reports it, e.g. "open", "in_progress" or "closed".',
                    "title": "State",
                },
                "sharing": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Only for meeting templates: "none", "descendants" or "system"; leave it out for a meeting.',
                    "title": "Sharing",
                },
                "notify": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                    "description": "true lets OpenProject email the invited participants about this meeting; for an occurrence of a series the series' setting applies.",
                    "title": "Notify",
                },
                "participant_user_refs": {
                    "anyOf": [
                        {"items": {"anyOf": [{"type": "integer"}, {"type": "string"}]}, "type": "array"},
                        {"type": "null"},
                    ],
                    "default": None,
                    "description": "Rejected: OpenProject 17.4 and 17.5 would add a user a second time and cannot remove anyone, and only administrators can read the server version that tells the releases apart. Change the participants in OpenProject.",
                    "title": "Participant User Refs",
                },
                "lock_version": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "The lock_version from get_meeting; the update is rejected if the meeting changed since. Omit it to skip this check.",
                    "title": "Lock Version",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["meeting_id"],
            "title": "update_meetingArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
        "classification": "write",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_WRITE", "OPENPROJECT_ENABLE_MEETING_READ"),
        "profiles": ("full",),
    },
    "update_meeting_agenda_item": {
        "description_hash": "13b6b2a10c643342f8e6375d4b28d776ce8cbeb2586e50e0dbcf0db463efd835",
        "input_schema": {
            "properties": {
                "agenda_item_id": {
                    "description": "Agenda item id, from list_meeting_agenda_items.",
                    "title": "Agenda Item Id",
                    "type": "integer",
                },
                "title": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Item title, at most 255 characters.",
                    "title": "Title",
                },
                "notes": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Notes in Markdown, at most 50,000 characters. "" clears them.',
                    "title": "Notes",
                },
                "duration_in_minutes": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Planned duration in minutes, 0 to 1440.",
                    "title": "Duration In Minutes",
                },
                "item_type": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": '"simple" (a titled item) or "work_package" (an item for '
                    "the work package given in work_package_id, which it "
                    "then requires).",
                    "title": "Item Type",
                },
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "meeting_section_id": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Section to move the item into, from "
                    "list_meeting_sections: one of the same "
                    "meeting, or of another meeting in the same "
                    "series.",
                    "title": "Meeting Section Id",
                },
                "position": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "New place, 1 = first. In the item's section a held place "
                    "shifts the items between by one and a free place leaves "
                    "a gap where the item was. Together with "
                    "meeting_section_id the item is inserted at that place of "
                    "the other section and the items from there on move down; "
                    "without a position it goes last there. Left out "
                    "otherwise, the place stays.",
                    "title": "Position",
                },
                "expect_display_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Display id of the work package you mean, e.g. "
                    '"PROJ-51"; see the server instructions.',
                    "title": "Expect Display Id",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; "
                    "get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["agenda_item_id"],
            "title": "update_meeting_agenda_itemArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
        "classification": "write",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_WRITE", "OPENPROJECT_ENABLE_MEETING_READ"),
        "profiles": ("full",),
    },
    "update_meeting_outcome": {
        "description_hash": "4a4f098771b626706bd71a78aff4406b7e5596dec744fff5670a88b9ccc551a8",
        "input_schema": {
            "properties": {
                "outcome_id": {"title": "Outcome Id", "type": "integer"},
                "kind": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Kind"},
                "notes": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Notes"},
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "expect_display_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Display id of the work package you mean, e.g. "PROJ-51"; see the server instructions.',
                    "title": "Expect Display Id",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["outcome_id"],
            "title": "update_meeting_outcomeArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_WRITE", "OPENPROJECT_ENABLE_MEETING_READ"),
        "profiles": ("full",),
    },
    "update_meeting_section": {
        "description_hash": "0015b15e6365174154be2b3bc38de1722d09c86b00637225e9075f7c48d7f004",
        "input_schema": {
            "properties": {
                "section_id": {
                    "description": "Meeting section id, from list_meeting_sections.",
                    "title": "Section Id",
                    "type": "integer",
                },
                "title": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "New section title; it cannot be emptied.",
                    "title": "Title",
                },
                "position": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "New place among the meeting's sections, 1 = first; the others shift.",
                    "title": "Position",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["section_id"],
            "title": "update_meeting_sectionArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_WRITE", "OPENPROJECT_ENABLE_MEETING_READ"),
        "profiles": ("full",),
    },
    "update_membership": {
        "description_hash": "52f6502447b1b9d5247753df020252e8535bc78a7d6d194ca5aba34bd2aa1c42",
        "input_schema": {
            "properties": {
                "membership_id": {
                    "description": "Membership id, from list_project_memberships.",
                    "title": "Membership Id",
                    "type": "integer",
                },
                "roles": {
                    "description": "Replaces all current roles; role ids or exact role names (case-insensitive), from list_roles.",
                    "items": {"anyOf": [{"type": "integer"}, {"type": "string"}]},
                    "title": "Roles",
                    "type": "array",
                },
                "notification_message": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": (
                        "Markdown text for OpenProject's membership notification; sent with this change only, so a blank text is the same as none."
                    ),
                    "title": "Notification Message",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["membership_id", "roles"],
            "title": "update_membershipArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
        "classification": "write",
        "scope": "membership",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEMBERSHIP_WRITE", "OPENPROJECT_ENABLE_MEMBERSHIP_READ"),
        "profiles": ("full",),
    },
    "update_my_preferences": {
        "description_hash": "937be2b4559088af4c75b40ed27d1ac35b55cec665acad82dfbdd732ac7ba522",
        "input_schema": {
            "properties": {
                "time_zone": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Time zone name, e.g. "Europe/Berlin".',
                    "title": "Time Zone",
                },
                "comment_sort_descending": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                    "description": "true shows comments newest first.",
                    "title": "Comment Sort Descending",
                },
                "warn_on_leaving_unsaved": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                    "description": "true warns before leaving a page with unsaved changes.",
                    "title": "Warn On Leaving Unsaved",
                },
                "auto_hide_popups": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                    "description": "true makes popups close automatically.",
                    "title": "Auto Hide Popups",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "title": "update_my_preferencesArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "personal",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PERSONAL_READ", "OPENPROJECT_ENABLE_PERSONAL_WRITE"),
        "profiles": ("full",),
    },
    "update_news": {
        "description_hash": "4bcb7ab35d1191724de03856ef46b38369a5bb586029162a70898df666a91f67",
        "input_schema": {
            "$defs": {
                "TextReplace": {
                    "additionalProperties": False,
                    "properties": {
                        "old": {"title": "Old", "type": "string"},
                        "new": {"title": "New", "type": "string"},
                    },
                    "required": ["old", "new"],
                    "title": "TextReplace",
                    "type": "object",
                }
            },
            "properties": {
                "news_id": {
                    "description": "Numeric news id, as returned by list_news.",
                    "title": "News Id",
                    "type": "integer",
                },
                "title": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "At most 255 characters.",
                    "title": "Title",
                },
                "summary": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Short plain text, at most 255 characters; "" clears it.',
                    "title": "Summary",
                },
                "description": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Full text in Markdown; "" clears it.',
                    "title": "Description",
                },
                "description_append": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Paragraph added after the stored text.",
                    "title": "Description Append",
                },
                "description_replace": {
                    "anyOf": [{"$ref": "#/$defs/TextReplace"}, {"type": "null"}],
                    "default": None,
                    "description": "Replaces the one passage old names with new (may be empty).",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. "
                    "true: applies it; get the user's "
                    "approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["news_id"],
            "title": "update_newsArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_WRITE", "OPENPROJECT_ENABLE_PROJECT_READ"),
        "profiles": ("full",),
    },
    "update_project": {
        "description_hash": "ee98e34e0036103f90453c391c89ed05abda6ef3d3a05a7a60060ae99e0c020f",
        "input_schema": {
            "$defs": {
                "TextReplace": {
                    "additionalProperties": False,
                    "properties": {
                        "old": {"title": "Old", "type": "string"},
                        "new": {"title": "New", "type": "string"},
                    },
                    "required": ["old", "new"],
                    "title": "TextReplace",
                    "type": "object",
                }
            },
            "properties": {
                "project": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": "Project identifier, id, or name; a "
                    "unique part of a name or identifier "
                    "also matches.",
                    "title": "Project",
                },
                "name": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Display name, at most 255 characters.",
                    "title": "Name",
                },
                "identifier": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'URL identifier such as "my-proj": letters, digits, ".", "_" and "-".',
                    "title": "Identifier",
                },
                "description": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Markdown text; "" clears it.',
                    "title": "Description",
                },
                "description_append": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Paragraph added after the stored text.",
                    "title": "Description Append",
                },
                "description_replace": {
                    "anyOf": [{"$ref": "#/$defs/TextReplace"}, {"type": "null"}],
                    "default": None,
                    "description": "Replaces the one passage old names with new (may be empty).",
                },
                "public": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                    "description": "Whether the project is public.",
                    "title": "Public",
                },
                "active": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                    "description": "false means archived.",
                    "title": "Active",
                },
                "status": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Status title, any case, as listed in "
                    "get_project_admin_context's "
                    "available_statuses.",
                    "title": "Status",
                },
                "status_explanation": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Markdown text explaining the status; "" clears it.',
                    "title": "Status Explanation",
                },
                "status_explanation_append": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Paragraph added after the stored text.",
                    "title": "Status Explanation Append",
                },
                "status_explanation_replace": {
                    "anyOf": [{"$ref": "#/$defs/TextReplace"}, {"type": "null"}],
                    "default": None,
                    "description": "Replaces the one passage old names with new (may be empty).",
                },
                "parent": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Parent project identifier, id, or name; 'none' makes the project top-level.",
                    "title": "Parent",
                },
                "custom_fields": {
                    "anyOf": [{"additionalProperties": True, "type": "object"}, {"type": "null"}],
                    "default": None,
                    "description": "Custom field values by "
                    "customField<N> or "
                    "customComment<N> key or field "
                    "name, at most 50; a key that "
                    "names no custom field is "
                    "refused. Text, number or boolean"
                    " as is; list, user and version "
                    "fields take an option id or "
                    "title (a list for several "
                    "values); null clears.",
                    "title": "Custom Fields",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. "
                    "true: applies it; get the user's "
                    "approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["project"],
            "title": "update_projectArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
        "classification": "write",
        "scope": "project",
        "capability_env_vars": ("OPENPROJECT_ENABLE_PROJECT_WRITE", "OPENPROJECT_ENABLE_PROJECT_READ"),
        "profiles": ("full",),
    },
    "update_recurring_meeting": {
        "description_hash": "b0dc25684d91522c9b168ee7d9c037abaafd08314f27fd148067cebfcecfaada",
        "input_schema": {
            "properties": {
                "recurring_meeting_id": {
                    "description": "Recurring meeting series id, from list_recurring_meetings.",
                    "title": "Recurring Meeting Id",
                    "type": "integer",
                },
                "title": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Title"},
                "frequency": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Frequency"},
                "start_time": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Start Time"},
                "interval": {"anyOf": [{"type": "integer"}, {"type": "null"}], "default": None, "title": "Interval"},
                "end_after": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "End After"},
                "end_date": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "End Date"},
                "iterations": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "title": "Iterations",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies "
                    "it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["recurring_meeting_id"],
            "title": "update_recurring_meetingArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
        "classification": "write",
        "scope": "meeting",
        "capability_env_vars": ("OPENPROJECT_ENABLE_MEETING_WRITE", "OPENPROJECT_ENABLE_MEETING_READ"),
        "profiles": ("full",),
    },
    "update_relation": {
        "description_hash": "34b51435d362a5b1b127b0dce543fbcf9e90843a0076549c87f97c015114f126",
        "input_schema": {
            "properties": {
                "relation_id": {"title": "Relation Id", "type": "integer"},
                "relation_type": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Relation Type",
                },
                "description": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Description",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["relation_id"],
            "title": "update_relationArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full",),
    },
    "update_reminder": {
        "description_hash": "e730e03aab1eae4c0900d98e72537b00a784d78ba377cb4872db650427c375b5",
        "input_schema": {
            "properties": {
                "reminder_id": {
                    "description": "Reminder id, from list_reminders.",
                    "title": "Reminder Id",
                    "type": "integer",
                },
                "remind_at": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "New ISO 8601 date-time with offset, e.g. 2026-12-01T09:00:00Z.",
                    "title": "Remind At",
                },
                "note": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'New note, at most 2000 characters; "" clears it.',
                    "title": "Note",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["reminder_id"],
            "title": "update_reminderArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full",),
    },
    "update_storage": {
        "description_hash": "ecef8c4921dd054f7f8494f037772cf3bb281925c951b309beb8af151d05aa65",
        "input_schema": {
            "properties": {
                "storage_id": {
                    "description": "Storage id, from list_storages.",
                    "title": "Storage Id",
                    "type": "integer",
                },
                "name": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "New display name; omit to keep it.",
                    "title": "Name",
                },
                "host": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "New host URL; on Nextcloud, confirm=true re-runs OpenProject's live reachability/setup probe.",
                    "title": "Host",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["storage_id"],
            "title": "update_storageArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "admin",
        "capability_env_vars": ("OPENPROJECT_ENABLE_ADMIN_WRITE", "OPENPROJECT_ENABLE_ADMIN_READ"),
        "profiles": ("full",),
    },
    "update_time_entry": {
        "description_hash": "48bb6e8a752be006405cb9c9dd6a0ed560d8dda241d1d2517be3f957286080a0",
        "input_schema": {
            "properties": {
                "time_entry_id": {"title": "Time Entry Id", "type": "integer"},
                "user": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "User",
                },
                "activity": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Activity",
                },
                "hours": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Hours"},
                "spent_on": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Spent On"},
                "start_time": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Start Time"},
                "comment": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Comment"},
                "ongoing": {"anyOf": [{"type": "boolean"}, {"type": "null"}], "default": None, "title": "Ongoing"},
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. "
                    "true: applies it; get the user's "
                    "approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["time_entry_id"],
            "title": "update_time_entryArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full",),
    },
    "update_time_entry_until": {
        "description_hash": "f47d9a4551025f9304c63dc8947138a871009c83b2352b0d3f8ae3330a58f446",
        "input_schema": {
            "properties": {
                "time_entry_id": {"title": "Time Entry Id", "type": "integer"},
                "start_time": {"title": "Start Time", "type": "string"},
                "end_time": {"title": "End Time", "type": "string"},
                "user": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "User",
                },
                "activity": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Activity",
                },
                "spent_on": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Spent On"},
                "comment": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Comment"},
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["time_entry_id", "start_time", "end_time"],
            "title": "update_time_entry_untilArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full",),
    },
    "update_user": {
        "description_hash": "57b25d6b138f7011e781b475d2265ca283b90a9edf39081e967b8b8c57839b0d",
        "input_schema": {
            "properties": {
                "user_id": {"description": "User id, from list_users.", "title": "User Id", "type": "integer"},
                "login": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Login name used to sign in.",
                    "title": "Login",
                },
                "email": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Email address.",
                    "title": "Email",
                },
                "firstname": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Given name.",
                    "title": "Firstname",
                },
                "lastname": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Family name.",
                    "title": "Lastname",
                },
                "admin": {
                    "anyOf": [{"type": "boolean"}, {"type": "null"}],
                    "default": None,
                    "description": "true grants, false revokes administrator rights.",
                    "title": "Admin",
                },
                "language": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Language code such as "en".',
                    "title": "Language",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["user_id"],
            "title": "update_userArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "admin",
        "capability_env_vars": ("OPENPROJECT_ENABLE_ADMIN_WRITE", "OPENPROJECT_ENABLE_ADMIN_READ"),
        "profiles": ("full",),
    },
    "update_user_non_working_time": {
        "description_hash": "84eeb5ab5b7e9a007de6f56ffbb13c5f23695328f263840f059dc8778285f6c0",
        "input_schema": {
            "properties": {
                "user_ref": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": '"me", a numeric user id, or a login (refused while user `login` is hidden).',
                    "title": "User Ref",
                },
                "non_working_time_id": {"title": "Non Working Time Id", "type": "integer"},
                "start_date": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Start Date"},
                "end_date": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "End Date"},
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["user_ref", "non_working_time_id"],
            "title": "update_user_non_working_timeArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "user_schedule",
        "capability_env_vars": ("OPENPROJECT_ENABLE_USER_SCHEDULE_WRITE", "OPENPROJECT_ENABLE_USER_SCHEDULE_READ"),
        "profiles": ("full",),
    },
    "update_user_working_hours": {
        "description_hash": "2150f7a6651778e400f453f3d6b73c7aba60de2be4e6246b89e001581eaf34fa",
        "input_schema": {
            "properties": {
                "user_ref": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": '"me", a numeric user id, or a login (refused while user `login` is hidden).',
                    "title": "User Ref",
                },
                "working_hours_id": {
                    "description": "Schedule entry id, from list_user_working_hours.",
                    "title": "Working Hours Id",
                    "type": "integer",
                },
                "valid_from": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "New start date (YYYY-MM-DD) of this entry; unique per user.",
                    "title": "Valid From",
                },
                "monday_hours": {
                    "anyOf": [{"type": "number"}, {"type": "null"}],
                    "default": None,
                    "description": "Hours that day, 0 to 24; at least one day must be above 0.",
                    "title": "Monday Hours",
                },
                "tuesday_hours": {
                    "anyOf": [{"type": "number"}, {"type": "null"}],
                    "default": None,
                    "description": "Hours that day, 0 to 24; at least one day must be above 0.",
                    "title": "Tuesday Hours",
                },
                "wednesday_hours": {
                    "anyOf": [{"type": "number"}, {"type": "null"}],
                    "default": None,
                    "description": "Hours that day, 0 to 24; at least one day must be above 0.",
                    "title": "Wednesday Hours",
                },
                "thursday_hours": {
                    "anyOf": [{"type": "number"}, {"type": "null"}],
                    "default": None,
                    "description": "Hours that day, 0 to 24; at least one day must be above 0.",
                    "title": "Thursday Hours",
                },
                "friday_hours": {
                    "anyOf": [{"type": "number"}, {"type": "null"}],
                    "default": None,
                    "description": "Hours that day, 0 to 24; at least one day must be above 0.",
                    "title": "Friday Hours",
                },
                "saturday_hours": {
                    "anyOf": [{"type": "number"}, {"type": "null"}],
                    "default": None,
                    "description": "Hours that day, 0 to 24; at least one day must be above 0.",
                    "title": "Saturday Hours",
                },
                "sunday_hours": {
                    "anyOf": [{"type": "number"}, {"type": "null"}],
                    "default": None,
                    "description": "Hours that day, 0 to 24; at least one day must be above 0.",
                    "title": "Sunday Hours",
                },
                "availability_factor": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "description": "Percentage of the working time dedicated to project work: pass a whole number 0 to 100.",
                    "title": "Availability Factor",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["user_ref", "working_hours_id"],
            "title": "update_user_working_hoursArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "user_schedule",
        "capability_env_vars": ("OPENPROJECT_ENABLE_USER_SCHEDULE_WRITE", "OPENPROJECT_ENABLE_USER_SCHEDULE_READ"),
        "profiles": ("full",),
    },
    "update_version": {
        "description_hash": "3b55282fc5166e976b7205ef178367c0a5aeeb1a794b2c22d324ef07b5b114dc",
        "input_schema": {
            "$defs": {
                "TextReplace": {
                    "additionalProperties": False,
                    "properties": {
                        "old": {"title": "Old", "type": "string"},
                        "new": {"title": "New", "type": "string"},
                    },
                    "required": ["old", "new"],
                    "title": "TextReplace",
                    "type": "object",
                }
            },
            "properties": {
                "version_id": {
                    "description": "Numeric version id, as returned by list_versions.",
                    "title": "Version Id",
                    "type": "integer",
                },
                "name": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Display name, at most 60 characters.",
                    "title": "Name",
                },
                "description": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Plain text, not Markdown; "" clears it.',
                    "title": "Description",
                },
                "description_append": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Paragraph added after the stored text.",
                    "title": "Description Append",
                },
                "description_replace": {
                    "anyOf": [{"$ref": "#/$defs/TextReplace"}, {"type": "null"}],
                    "default": None,
                    "description": "Replaces the one passage old names with new (may be empty).",
                },
                "start_date": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "ISO 8601 date (YYYY-MM-DD).",
                    "title": "Start Date",
                },
                "end_date": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "ISO 8601 date (YYYY-MM-DD).",
                    "title": "End Date",
                },
                "status": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'One of "open", "locked", "closed".',
                    "title": "Status",
                },
                "sharing": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'One of "none", "descendants", "hierarchy", "tree".',
                    "title": "Sharing",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["version_id"],
            "title": "update_versionArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "version",
        "capability_env_vars": ("OPENPROJECT_ENABLE_VERSION_WRITE", "OPENPROJECT_ENABLE_VERSION_READ"),
        "profiles": ("full",),
    },
    "update_work_package": {
        "description_hash": "f7663f8e81dae1c0bfa273bfe0462e3959885877b4e75e62ed559cf81e8a2761",
        "input_schema": {
            "$defs": {
                "TextReplace": {
                    "additionalProperties": False,
                    "properties": {
                        "old": {"title": "Old", "type": "string"},
                        "new": {"title": "New", "type": "string"},
                    },
                    "required": ["old", "new"],
                    "title": "TextReplace",
                    "type": "object",
                }
            },
            "properties": {
                "work_package_id": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}],
                    "description": 'Work package id (e.g. 952) or display id (e.g. "PROJ-51"), not the bare number 51.',
                    "title": "Work Package Id",
                },
                "subject": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Subject"},
                "description": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Description",
                },
                "description_append": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Paragraph added after the stored text.",
                    "title": "Description Append",
                },
                "description_replace": {
                    "anyOf": [{"$ref": "#/$defs/TextReplace"}, {"type": "null"}],
                    "default": None,
                    "description": "Replaces the one passage old names with new (may be empty).",
                },
                "type": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Type",
                },
                "version": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Version",
                },
                "target_versions": {
                    "anyOf": [
                        {"items": {"anyOf": [{"type": "integer"}, {"type": "string"}]}, "type": "array"},
                        {"type": "null"},
                    ],
                    "default": None,
                    "title": "Target Versions",
                },
                "observed_in_versions": {
                    "anyOf": [
                        {"items": {"anyOf": [{"type": "integer"}, {"type": "string"}]}, "type": "array"},
                        {"type": "null"},
                    ],
                    "default": None,
                    "title": "Observed In Versions",
                },
                "sprint": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Sprint",
                },
                "project_phase": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Project Phase",
                },
                "status": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Status",
                },
                "assignee": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Assignee",
                },
                "responsible": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Responsible",
                },
                "priority": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Priority",
                },
                "category": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Category",
                },
                "custom_fields": {
                    "anyOf": [{"additionalProperties": True, "type": "object"}, {"type": "null"}],
                    "default": None,
                    "description": "Custom field values by "
                    "customField<N> or "
                    "customComment<N> key or field "
                    "name, at most 50; a key that "
                    "names no custom field is "
                    "refused. Text, number or boolean"
                    " as is; list, user and version "
                    "fields take an option id or "
                    "title (a list for several "
                    "values); null clears.",
                    "title": "Custom Fields",
                },
                "parent": {
                    "anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Parent work package: id (e.g. 952) or "
                    'display id (e.g. "PROJ-51"), not the '
                    "bare number 51.",
                    "title": "Parent",
                },
                "start_date": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Start Date"},
                "due_date": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Due Date"},
                "estimated_time": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Estimated Time",
                },
                "remaining_time": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Remaining Time",
                },
                "duration": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Duration"},
                "percentage_done": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "title": "Percentage Done",
                },
                "expect_display_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Display id of the work "
                    "package you mean, e.g. "
                    '"PROJ-51"; see the server '
                    "instructions.",
                    "title": "Expect Display Id",
                },
                "expect_parent_display_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": 'Display id of the parent you mean, e.g. "PROJ-51"; see the server instructions.',
                    "title": "Expect Parent Display Id",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. "
                    "true: applies it; get the user's "
                    "approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["work_package_id"],
            "title": "update_work_packageArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True},
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full", "core"),
    },
    "update_work_package_comment": {
        "description_hash": "34eb80418d6bb04a80c6acbaf77d6221a1c2396a15f2f98e34cb038f0ea34fba",
        "input_schema": {
            "$defs": {
                "TextReplace": {
                    "additionalProperties": False,
                    "properties": {
                        "old": {"title": "Old", "type": "string"},
                        "new": {"title": "New", "type": "string"},
                    },
                    "required": ["old", "new"],
                    "title": "TextReplace",
                    "type": "object",
                }
            },
            "properties": {
                "activity_id": {
                    "description": "The comment's activity id, from list_work_package_activities or add_work_package_comment's result.",
                    "title": "Activity Id",
                    "type": "integer",
                },
                "comment": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "The new comment text in Markdown; replaces the whole text. Must not be blank. Leave off the user-content tags a read adds.",
                    "title": "Comment",
                },
                "comment_append": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "description": "Paragraph added after the stored text.",
                    "title": "Comment Append",
                },
                "comment_replace": {
                    "anyOf": [{"$ref": "#/$defs/TextReplace"}, {"type": "null"}],
                    "default": None,
                    "description": "Replaces the one passage old names with new (may be empty).",
                },
                "confirm": {
                    "default": False,
                    "description": "false: preview only, nothing changes. true: applies it; get the user's approval of the preview first.",
                    "title": "Confirm",
                    "type": "boolean",
                },
            },
            "required": ["activity_id"],
            "title": "update_work_package_commentArguments",
            "type": "object",
            "additionalProperties": False,
        },
        "output_schema": None,
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
        "classification": "write",
        "scope": "work_package",
        "capability_env_vars": ("OPENPROJECT_ENABLE_WORK_PACKAGE_WRITE", "OPENPROJECT_ENABLE_WORK_PACKAGE_READ"),
        "profiles": ("full",),
    },
}


def test_live_tool_count_matches_the_fixture(live_catalog: dict[str, Any]) -> None:
    assert len(live_catalog) == len(TOOL_CONTRACT_SNAPSHOT), (
        f"live tool count {len(live_catalog)} != fixture tool count {len(TOOL_CONTRACT_SNAPSHOT)} "
        "-- run the regeneration steps in this module's own docstring"
    )


def test_every_registered_tool_is_captured_in_the_fixture(live_catalog: dict[str, Any]) -> None:
    found = set(live_catalog)
    expected = set(TOOL_CONTRACT_SNAPSHOT)
    assert found == expected, (
        f"Registered tools changed since the fixture was captured: added={found - expected} removed={expected - found}"
    )


_CLASSIFICATION = _classify()


def _profiles_of(name: str) -> tuple[str, ...]:
    return tuple(
        profile
        for profile in TOOL_PROFILES
        if tools.TOOLS_BY_PROFILE[profile] is None or name in tools.TOOLS_BY_PROFILE[profile]
    )


@pytest.mark.parametrize("name", sorted(TOOL_CONTRACT_SNAPSHOT))
def test_tool_contract_unchanged(name: str, live_catalog: dict[str, Any]) -> None:
    tool = live_catalog[name]
    expected = TOOL_CONTRACT_SNAPSHOT[name]

    assert without_generated_titles(tool.input_schema) == without_generated_titles(expected["input_schema"]), (
        f"{name}: inputSchema changed"
    )
    assert tool.output_schema == expected["output_schema"], f"{name}: output schema changed"
    annotations = tool.annotations.model_dump(by_alias=True, exclude_none=True) if tool.annotations else None
    assert annotations == expected["annotations"], f"{name}: annotations changed"

    live_hash = hashlib.sha256((tool.description or "").encode()).hexdigest()
    assert live_hash == expected["description_hash"], (
        f"{name}: description changed -- current text:\n{tool.description!r}"
    )

    actual_classification, actual_scope, actual_env_vars = _CLASSIFICATION[name]
    assert actual_classification == expected["classification"], f"{name}: read/write classification changed"
    assert actual_scope == expected["scope"], f"{name}: scope changed"
    assert actual_env_vars == expected["capability_env_vars"], f"{name}: required capability changed"
    assert _profiles_of(name) == expected["profiles"], f"{name}: profile membership changed"
