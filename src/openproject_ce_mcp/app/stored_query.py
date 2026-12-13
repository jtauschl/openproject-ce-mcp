"""The selection and the order a saved query stores, in a module of its own so that no layer imports another to share them."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote


def link_slug(link: Any) -> str | None:
    """The last path segment of a `{"href": ...}` link, URL-unescaped (`/api/v3/queries/operators/%3D` is `=`)."""
    href = link.get("href") if isinstance(link, dict) else None
    return (unquote(href.rsplit("/", 1)[-1]) if isinstance(href, str) else "") or None


def filter_key_of(item: Any) -> str | None:
    """The API name of the key of a filter as the server renders it (`filters[]._links.filter`), in the one reading
    that the policy and the masking of an echo share."""
    links = item.get("_links") if isinstance(item, dict) else None
    return link_slug(links.get("filter")) if isinstance(links, dict) else None


@dataclass(frozen=True)
class LinkValue:
    """A linked value of a filter, by the href the server sent."""

    href: str


@dataclass(frozen=True, eq=False)
class UnidentifiedValue:
    """A linked value the server renders without an href (an object class without a path helper, such as a deleted
    user), by the title it sent. A title names no record, so the value equals nothing, not even another read of it."""

    title: str


StoredValue = str | LinkValue | UnidentifiedValue


@dataclass(frozen=True)
class StoredFilter:
    """A filter of the stored query: the API name of the filter (`assignee`, `dueDate`, `customField5`), the slug of
    its operator (`=`, `o`) and its values in the server's order: scalars as text, linked values as a `LinkValue` or,
    where the server renders no href, an `UnidentifiedValue`. The policy judges what the filter selects by, its key and
    operator; the values are carried so that two definitions are equal only when they carry the same values as the
    server renders them."""

    key: str
    operator: str
    values: tuple[StoredValue, ...] = ()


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
