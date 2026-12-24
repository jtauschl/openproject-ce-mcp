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


def _linked_value(link: Any) -> LinkValue | UnidentifiedValue | None:
    """A linked value by its href; the server renders `href: nil` for an object class without a path helper, then the
    title (the object's name) is all there is and names no record. Neither: unknown."""
    if not isinstance(link, dict):
        return None
    if isinstance(link.get("href"), str):
        return LinkValue(link["href"])
    return UnidentifiedValue(link["title"]) if isinstance(link.get("title"), str) else None


def filter_values_of(item: Any) -> tuple[StoredValue, ...] | None:
    """What a filter of the server's rendering compares against: the scalar `values` and the linked values
    (`_links.values`). None when a member is present in a shape this reader does not know, so that two unknown values
    never read as equal; the adapter that reads a definition and the masking of an echo share this one reading."""
    item_links = item.get("_links") if isinstance(item, dict) else None
    if not isinstance(item, dict) or not isinstance(item_links, dict):
        return None
    scalars, linked = item.get("values", []), item_links.get("values", [])
    if not isinstance(scalars, list) or not isinstance(linked, list):
        return None
    linked_values = [_linked_value(link) for link in linked]
    if None in linked_values:
        return None
    return (*(str(value) for value in scalars), *(value for value in linked_values if value is not None))


def with_stored_values(target: Any, values: tuple[StoredValue, ...] | None) -> Any:
    """Attaches the stored values of the response a result was built from, as an attribute that is no dataclass field:
    no schema, serializer or comparison sees it. None means the values had a shape the reader does not know."""
    target._stored_values = values
    return target


def stored_values_of(target: Any) -> tuple[StoredValue, ...] | None:
    """The values `with_stored_values` attached, None when none were attached or they were not readable: both are
    nothing known about what the server rendered."""
    return getattr(target, "_stored_values", None)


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
