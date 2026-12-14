"""The operators a stored work package filter can carry, read from one pinned OpenProject checkout.

A filter gets its operators the way the server resolves them (`Queries::Filters::Base#available_operators`): the
nearest `available_operators` override (a literal list of operator classes) or `type_strategy` override in Ruby lookup
order (the class, its included modules last first, then its superclass), else the strategy that the filter's `type`
names in `Queries::Filters::STRATEGIES`. A strategy lists operator symbols (`supported_operators`) and maps each to an
operator class (`operator_map`: the global `Queries::Operators::OPERATORS`, then the additions and replacements of
every strategy along its superclass chain); a symbol the map does not know is dropped, like the server's `slice`.

The filter of a custom field has no fixed operators: its format picks a subfilter, a `type` and a strategy table. The
reader follows that dispatch per registered format (`config/initializers/custom_field_format.rb`).

Stated boundary: the reader knows the forms the pinned releases use, and every other form is recorded in `problems`
(the snapshot pins that list empty), never read as a default. What an operator class reads in SQL is a judgement made
in `stored_query_policy`, not read here. A module that no file defines (a Rails or Ruby constant) is not a source of
operators; the unresolved ancestors of the registered filters are pinned separately.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

_CLASS_LINE = re.compile(r"^\s*class\s+([\w:]+)(?:\s*<\s*((?:::)?[A-Z][\w:]*))?", re.M)
_INCLUDE = re.compile(r"^\s*include\s+((?:::)?[A-Z][\w:]*)", re.M)
_SET_SYMBOL = re.compile(r"^\s*set_symbol\s+(\S+)\s*$", re.M)
_OPERATOR_CONSTANT = re.compile(r"(?<![\w:])(?:::)?(Queries::Operators::[A-Z][\w:]*)")
_STRATEGY_CONSTANT = r"(?:::)?(Queries::Filters::Strategies::[A-Z][\w:]*)"
_TYPE_STRATEGY_BODY = re.compile(rf"\s*@type_strategy\s*\|\|=\s*{_STRATEGY_CONSTANT}\.new[ (]+self\)?\s*")
_GENERIC_TYPE_STRATEGY = re.compile(r"\s*@type_strategy\s*\|\|=\s*type_strategy_class\.new\(self\)\s*")
_GENERIC_STRATEGY_CLASS = re.compile(r"\s*strategies\[type\]\s*\|\|\s*strategies\[:inexistent\]\s*")
_PARAMETERS = re.compile(r"(?:\(\s*\w*(?:\s*,\s*\w+)*\s*\))?")
_MAP_ASSIGNMENT = re.compile(r"super_value\[\"([^\"]+)\"\]\s*=\s*((?:::)?[A-Z][\w:]*)")
_MAP_PAIR = re.compile(r"\"([^\"]+)\"\s*=>\s*((?:::)?[A-Z][\w:]*),?")
# The three whole-body shapes an `operator_map` override takes: first line, last line, and the pattern of every line between.
_MAP_SHAPES = (
    ("super_value = super.dup", "super_value", _MAP_ASSIGNMENT),
    ("super.dup.tap do |super_value|", "end", _MAP_ASSIGNMENT),
    ("super.dup.merge(", ")", _MAP_PAIR),
)

_RELATION_CONSTANT = re.compile(r"^\s*(TYPE_[A-Z]+)\s*=\s*\"(\w+)\"", re.M)
_RELATION_TYPE_KEY = re.compile(r"^ {4}(TYPE_[A-Z]+) => \{", re.M)
_STRATEGIES_ENTRY = re.compile(r"^\s*(\w+):\s*(?:::)?Queries::Filters::Strategies::([A-Z][\w:]*),?\s*$", re.M)
_STRATEGY_CONDITIONAL = re.compile(
    rf"(\w+):\s*if custom_field\.field_format == \"(\w+)\"\s*{_STRATEGY_CONSTANT}\s*else\s*{_STRATEGY_CONSTANT}\s*end,?"
)
_STRATEGY_NOISE = {
    "",
    "{",
    "}",
    "strategies = Queries::Filters::STRATEGIES.dup",
    "strategies",
    "**Queries::Filters::STRATEGIES",
}
_REGISTRY = "config/initializers/custom_field_format.rb"
_REGISTRATIONS = (
    re.compile(r"^\s*formats\.register\(\s*\"(\w+)\""),
    re.compile(r"^\s*fields\.register\s+OpenProject::CustomFieldFormat\.new\(\s*\"(\w+)\""),
)
_WHEN = re.compile(r"^when\s+((?:\"\w+\"\s*,?\s*)+)$")
_SUBFILTER = re.compile(r"(?:::)?Queries::Filters::Shared::CustomFields::\w+")
# The class whose own behaviour is the default every filter starts from (`type_strategy` by `type`).
_STOP_ANCESTORS = {"Queries::Filters::Base"}
_STOP_STRATEGY = {"Queries::Filters::Strategies::BaseStrategy"}


class Source(Protocol):
    """The part of one pinned checkout this module reads (`query_filter_keys.Checkout`)."""

    root: Path

    def resolve(self, constant: str, *, namespaces: tuple[str, ...] = ()) -> Path: ...

    def declared_class(self, path: Path) -> str: ...


@dataclass(frozen=True)
class Operators:
    """The operator symbols of one filter and, per symbol, the operator classes the server runs for it."""

    classes: dict[str, frozenset[str]]

    @property
    def symbols(self) -> frozenset[str]:
        return frozenset(self.classes)


@dataclass(frozen=True)
class FormatFacts:
    """What one custom field format dispatches to in one release."""

    subfilter: str
    type: str | None
    strategy: str
    operators: Operators


def _namespaces(declared: str) -> tuple[str, ...]:
    segments = declared.split("::")[:-1]
    return tuple("::".join(segments[:n]) for n in range(len(segments), 0, -1))


def _without_comments(text: str) -> str:
    return re.sub(r"^\s*#.*$", "", text, flags=re.M)


def _split_top_level(text: str, separator: str) -> list[str]:
    """Split on `separator` outside quotes and brackets (an operator symbol such as `"t+"` holds a plus)."""
    parts: list[str] = []
    depth = 0
    quote = False
    start = 0
    for index, char in enumerate(text):
        if char == '"':
            quote = not quote
        elif quote:
            continue
        elif char in "[(":
            depth += 1
        elif char in "])":
            depth -= 1
        elif depth == 0 and char == separator:
            parts.append(text[start:index].strip())
            start = index + 1
    parts.append(text[start:].strip())
    return [part for part in parts if part]


def _assignment(text: str, pattern: str) -> str | None:
    """The expression after the first line matching `pattern` (a name and `=`), over as many lines as its brackets,
    a trailing `+` and a following line that starts with a method call need."""
    match = re.search(pattern, _without_comments(text), re.M)
    if match is None:
        return None
    lines = _without_comments(text)[match.end() :].split("\n")
    expression = ""
    for index, line in enumerate(lines):
        expression += line.strip()
        balanced = sum(expression.count(c) for c in "[(") == sum(expression.count(c) for c in "])")
        following = next((later.strip() for later in lines[index + 1 :] if later.strip()), "")
        if balanced and not expression.endswith(("+", ",")) and not following.startswith((".", "&.")):
            break
        expression += " "
    return expression.strip()


def _method_body(text: str, name: str) -> str | None:
    """The body of the first `def name` in `text` (up to the `end` at the indentation of the `def`), comments
    removed. Whatever follows the name on the `def` line besides a parameter list (a `;` statement) is the first line
    of the body, so no form check accepts it."""
    text = _without_comments(text)
    start = re.search(rf"^([ \t]*)def {re.escape(name)}\b([^\n]*)\n", text, re.M)
    if start is None:
        return None
    body = text[start.end() :]
    stop = re.search(rf"^{start.group(1)}end\b", body, re.M)
    suffix = start.group(2).strip()
    return ("" if _PARAMETERS.fullmatch(suffix) else suffix + "\n") + (body[: stop.start()] if stop else body)


class OperatorReader:
    """The operators of the filters and custom field formats of one checkout. `problems` lists every form no rule
    reads."""

    def __init__(self, source: Source) -> None:
        self.source = source
        self.problems: list[str] = []
        self._symbols: dict[str, str | None] = {}
        self._relation_constants, self._relation_types = self._read_relation()
        self._global_map = self._read_global_map()
        self._strategy_table = self._read_strategy_table()

    def _problem(self, message: str) -> None:
        if message not in self.problems:
            self.problems.append(message)

    def _text(self, relative: str) -> str | None:
        path = self.source.root / relative
        return path.read_text() if path.is_file() else None

    def _canonical(self, constant: str, namespaces: tuple[str, ...]) -> str | None:
        try:
            return self.source.declared_class(self.source.resolve(constant, namespaces=namespaces))
        except RuntimeError:
            return None

    def _source_of(self, declared: str) -> str:
        return self.source.resolve(declared).read_text()

    def _lineage(self, declared: str, *, stop: set[str]) -> list[str]:
        """The class and its ancestors in Ruby lookup order: the class, its included modules last first (each with
        its own), then the superclass. A module or class no file defines is skipped."""
        seen: list[str] = []

        def visit(name: str) -> None:
            if name in seen or name in stop:
                return
            seen.append(name)
            text = self._source_of(name)
            scopes = _namespaces(name)
            for included in reversed(_INCLUDE.findall(text)):
                resolved = self._canonical(included, scopes)
                if resolved is not None:
                    visit(resolved)
            parent = _CLASS_LINE.search(text)
            if parent and parent.group(2):
                resolved = self._canonical(parent.group(2), scopes)
                if resolved is not None:
                    visit(resolved)

        visit(declared)
        return seen

    # --- relation types and operator classes ----------------------------------------------------------------

    def _read_relation(self) -> tuple[dict[str, str], list[str]]:
        text = self._text("app/models/relation.rb")
        if text is None:
            self._problem("relation.rb is missing")
            return {}, []
        constants = dict(_RELATION_CONSTANT.findall(text))
        block = re.search(r"^\s*TYPES\s*=\s*\{(.*?)^\s*\}\.freeze", text, re.M | re.S)
        keys = [constants[name] for name in _RELATION_TYPE_KEY.findall(block.group(1))] if block else []
        if not keys:
            self._problem("relation.rb: TYPES")
        return constants, keys

    def _relation_symbol(self, name: str, source: str) -> str | None:
        found = self._relation_constants.get(name)
        if found is None:
            self._problem(f"{source}: relation constant {name}")
        return found

    def operator_symbol(self, declared: str) -> str | None:
        """The symbol an operator class stands for: its own `set_symbol`, else its superclass's."""
        if declared in self._symbols:
            return self._symbols[declared]
        self._symbols[declared] = None
        text = self._source_of(declared)
        symbol: str | None = None
        match = _SET_SYMBOL.search(text)
        if match:
            literal = re.fullmatch(r"\"([^\"]+)\"", match.group(1))
            relation = re.fullmatch(r"(?:::)?Relation::(TYPE_[A-Z]+)", match.group(1))
            if literal:
                symbol = literal.group(1)
            elif relation:
                symbol = self._relation_symbol(relation.group(1), declared)
            else:
                self._problem(f"{declared}: set_symbol {match.group(1)}")
        else:
            parent = _CLASS_LINE.search(text)
            resolved = self._canonical(parent.group(2), _namespaces(declared)) if parent and parent.group(2) else None
            if resolved is not None and resolved != "Queries::Operators::Base":
                symbol = self.operator_symbol(resolved)
            if symbol is None:
                self._problem(f"{declared}: no operator symbol")
        self._symbols[declared] = symbol
        return symbol

    def _operator_class(self, name: str, scopes: tuple[str, ...], source: str) -> tuple[str, str] | None:
        declared = self._canonical(name, scopes)
        symbol = self.operator_symbol(declared) if declared else None
        if declared is None or symbol is None:
            self._problem(f"{source}: operator class {name}")
            return None
        return symbol, declared

    def _read_global_map(self) -> dict[str, str]:
        text = self._text("app/models/queries/operators.rb") or ""
        block = re.search(r"OPERATORS\s*=\s*\[(.*?)\]\.index_by\s*\{\s*\|o\|\s*o\.symbol\.to_s\s*\}", text, re.S)
        if block is None:
            self._problem("operators.rb: OPERATORS")
            return {}
        mapping: dict[str, str] = {}
        for name in _OPERATOR_CONSTANT.findall(block.group(1)):
            found = self._operator_class(name, (), "operators.rb")
            if found:
                mapping[found[0]] = found[1]
        return mapping

    def _read_strategy_table(self) -> dict[str, str]:
        text = self._text("app/models/queries/filters.rb") or ""
        block = re.search(r"STRATEGIES\s*=\s*\{(.*?)\}\.freeze", text, re.S)
        if block is None:
            self._problem("filters.rb: STRATEGIES")
            return {}
        return {
            name: f"Queries::Filters::Strategies::{constant}"
            for name, constant in _STRATEGIES_ENTRY.findall(block.group(1))
        }

    # --- strategies -----------------------------------------------------------------------------------------

    def _supported(self, declared: str) -> list[str] | None:
        """The `supported_operators` the strategy ends up with: the nearest assignment of its own, of a module it
        includes (the `included` hook of `Numeric`) or of a superclass."""
        for current in self._lineage(declared, stop=_STOP_STRATEGY):
            expression = _assignment(self._source_of(current), r"^\s*(?:self|base)\.supported_operators\s*=")
            if expression is not None:
                return self._evaluate_supported(expression, current)
        self._problem(f"{declared}: no supported_operators")
        return None

    def _evaluate_supported(self, expression: str, source: str) -> list[str] | None:
        symbols: list[str] = []
        for term in _split_top_level(expression, "+"):
            if term.startswith("%w"):
                words = re.fullmatch(r"%w\[([^\]]*)\]", term)
                if words is None:
                    self._problem(f"{source}: supported_operators term {term}")
                    return None
                symbols += words.group(1).split()
            elif term.startswith("["):
                for item in _split_top_level(term[1:-1], ","):
                    literal = re.fullmatch(r"\"([^\"]+)\"", item)
                    relation = re.fullmatch(r"(?:::)?Relation::(TYPE_[A-Z]+)", item)
                    if literal:
                        symbols.append(literal.group(1))
                    elif relation and (found := self._relation_symbol(relation.group(1), source)):
                        symbols.append(found)
                    else:
                        self._problem(f"{source}: supported_operators item {item}")
                        return None
            elif term in {"::Relation::TYPES.keys", "Relation::TYPES.keys"}:
                symbols += self._relation_types
            elif match := re.fullmatch(r"([A-Z][\w:]*)\.supported_operators", term):
                other = self._canonical(match.group(1), _namespaces(source))
                inherited = self._supported(other) if other else None
                if inherited is None:
                    self._problem(f"{source}: supported_operators of {match.group(1)}")
                    return None
                symbols += inherited
            else:
                self._problem(f"{source}: supported_operators term {term}")
                return None
        return symbols

    def _map_edits(self, declared: str) -> dict[str, str]:
        body = _method_body(self._source_of(declared), "operator_map")
        if body is None:
            return {}
        lines = [stripped for raw in body.splitlines() if (stripped := raw.strip())]
        if not any("super.dup" in line for line in lines):
            self._problem(f"{declared}: operator_map form")
            return {}
        shape = next(((first, last, edit) for first, last, edit in _MAP_SHAPES if lines[0] == first), None)
        if shape is None or len(lines) < 2 or lines[-1] != shape[1]:
            self._problem(f"{declared}: operator_map form {lines[0]}")
            return {}
        edits: dict[str, str] = {}
        for line in lines[1:-1]:
            edit = shape[2].fullmatch(line)
            found = self._operator_class(edit.group(2), ("Queries::Operators",), declared) if edit else None
            if edit is None or found is None:
                self._problem(f"{declared}: operator_map line {line}")
                return {}
            edits[edit.group(1)] = found[1]
        if not edits:
            self._problem(f"{declared}: operator_map without edits")
        return edits

    def strategy_operators(self, declared: str) -> Operators | None:
        """The operator classes a strategy offers, by symbol."""
        supported = self._supported(declared)
        if supported is None:
            return None
        mapping = dict(self._global_map)
        for current in reversed(self._lineage(declared, stop=_STOP_STRATEGY)):
            mapping.update(self._map_edits(current))
        return Operators({symbol: frozenset({mapping[symbol]}) for symbol in supported if symbol in mapping})

    # --- filters --------------------------------------------------------------------------------------------

    def filter_operators(self, declared: str, kind: str | None) -> Operators | None:
        """The operators of the filter class `declared` whose `type` is `kind` (None: a base class decides)."""
        lineage = self._lineage(declared, stop=_STOP_ANCESTORS)
        for current in lineage:
            available = _method_body(self._source_of(current), "available_operators")
            if available is not None:
                return self._literal_operators(available, current)
        for current in lineage:
            override = _method_body(self._source_of(current), "type_strategy")
            if override is not None:
                match = _TYPE_STRATEGY_BODY.fullmatch(override)
                if match is None:
                    self._problem(f"{current}: type_strategy form")
                    return None
                return self.strategy_operators(match.group(1))
        if kind is None:
            self._problem(f"{declared}: no type and no operator override")
            return None
        strategy = self._strategy_table.get(kind)
        if strategy is None:
            self._problem(f"{declared}: no strategy for type {kind}")
            return None
        return self.strategy_operators(strategy)

    def _literal_operators(self, body: str, source: str) -> Operators | None:
        if re.sub(r"[\s,\[\]]", "", _OPERATOR_CONSTANT.sub("", body)):
            self._problem(f"{source}: available_operators form")
            return None
        classes: dict[str, set[str]] = {}
        for name in _OPERATOR_CONSTANT.findall(body):
            found = self._operator_class(name, (), source)
            if found is None:
                return None
            classes.setdefault(found[0], set()).add(found[1])
        return Operators({symbol: frozenset(found) for symbol, found in classes.items()})

    # --- custom field formats -------------------------------------------------------------------------------

    def formats(self) -> list[str]:
        """The formats the registry registers, in file order."""
        text = self._text(_REGISTRY)
        if text is None:
            self._problem(f"{_REGISTRY} is missing")
            return []
        found: list[str] = []
        for line in text.splitlines():
            if line.lstrip().startswith("#") or ".register" not in line:
                continue
            matches = [m.group(1) for pattern in _REGISTRATIONS if (m := pattern.match(line))]
            if matches:
                found += matches
            else:
                self._problem(f"{_REGISTRY}: {line.strip()}")
        return found

    def custom_field_formats(self) -> dict[str, FormatFacts]:
        """Per registered format: the subfilter, `type` and strategy its dispatch ends in, and the operators."""
        dispatch = self._subfilter_dispatch()
        result: dict[str, FormatFacts] = {}
        for name in self.formats():
            facts = self._format_facts(name, dispatch(name)) if dispatch else None
            if facts is not None:
                result[name] = facts
        return result

    def _subfilter_dispatch(self) -> Callable[[str], str] | None:
        body = _method_body(
            self._text("app/models/queries/filters/shared/custom_field_filter.rb") or "", "subfilter_class"
        )
        if body is None:
            self._problem("custom_field_filter.rb: subfilter_class")
            return None
        cases: list[tuple[list[str], str]] = []
        default: str | None = None
        branch: list[str] | None = None
        for line in (raw.strip() for raw in body.splitlines()):
            when = _WHEN.match(line)
            if when:
                branch = re.findall(r"\"(\w+)\"", when.group(1))
            elif line == "else":
                branch = []
            elif _SUBFILTER.fullmatch(line) and branch is not None:
                resolved = self._canonical(line, ())
                if resolved is None:
                    self._problem(f"subfilter_class: {line}")
                elif branch:
                    cases.append((branch, resolved))
                else:
                    default = resolved
            elif line not in {"", "case custom_field.field_format", "end"}:
                self._problem(f"subfilter_class form: {line}")
        if default is None:
            self._problem("subfilter_class: no else branch")
            return None
        fallback = default
        return lambda name: next((sub for formats, sub in cases if name in formats), fallback)

    def _format_facts(self, name: str, subfilter: str) -> FormatFacts | None:
        lineage = self._lineage(subfilter, stop=_STOP_ANCESTORS)
        for current in lineage:
            override = _method_body(self._source_of(current), "type_strategy")
            if override is None:
                continue
            literal = _TYPE_STRATEGY_BODY.fullmatch(override)
            if literal:
                return FormatFacts(subfilter, None, literal.group(1), self._operators_of(literal.group(1)))
            if not _GENERIC_TYPE_STRATEGY.fullmatch(override):
                self._problem(f"{current}: type_strategy form")
                return None
            break
        kind = self._format_type(name, lineage)
        strategy = self._format_strategy(name, lineage, kind)
        if strategy is None:
            return None
        return FormatFacts(subfilter, kind, strategy, self._operators_of(strategy))

    def _operators_of(self, strategy: str) -> Operators:
        return self.strategy_operators(strategy) or Operators({})

    def _nearest(self, lineage: list[str], method: str) -> tuple[str, str] | None:
        for current in lineage:
            body = _method_body(self._source_of(current), method)
            if body is not None:
                return current, body
        self._problem(f"{lineage[0]}: no {method}")
        return None

    def _format_type(self, name: str, lineage: list[str]) -> str | None:
        found = self._nearest(lineage, "type")
        if found is None:
            return None
        source, body = found
        literal = re.fullmatch(r"\s*:(\w+)\s*", body)
        if literal:
            return literal.group(1)
        lines = [line.strip() for line in body.strip().splitlines()]
        if not lines or lines[0] != "case custom_field.field_format":
            self._problem(f"{source}: type form")
            return None
        branch: list[str] | None = None
        by_branch: list[tuple[list[str], str]] = []
        for line in lines[1:]:
            when = _WHEN.match(line)
            if when:
                branch = re.findall(r"\"(\w+)\"", when.group(1))
            elif line == "else":
                branch = []
            elif re.fullmatch(r":\w+", line) and branch is not None:
                by_branch.append((branch, line[1:]))
            elif line != "end":
                self._problem(f"{source}: type form {line}")
                return None
        named = next((value for formats, value in by_branch if name in formats), None)
        return named or next((value for formats, value in by_branch if not formats), None)

    def _format_strategy(self, name: str, lineage: list[str], kind: str | None) -> str | None:
        found = self._nearest(lineage, "type_strategy_class")
        if found is None:
            return None
        source, body = found
        literal = re.fullmatch(rf"\s*{_STRATEGY_CONSTANT}\s*", body)
        if literal:
            return literal.group(1)
        if not _GENERIC_STRATEGY_CLASS.fullmatch(body) or kind is None:
            self._problem(f"{source}: type_strategy_class form")
            return None
        table = self._format_strategies(name, lineage)
        return table.get(kind) or table.get("inexistent")

    def _format_strategies(self, name: str, lineage: list[str]) -> dict[str, str]:
        found = self._nearest(lineage, "strategies")
        if found is None:
            return {}
        source, body = found
        table = dict(self._strategy_table)
        for key, format_name, when_true, otherwise in _STRATEGY_CONDITIONAL.findall(body):
            table[key] = when_true if name == format_name else otherwise
        for raw in _STRATEGY_CONDITIONAL.sub("", body).splitlines():
            line = raw.strip().rstrip(",")
            plain = re.fullmatch(rf"(?:strategies\[:(\w+)\]\s*=\s*|(\w+):\s*){_STRATEGY_CONSTANT}", line)
            if plain:
                table[plain.group(1) or plain.group(2)] = plain.group(3)
            elif line not in _STRATEGY_NOISE:
                self._problem(f"{source}: strategies form {line}")
        return table
