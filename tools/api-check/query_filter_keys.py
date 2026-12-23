#!/usr/bin/env python3
"""The work package filters a stored query can carry, read from the pinned OpenProject sources.

A saved OpenProject query stores its filters by the API name of the filter (`assignee`, `dueDate`,
`customField5`). The server builds that name from the key of the filter class with
`PropertyNameConverter.from_ar_name`; the filter classes are registered per query class in
`Queries::Register.register(Query) do ... end` blocks of the core and of the modules. A stored selection is judged
by this name (`app/policies/stored_query_policy.py`), so the set of names per pinned version has to be known: this
tool lists, per version, every filter class a `Query` registers, resolves its key (the explicit `def self.key`, or
the default derived from the class name), converts it the way the server does, and compares the result with a
committed snapshot (`query_filter_keys.json`).

    python tools/api-check/query_filter_keys.py --check   # exit 1 when the snapshot is stale
    python tools/api-check/query_filter_keys.py --write   # rewrite the snapshot after fetch-sources.sh

Stated boundary: the names come from the Ruby sources by pattern, not by running them. A registration is looked
for in the files under a `queries/` directory and in the module engines (`modules/*/lib/**/engine.rb`), and a
block of another query class nested in it is not part of it. A registration block holds class names only (a computed name is `unresolved`); a class is found by its Zeitwerk path (the constant `A::B::C`
lives in `.../app/<dir>/a/b/c.rb`) and must be unique; the filter whose name carries a custom field id
(`CustomFieldFilter`) is the pattern `customField<N>`, never a fixed name; `type` is read from the class, its
included mixins and its superclasses, and is `null` where a base class decides at run time; the operators of a
filter, and of each custom field format, are read by `filter_operators.py` (its own boundary applies: a form it does
not know is listed in `unresolved_operators`, which a test pins empty). The server omits a filter from its schema when its module is off or its `available?` is false, so the
snapshot is a superset of what one instance lists. The proof against a running instance is a comparison, not an
equality (every name an instance lists is in the snapshot or matches the pattern).

Per key and per custom field format the snapshot also records how the server renders the stored values
(`representation`: `linked`, `scalar` or `valueless`) and, for a linked filter, the collections the rendered links
point into (`value_collections`). `value_models.py` reads the model of a value from the filter class and
`value_collections.py` the collection of that model from the path helper; each rule fails generation on a source it
does not read, so a new filter class or path stops the tool instead of passing unclassified.
"""

from __future__ import annotations

import argparse
import functools
import json
import re
import sys
from collections.abc import Iterable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import error_keys  # noqa: E402
import filter_operators  # noqa: E402
import op_sources  # noqa: E402
import value_collections  # noqa: E402
import value_models  # noqa: E402

SNAPSHOT = Path(__file__).resolve().parent / "query_filter_keys.json"
# The shipped copy of the operators per key: `tools/` is not part of the package, the policy needs them at run time.
OPERATOR_MODULE = Path(__file__).resolve().parents[2] / "src/openproject_ce_mcp/app/policies/stored_filter_operators.py"
# The shipped copy of the spellings and the value model per key: the echo of a grid names a filter by any spelling the
# server stores and must tell an id from a plain value without the snapshot at run time.
NAMES_MODULE = Path(__file__).resolve().parents[2] / "src/openproject_ce_mcp/app/policies/stored_filter_names.py"

CUSTOM_FIELD_PATTERN = value_models.CUSTOM_FIELD_KEY
# The registered filter that exists once per custom field: its name is built from the id at run time.
DYNAMIC_FILTER_CLASSES = {"Queries::WorkPackages::Filter::CustomFieldFilter": CUSTOM_FIELD_PATTERN}

