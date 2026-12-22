"""The stored queries of a grid form echo, judged like the filters of a board.

A widget that holds a query stores its filters in two shapes: the frontend's `queryProps.filters`, a JSON string, and
the backend's `filters`, an array (the options of a board widget and of the grid). Both are lists of one-key objects
`{"<name>": {"operator": ..., "values": [...]}}`. The name is any spelling the server stores for a filter
(`assigned_to` up to 17.3, `assignee` from 17.4, `version_id` for a version board), so it is mapped to the API name the
policy judges by. A value that is not a link names no collection: of an id-valued key it is unidentified (withheld
while any setting is active), of a scalar-valued key it is plain text.

Functions only, in an underscore-prefixed module: every public class under app/services/ must be named
`*Service`/`*Resolver`.
"""

from __future__ import annotations

import json
import math
from typing import Any

from ...config import Settings
from ..policies import hidden_fields
from ..policies.stored_filter_names import API_NAME_OF_SPELLING, ID_VALUED_KEYS, ME_VALUED_KEYS
from ..policies.stored_query_policy import (
    CUSTOM_FIELD_FILTER_KEY,
    filter_value_refusal,
    filter_values_withheld,
    is_custom_field_filter,
)
from ..stored_query import LinkValue, StoredValue, UnidentifiedValue

# `me` stands for the user the query runs for: a nameless value of the users collection.
_CALLER = LinkValue("/api/v3/users/me")
_UNREADABLE: Any = object()


class _DuplicateMember(ValueError):
    pass


def _members_once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    names = [name for name, _ in pairs]
    if len(set(names)) != len(names):
        raise _DuplicateMember(names)
    return dict(pairs)


def _readable_value(value: Any) -> bool:
    return isinstance(value, (str, bool, int)) or (isinstance(value, float) and math.isfinite(value))


def _readable_body(body: Any) -> bool:
    if (
        not isinstance(body, dict)
        or not isinstance(body.get("operator"), str)
        or not set(body) <= {"operator", "values"}
    ):
        return False
    values = body.get("values", [])
    return isinstance(values, list) and all(_readable_value(value) for value in values)


def _read_entries(filters: Any) -> list[dict[str, Any]] | None:
    """The entries of a `filters` member in either shape, or None when any part of it is not what the server writes:
    nothing is shown that was not read."""
    if isinstance(filters, str):
        try:
            filters = json.loads(filters, object_pairs_hook=_members_once)
        except (ValueError, RecursionError):
            return None
    if not isinstance(filters, list):
        return None
    for item in filters:
        if not isinstance(item, dict) or len(item) != 1 or not _readable_body(next(iter(item.values()))):
            return None
    return filters


def _stored_values(key: str, values: list[Any]) -> tuple[StoredValue, ...]:
    model_key = CUSTOM_FIELD_FILTER_KEY if is_custom_field_filter(key) else key
    if model_key not in ID_VALUED_KEYS:
        return tuple(str(value) for value in values)
    accepts_me = model_key in ME_VALUED_KEYS
    return tuple(
        _CALLER if accepts_me and isinstance(value, str) and value == "me" else UnidentifiedValue(str(value))
        for value in values
    )


def _values_withheld(name: str, body: dict[str, Any], *, settings: Settings) -> bool:
    key = API_NAME_OF_SPELLING.get(name, name)
    values = _stored_values(key, body.get("values", []))
    return filter_values_withheld(key, settings=settings) or (
        filter_value_refusal(key, values, settings=settings) is not None
    )


def _shown_entry(entry: dict[str, Any], *, settings: Settings) -> dict[str, Any]:
    ((name, body),) = entry.items()
    if "values" not in body or not _values_withheld(name, body, settings=settings):
        return entry
    return {name: {member: value for member, value in body.items() if member != "values"}}


def _utf8_text(text: str) -> bool:
    try:
        text.encode()
    except UnicodeEncodeError:
        return False
    return True


def _shown_filters(filters: Any, *, settings: Settings) -> Any:
    if filters is None:
        return filters
    entries = _read_entries(filters)
    if entries is None:
        return _UNREADABLE
    shown = [_shown_entry(entry, settings=settings) for entry in entries]
    if all(new is old for new, old in zip(shown, entries, strict=True)):
        return filters
    if not isinstance(filters, str):
        return shown
    text = json.dumps(shown, separators=(",", ":"), ensure_ascii=False)
    # An escaped lone surrogate in the stored text becomes a raw one here, which the result serializer cannot encode.
    return text if _utf8_text(text) else _UNREADABLE


def _with_member(container: dict[str, Any], name: str, shown: Any) -> dict[str, Any]:
    if shown is container[name]:
        return container
    if shown is _UNREADABLE:
        return {member: value for member, value in container.items() if member != name}
    return {**container, name: shown}


def _with_shown_filters(container: dict[str, Any], *, settings: Settings) -> dict[str, Any]:
    if "filters" not in container:
        return container
    return _with_member(container, "filters", _shown_filters(container["filters"], settings=settings))


def _shown_query_props(props: Any, *, settings: Settings) -> Any:
    if props is None:
        return props
    return _with_shown_filters(props, settings=settings) if isinstance(props, dict) else _UNREADABLE


def _shown_options(options: Any, *, settings: Settings) -> Any:
    if options is None:
        return options
    if not isinstance(options, dict):
        return _UNREADABLE
    shown = _with_shown_filters(options, settings=settings)
    if "queryProps" not in shown:
        return shown
    return _with_member(shown, "queryProps", _shown_query_props(shown["queryProps"], settings=settings))


def _shown_widget(widget: Any, *, settings: Settings) -> Any:
    if not isinstance(widget, dict):
        return _UNREADABLE
    if "options" not in widget:
        return widget
    return _with_member(widget, "options", _shown_options(widget["options"], settings=settings))


def _shown_widgets(widgets: Any, *, settings: Settings) -> Any:
    if widgets is None:
        return widgets
    if not isinstance(widgets, list):
        return _UNREADABLE
    shown = [_shown_widget(widget, settings=settings) for widget in widgets]
    if all(new is old for new, old in zip(shown, widgets, strict=True)):
        return widgets
    return [widget for widget in shown if widget is not _UNREADABLE]


def without_hidden_widget_queries(payload: dict[str, Any], *, settings: Settings) -> dict[str, Any]:
    """The echo of a grid with the values of every stored widget filter left out whose owner is hidden, whose value
    names a hidden entity or names nothing known, while any hide setting is active; key and operator stay. A member
    that is not read in full (a `filters` member, or an `options`, `queryProps` or `widgets` member of another shape
    than the server writes) is left out whole. With nothing hidden the payload comes back untouched."""
    if not hidden_fields.any_hide_active(settings):
        return payload
    shown = payload
    for name, reader in (("options", _shown_options), ("widgets", _shown_widgets)):
        if name in shown:
            shown = _with_member(shown, name, reader(shown[name], settings=settings))
    return shown
