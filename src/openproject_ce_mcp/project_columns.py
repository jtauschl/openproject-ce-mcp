"""The project columns OpenProject sorts by, and the release each needs.

A pure rule shared by the tool layer and `app/`, neither of which may import the other. Derived from the
order classes of `app/models/queries/projects/` on 16.0 to 17.9: the built-in keys below, `cf_<id>`
(a visible custom field, `text` format excluded by the server) and `project_phase_<id>`. A key an
older instance lacks is rejected by that instance, and `floors_used` names the release in the error.
There is no group-by for projects.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from . import column_floors

SORTABLE_FIELDS = frozenset(
    {
        "id",
        "identifier",
        "name",
        "public",
        "created_at",
        "updated_at",
        "latest_activity_at",
        "project_status",
        "required_disk_space",
        "lft",
        "typeahead",
    }
)

# The two key families with an id: a custom field and a project phase definition.
PATTERNS = (re.compile(r"cf_[1-9]\d*"), re.compile(r"project_phase_[1-9]\d*"))
_PHASE_PATTERN = PATTERNS[1]
PHASE_KEY = "project_phase_<id>"

COLUMN_FLOORS = {"updated_at": "16.5"}


def is_sortable(field: str) -> bool:
    return field in SORTABLE_FIELDS or any(pattern.fullmatch(field) for pattern in PATTERNS)


def floors_used(sort_fields: Iterable[str]) -> list[tuple[str, str]]:
    return column_floors.floors_used(sort_fields, COLUMN_FLOORS)


def sort_by_description() -> str:
    fields = ", ".join(sorted(SORTABLE_FIELDS))
    return (
        'Sort criteria as "field:direction" or "field-direction" (e.g. ["name:desc", "created_at-asc"]); '
        f"the direction defaults to asc. Fields: {fields}, a custom field's cf_<id> (not a text field), "
        "or project_phase_<id>. "
        f"Newer columns need an OpenProject release: {column_floors.describe_floors(COLUMN_FLOORS)}."
    )


# `lft` is the position in the project tree, and `typeahead` orders by it (`TypeaheadOrder` is `lft asc`). The tree
# keeps the siblings sorted by name, so the order shows the names, the parent and the chain of ancestors (`ancestors`
# is carried by the project detail only).
_TREE_POSITION = ("name", "parent_id", "parent_name", "ancestors")

# The result fields that show what a sort column orders by: a hidden field closes the column too. A
# column without an entry orders by a value no project result field carries.
COLUMN_RESULT_FIELDS: dict[str, tuple[str, ...]] = {
    "id": ("id",),
    "identifier": ("identifier",),
    "name": ("name",),
    "typeahead": _TREE_POSITION,
    "public": ("public",),
    "created_at": ("created_at",),
    "updated_at": ("updated_at",),
    "project_status": ("status",),
    "lft": _TREE_POSITION,
}

# The result field of each filter parameter of the list tool.
FILTER_RESULT_FIELDS: dict[str, tuple[str, ...]] = {
    "search": ("name", "identifier"),
    "custom_field_filters": ("custom_fields",),
}


def owner_key(column: str) -> str:
    """The key the owner tables use: every `project_phase_<id>` stands for one row."""
    return PHASE_KEY if _PHASE_PATTERN.fullmatch(column) else column


@dataclass(frozen=True)
class Shown:
    """A value some result field shows: hiding that field closes the sort that orders by the value."""

    owners: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class NoField:
    """A value no result field shows, so no setting can hide it. `entity` is the hide entity that carries or would
    carry it and `fields` the names it would have there; a test keeps the row true against the result classes."""

    entity: str
    fields: tuple[str, ...]
    reason: str


Source = Shown | NoField

# What `latest_activity_at` orders by: the latest `updated_at` (`committed_on` for a changeset) over every provider the
# server registers in `OpenProject::ProjectLatestActivity`, keyed by (model, attribute).
LATEST_ACTIVITY_PROVIDERS: dict[tuple[str, str], Source] = {
    ("Project", "updated_at"): Shown((("project", "updated_at"),)),
    ("WorkPackage", "updated_at"): Shown((("work_package", "updated_at"),)),
    ("TimeEntry", "updated_at"): Shown((("time_entry", "updated_at"),)),
    ("Meeting", "updated_at"): Shown((("meeting", "updated_at"),)),
    ("News", "updated_at"): NoField("news", ("updated_at",), "the news result shows its creation time only"),
    ("WikiPage", "updated_at"): NoField("wiki_page", ("updated_at",), "the wiki page result shows no timestamp"),
    ("Message", "updated_at"): NoField("post", ("updated_at",), "the forum post result shows no timestamp"),
    ("Changeset", "committed_on"): NoField("revision", ("created_at",), "no revision entity on this line"),
    ("Budget", "updated_at"): NoField("budget", ("updated_at",), "no budget entity on this line"),
}

# What `required_disk_space` adds up: the attachment sizes of the work packages and of the wiki pages, and the bytes
# of the repository.
REQUIRED_DISK_SPACE_SUMMANDS: dict[str, Source] = {
    "work_package_attachments": Shown((("attachment", "file_size_bytes"),)),
    "wiki_attachments": Shown((("attachment", "file_size_bytes"),)),
    "repository_storage": NoField("repository", ("required_storage_bytes",), "no repository entity"),
}


def _union(sources: Iterable[Source]) -> tuple[tuple[str, str], ...]:
    return tuple(dict.fromkeys(owner for source in sources if isinstance(source, Shown) for owner in source.owners))


# The columns whose value other entities show (the project's own `updated_at` among them for the latest activity).
# The phase sort joins the phases that are active and have the typed definition, so the phase fields that say both
# close it.
OTHER_ENTITY_OWNERS_OF_COLUMN: dict[str, tuple[tuple[str, str], ...]] = {
    "latest_activity_at": _union(LATEST_ACTIVITY_PROVIDERS.values()),
    "required_disk_space": _union(REQUIRED_DISK_SPACE_SUMMANDS.values()),
    PHASE_KEY: (
        ("project_phase", "active"),
        ("project_phase", "phase_definition_id"),
        ("project_phase", "phase_definition"),
    ),
}