_REGISTER = re.compile(r"Register\.register\(\s*(?:::)?Query\s*\)\s*do\s*$")
_NESTED_REGISTER = re.compile(r"Register\.register\([^)]*\)\s*do\s*$")
_CONSTANT = re.compile(r"(?<![\w:])((?:::)?[A-Z]\w*(?:::[A-Z]\w*)*Filter)\b")
_FILTER_LINE = re.compile(r"^\s*filter\b")
_EXCLUDE_LINE = re.compile(r"^\s*exclude\s+(\S+)")
_LOOP_VARIABLE = re.compile(r"\.each do \|(\w+)\|")
_VARIABLE_FILTER_LINE = re.compile(r"^\s*filter\s+([a-z_]\w*)\s*$")
_MODULE = re.compile(r"^module\s+([A-Z][\w:]*)\s*$")
_SELF_KEY_BLOCK = re.compile(r"def self\.key\s*\n\s*:(\w+)\s*\n\s*end")
_SELF_KEY_INLINE = re.compile(r"def self\.key\s*=\s*:(\w+)")
_TYPE_BLOCK = re.compile(r"def type\s*\n\s*:(\w+)\s*\n\s*end")
_TYPE_INLINE = re.compile(r"def type\s*=\s*:(\w+)")
_SUPERCLASS = re.compile(r"^\s*class\s+[\w:]+\s*<\s*\n?\s*((?:::)?[A-Z][\w:]*)", re.M)
_INCLUDE = re.compile(r"^\s*include\s+((?:::)?[A-Z][\w:]*)", re.M)
_RUNTIME_CONVERSION = re.compile(r"ARToAPIConversions\.add\(\s*(?P<body>[^)]*)\)")
_RUNTIME_PAIR = re.compile(r"(?:\"([\w/]+)\"|(\w+)):\s*\"(\w+)\"")
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
# The classes whose own `type` and operators come from a base class that decides at run time.
_STOP_ANCESTORS = {"Queries::Filters::Base", "Queries::WorkPackages::Filter::WorkPackageFilter"}
_BOOLEAN_ANCESTOR = "Queries::Filters::Shared::BooleanFilter"
_BOOLEAN_STRATEGY = re.compile(r"\bStrategies::BooleanList\b")
_ME_ANCESTORS = frozenset(
    {"Queries::Filters::Shared::MeValueFilter", "Queries::WorkPackages::Filter::MeValueFilterMixin"}
)

# The value model of a filter, from the type its class reports. Every type is listed: a type that is in neither set
# stops the generator, so a new kind of filter is classified by a person.
ID_VALUED_TYPES = frozenset({"list", "list_optional", "relation", "shared_with_user_list_optional"})
SCALAR_VALUED_TYPES = frozenset({"text", "date", "integer", "search", "datetime_past", "empty_value"})
# Filters of an id-valued type whose values are plain text, with the source that says so.
SCALAR_LIST_KEYS = {
    "storageUrl": "`StorageUrlFilter#filter_column` is `host`: the values are storage hosts, matched as given",
    "linkableToStorageUrl": "`LinkableToStorageUrlFilter#filter_column` is `host`: the values are storage hosts",
}
_ROOTS = ("app", "modules/*/app", "modules/*/lib")


class UnresolvedConstantError(RuntimeError):
    """A registered filter class that names no single file, or no file at all."""


class NoFileError(UnresolvedConstantError):
    """A constant that no file defines: a constant of Ruby or Rails, or a name that is misspelled."""


class UnreadableRegistrationError(RuntimeError):
    """A `filter` line of a `Query` registration block that does not name exactly one filter class."""


def underscore(name: str) -> str:
    return _CAMEL_BOUNDARY.sub("_", name).lower()


def zeitwerk_suffix(constant: str) -> str:
    return "/".join(underscore(part) for part in constant.removeprefix("::").split("::")) + ".rb"


