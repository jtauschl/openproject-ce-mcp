"""The selection and the order a saved query stores, read from a query payload.

One reader for every response that carries a query definition: the stored query a run returns and the form echo of a
board write. Both are judged by `stored_query_policy`, so both must be read the same way.
"""

from __future__ import annotations

import re
from typing import Any

from ..stored_query import StoredFilter, StoredQuery, StoredSort, filter_key_of, filter_values_of, link_slug

# OpenProject renders a project link from the workspace type of the project (`/projects` and on 17.x `/programs` or
# `/portfolios`), all in one id space.
_PROJECT_HREF = re.compile(r"/(?:projects|programs|portfolios)/[1-9][0-9]*\Z")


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
            filter_key_of(item),
            link_slug(item_links.get("operator")),
            filter_values_of(item),
        )
        if key is None or operator is None or values is None:
            return None
        filters.append(StoredFilter(key=key, operator=operator, values=values))
    sorts = []
    for item in raw_sorts:
        column, _, direction = (link_slug(item) or "").rpartition("-")
        if not column or direction not in ("asc", "desc"):
            return None
        sorts.append(StoredSort(column=column, direction=direction))
    group = link_slug(group_link)
    if group_link["href"] is not None and group is None:
        return None
    return StoredQuery(
        filters=tuple(filters),
        sort_by=tuple(sorts),
        group_by=group,
        include_subprojects=include_subprojects,
        project_href=project_href,
    )
