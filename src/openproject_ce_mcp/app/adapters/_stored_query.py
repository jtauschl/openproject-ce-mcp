"""The selection and the order a saved query stores, read from a query payload.

One reader for every response that carries a query definition: the stored query a run returns and the form echo of a
board write. Both are judged by `stored_query_policy`, so both must be read the same way.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import unquote

from ..stored_query import StoredFilter, StoredQuery, StoredSort

# OpenProject renders a project link from the workspace type of the project (`/projects` and on 17.x `/programs` or
# `/portfolios`), all in one id space.
_PROJECT_HREF = re.compile(r"/(?:projects|programs|portfolios)/[1-9][0-9]*\Z")


def _slug(link: Any) -> str | None:
    """The last path segment of a `{"href": ...}` link, URL-unescaped (`/api/v3/queries/operators/%3D` is `=`)."""
    href = link.get("href") if isinstance(link, dict) else None
    return (unquote(href.rsplit("/", 1)[-1]) if isinstance(href, str) else "") or None


def _linked_value(link: Any) -> str | None:
    """A linked value by its href; the server renders `href: nil` for an object class without a path helper, then the
    title (the object's name) stands for it. Neither: unknown."""
    if not isinstance(link, dict):
        return None
    if isinstance(link.get("href"), str):
        return str(link["href"])
    return f"title:{link['title']}" if isinstance(link.get("title"), str) else None


def _values(item: dict[str, Any], item_links: dict[str, Any]) -> tuple[str, ...] | None:
    """What the filter compares against, as the server renders it: the scalar `values` and the linked values. None when
    a member is present in a shape this reader does not know, so that two unknown values never read as equal."""
    scalars, linked = item.get("values", []), item_links.get("values", [])
    if not isinstance(scalars, list) or not isinstance(linked, list):
        return None
    linked_values = [_linked_value(link) for link in linked]
    if None in linked_values:
        return None
    return (*(str(value) for value in scalars), *(value for value in linked_values if value is not None))


def read_stored_query(payload: dict[str, Any]) -> StoredQuery | None:
    """The definition a response carries, or None when any member the policy judges is missing or has a shape this
    reader does not know: the caller then cannot tell what the server selected or ordered by."""
    links = payload.get("_links")
    raw_filters, include_subprojects = payload.get("filters"), payload.get("includeSubprojects")
    if not isinstance(links, dict) or not isinstance(raw_filters, list) or not isinstance(include_subprojects, bool):
        return None
    raw_sorts, group_link, project_link = links.get("sortBy"), links.get("groupBy"), links.get("project")
    if not isinstance(raw_sorts, list) or not isinstance(group_link, dict) or "href" not in group_link:
        return None
    if not isinstance(project_link, dict) or "href" not in project_link:
        return None
    project_href = project_link["href"]
    if project_href is not None and not (isinstance(project_href, str) and _PROJECT_HREF.search(project_href)):
        return None
    filters = []
    for item in raw_filters:
        item_links = item.get("_links") if isinstance(item, dict) else None
        if not isinstance(item, dict) or not isinstance(item_links, dict):
            return None
        key, operator, values = (
            _slug(item_links.get("filter")),
            _slug(item_links.get("operator")),
            _values(item, item_links),
        )
        if key is None or operator is None or values is None:
            return None
        filters.append(StoredFilter(key=key, operator=operator, values=values))
    sorts = []
    for item in raw_sorts:
        column, _, direction = (_slug(item) or "").rpartition("-")
        if not column or direction not in ("asc", "desc"):
            return None
        sorts.append(StoredSort(column=column, direction=direction))
    group = _slug(group_link)
    if group_link["href"] is not None and group is None:
        return None
    return StoredQuery(
        filters=tuple(filters),
        sort_by=tuple(sorts),
        group_by=group,
        include_subprojects=include_subprojects,
        project_href=project_href,
    )