class Checkout:
    """One pinned checkout: its Ruby files by path, and the conversions the server applies to a key."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.files = sorted(p for pattern in _ROOTS for p in root.glob(f"{pattern}/**/*.rb"))
        self.conversions, self.runtime_conversions = self._conversions()
        self.acronyms = error_keys.read_acronyms(root)

    def _conversions(self) -> tuple[dict[str, str], dict[str, str]]:
        conversions = dict(error_keys.read_conversions(self.root))
        runtime: dict[str, str] = {}
        for path in sorted(self.root.glob("modules/*/lib/**/engine.rb")):
            for call in _RUNTIME_CONVERSION.finditer(path.read_text()):
                for quoted, bare, value in _RUNTIME_PAIR.findall(call.group("body")):
                    runtime[quoted or bare] = value
        return {**conversions, **runtime}, runtime

    def api_name(self, ar_key: str) -> str:
        return error_keys.from_ar_name(ar_key, conversions=self.conversions, acronyms=self.acronyms)

    def resolve(self, constant: str, *, namespaces: tuple[str, ...] = ()) -> Path:
        """The one file a constant lives in, by its Zeitwerk path. A name written relative to a module is tried
        under each enclosing namespace, innermost first, like Ruby's lexical lookup; a leading `::` is absolute."""
        candidates = [constant.removeprefix("::")]
        if not constant.startswith("::"):
            candidates = [f"{namespace}::{constant}" for namespace in namespaces if namespace] + candidates
        for spelling in candidates:
            suffix = zeitwerk_suffix(spelling)
            matches = [
                p for p in self.files if p.as_posix().endswith(f"/{suffix}") and _is_autoload_root(self.root, p, suffix)
            ]
            if len(matches) > 1:
                raise UnresolvedConstantError(
                    f"{constant}: {sorted(p.relative_to(self.root).as_posix() for p in matches)}"
                )
            if matches:
                return matches[0]
        raise NoFileError(f"{constant}: no file")

    def lookup(self, constant: str, *, namespaces: tuple[str, ...] = ()) -> Path | None:
        """`resolve`, or `None` where no file defines the constant; a name two files claim still raises."""
        try:
            return self.resolve(constant, namespaces=namespaces)
        except NoFileError:
            return None

    def declared_class(self, path: Path) -> str:
        return _declared_class(self, path)

    def registration_files(self) -> list[Path]:
        """The files a `Query` registration can sit in: the query objects of the core and of the modules, and the
        engines of the modules."""
        candidates = [p for p in self.files if "/queries/" in p.as_posix()] + sorted(
            self.root.glob("modules/*/lib/**/engine.rb")
        )
        return sorted({p for p in candidates if "Register.register(" in p.read_text()})


def _is_autoload_root(root: Path, path: Path, suffix: str) -> bool:
    """The suffix starts right after an autoload directory (`app/<dir>` or a module's `lib`), so `foo/a.rb` does
    not match `bar/foo/a.rb`."""
    remainder = path.relative_to(root).as_posix().removesuffix(suffix).rstrip("/").split("/")
    return (
        (len(remainder) >= 2 and remainder[-2] == "app")
        or (remainder[:1] == ["modules"] and remainder[-1:] == ["lib"] and len(remainder) == 3)
        or remainder == ["lib"]
    )


def registrations(path: Path) -> tuple[dict[str, bool], str]:
    """(filter constants of the `Query` registration blocks of a file -> excluded, the file's namespace). A
    registration of another query class nested in the block (the engine of the storages module does that) is
    not part of it."""
    lines = path.read_text().splitlines()
    namespace = next((m.group(1) for line in lines if (m := _MODULE.match(line))), "")
    found: dict[str, bool] = {}
    index = 0
    while index < len(lines):
        if _REGISTER.search(lines[index]):
            body, index = _block(lines, index)
            loop_lists = _loop_lists(body)
            loop_variables = set(loop_lists)
            excluded_named = {m.group(1).removeprefix("::") for line in body if (m := _EXCLUDE_LINE.match(line))}
            excluded_named |= {c.removeprefix("::") for v in excluded_named & loop_variables for c in loop_lists[v]}
            for text in body:
                if text.lstrip().startswith("#"):
                    continue
                if _FILTER_LINE.match(text) and not _names_one_filter(text, loop_variables):
                    raise UnreadableRegistrationError(f"{path.name}: {text.strip()}")
                for constant in _CONSTANT.findall(text):
                    name = constant.removeprefix("::")
                    found[constant] = found.get(constant, False) or name in excluded_named
        index += 1
    return found, namespace


