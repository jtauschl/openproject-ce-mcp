#!/usr/bin/env python3
"""What a stored filter renders its values as, and the model of the records it renders, read from the pinned sources.

The server renders the values of a stored filter in one of two ways (`query_filter_instance_representer.rb`): a filter
whose `ar_object_filter?` is true renders `_links.values` from its `value_objects`, one link per record; every other
filter renders `represented.values` as they are. The representation of a filter is therefore decided first, from the
class itself and what it inherits, never from its name or its type:

    linked      `ar_object_filter?` is true and `value_objects` is a method of the filter's own lineage
    valueless   `ar_object_filter?` is true but `value_objects` is the inherited `[]` of `queries/filters/base.rb`
                (the `empty_value` filters render no value)
    scalar      `ar_object_filter?` is false

The model of a linked filter is not guessed from a constant that occurs somewhere in its file. `VALUE_MODELS` lists, per
filter key (or custom field format as `customField<N>:<format>`), the chain of `(file, method)` hops from
`value_objects` down to the read that yields the records, the terminal tokens that read holds (a model constant such as
`IssuePriority`, or an association such as `custom_options`) and the models it yields. Per release the reader checks
that the first hop is where the class gets its `value_objects`, that each later hop is named by the body of the hop
before it, and that every terminal occurs in the body of the last hop (in the branch of its `case` where the entry names
one). A constant elsewhere in a file never satisfies a hop.

Stated boundary: the chains come from the Ruby sources by pattern, not by running them. The reader knows `def` blocks
that end at the indentation of their `def` and endless one-line `def`s; a class lineage follows `include` lines and the
first `class A < B` of a file. Every form it does not know fails with its own error instead of a default. The table is
written by a person who has read the sources of each release it covers; the reader proves that those sources still
say it.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import op_sources

CUSTOM_FIELD_KEY = "customField<N>"
BASE_FILE = "app/models/queries/filters/base.rb"
VALUE_OBJECTS = "value_objects"
OBJECT_FLAG = "ar_object_filter?"
EMPTY_VALUE_OBJECTS = "def value_objects [] end"
_OBJECT_FLAGS = {"def ar_object_filter? true end": True, "def ar_object_filter? false end": False}

_DEF = re.compile(r"^[ \t]*def (?P<name>[a-z_]\w*[?!]?)(?P<rest>.*)$")
_ENDLESS = re.compile(r"(?:\([^)]*\))?\s*=(?!=)")
_INCLUDE = re.compile(r"^\s*include\s+((?:::)?[A-Z][\w:]*)", re.M)
_CLASS_LINE = re.compile(r"^\s*class\s+([\w:]+)(?:\s*<\s*((?:::)?[A-Z][\w:]*))?", re.M)


class ValueModelError(RuntimeError):
    """The sources say something the table of value models does not."""


class UnreadableRepresentationError(ValueModelError):
    """`ar_object_filter?` is missing or is not the literal `true` or `false`, or no `value_objects` exists."""


class ValueObjectsChangedError(ValueModelError):
    """A filter that inherits the empty `value_objects` of the base class now inherits a body that is not `[]`."""


class MissingValueModelError(ValueModelError):
    """A linked filter that no entry of `VALUE_MODELS` covers in a release."""


class AmbiguousValueModelError(ValueModelError):
    """Two entries of one filter that cover the same release."""


class UnusedValueModelError(ValueModelError):
    """An entry for a filter that is not linked in a release it covers, or that no release has."""


class MissingSourceFileError(ValueModelError):
    """A file of a chain that the release does not have."""


class AmbiguousMethodError(ValueModelError):
    """A method that one file defines twice."""


class HopMethodMissingError(ValueModelError):
    """A hop whose file does not define its method."""


class HopNotReachedError(ValueModelError):
    """A hop whose method the body of the hop before it does not name."""


class NotEffectiveDefinitionError(ValueModelError):
    """The first hop is not the file the class gets its `value_objects` from."""


class TerminalNotFoundError(ValueModelError):
    """A terminal that the body of the last hop (or its branch) does not hold."""


class Collections(Protocol):
    def collections_of(self, model: str) -> frozenset[str]: ...


class Source(Protocol):
    """The part of one pinned checkout this module reads (`query_filter_keys.Checkout`)."""

    root: Path

    def lookup(self, constant: str, *, namespaces: tuple[str, ...] = ()) -> Path | None: ...

    def resolve(self, constant: str, *, namespaces: tuple[str, ...] = ()) -> Path: ...

    def declared_class(self, path: Path) -> str: ...


@dataclass(frozen=True)
class Hop:
    file: str
    method: str


@dataclass(frozen=True)
class ValueModel:
    """One chain that gives the models of a filter in the releases `since` to `until` (both included; open where
    `None`). `branch` names the `when` of a `case` in the last hop that holds the terminals."""

    hops: tuple[Hop, ...]
    terminals: tuple[str, ...]
    models: tuple[str, ...]
    branch: str | None = None
    since: str | None = None
    until: str | None = None

    def __post_init__(self) -> None:
        if not self.hops or self.hops[0].method != VALUE_OBJECTS:
            raise ValueError(f"the first hop of a chain is `{VALUE_OBJECTS}`")
        if not self.terminals:
            raise ValueError("a chain needs terminals: what its last hop reads")
        if not self.models:
            raise ValueError("a chain needs models: what its last hop yields")

    def covers(self, release: str) -> bool:
        key = op_sources.version_key(release)
        return (self.since is None or key >= op_sources.version_key(self.since)) and (
            self.until is None or key <= op_sources.version_key(self.until)
        )


_FILTER = "app/models/queries/work_packages/filter"
_CUSTOM_FIELDS = "app/models/queries/filters/shared/custom_fields"
_BACKLOGS = "modules/backlogs"


def _chain(*hops: tuple[str, str], terminals: tuple[str, ...], models: tuple[str, ...], **window: str) -> ValueModel:
    return ValueModel(tuple(Hop(file, method) for file, method in hops), terminals, models, **window)


def _own_helper(name: str, helper: str, terminals: tuple[str, ...], models: tuple[str, ...]) -> tuple[ValueModel, ...]:
    """A filter whose `value_objects` indexes the records its own private `helper` reads."""
    file = f"{_FILTER}/{name}.rb"
    return (_chain((file, VALUE_OBJECTS), (file, helper), terminals=terminals, models=models),)


# `Principal.where(id:)`: any principal id renders, as the user, group or placeholder user it is.
_PRINCIPAL = (
    _chain((f"{_FILTER}/me_value_filter_mixin.rb", VALUE_OBJECTS), terminals=("Principal",), models=("Principal",)),
)
# `visible_scope.find`: a work package the caller may see.
_WORK_PACKAGE = (
    _chain(
        (f"{_FILTER}/filter_for_wp_mixin.rb", VALUE_OBJECTS),
        (f"{_FILTER}/filter_for_wp_mixin.rb", "visible_scope"),
        terminals=("WorkPackage",),
        models=("WorkPackage",),
    ),
)
_HIERARCHY = _chain(
    (f"{_CUSTOM_FIELDS}/hierarchy.rb", VALUE_OBJECTS),
    terminals=("CustomField::Hierarchy::HierarchyItemAdapter",),
    models=("CustomField::Hierarchy::HierarchyItemAdapter",),
)


def _versions(file: str, **window: str) -> ValueModel:
    return _chain(
        (file, VALUE_OBJECTS),
        (file, "versions"),
        terminals=("Version", "shared_versions"),
        models=("Version",),
        **window,
    )


def _module_helper(file: str, helper: str, model: str, **window: str) -> ValueModel:
    return _chain((file, VALUE_OBJECTS), (file, helper), terminals=(model,), models=(model,), **window)


_SPRINT_FILTER = f"{_BACKLOGS}/app/models/queries/work_packages/filter/sprint_filter.rb"
_BACKLOG_BUCKET_FILTER = f"{_BACKLOGS}/app/models/queries/work_packages/filter/backlog_bucket_filter.rb"
_BUDGET_FILTER = "modules/budgets/app/models/queries/work_packages/filter/budget_filter.rb"
_VERSION_FILTER = f"{_FILTER}/version_filter.rb"
_TARGET_MIXIN = f"{_FILTER}/filter_on_target_versions_mixin.rb"
_VERSIONS_MIXIN = f"{_FILTER}/filter_on_versions_mixin.rb"
_ROLES = ("Role", "ProjectRole", "GlobalRole", "WorkPackageRole")

# The chain of every linked filter key and custom field format (`customField<N>:<format>`), per release window. A key
# that no release has, or that is not linked in a release its entry covers, fails the generator.
VALUE_MODELS: dict[str, tuple[ValueModel, ...]] = {
    **dict.fromkeys(("assignee", "assigneeOrGroup", "author", "responsible", "sharedWithUser", "watcher"), _PRINCIPAL),
    **dict.fromkeys(
        (
            "ancestor",
            "blocked",
            "blocks",
            "duplicated",
            "duplicates",
            "follows",
            "id",
            "includes",
            "parent",
            "partof",
            "precedes",
            "relatable",
            "relates",
            "required",
            "requires",
        ),
        _WORK_PACKAGE,
    ),
    "version": (
        _versions(_VERSION_FILTER, until="17.6"),
        _versions(_TARGET_MIXIN, since="17.7", until="17.8"),
        _versions(_VERSIONS_MIXIN, since="17.9"),
    ),
    "targetVersion": (_versions(_TARGET_MIXIN, until="17.8"), _versions(_VERSIONS_MIXIN, since="17.9")),
    "observedInVersion": (_versions(_VERSIONS_MIXIN),),
    "priority": _own_helper("priority_filter", "priorities", ("IssuePriority",), ("IssuePriority",)),
    "status": _own_helper("status_filter", "all_statuses", ("Status",), ("Status",)),
    "type": _own_helper("type_filter", "types", ("Type", "rolled_up_types"), ("Type",)),
    "category": _own_helper("category_filter", "all_project_categories", ("categories",), ("Category",)),
    "project": _own_helper("project_filter", "visible_projects", ("Project",), ("Project",)),
    "subprojectId": _own_helper("subproject_filter", "visible_subprojects", ("descendants",), ("Project",)),
    "onlySubproject": _own_helper("subproject_filter", "visible_subprojects", ("descendants",), ("Project",)),
    "assignedToRole": _own_helper("role_filter", "roles", ("Role",), _ROLES),
    "memberOfGroup": _own_helper("group_filter", "all_groups", ("Group",), ("Group",)),
    "projectPhaseDefinition": _own_helper(
        "project_phase_filter",
        "project_phase_definitions",
        ("Project::PhaseDefinition",),
        ("Project::PhaseDefinition",),
    ),
    "sprint": (
        _module_helper(_SPRINT_FILTER, "sprints", "Agile::Sprint", until="17.4"),
        _module_helper(_SPRINT_FILTER, "sprints", "Sprint", since="17.5"),
    ),
    "backlogBucket": (_module_helper(_BACKLOG_BUCKET_FILTER, "backlog_buckets", "BacklogBucket"),),
    "budget": (_module_helper(_BUDGET_FILTER, "budgets", "Budget"),),
    "backlogsWorkPackageType": (
        _chain(
            (f"{_BACKLOGS}/lib/open_project/backlogs/work_package_filter.rb", VALUE_OBJECTS),
            terminals=("BacklogsType",),
            models=("BacklogsType",),
        ),
    ),
    f"{CUSTOM_FIELD_KEY}:list": (
        _chain(
            (f"{_CUSTOM_FIELDS}/list_optional.rb", VALUE_OBJECTS),
            terminals=("custom_options",),
            models=("CustomOption",),
            branch="list",
        ),
    ),
    f"{CUSTOM_FIELD_KEY}:version": (
        _chain(
            (f"{_CUSTOM_FIELDS}/list_optional.rb", VALUE_OBJECTS),
            terminals=("Version",),
            models=("Version",),
            branch="version",
        ),
    ),
    f"{CUSTOM_FIELD_KEY}:user": _PRINCIPAL,
    f"{CUSTOM_FIELD_KEY}:hierarchy": (_HIERARCHY,),
    f"{CUSTOM_FIELD_KEY}:scored_list": (ValueModel(**{**vars(_HIERARCHY), "since": "16.5"}),),
    f"{CUSTOM_FIELD_KEY}:weighted_item_list": (_HIERARCHY,),
}


def format_subject(name: str) -> str:
    return f"{CUSTOM_FIELD_KEY}:{name}"


def normalise(text: str) -> str:
    code = (line for line in text.splitlines() if not line.lstrip().startswith("#"))
    return " ".join(" ".join(code).split())


def method_body(path: Path, name: str) -> str | None:
    """The normalised text of the one `def name` of `path` (comments dropped, whitespace collapsed), or `None`."""
    lines = path.read_text().splitlines()
    found = [(i, m) for i, line in enumerate(lines) if (m := _DEF.match(line)) and m["name"] == name]
    if len(found) > 1:
        raise AmbiguousMethodError(f"{path.name}: `{name}` is defined {len(found)} times")
    if not found:
        return None
    start, match = found[0]
    if _ENDLESS.match(match["rest"].strip()):
        return normalise(lines[start])
    indent = len(lines[start]) - len(lines[start].lstrip())
    end = next(
        (
            i
            for i in range(start + 1, len(lines))
            if lines[i].strip() == "end" and len(lines[i]) - len(lines[i].lstrip()) == indent
        ),
        None,
    )
    if end is None:
        raise UnreadableRepresentationError(f"{path.name}: `{name}` does not end")
    return normalise("\n".join(lines[start : end + 1]))


def _namespaces(declared: str) -> tuple[str, ...]:
    segments = declared.split("::")[:-1]
    return tuple("::".join(segments[:n]) for n in range(len(segments), 0, -1))


def lineage(source: Source, path: Path) -> list[Path]:
    """The files of a class in Ruby lookup order: the class, its included modules last first (each with its own), then
    its superclass. A module or class no file defines (a constant of Ruby or Rails) is skipped."""
    found: list[Path] = []

    def visit(current: Path) -> None:
        if current in found:
            return
        found.append(current)
        text = current.read_text()
        scopes = _namespaces(source.declared_class(current))
        for included in reversed(_INCLUDE.findall(text)):
            resolved = source.lookup(included, namespaces=scopes)
            if resolved is not None:
                visit(resolved)
        parent = _CLASS_LINE.search(text)
        if parent and parent.group(2):
            resolved = source.lookup(parent.group(2), namespaces=scopes)
            if resolved is not None:
                visit(resolved)

    visit(path)
    return found


def _nearest(source: Source, path: Path, method: str) -> tuple[Path, str] | None:
    for current in lineage(source, path):
        body = method_body(current, method)
        if body is not None:
            return current, body
    return None


def representation_of(source: Source, path: Path) -> str:
    """`linked`, `valueless` or `scalar` for the filter class in `path`, decided from what its lineage defines."""
    flag = _nearest(source, path, OBJECT_FLAG)
    if flag is None or flag[1] not in _OBJECT_FLAGS:
        where = "no definition" if flag is None else f"`{flag[1]}` in {flag[0].name}"
        raise UnreadableRepresentationError(f"{path.name}: `{OBJECT_FLAG}` is not a literal ({where})")
    if not _OBJECT_FLAGS[flag[1]]:
        return "scalar"
    objects = _nearest(source, path, VALUE_OBJECTS)
    if objects is None:
        raise UnreadableRepresentationError(f"{path.name}: no `{VALUE_OBJECTS}` in the lineage")
    owner, body = objects
    if owner != source.root / BASE_FILE:
        return "linked"
    if body != EMPTY_VALUE_OBJECTS:
        raise ValueObjectsChangedError(f"{path.name} inherits `{body}` from {BASE_FILE}, which is not `[]`")
    return "valueless"


def _names(body: str, method: str) -> bool:
    return re.search(rf"(?<![\w@:$]){re.escape(method)}(?![\w?!])", body) is not None


def _holds(body: str, terminal: str) -> bool:
    return re.search(rf"(?<![\w:@$])(?:::)?{re.escape(terminal)}(?!\w)", body) is not None


def _branch_of(body: str, branch: str) -> str | None:
    match = re.search(rf'\bwhen "{re.escape(branch)}"(.*?)(?=\bwhen "|\belse\b|\bend\b|$)', body)
    return None if match is None else match.group(1)


def _covering(table: dict[str, tuple[ValueModel, ...]], subject: str, release: str) -> list[ValueModel]:
    return [entry for entry in table.get(subject, ()) if entry.covers(release)]


def resolve_models(
    source: Source,
    release: str,
    subject: str,
    path: Path,
    table: dict[str, tuple[ValueModel, ...]] = VALUE_MODELS,
) -> tuple[str, ...]:
    """The models the linked filter class in `path` yields in `release`, after the chain of its entry holds."""
    covering = _covering(table, subject, release)
    if not covering:
        raise MissingValueModelError(
            f"{subject}: linked in {release}, and no entry of VALUE_MODELS covers that release"
        )
    if len(covering) > 1:
        raise AmbiguousValueModelError(f"{subject}: {len(covering)} entries cover {release}")
    entry = covering[0]
    where = f"{subject} in {release}"
    previous: str | None = None
    last = ""
    for hop in entry.hops:
        file = source.root / hop.file
        if not file.is_file():
            raise MissingSourceFileError(f"{where}: {hop.file} does not exist")
        body = method_body(file, hop.method)
        if body is None:
            raise HopMethodMissingError(f"{where}: {hop.file} defines no `{hop.method}`")
        if previous is not None and not _names(previous, hop.method):
            raise HopNotReachedError(f"{where}: the hop before does not name `{hop.method}` (in {hop.file})")
        previous = last = body
    nearest = _nearest(source, path, VALUE_OBJECTS)
    if nearest is None or nearest[0] != source.root / entry.hops[0].file:
        owner = "none" if nearest is None else nearest[0].relative_to(source.root).as_posix()
        raise NotEffectiveDefinitionError(
            f"{where}: {path.name} gets `{VALUE_OBJECTS}` from {owner}, the chain starts in {entry.hops[0].file}"
        )
    searched = last if entry.branch is None else _branch_of(last, entry.branch)
    if searched is None:
        raise TerminalNotFoundError(f"{where}: `{entry.hops[-1].method}` has no branch `{entry.branch}`")
    for terminal in entry.terminals:
        if not _holds(searched, terminal):
            raise TerminalNotFoundError(
                f"{where}: `{terminal}` does not occur in `{entry.hops[-1].method}` of {entry.hops[-1].file}"
                + ("" if entry.branch is None else f" (branch `{entry.branch}`)")
            )
    return entry.models


def ensure_not_modelled(table: dict[str, tuple[ValueModel, ...]], subject: str, release: str) -> None:
    if _covering(table, subject, release):
        raise UnusedValueModelError(f"{subject}: an entry of VALUE_MODELS covers {release}, where it is not linked")


def ensure_every_entry_used(table: dict[str, tuple[ValueModel, ...]], linked: Iterable[str]) -> None:
    unused = sorted(set(table) - set(linked))
    if unused:
        raise UnusedValueModelError(f"entries of VALUE_MODELS for filters that no release links: {unused}")


def value_facts(
    source: Source,
    collections: Callable[[], Collections],
    release: str,
    data: dict,
    table: dict[str, tuple[ValueModel, ...]] = VALUE_MODELS,
) -> dict:
    """The representation of every filter and custom field format of one release and, for the linked ones, the models
    and the collections their values render in. `collections()` is asked only when a linked subject needs it."""
    subjects = {api: source.root / facts["file"] for api, facts in data["filters"].items() if api != CUSTOM_FIELD_KEY}
    formats = {name: source.resolve(facts["subfilter"]) for name, facts in data["formats"].items()}

    def facts_of(subject: str, path: Path) -> dict:
        representation = representation_of(source, path)
        if representation != "linked":
            ensure_not_modelled(table, subject, release)
            return {"representation": representation}
        models = resolve_models(source, release, subject, path, table)
        found = frozenset().union(*(collections().collections_of(model) for model in models))
        return {
            "representation": representation,
            "value_models": sorted(models),
            "value_collections": sorted(found),
        }

    return {
        "filters": {api: facts_of(api, path) for api, path in subjects.items()},
        "formats": {name: facts_of(format_subject(name), path) for name, path in formats.items()},
    }
