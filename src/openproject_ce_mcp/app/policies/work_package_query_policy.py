"""A hidden work package field cannot be used to query either.

The field is left out of every result and refused in every write. A filter, an ordering or a
grouping by it would still show its values, one query at a time, so each of them is refused too.
Pure, no I/O.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from ...config import Settings
from ...work_package_columns import (
    COLUMN_RESULT_FIELDS,
    FILTER_RESULT_FIELDS,
    OTHER_ENTITY_OWNERS_OF_COLUMN,
    OTHER_ENTITY_OWNERS_OF_FILTER,
    PROJECT_HIERARCHY_OWNERS,
)
from . import hidden_fields
from .identity_fields import PERCENTAGE_DONE_OWNERS

Owners = tuple[tuple[str, str], ...]


def _owners(fields: Iterable[str], others: Owners) -> Owners:
    return tuple(("work_package", field) for field in fields) + others


def project_hierarchy_hidden(*, settings: Settings) -> bool:
    """True when a project field that shows where a project sits in the hierarchy is hidden: a selection that
    expands a project to its subprojects would then show the hierarchy through the rows it returns."""
    return hidden_fields.first_hidden_owner(PROJECT_HIERARCHY_OWNERS, settings=settings) is not None


def ensure_query_allowed(
    *, settings: Settings, filters: Iterable[str], sort_fields: Sequence[str], group_by: str | None
) -> None:
    """Raises when a requested filter parameter, sort column or group column is a hidden field.
    A column or parameter that stands for several result fields (`version` and `target_versions`)
    is closed when any of them is hidden, and so is one whose value another entity shows (the
    closed flag of a status, the position of a type) when that entity's setting hides it."""

    def column_owners(name: str) -> Owners:
        return _owners(COLUMN_RESULT_FIELDS.get(name, ()), OTHER_ENTITY_OWNERS_OF_COLUMN.get(name, ()))

    uses = (
        [
            ("filter", name, _owners(FILTER_RESULT_FIELDS.get(name, ()), OTHER_ENTITY_OWNERS_OF_FILTER.get(name, ())))
            for name in filters
        ]
        + [("sort", name, column_owners(name)) for name in sort_fields]
        + ([("group", group_by, column_owners(group_by))] if group_by else [])
    )
    for use, name, owners in uses:
        hidden = hidden_fields.first_hidden_owner(owners, settings=settings)
        if hidden is not None:
            raise hidden_fields.query_refusal(hidden, use, name)
    for use, column in [("sort", name) for name in sort_fields] + ([("group", group_by)] if group_by else []):
        hidden_fields.ensure_custom_field_column_usable(column, use, entity="work_package", settings=settings)


# The summable fields OpenProject aggregates, by the result fields the sum is computed from. The
# costs, story points and similar sums have no result field, so no setting can hide them.
SUM_OWNERS: dict[str, tuple[tuple[str, str], ...]] = {
    "estimatedTime": (("work_package", "estimated_time"),),
    "remainingTime": (("work_package", "remaining_time"),),
    "percentageDone": PERCENTAGE_DONE_OWNERS,
}


def sums_without_hidden_fields(sums: dict[str, Any] | None, *, settings: Settings) -> dict[str, Any] | None:
    """The aggregates (`totalSums` or a group's sums) without the ones computed from a hidden field: a sum
    shows the values of the fields it is computed from in aggregate."""
    if sums is None:
        return None

    def shown(key: str) -> bool:
        owners = SUM_OWNERS.get(key)
        if owners is not None:
            return hidden_fields.first_hidden_owner(owners, settings=settings) is None
        if key.startswith("customField"):
            return not (
                hidden_fields.field_hidden("work_package", "custom_fields", settings=settings)
                or hidden_fields.custom_field_hidden(key, key, settings=settings)
            )
        return True

    return {key: value for key, value in sums.items() if shown(key)}