def _loop_lists(body: list[str]) -> dict[str, set[str]]:
    """The classes of each list a block loops over (`[ ... ].each do |variable|`), by loop variable."""
    lists: dict[str, set[str]] = {}
    group: set[str] = set()
    for line in body:
        if line.lstrip().startswith("#"):
            continue
        if "[" in line:
            group = set()
            line = line[line.index("[") :]
        group |= set(_CONSTANT.findall(line))
        loop = _LOOP_VARIABLE.search(line)
        if loop:
            lists[loop.group(1)] = group
            group = set()
    return lists


def _names_one_filter(line: str, loop_variables: set[str]) -> bool:
    """A `filter` line names one class, or the variable of a loop over a list of classes written in the same block
    (the storages engine registers its five work package filters that way)."""
    variable = _VARIABLE_FILTER_LINE.match(line)
    if variable:
        return variable.group(1) in loop_variables
    return len(_CONSTANT.findall(line)) == 1


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _block(lines: list[str], start: int) -> tuple[list[str], int]:
    """(the lines of the `do` block that opens on `lines[start]` without nested registrations, the index of its
    closing `end`)."""
    indent = _indent(lines[start])
    body: list[str] = []
    index = start + 1
    while index < len(lines) and not (_indent(lines[index]) == indent and lines[index].strip() == "end"):
        if _NESTED_REGISTER.search(lines[index]):
            _, index = _block(lines, index)
        else:
            body.append(lines[index])
        index += 1
    return body, index


def _read_literal(text: str, block: re.Pattern[str], inline: re.Pattern[str]) -> str | None:
    match = block.search(text) or inline.search(text)
    return match.group(1) if match else None


def class_facts(checkout: Checkout, path: Path) -> dict:
    """Key and type of the filter class in `path`, read through its mixins and superclasses."""
    seen: set[Path] = set()
    key: str | None = None
    kind: str | None = None
    unresolved: list[str] = []
    ancestors: set[str] = set()
    boolean_strategy = False
    queue = [path]
    while queue:
        current = queue.pop(0)
        if current in seen:
            continue
        seen.add(current)
        text = current.read_text()
        ancestors.add(_declared_class(checkout, current))
        boolean_strategy = boolean_strategy or bool(_BOOLEAN_STRATEGY.search(text))
        if key is None:
            key = _read_literal(text, _SELF_KEY_BLOCK, _SELF_KEY_INLINE)
        if kind is None:
            kind = _read_literal(text, _TYPE_BLOCK, _TYPE_INLINE)
        for ancestor in [*_SUPERCLASS.findall(text), *_INCLUDE.findall(text)]:
            if ancestor.removeprefix("::") in _STOP_ANCESTORS:
                continue
            try:
                queue.append(checkout.resolve(ancestor, namespaces=_scopes(checkout, current)))
            except UnresolvedConstantError:
                unresolved.append(ancestor.removeprefix("::"))
    return {
        "key": key,
        "type": kind,
        "boolean": _BOOLEAN_ANCESTOR in ancestors or boolean_strategy,
        "accepts_me": bool(ancestors & _ME_ANCESTORS),
        "unresolved_ancestors": sorted(set(unresolved)),
    }


def _scopes(checkout: Checkout, path: Path) -> tuple[str, ...]:
    """The enclosing namespaces of the class in `path`, innermost first (`A::B::C` is looked up in `A::B`, `A`)."""
    segments = _declared_class(checkout, path).split("::")[:-1]
    return tuple("::".join(segments[:n]) for n in range(len(segments), 0, -1))


def default_key(constant: str) -> str:
    return re.sub(r"_filter\Z", "", underscore(constant.removeprefix("::").split("::")[-1]))


def source_of(checkout: Checkout, path: Path) -> str:
    parts = path.relative_to(checkout.root).parts
    return parts[1] if parts[0] == "modules" else "core"


