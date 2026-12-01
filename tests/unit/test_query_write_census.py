"""Every adapter call that writes a saved query is a board call or a star toggle, and the board service judges what
a board call writes.

A saved query stores a selection (filters, sort, group-by) that the server applies when it runs. `execute_query` refuses
the run of a stored selection that uses a hidden field; a write path that stores one without the same check reopens it.
The census lists the transport writes whose path is `queries...`, so a new write path to the resource fails here until it
is classified, and the second half pins that the board create and update run the policy between the form and the
commit. Stated boundary: the census reads the adapters (`app/adapters/*.py`) and the calls made on `self._transport`;
a path counts as a query write when a literal part of it holds a `queries` segment, and a write whose path starts with
a computed part is listed with the reason it is no query write, so a new computed path fails too. A write that goes
through another receiver, a helper or a module outside `app/adapters` is outside the census, as is a path whose
literal start is followed by a computed segment that evaluates to `queries`.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import openproject_ce_mcp

APP = Path(openproject_ce_mcp.__file__).parent / "app"
WRITE_METHODS = {"post_json", "post_text", "post_multipart", "patch_json", "delete", "delete_json", "request_raw"}

# (module, transport method, path expression) of every board write to the `queries` resource.
QUERY_WRITES = {
    ("httpx_board_api.py", "post_json", "'queries/form'"),
    ("httpx_board_api.py", "post_json", "f'queries/{board_id}/form'"),
    ("httpx_board_api.py", "post_json", "'queries'"),
    ("httpx_board_api.py", "patch_json", "f'queries/{board_id}'"),
    ("httpx_board_api.py", "delete", "f'queries/{board_id}'"),
}

# The star toggle sends an empty body: it changes who sees the query among the starred ones, never what it selects.
STAR_WRITES = {
    ("httpx_query_star_api.py", "request_raw", "f\"queries/{query_id}/{('star' if starred else 'unstar')}\""),
}

# (module, transport method, path expression) of the writes whose path is computed, with the reason it is no query path.
COMPUTED_PATH_WRITES = {
    ("httpx_attachment_api.py", "post_multipart", "f'{container_path}/attachments'"): (
        "uploads a file to a container of a fixed type: wiki page, post, meeting, comment or work package"
    ),
    ("httpx_extended_metadata_api.py", "post_text", "endpoint"): "renders text, stores nothing",
    ("httpx_notification_api.py", "request_raw", "path"): "marks notifications read, built from a notification id",
    ("httpx_user_non_working_time_api.py", "post_json", "self._path(user_ref)"): "a user's schedule path",
    (
        "httpx_user_non_working_time_api.py",
        "patch_json",
        "self._path(user_ref, str(non_working_time_id))",
    ): "a user's schedule path",
    (
        "httpx_user_non_working_time_api.py",
        "delete",
        "self._path(user_ref, str(non_working_time_id))",
    ): "a user's schedule path",
    ("httpx_user_working_hours_api.py", "post_json", "self._path(user_ref)"): "a user's schedule path",
    (
        "httpx_user_working_hours_api.py",
        "patch_json",
        "self._path(user_ref, str(working_hours_id))",
    ): "a user's schedule path",
    (
        "httpx_user_working_hours_api.py",
        "delete",
        "self._path(user_ref, str(working_hours_id))",
    ): "a user's schedule path",
}


def _literal_text(node: ast.expr) -> str | None:
    """The literal parts of a path joined, or None when the path starts with a computed part."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr) and node.values and isinstance(node.values[0], ast.Constant):
        return "".join(str(part.value) for part in node.values if isinstance(part, ast.Constant))
    return None


def _names_the_queries_resource(path: ast.expr) -> bool:
    parts = [
        str(part.value) for part in ast.walk(path) if isinstance(part, ast.Constant) and isinstance(part.value, str)
    ]
    return re.search(r"(?:^|/)queries(?:/|$)", "/".join(parts)) is not None


def _transport_writes() -> tuple[set[tuple[str, str, str]], set[tuple[str, str, str]]]:
    queries: set[tuple[str, str, str]] = set()
    computed: set[tuple[str, str, str]] = set()
    for module in sorted((APP / "adapters").glob("*.py")):
        for node in ast.walk(ast.parse(module.read_text())):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in WRITE_METHODS
                and isinstance(node.func.value, ast.Attribute)
                and node.func.value.attr == "_transport"
            ):
                continue
            path = node.args[1 if node.func.attr == "request_raw" else 0]
            entry = (module.name, node.func.attr, ast.unparse(path))
            if _names_the_queries_resource(path):
                queries.add(entry)
            elif _literal_text(path) is None:
                computed.add(entry)
    return queries, computed


def test_every_write_to_the_queries_resource_is_a_board_call_or_a_star_toggle() -> None:
    queries, _ = _transport_writes()

    assert queries == QUERY_WRITES | STAR_WRITES


def test_every_write_with_a_computed_path_is_classified() -> None:
    _, computed = _transport_writes()

    assert computed == COMPUTED_PATH_WRITES.keys()


def _calls_in_order(method: str) -> list[str]:
    tree = ast.parse((APP / "services" / "board_service.py").read_text())
    function = next(node for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef) and node.name == method)
    calls = [(node.lineno, ast.unparse(node.func)) for node in ast.walk(function) if isinstance(node, ast.Call)]
    return [name for _, name in sorted(calls)]


def test_board_create_and_update_judge_the_selection_between_the_form_and_the_commit() -> None:
    for method, form in (("create", "self._api.create_form"), ("update", "self._api.update_form")):
        calls = _calls_in_order(method)

        assert (
            calls.index(form)
            < calls.index("stored_query_policy.ensure_stored_query_allowed")
            < calls.index("_finalize_write")
        )
