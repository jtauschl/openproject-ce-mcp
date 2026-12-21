"""Characterization test: freezes the 1 Query Execution MCP tool schemas.

Proves that where these tool functions live (tools.py vs. their own per-domain
file) has zero effect on what an MCP client actually sees -- parameter names/
order/types, descriptions, required fields, and whether the tool carries an
output_schema (no tool carries one, see test_compact_result_seam.py). A future relocation of any of these functions to
a different module must leave this file completely unmodified; a diff to it
would mean the move changed the public tool contract, not just its location.
"""

from __future__ import annotations

from _schema_titles import without_generated_titles
from pydantic import SecretStr

from openproject_ce_mcp.config import Settings
from openproject_ce_mcp.server import create_app


def _make_settings(**overrides) -> Settings:
    defaults = {
        "base_url": "https://op.example.com",
        "api_token": SecretStr("token"),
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


def test_execute_query_schema() -> None:
    tool = _tools(create_app(_make_settings()))["execute_query"]
    assert (
        tool.description
        == "Execute a saved OpenProject query by id and return its resolved work packages.\n\nquery_id: the query's own numeric id; obtain it from get_view/list_views's\nquery_id field, or from list_boards/get_board (a board's id IS its\nunderlying query id, since OpenProject Boards are Query resources).\n\nRuns the query server-side (OpenProject resolves its stored filters/sort/\ngroup_by and returns real work packages, not just the query's\ndefinition); no client-side filter translation happens here. Results are\nstill filtered against this MCP's own OPENPROJECT_READ_PROJECTS allowlist\nbefore being returned, since the query itself executes with the API\ntoken's full server-side permissions. A query whose stored filter, sort or\ngroup-by uses a hidden field is refused, naming the part, and returns no row. A filter whose values cannot be\nread (a deleted user, a malformed `values` list) is refused while any field is hidden.\n"
    )
    assert tool.output_schema is None
    assert without_generated_titles(tool.parameters) == without_generated_titles(
        {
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
        }
    )
    # Dict equality above doesn't check key order -- assert it separately.
    assert list(tool.parameters["properties"]) == ["query_id", "offset", "limit"]