def read_filters(root: Path) -> dict:
    """Every filter a `Query` registers on a checkout, by API name (or pattern)."""
    checkout = Checkout(root)
    reader = filter_operators.OperatorReader(checkout)
    formats = reader.custom_field_formats()
    operator_sets = [format_facts.operators for format_facts in formats.values()]
    filters: dict[str, dict] = {}
    unresolved: list[str] = []
    for registration in checkout.registration_files():
        found, namespace = registrations(registration)
        for constant, excluded in sorted(found.items()):
            try:
                path = checkout.resolve(constant, namespaces=(namespace,))
            except UnresolvedConstantError as error:
                unresolved.append(f"{registration.relative_to(root).as_posix()}: {error}")
                continue
            declared = _declared_class(checkout, path)
            facts = class_facts(checkout, path)
            dynamic = DYNAMIC_FILTER_CLASSES.get(declared)
            if dynamic:
                api, ar_key = dynamic, None
                operators = sorted(
                    {symbol for format_facts in formats.values() for symbol in format_facts.operators.symbols}
                )
            else:
                ar_key = facts["key"] or default_key(constant)
                api = checkout.api_name(ar_key)
                read = reader.filter_operators(declared, facts["type"])
                operators = sorted(read.symbols) if read else []
                operator_sets.extend([read] if read else [])
            filters[api] = {
                "class": declared,
                "file": path.relative_to(root).as_posix(),
                "ar_key": ar_key,
                "source": source_of(checkout, path),
                "excluded": excluded,
                "type": facts["type"],
                "boolean": facts["boolean"],
                "accepts_me": facts["accepts_me"],
                "operators": operators,
                "unresolved_ancestors": facts["unresolved_ancestors"],
            }
    return {
        "filters": filters,
        "formats": {
            name: {
                "subfilter": format_facts.subfilter,
                "type": format_facts.type,
                "strategy": format_facts.strategy,
                "operators": sorted(format_facts.operators.symbols),
            }
            for name, format_facts in formats.items()
        },
        "operator_classes": _union_by_symbol(
            {symbol: sorted(found) for symbol, found in operator_set.classes.items()} for operator_set in operator_sets
        ),
        "unresolved_operators": sorted(reader.problems),
        "unresolved": sorted(unresolved),
        "runtime_conversions": checkout.runtime_conversions,
    }


def read_release(version: str, root: Path) -> dict:
    """`read_filters`, and for every filter and custom field format its representation and, where its values are
    linked, the models and collections they render in."""
    data = read_filters(root)

    @functools.cache
    def collections() -> value_collections.ValueCollections:
        return value_collections.ValueCollections(root)

    found = value_models.value_facts(Checkout(root), collections, version, data)
    for api, facts in found["filters"].items():
        data["filters"][api].update(facts)
    for name, facts in found["formats"].items():
        data["formats"][name].update(facts)
    return data


def _declared_class(checkout: Checkout, path: Path) -> str:
    """The full constant of the registered class: its Zeitwerk path read back (`app/models/queries/a/b.rb` is
    `Queries::A::B`, `modules/m/lib/a/b.rb` is `A::B`), so a name written relative to a module carries its
    namespace in the snapshot."""
    parts = path.relative_to(checkout.root).parts
    rest = parts[2:] if parts[0] == "modules" else parts
    segments = rest[2:] if rest[0] == "app" else rest[1:]
    return "::".join(_camelize(segment.removesuffix(".rb")) for segment in segments)


def _camelize(segment: str) -> str:
    return "".join(word.capitalize() for word in segment.split("_"))


def _union_by_symbol(per_release: Iterable[dict[str, list[str]]]) -> dict[str, list[str]]:
    merged: dict[str, set[str]] = {}
    for classes in per_release:
        for symbol, found in classes.items():
            merged.setdefault(symbol, set()).update(found)
    return {symbol: sorted(found) for symbol, found in sorted(merged.items())}


def _format_variants(per_version: dict[str, dict]) -> dict[str, dict]:
    """Per custom field format: the releases that register it and, grouped by identical dispatch, what it ends in."""
    by_format: dict[str, dict[str, list[str]]] = {}
    for version, data in per_version.items():
        for name, facts in data["formats"].items():
            by_format.setdefault(name, {}).setdefault(json.dumps(facts, sort_keys=True), []).append(version)
    result: dict[str, dict] = {}
    for name, variants in by_format.items():
        entries = [{"versions": versions, **json.loads(facts)} for facts, versions in variants.items()]
        entries.sort(key=lambda entry: op_sources.version_key(entry["versions"][0]))
        result[name] = {
            "versions": sorted({v for entry in entries for v in entry["versions"]}, key=op_sources.version_key),
            "operators": sorted({symbol for entry in entries for symbol in entry["operators"]}),
            **_merged_value_facts(value_models.format_subject(name), entries),
            "variants": entries,
        }
    return dict(sorted(result.items(), key=lambda item: op_sources.version_key(item[1]["versions"][0])))


