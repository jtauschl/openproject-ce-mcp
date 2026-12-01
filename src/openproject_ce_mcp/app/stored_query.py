"""The selection and the order a saved query stores, in a module of its own so that no layer imports another to share them."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class StoredFilter:
    """A filter of the stored query: the API name of the filter (`assignee`, `dueDate`, `customField5`), the slug of
    its operator (`=`, `o`) and its values (scalars, and linked values by their href or, where the server renders no
    href, by their title; in the server's order). The policy judges what the filter selects by, its key and operator;
    the values are carried so that two definitions are equal only when they carry the same values as the server
    renders them."""

    key: str
    operator: str
    values: tuple[str, ...] = ()


@dataclass(frozen=True)
class StoredSort:
    column: str
    direction: str


@dataclass(frozen=True)
class StoredQuery:
    """The selection and the order the server applies when it runs the saved query."""

    filters: tuple[StoredFilter, ...]
    sort_by: tuple[StoredSort, ...]
    group_by: str | None
    include_subprojects: bool
    project_href: str | None

    @property
    def project_scoped(self) -> bool:
        return self.project_href is not None
