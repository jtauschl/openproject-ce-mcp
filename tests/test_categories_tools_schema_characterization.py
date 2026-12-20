"""Characterization test: freezes the 2 Categories MCP tool schemas.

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


def test_list_categories_schema() -> None:
    tool = _tools(create_app(_make_settings()))["list_categories"]
    assert tool.description == "List work-package categories configured for a project."
    assert tool.output_schema is None
    assert without_generated_titles(tool.parameters) == without_generated_titles(
        {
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
        }
    )
    # Dict equality above doesn't check key order -- assert it separately.
    assert list(tool.parameters["properties"]) == ["project", "select"]


def test_get_category_schema() -> None:
    tool = _tools(create_app(_make_settings()))["get_category"]
    assert (
        tool.description
        == "Get a single category by id.\n\nproject is optional: when given, it's cross-checked against the\ncategory's real project and a mismatch raises a not-found error, rather\nthan being the sole source of authorization.\n"
    )
    assert without_generated_titles(tool.output_schema, keep_root_title=True) == without_generated_titles(
        {
            "properties": {
                "id": {
                    "title": "Id",
                    "type": "integer",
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
                "default_assignee_id": {
                    "anyOf": [
                        {
                            "type": "integer",
                        },
                        {
                            "type": "null",
                        },
                    ],
                    "default": None,
                    "title": "Default Assignee Id",
                },
                "default_assignee": {
                    "anyOf": [
                        {
                            "type": "string",
                        },
                        {
                            "type": "null",
                        },
                    ],
                    "default": None,
                    "title": "Default Assignee",
                },
            },
            "required": ["id", "name", "project_id", "project"],
            "title": "CategorySummary",
            "type": "object",
        },
        keep_root_title=True,
    )
    assert without_generated_titles(tool.parameters) == without_generated_titles(
        {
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
        }
    )
    # Dict equality above doesn't check key order -- assert it separately.
    assert list(tool.parameters["properties"]) == ["category_id", "project"]