class UnclassifiedFilterError(RuntimeError):
    pass


class RepresentationConflictError(RuntimeError):
    """A filter that renders as two kinds of value in different releases, none of them linked."""


class SpellingCollisionError(RuntimeError):
    pass


def value_model(api: str, facts: dict) -> str:
    """`id` where the values of a stored filter name records, `scalar` where they are plain text, numbers, dates or
    booleans. A boolean class (the mixin or the strategy) and the listed text filters are scalar although their type
    reads `list`; the filter of a custom field is `id` (its format is not in its name)."""
    if api == CUSTOM_FIELD_PATTERN:
        return "id"
    if facts["boolean"] or api in SCALAR_LIST_KEYS:
        return "scalar"
    if facts["type"] in ID_VALUED_TYPES:
        return "id"
    if facts["type"] in SCALAR_VALUED_TYPES:
        return "scalar"
    raise UnclassifiedFilterError(f"filter {api!r} has the type {facts['type']!r}: classify it as id or scalar")


def _shared_value_model(api: str, facts_of_releases: Iterable[dict]) -> str:
    """`scalar` only where every release that has the filter says so: an id a release stores is never read as text."""
    models = {value_model(api, facts) for facts in facts_of_releases}
    return "scalar" if models == {"scalar"} else "id"


def _shared_accepts_me(api: str, facts_of_releases: Iterable[dict]) -> bool:
    """`me` is read as the caller only where every release that has the filter accepts it."""
    return api == CUSTOM_FIELD_PATTERN or all(facts["accepts_me"] for facts in facts_of_releases)


def merged_representation(subject: str, found: set[str]) -> str:
    """The one representation of a subject over the releases that have it. A release that links the values decides:
    the reductions it reads apply to the key whichever release a query comes from."""
    if "linked" in found:
        return "linked"
    if len(found) == 1:
        return next(iter(found))
    raise RepresentationConflictError(f"{subject} is {sorted(found)} in different releases: decide which one holds")


def _merged_value_facts(subject: str, facts_of_releases: Iterable[dict]) -> dict:
    facts = list(facts_of_releases)
    representation = merged_representation(subject, {f["representation"] for f in facts})
    merged: dict = {"representation": representation}
    if representation == "linked":
        merged["value_models"] = sorted({m for f in facts for m in f.get("value_models", [])})
        merged["value_collections"] = sorted({c for f in facts for c in f.get("value_collections", [])})
    return merged


def value_subjects(snapshot: dict) -> dict[str, dict]:
    """The filter keys and the custom field formats (`customField<N>:<format>`) that carry a representation, by name.
    The dynamic key itself has none: what its values are depends on the format of the field."""
    found = {api: entry for api, entry in snapshot["filters"].items() if "representation" in entry}
    found |= {value_models.format_subject(name): entry for name, entry in snapshot["custom_field_formats"].items()}
    return dict(sorted(found.items()))


def linked_subjects(snapshot: dict) -> set[str]:
    return {subject for subject, entry in value_subjects(snapshot).items() if entry["representation"] == "linked"}


def spellings(snapshot: dict) -> dict[str, str]:
    """Every name a stored query can carry for a filter, by the API name: the API name, the key of the filter class
    and that key without the `_id` suffix (`assigned_to` for `assignee`, `version_id` for `version`)."""
    found: dict[str, str] = {}
    for api, entry in snapshot["filters"].items():
        if entry["ar_key"] is None:
            continue
        for spelling in {api, entry["ar_key"], entry["ar_key"].removesuffix("_id")}:
            if found.setdefault(spelling, api) != api:
                raise SpellingCollisionError(f"{spelling!r} names both {found[spelling]!r} and {api!r}")
    return dict(sorted(found.items()))


