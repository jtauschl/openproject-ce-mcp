"""Characterization test: freezes the 2 Views MCP tool schemas.

Proves that where these tool functions live (tools.py vs. their own per-domain
file) has zero effect on what an MCP client actually sees -- parameter names/
order/types, descriptions, required fields, and whether the tool carries an
output_schema (trimmed tools register with structured_output=False and have
none, see test_trimming.py). A future relocation of any of these functions to
a different module must leave this file completely unmodified; a diff to it
would mean the move changed the public tool contract, not just its location.
"""

from __future__ import annotations

from _schema_titles import without_generated_titles

from openproject_ce_mcp.config import Settings
from openproject_ce_mcp.server import create_app


def _make_settings(**overrides) -> Settings:
    defaults = {
        "base_url": "https://op.example.com",
        "api_token": "token",
        "timeout": 12,
        "verify_ssl": True,
        "default_page_size": 20,
        "max_page_size": 50,
        "max_results": 100,
        "log_level": "WARNING",
        "enable_work_package_write": True,
        "enable_project_write": True,
        "enable_membership_write": True,
        "enable_version_write": True,
        "enable_board_write": True,
        "enable_admin_write": True,
        "read_projects": ("*",),
        "write_projects": ("*",),
        "enable_metadata_tools": True,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _tools(mcp) -> dict:
    return {t.name: t for t in mcp._tool_manager.list_tools()}


def test_list_views_schema() -> None:
    tool = _tools(create_app(_make_settings()))["list_views"]
    assert (
        tool.description
        == "List saved OpenProject views, optionally filtered by project, view subtype, or name search.\n\ntotal is only the count of allowed views returned on THIS page, not a full count of all matches; the search\nstops as soon as it has enough, so an exact total would need an extra full walk. Page until next_offset is null.\n"
    )
    assert tool.output_schema is None
    assert without_generated_titles(tool.parameters) == without_generated_titles(
        {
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
        }
    )
    # Dict equality above doesn't check key order -- assert it separately.
    assert list(tool.parameters["properties"]) == ["project", "type", "search", "offset", "limit", "select"]


def test_get_view_schema() -> None:
    tool = _tools(create_app(_make_settings()))["get_view"]
    assert tool.description == "Get a single OpenProject view by id."
    assert without_generated_titles(tool.output_schema, keep_root_title=True) == without_generated_titles(
        {
            "properties": {
                "id": {
                    "title": "Id",
                    "type": "integer",
                },
                "type": {
                    "anyOf": [
                        {
                            "type": "string",
                        },
                        {
                            "type": "null",
                        },
                    ],
                    "title": "Type",
                },
                "name": {
                    "title": "Name",
                    "type": "string",
                },
                "project_id": {
                    "anyOf": [
                        {
                            "type": "integer",
                        },
                        {
                            "type": "null",
                        },
                    ],
                    "title": "Project Id",
                },
                "project": {
                    "anyOf": [
                        {
                            "type": "string",
                        },
                        {
                            "type": "null",
                        },
                    ],
                    "title": "Project",
                },
                "query_id": {
                    "anyOf": [
                        {
                            "type": "integer",
                        },
                        {
                            "type": "null",
                        },
                    ],
                    "title": "Query Id",
                },
                "query": {
                    "anyOf": [
                        {
                            "type": "string",
                        },
                        {
                            "type": "null",
                        },
                    ],
                    "title": "Query",
                },
                "public": {
                    "title": "Public",
                    "type": "boolean",
                },
                "starred": {
                    "title": "Starred",
                    "type": "boolean",
                },
                "created_at": {
                    "anyOf": [
                        {
                            "type": "string",
                        },
                        {
                            "type": "null",
                        },
                    ],
                    "title": "Created At",
                },
                "updated_at": {
                    "anyOf": [
                        {
                            "type": "string",
                        },
                        {
                            "type": "null",
                        },
                    ],
                    "title": "Updated At",
                },
                "links": {
                    "items": {
                        "type": "string",
                    },
                    "title": "Links",
                    "type": "array",
                },
            },
            "required": [
                "id",
                "type",
                "name",
                "project_id",
                "project",
                "query_id",
                "query",
                "public",
                "starred",
                "created_at",
                "updated_at",
                "links",
            ],
            "title": "ViewDetail",
            "type": "object",
        },
        keep_root_title=True,
    )
    assert without_generated_titles(tool.parameters) == without_generated_titles(
        {
            "properties": {
                "view_id": {
                    "title": "View Id",
                    "type": "integer",
                },
            },
            "required": ["view_id"],
            "title": "get_viewArguments",
            "type": "object",
            "additionalProperties": False,
        }
    )
    # Dict equality above doesn't check key order -- assert it separately.
    assert list(tool.parameters["properties"]) == ["view_id"]
