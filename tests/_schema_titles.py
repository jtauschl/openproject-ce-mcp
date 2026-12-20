"""Schema characterization without the `title` keywords that pydantic derives from field names.

`mcp` 2.4.0 stopped emitting two kinds of generated title: the title of the input schema root
(`<tool>Arguments`) and the title of every member schema of a `properties` map, in input and in
output schemas. The class-name titles of `$defs` entries and of output roots are still emitted, so
they stay pinned. A property that is itself called `title` is a real parameter, not a generated
keyword: the helper strips the `title` keyword out of that member's schema and keeps the member.
It cannot tell a generated member title from an explicit `Field(title=...)`, which 2.4.0 keeps;
no tool sets one, and a tool that did would need its own pin.
"""

from __future__ import annotations

from typing import Any

_SCHEMA_LISTS = ("anyOf", "oneOf", "allOf", "prefixItems")


def without_generated_titles(schema: dict[str, Any], *, keep_root_title: bool = False) -> dict[str, Any]:
    """An input schema loses its root title too; an output schema keeps the class name it carries."""
    root = schema if keep_root_title else {key: value for key, value in schema.items() if key != "title"}
    return _walk(root)


def _walk(schema: dict[str, Any]) -> dict[str, Any]:
    walked: dict[str, Any] = {}
    for key, value in schema.items():
        if key == "properties" and isinstance(value, dict):
            walked[key] = {name: _walk(_without_title(member)) for name, member in value.items()}
        elif key == "$defs" and isinstance(value, dict):
            walked[key] = {name: _walk(definition) for name, definition in value.items()}
        elif key in _SCHEMA_LISTS and isinstance(value, list):
            walked[key] = [_walk(option) if isinstance(option, dict) else option for option in value]
        elif key in ("items", "additionalProperties") and isinstance(value, dict):
            walked[key] = _walk(value)
        else:
            walked[key] = value
    return walked


def _without_title(member: Any) -> Any:
    if isinstance(member, dict):
        return {key: value for key, value in member.items() if key != "title"}
    return member