def build(pins: dict[str, str], sources: Path = op_sources.SOURCES) -> dict:
    per_version = {version: read_release(version, sources / version) for version in pins}
    names: dict[str, dict] = {}
    for version, data in per_version.items():
        for api, facts in data["filters"].items():
            entry = names.setdefault(api, {"facts": {}, "versions": []})
            entry["versions"].append(version)
            entry["facts"][version] = facts
    filters = {}
    for api, entry in sorted(names.items()):
        latest = entry["facts"][entry["versions"][-1]]
        filters[api] = {
            "class": latest["class"],
            "ar_key": latest["ar_key"],
            "source": latest["source"],
            "type": latest["type"],
            "value_model": _shared_value_model(api, entry["facts"].values()),
            **({} if api == CUSTOM_FIELD_PATTERN else _merged_value_facts(api, entry["facts"].values())),
            "accepts_me": _shared_accepts_me(api, entry["facts"].values()),
            "operators": sorted({symbol for facts in entry["facts"].values() for symbol in facts["operators"]}),
            "excluded": sorted((v for v, f in entry["facts"].items() if f["excluded"]), key=op_sources.version_key),
            "versions": sorted(entry["versions"], key=op_sources.version_key),
        }
        groups: dict[tuple[str, ...], list[str]] = {}
        for version, facts in entry["facts"].items():
            groups.setdefault(tuple(facts["operators"]), []).append(version)
        if len(groups) > 1:
            filters[api]["operators_by_version"] = [
                {"versions": sorted(versions, key=op_sources.version_key), "operators": list(operators)}
                for operators, versions in sorted(groups.items(), key=lambda g: op_sources.version_key(g[1][0]))
            ]
    return {
        "pins": pins,
        "filters": filters,
        "custom_field_formats": _format_variants(per_version),
        "operator_classes_by_symbol": _union_by_symbol(data["operator_classes"] for data in per_version.values()),
        "unresolved_operators": {
            v: d["unresolved_operators"] for v, d in per_version.items() if d["unresolved_operators"]
        },
        "unresolved": {v: d["unresolved"] for v, d in per_version.items() if d["unresolved"]},
        "unresolved_ancestors": {
            api: sorted({a for f in entry["facts"].values() for a in f["unresolved_ancestors"]})
            for api, entry in sorted(names.items())
            if any(f["unresolved_ancestors"] for f in entry["facts"].values())
        },
        "runtime_conversions": {v: d["runtime_conversions"] for v, d in per_version.items()},
    }


def render_operator_module(snapshot: dict) -> str:
    """The module `stored_query_policy` imports: the operators of every stored filter key and the operator classes
    of every symbol, as the snapshot holds them. The data sits between `fmt` markers (one entry per line), so the
    formatter never rewrites it and a regeneration is a plain text comparison."""
    by_key = "".join(f'    "{key}": "{" ".join(entry["operators"])}",\n' for key, entry in snapshot["filters"].items())
    by_symbol = "".join(
        f'    "{symbol}": "{" ".join(classes)}",\n'
        for symbol, classes in snapshot["operator_classes_by_symbol"].items()
    )
    return (
        '"""The operators of every stored work package filter and the operator classes of every symbol, read from the\n'
        "server sources of every pinned release. Generated by `tools/api-check/query_filter_keys.py --write` from\n"
        '`query_filter_keys.json`; do not edit."""\n\n'
        "# fmt: off\n"
        f"_OPERATORS_BY_KEY = {{\n{by_key}}}\n\n"
        f"_CLASSES_BY_SYMBOL = {{\n{by_symbol}}}\n"
        "# fmt: on\n\n"
        "# The filter of a custom field is the key `customField<N>`: its operators are those of every format.\n"
        "STORED_FILTER_OPERATORS: dict[str, frozenset[str]] = {\n"
        "    key: frozenset(operators.split()) for key, operators in _OPERATORS_BY_KEY.items()\n"
        "}\n"
        "OPERATOR_CLASSES_BY_SYMBOL: dict[str, frozenset[str]] = {\n"
        "    symbol: frozenset(classes.split()) for symbol, classes in _CLASSES_BY_SYMBOL.items()\n"
        "}\n"
    )


