#!/usr/bin/env python3
"""The collection a stored filter value renders as, read from the pinned OpenProject sources.

The server renders each value of an object filter as a link whose path it builds from the model of the value: through
17.3 the representer builds the path name inline (`value_object.class.name.demodulize.underscore`); from 17.4
`path_for_object` picks a strategy by the class (`DefaultStrategy`, `ProjectStrategy`). The path name is a method of
`API::V3::Utilities::PathHelper::ApiV3Path` (`show`, `index`, `resources`, `alias`, an explicit `def self.<name>`) or a
path a module registers with `add_api_path`. The collection of a value is the plural segment of that path
(`root/<collection>/<id>`).

    value_collections(release_directory, ["Version", "Project"])
        -> {"Version": frozenset({"versions"}), "Project": frozenset({"projects", "programs", "portfolios"})}

Stated boundary: the paths come from the Ruby sources by pattern, not by running them. Each rule the result rests on is
pinned (the macros of the path helper, the dispatch of the release, each strategy) and fails with a specific error when
the source says anything else; a path body is read only as `"<root>/<collection>/<id>"` (a trailing query literal or a
reference to another registered path is allowed), or as a forwarder to another path with the same argument. A name
registered twice is ambiguous and fails; a macro followed by an explicit definition of the same name is the one allowed
repetition. The `Principal` base is a table checked against the classes of the release: a concrete
subclass without a path helper is a no-href outcome (the renderer logs the error and renders `href: nil`), a class that
cannot be stored through `Principal` is no value, and any other subclass stops the reader. The subclasses are looked for
in the model directories of the core and of the modules (`app/models`, `modules/*/app/models`), where a single-table
inheritance class lives.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path

PATH_HELPER = "lib/api/v3/utilities/path_helper.rb"
REPRESENTER = "lib/api/v3/queries/filters/query_filter_instance_representer.rb"
STRATEGY_DIRECTORY = "lib/api/v3/utilities/path_helper"

# The macros the class body of the path helper calls, each with the semantics the reader relies on. A body that
# differs stops the reader: a person reads the new source and updates the rule.
MACRO_DEFINITIONS = {
    "index": (
        "def self.index(name, path = nil) plural_name = name.to_s.pluralize path ||= plural_name "
        'define_singleton_method(plural_name) do RequestStore.store[:"cached_#{plural_name}"] ||= "#{root}/#{path}" '
        "end end"
    ),
    "show": "def self.show(name, path = name) define_singleton_method(name) { |id| build_path(path, id) } end",
    "build_path": 'def self.build_path(name, *kwargs) [root, name.to_s.pluralize, *kwargs].compact.join("/") end',
}
RESOURCES_BODY = "(Array(only) - Array(except)).each do |method| send(method, name) end"
# The macros that name a path of a model, and the macros that name only a form or a schema.
MODEL_MACROS = frozenset({"index", "show"})
FORM_MACROS = frozenset({"create_form", "update_form", "schema"})
MACRO_NAMES = MODEL_MACROS | FORM_MACROS | {"resources", "build_path"}

INLINE_DISPATCH = (
    "path_name = value_object.class.name.demodulize.underscore api_v3_paths.send(path_name, value_object.id) rescue"
)
STRATEGY_DISPATCH = "href: api_v3_paths.path_for_object(value_object),"
PATH_FOR_OBJECT = (
    "def self.path_for_object(object) "
    'strategy = if self.class.const_defined?("API::V3::Utilities::PathHelper::#{object.class}Strategy") '
    '"API::V3::Utilities::PathHelper::#{object.class}Strategy".constantize '
    "else API::V3::Utilities::PathHelper::DefaultStrategy end "
    "send(strategy.path_name_for_object(object), object.id)"
)
DEFAULT_STRATEGY = "def self.path_name_for_object(object) object.class.name.demodulize.underscore end"
STRATEGIES = {
    "Project": (
        "def self.path_name_for_object(object) if object.portfolio? :portfolio elsif object.program? :program "
        "else :project end end"
    ),
}

PRINCIPAL = "Principal"
PRINCIPAL_WITH_PATH = ("User", "Group", "PlaceholderUser")
PRINCIPAL_WITHOUT_HREF = ("AnonymousUser", "DeletedUser", "SystemUser", "ServiceAccount")
# `sti_name` is `nil`: `Principal` never instantiates it from a row, so no stored value is of this class.
PRINCIPAL_NOT_STORED = "Users::InexistentUser"
NOT_STORED_DEFINITION = "def self.sti_name nil end"

ROOT = "{root}"
ID = "{id}"

_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_CLASS = re.compile(r"^(?P<indent>\s*)class ApiV3Path\s*$", re.M)
_DEF = re.compile(r"^def self\.(?P<name>[a-z_]\w*[?!]?)(?P<signature>\(.*)?$")
_MODEL_MACRO_CALL = re.compile(
    r"^(?P<macro>index|show)\s+:(?P<name>\w+)(?:,\s*(?::(?P<symbol>\w+)|\"(?P<text>\w+)\"))?$"
)
_FORM_MACRO_CALL = re.compile(r"^(?P<macro>create_form|update_form|schema)\s+:\w+$")
_RESOURCES_CALL = re.compile(r"^resources\s+:(?P<name>\w+)(?:,\s*(?P<options>.+))?$")
_RESOURCES_OPTION = re.compile(r"(?P<key>except|only):\s*(?::(?P<symbol>\w+)|%i\[(?P<list>[^\]]*)\])")
_RESOURCES_SIGNATURE = re.compile(
    r"^def self\.resources\(name, except: \[\], only: %i\[(?P<only>[\w ]+)\]\) (?P<body>.*) end$"
)
_ALIAS = re.compile(r"^alias\s+:(?P<new>\w+)\s+:(?P<old>\w+)$")
_BLOCK_FORM = re.compile(r"^(?P<indent>\s*)add_api_path\s+:(?P<name>\w+)\s+do(?:\s*\|(?P<params>[^|]*)\|)?\s*$")
_BRACE_FORM = re.compile(
    r"^\s*add_api_path\(:(?P<name>\w+)\)\s*\{(?:\s*\|(?P<params>[^|]*)\|)?\s*(?P<body>.*?)\s*\}\s*$"
)
_FORWARDER = re.compile(r"^(?P<target>[a-z_]\w*)\((?P<argument>\w+)\)$")
_LITERAL = re.compile(r'"((?:[^"\\]|\\.)*)"')
_INTERPOLATION = re.compile(r"#\{([^{}]*)\}")
_SUBCLASS = re.compile(r"^\s*class\s+(?P<name>[A-Z][\w:]*)\s*<\s*(?:::)?(?P<parent>[A-Z][\w:]*)", re.M)


class ValueCollectionError(RuntimeError):
    """A rule the collection of a value rests on does not hold in the sources."""


class UnreadablePathError(ValueCollectionError):
    """A statement of the path helper or a registration the reader has no rule for."""


class MacroChangedError(ValueCollectionError):
    """A macro of the path helper no longer reads as the pinned definition."""


class DispatchChangedError(ValueCollectionError):
    """The dispatch from the model of a value to a path name no longer reads as the pinned one."""


class UnresolvedPathError(ValueCollectionError):
    """A model or a reference names a path that nothing registers."""


class UnsupportedPathBodyError(ValueCollectionError):
    """A registered path that is not `root/<collection>/<id>` or a forwarder to one."""


class AmbiguousPathError(ValueCollectionError):
    """A path name that two registrations define."""


class PrincipalTableError(ValueCollectionError):
    """The table of the subclasses of `Principal` does not match the classes of the release."""


class UnknownPrincipalSubclassError(PrincipalTableError):
    """A subclass of `Principal` the table does not classify."""


def underscore(name: str) -> str:
    return _CAMEL_BOUNDARY.sub("_", name).lower()


def pluralize(word: str) -> str:
    """The plural ActiveSupport builds for the words the path helper names."""
    if re.search(r"(alias|status)$", word):
        return word + "es"
    if re.search(r"([^aeiouy]|qu)y$", word):
        return word[:-1] + "ies"
    if re.search(r"(x|ch|ss|sh)$", word):
        return word + "es"
    if word.endswith("s"):
        return word
    return word + "s"


def _normalise(text: str) -> str:
    code = (line for line in text.splitlines() if not line.lstrip().startswith("#"))
    return " ".join(" ".join(code).split())


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _param_names(parameters: str) -> tuple[str, ...]:
    names: list[str] = []
    depth = 0
    current = ""
    for char in parameters + ",":
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        if char == "," and depth == 0:
            match = re.match(r"[*&]*([a-z_]\w*)", current.strip())
            if match:
                names.append(match.group(1))
            current = ""
        else:
            current += char
    return tuple(names)


@dataclass(frozen=True)
class _Path:
    name: str
    kind: str  # "member" takes the id of a record, "collection" takes nothing
    origin: str
    form: str  # "macro", "def", "alias" or "add_api_path"
    segments: tuple[str, ...] | None = None
    body: str | None = None
    params: tuple[str, ...] = ()


class ValueCollections:
    """The paths of one release and what a model renders as."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._paths: dict[str, _Path] = {}
        self._subclasses: dict[str, tuple[str, Path]] | None = None
        self._read_path_helper()
        self._read_modules()
        self._strategy_dispatch = self._read_dispatch()

    def collections_of(self, model: str) -> frozenset[str]:
        """The collections a value of the model renders in; empty for a class that renders no href."""
        if model == PRINCIPAL:
            return frozenset().union(*(self.collections_of(name) for name in self._principals()[0]))
        if model in PRINCIPAL_WITHOUT_HREF:
            self._require_present(model)
            return frozenset()
        return frozenset(self._collection(name, model) for name in self._path_names(model))

    def no_href_of(self, model: str) -> frozenset[str]:
        """The classes of the model whose value renders `href: nil`."""
        if model == PRINCIPAL:
            return self._principals()[1]
        if model in PRINCIPAL_WITHOUT_HREF:
            self._require_present(model)
            return frozenset({model})
        return frozenset()

    def _require_present(self, model: str) -> None:
        if model not in self._principals()[1]:
            raise UnresolvedPathError(f"{model}: not a subclass of {PRINCIPAL} in this release")

    def _path_names(self, model: str) -> list[str]:
        if model in STRATEGIES and self._strategy_dispatch:
            return re.findall(r":(\w+)", STRATEGIES[model])
        return [underscore(model.rsplit("::", 1)[-1])]

    def _collection(self, name: str, model: str) -> str:
        path = self._paths.get(name)
        if path is None or path.kind != "member":
            raise UnresolvedPathError(f"{model}: no path helper `{name}`")
        segments = self._segments(path)
        if len(segments) != 3 or segments[0] != ROOT or segments[2] != ID or "{" in segments[1]:
            raise UnsupportedPathBodyError(
                f"{path.origin}: `{name}` is {'/'.join(segments)!r}, not {ROOT}/<collection>/{ID}"
            )
        return segments[1]

    def _segments(self, path: _Path) -> tuple[str, ...]:
        if path.segments is not None:
            return path.segments
        body = (path.body or "").strip()
        forwarder = _FORWARDER.match(body)
        if forwarder:
            if path.params != (forwarder["argument"],):
                raise UnsupportedPathBodyError(
                    f"{path.origin}: `{path.name}` forwards `{forwarder['argument']}`, not its own argument"
                )
            target = self._paths.get(forwarder["target"])
            if target is None:
                raise UnresolvedPathError(
                    f"{path.origin}: `{path.name}` forwards to `{forwarder['target']}`, which has no path helper"
                )
            return self._segments(target)
        literals = _LITERAL.findall(body)
        if not body.startswith('"') or any(not query.startswith("?") for query in literals[1:]):
            raise UnsupportedPathBodyError(
                f"{path.origin}: `{path.name}` is neither one path string (plus a query) nor a forwarder"
            )
        return tuple(self._render(literals[0], path).split("/"))

    def _render(self, literal: str, path: _Path) -> str:
        def replace_expression(match: re.Match[str]) -> str:
            expression = match.group(1).strip()
            if expression == "root":
                return ROOT
            if expression in path.params:
                return ID
            if not re.fullmatch(r"[a-z_]\w*", expression):
                raise UnsupportedPathBodyError(f"{path.origin}: `{path.name}` interpolates `{expression}`")
            referenced = self._paths.get(expression)
            if referenced is None:
                raise UnresolvedPathError(
                    f"{path.origin}: `{path.name}` references `{expression}`, which has no path helper"
                )
            return "/".join(self._segments(referenced))

        return _INTERPOLATION.sub(replace_expression, literal)

    def _register(self, path: _Path) -> None:
        existing = self._paths.get(path.name)
        if existing is not None and not (
            existing.form == "macro" and path.form == "def" and existing.origin == path.origin
        ):
            raise AmbiguousPathError(
                f"`{path.name}` is registered twice: {existing.origin} ({existing.form}) and {path.origin} ({path.form})"
            )
        self._paths[path.name] = path

    # -- the path helper of the core ---------------------------------------------------------------------------------

    def _read_path_helper(self) -> None:
        lines = (self.root / PATH_HELPER).read_text().splitlines()
        defaults = self._pin_macros(lines)
        start = self._class_start(lines)
        end = self._block_end(lines, start)
        body_indent = _indent(lines[start]) + 2
        index = start + 1
        while index < end:
            stripped = lines[index].strip()
            if not stripped or stripped.startswith("#") or _indent(lines[index]) != body_indent or stripped == "end":
                index += 1
            else:
                index = self._statement(lines, index, body_indent, defaults)

    @staticmethod
    def _block_end(lines: list[str], start: int) -> int:
        end = next(
            (
                i
                for i in range(start + 1, len(lines))
                if _indent(lines[i]) == _indent(lines[start]) and lines[i].strip() == "end"
            ),
            None,
        )
        if end is None:
            raise UnreadablePathError(f"{PATH_HELPER}: the block that starts at `{lines[start].strip()}` does not end")
        return end

    def _class_start(self, lines: list[str]) -> int:
        found = [i for i, line in enumerate(lines) if _CLASS.match(line)]
        if len(found) != 1:
            raise UnreadablePathError(f"{PATH_HELPER}: expected one `class ApiV3Path`, found {len(found)}")
        return found[0]

    def _pin_macros(self, lines: list[str]) -> list[str]:
        def definition(name: str) -> str:
            start = next((i for i, line in enumerate(lines) if line.lstrip().startswith(f"def self.{name}(")), None)
            end = next((i for i, line in enumerate(lines) if line.strip() == f"private_class_method :{name}"), None)
            if start is None or end is None or end < start:
                raise MacroChangedError(f"{PATH_HELPER}: the macro `{name}` is not defined and made private")
            return _normalise("\n".join(lines[start:end]))

        for name, pinned in MACRO_DEFINITIONS.items():
            if definition(name) != pinned:
                raise MacroChangedError(f"{PATH_HELPER}: the macro `{name}` no longer reads as the pinned definition")
        resources = _RESOURCES_SIGNATURE.match(definition("resources"))
        if resources is None or resources["body"] != RESOURCES_BODY:
            raise MacroChangedError(f"{PATH_HELPER}: the macro `resources` no longer reads as the pinned definition")
        defaults = resources["only"].split()
        unknown = sorted(set(defaults) - MODEL_MACROS - FORM_MACROS)
        if unknown:
            raise UnreadablePathError(f"{PATH_HELPER}: `resources` runs {unknown}, which the reader has no rule for")
        return defaults

    def _statement(self, lines: list[str], index: int, body_indent: int, defaults: list[str]) -> int:
        """Handle the statement that starts at `lines[index]`; the index of the first line after it."""
        stripped = lines[index].strip()
        if stripped.startswith("def self."):
            return self._definition(lines, index, body_indent)
        if stripped == "class << self":
            return self._singleton_class(lines, index)
        if stripped.startswith(("private_class_method ", "include ", "extend ")):
            return index + 1
        model = _MODEL_MACRO_CALL.match(stripped)
        if model:
            self._macro(model["macro"], model["name"], model["symbol"] or model["text"])
            return index + 1
        if _FORM_MACRO_CALL.match(stripped):
            return index + 1
        resources = _RESOURCES_CALL.match(stripped)
        if resources:
            self._resources(resources["name"], resources["options"] or "", defaults)
            return index + 1
        raise UnreadablePathError(f"{PATH_HELPER}: a statement the reader has no rule for: {stripped}")

    def _macro(self, macro: str, name: str, path: str | None) -> None:
        if macro == "show":
            segments = (ROOT, pluralize(path or name), ID)
            self._register(_Path(name, "member", PATH_HELPER, "macro", segments))
        else:
            plural = pluralize(name)
            self._register(_Path(plural, "collection", PATH_HELPER, "macro", (ROOT, path or plural)))

    def _resources(self, name: str, options: str, defaults: list[str]) -> None:
        given = {m["key"]: (m["symbol"] or m["list"]).split() for m in _RESOURCES_OPTION.finditer(options)}
        if _RESOURCES_OPTION.sub("", options).strip(" ,"):
            raise UnreadablePathError(f"{PATH_HELPER}: `resources :{name}` has options the reader has no rule for")
        unknown = sorted((set(given.get("only", [])) | set(given.get("except", []))) - MODEL_MACROS - FORM_MACROS)
        if unknown:
            raise UnreadablePathError(
                f"{PATH_HELPER}: `resources :{name}` names {unknown}, which the reader has no rule for"
            )
        for macro in [m for m in given.get("only", defaults) if m not in given.get("except", [])]:
            if macro in MODEL_MACROS:
                self._macro(macro, name, None)

    def _definition(self, lines: list[str], index: int, body_indent: int) -> int:
        signature = lines[index].strip()
        end = index
        while signature.count("(") != signature.count(")"):
            end += 1
            signature += " " + lines[end].strip()
        match = _DEF.match(signature)
        if match is None:
            raise UnreadablePathError(f"{PATH_HELPER}: a definition the reader has no rule for: {signature}")
        close = next(
            (i for i in range(end + 1, len(lines)) if lines[i].strip() == "end" and _indent(lines[i]) == body_indent),
            None,
        )
        if close is None:
            raise UnreadablePathError(f"{PATH_HELPER}: the definition of `{match['name']}` does not end")
        if match["name"] not in MACRO_NAMES:
            params = _param_names(match["signature"][1:-1] if match["signature"] else "")
            body = "\n".join(line.strip() for line in lines[end + 1 : close])
            kind = "member" if params else "collection"
            self._register(_Path(match["name"], kind, PATH_HELPER, "def", None, body, params))
        return close + 1

    def _singleton_class(self, lines: list[str], index: int) -> int:
        end = self._block_end(lines, index)
        for line in lines[index + 1 : end]:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            alias = _ALIAS.match(stripped)
            if alias is None:
                raise UnreadablePathError(
                    f"{PATH_HELPER}: a statement of `class << self` the reader has no rule for: {stripped}"
                )
            target = self._paths.get(alias["old"])
            if target is None:
                raise UnresolvedPathError(
                    f"{PATH_HELPER}: `{alias['new']}` is an alias of `{alias['old']}`, which has no path helper"
                )
            self._register(replace(target, name=alias["new"], form="alias"))
        return end + 1

    # -- the modules --------------------------------------------------------------------------------------------------

    def _read_modules(self) -> None:
        for file in sorted(self.root.glob("modules/*/lib/**/*.rb")):
            text = file.read_text()
            if "add_api_path" not in text:
                continue
            origin = file.relative_to(self.root).as_posix()
            lines = text.splitlines()
            index = 0
            while index < len(lines):
                line = lines[index]
                index += 1
                if "add_api_path" not in line or line.lstrip().startswith("#"):
                    continue
                block = _BLOCK_FORM.match(line)
                brace = _BRACE_FORM.match(line)
                if block:
                    close = next(
                        (
                            i
                            for i in range(index, len(lines))
                            if lines[i].strip() == "end" and _indent(lines[i]) == _indent(line)
                        ),
                        None,
                    )
                    if close is None:
                        raise UnreadablePathError(f"{origin}: the registration of `{block['name']}` does not end")
                    body = "\n".join(part.strip() for part in lines[index:close] if not part.lstrip().startswith("#"))
                    index = close + 1
                    match = block
                elif brace:
                    match, body = brace, brace["body"]
                else:
                    raise UnreadablePathError(f"{origin}: a registration the reader has no rule for: {line.strip()}")
                params = _param_names(match["params"] or "")
                self._register(
                    _Path(
                        match["name"], "member" if params else "collection", origin, "add_api_path", None, body, params
                    )
                )

    # -- the dispatch of the release ---------------------------------------------------------------------------------

    def _read_dispatch(self) -> bool:
        """Whether the release dispatches through strategies (from 17.4) rather than inline; the pinned parts of the
        one that applies are checked."""
        representer = _normalise((self.root / REPRESENTER).read_text())
        inline, strategy = INLINE_DISPATCH in representer, STRATEGY_DISPATCH in representer
        if inline and strategy:
            raise DispatchChangedError(f"{REPRESENTER}: matches both the inline dispatch and path_for_object")
        if not (inline or strategy):
            raise DispatchChangedError(f"{REPRESENTER}: matches neither the inline dispatch nor path_for_object")
        if inline:
            return False
        helper = _normalise((self.root / PATH_HELPER).read_text())
        if PATH_FOR_OBJECT not in helper:
            raise DispatchChangedError(f"{PATH_HELPER}: path_for_object no longer reads as the pinned definition")
        expected = {"default_strategy.rb": DEFAULT_STRATEGY} | {
            f"{'/'.join(underscore(part) for part in model.split('::'))}_strategy.rb": body
            for model, body in STRATEGIES.items()
        }
        found = {
            p.relative_to(self.root / STRATEGY_DIRECTORY).as_posix(): p
            for p in (self.root / STRATEGY_DIRECTORY).rglob("*_strategy.rb")
        }
        if set(found) != set(expected):
            raise DispatchChangedError(f"{STRATEGY_DIRECTORY}: strategies {sorted(found)}, pinned {sorted(expected)}")
        for file, body in expected.items():
            if body not in _normalise(found[file].read_text()):
                name = "".join(word.capitalize() for word in file.removesuffix(".rb").split("_"))
                raise DispatchChangedError(
                    f"{STRATEGY_DIRECTORY}/{file}: {name} no longer reads as the pinned definition"
                )
        return True

    # -- the principals -----------------------------------------------------------------------------------------------

    def _principals(self) -> tuple[list[str], frozenset[str]]:
        """(the subclasses of `Principal` that have a path helper, those that render no href) of this release."""
        if self._subclasses is None:
            self._subclasses = self._scan_subclasses()
        present = set(self._subclasses)
        unknown = present - set(PRINCIPAL_WITH_PATH) - set(PRINCIPAL_WITHOUT_HREF) - {PRINCIPAL_NOT_STORED}
        if unknown:
            raise UnknownPrincipalSubclassError(
                f"subclasses of {PRINCIPAL} the table does not classify: {sorted(unknown)}"
            )
        if PRINCIPAL_NOT_STORED in present:
            file = self._subclasses[PRINCIPAL_NOT_STORED][1]
            if NOT_STORED_DEFINITION not in _normalise(file.read_text()):
                raise UnknownPrincipalSubclassError(f"{PRINCIPAL_NOT_STORED}: `sti_name` is no longer nil")
        without_href = [name for name in PRINCIPAL_WITHOUT_HREF if name in present]
        for name in without_href:
            if underscore(name) in self._paths:
                raise PrincipalTableError(
                    f"{name} is recorded as rendering no href but `{underscore(name)}` has a path helper"
                )
        return [name for name in PRINCIPAL_WITH_PATH if name in present], frozenset(without_href)

    def _scan_subclasses(self) -> dict[str, tuple[str, Path]]:
        """The descendants of `Principal`, each by the constant its file defines: a class written relative to a module
        (`class User < ListOptional` inside `Queries::...`) must not take the name of the model."""
        parents: dict[str, tuple[str, Path]] = {}
        for pattern in ("app/models/**/*.rb", "modules/*/app/models/**/*.rb"):
            for file in sorted(self.root.glob(pattern)):
                match = _SUBCLASS.search(file.read_text())
                if match:
                    parents[self._declared_class(file)] = (match["parent"], file)
        known = {PRINCIPAL}
        grown = True
        while grown:
            grown = False
            for name, (parent, _) in parents.items():
                if parent in known and name not in known:
                    known.add(name)
                    grown = True
        return {name: parents[name] for name in known - {PRINCIPAL}}

    def _declared_class(self, file: Path) -> str:
        """The constant Zeitwerk expects in `file` (`app/models/users/inexistent_user.rb` is `Users::InexistentUser`)."""
        parts = file.relative_to(self.root).parts
        rest = parts[2:] if parts[0] == "modules" else parts
        segments = rest[2:] if rest[0] == "app" else rest[1:]
        return "::".join(
            "".join(word.capitalize() for word in part.removesuffix(".rb").split("_")) for part in segments
        )


def value_collections(root: Path, models: Iterable[str]) -> dict[str, frozenset[str]]:
    """The collections each model renders in on one release checkout."""
    reader = ValueCollections(root)
    return {model: reader.collections_of(model) for model in models}
