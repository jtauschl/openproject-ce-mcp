"""A hidden project field cannot be used to query either.

The field is left out of every result and refused in every write. A filter or an ordering by it would
still show its values, one query at a time, so each of them is refused too. Pure, no I/O.
"""

from __future__ import annotations

from collections.abc import Iterable

from ...config import Settings
from ...project_columns import (
    COLUMN_RESULT_FIELDS,
    FILTER_RESULT_FIELDS,
    OTHER_ENTITY_OWNERS_OF_COLUMN,
    owner_key,
)
from . import hidden_fields


def ensure_query_allowed(*, settings: Settings, filters: Iterable[str], sort_fields: Iterable[str]) -> None:
    """Raises when a requested filter parameter or sort column is a hidden field."""
    for name in filters:
        owners = tuple(("project", field) for field in FILTER_RESULT_FIELDS.get(name, ()))
        _refuse_hidden(owners, "filter", name, settings=settings)
    for name in sort_fields:
        key = owner_key(name)
        owners = tuple(("project", field) for field in COLUMN_RESULT_FIELDS.get(key, ()))
        _refuse_hidden(owners + OTHER_ENTITY_OWNERS_OF_COLUMN.get(key, ()), "sort", name, settings=settings)
        hidden_fields.ensure_custom_field_column_usable(name, "sort", entity="project", settings=settings)


def _refuse_hidden(owners: Iterable[tuple[str, str]], use: str, name: str, *, settings: Settings) -> None:
    hidden = hidden_fields.first_hidden_owner(owners, settings=settings)
    if hidden is not None:
        raise hidden_fields.query_refusal(hidden, use, name)