def render_names_module(snapshot: dict) -> str:
    """The module the echo of a grid imports: every spelling of a filter name and the value model of each key. The data
    sits between `fmt` markers, one entry per line, so the formatter never rewrites it."""
    names = "".join(f'    "{spelling}": "{api}",\n' for spelling, api in spellings(snapshot).items())
    models = "".join(
        f'    "{api}": "{entry["value_model"]}{" me" if entry["accepts_me"] else ""}",\n'
        for api, entry in snapshot["filters"].items()
    )
    subjects = value_subjects(snapshot)
    representations = "".join(f'    "{key}": "{entry["representation"]}",\n' for key, entry in subjects.items())
    collections = "".join(
        f'    "{key}": "{" ".join(entry["value_collections"])}",\n'
        for key, entry in subjects.items()
        if "value_collections" in entry
    )
    return (
        '"""The names a stored work package filter carries and the kind of its values, read from the server sources of\n'
        "every pinned release. Generated by `tools/api-check/query_filter_keys.py --write` from\n"
        '`query_filter_keys.json`; do not edit."""\n\n'
        "# fmt: off\n"
        f"_API_NAME_OF_SPELLING = {{\n{names}}}\n\n"
        f"_VALUE_MODEL_BY_KEY = {{\n{models}}}\n\n"
        f"_REPRESENTATION_BY_KEY = {{\n{representations}}}\n\n"
        f"_VALUE_COLLECTIONS_BY_KEY = {{\n{collections}}}\n"
        "# fmt: on\n\n"
        "# Every spelling a stored query can carry for a filter -> the API name of the filter.\n"
        "API_NAME_OF_SPELLING: dict[str, str] = _API_NAME_OF_SPELLING\n"
        "# The values of these keys name records (the custom field filter is the key `customField<N>`).\n"
        'ID_VALUED_KEYS: frozenset[str] = frozenset(k for k, m in _VALUE_MODEL_BY_KEY.items() if m.startswith("id"))\n'
        "# The values of these keys are plain text, numbers, dates or booleans.\n"
        'SCALAR_VALUED_KEYS: frozenset[str] = frozenset(k for k, m in _VALUE_MODEL_BY_KEY.items() if m == "scalar")\n'
        "# These keys accept `me`, the user the query runs for.\n"
        'ME_VALUED_KEYS: frozenset[str] = frozenset(k for k, m in _VALUE_MODEL_BY_KEY.items() if m.endswith(" me"))\n'
        "# How the server renders the values of a key (`linked`, `scalar` or `valueless`) and, for a linked key, the\n"
        "# collections its values can point into over every pinned release. A custom field format is the key\n"
        "# `customField<N>:<format>`. Nothing at run time reads them: the tests judge the policy tables against them.\n"
        "REPRESENTATION: dict[str, str] = _REPRESENTATION_BY_KEY\n"
        "VALUE_COLLECTIONS: dict[str, frozenset[str]] = {\n"
        "    key: frozenset(collections.split()) for key, collections in _VALUE_COLLECTIONS_BY_KEY.items()\n"
        "}\n"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    pins = error_keys.read_tags(list(op_sources.pinned_versions()))
    built = build(pins)
    value_models.ensure_every_entry_used(value_models.VALUE_MODELS, linked_subjects(built))
    outputs = {
        SNAPSHOT: json.dumps(built, indent=1) + "\n",
        OPERATOR_MODULE: render_operator_module(built),
        NAMES_MODULE: render_names_module(built),
    }
    if args.write:
        for path, text in outputs.items():
            path.write_text(text)
        return 0
    stale = [path for path, text in outputs.items() if not path.is_file() or path.read_text() != text]
    for path in stale:
        print(f"{path.name} is stale: run tools/api-check/query_filter_keys.py --write", file=sys.stderr)
    return 1 if stale else 0


if __name__ == "__main__":
    raise SystemExit(main())
