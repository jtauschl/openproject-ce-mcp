#!/usr/bin/env python3
"""What the project sorts that read other entities order by, read from the pinned OpenProject sources.

`latest_activity_at`, `required_disk_space` and `project_phase_<id>` order projects by values other entities show
(`app/policies/project_query_policy.py` judges them by `project_columns.OTHER_ENTITY_OWNERS_OF_COLUMN`). The owner
rows were judged on three facts of the server, which this tool pins per pinned release in a committed snapshot
(`project_orders.json`):

- the providers of the latest activity: every `OpenProject::ProjectLatestActivity.register` call with the model, the
  attribute (the default is read from the signature of `register`, never written here), the chain and the project
  id attribute;
- the definitions the rows were judged on, as whole normalised bodies (full-line comments and blank lines removed):
  the consumption of the registered set, the order classes of the three sorts, the two storage SQL methods, the
  phase representer, and the default order of a work package list with the `id` sort entry;
- which releases carry which variant of each body.

    python tools/api-check/project_orders.py --check   # exit 1 when the snapshot is stale
    python tools/api-check/project_orders.py --write   # rewrite the snapshot after fetch-sources.sh

Stated boundary: a registration is looked for in `config/initializers/activity.rb` and in the module engines
(`modules/*/lib/**/engine.rb`); a later release that registers a provider elsewhere is missed until the globs are
widened (the pinned consumption bodies make a changed consumption visible, not a new registration site). A call this
tool cannot read, or a signature without a default for `attribute`, is an error, not a skip. A body is found by its
header line and the first following line that is the same indentation as the header and closes it; a source layout
that differs from that is an error. A pinned body that changes between releases is recorded as a second variant; a
test compares the shipped owner tables with the snapshot, and a body that changed forces a new judgement of the row
it backs.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import error_keys  # noqa: E402
import op_sources  # noqa: E402

SNAPSHOT = Path(__file__).resolve().parent / "project_orders.json"

REGISTRATION_FILES = ("config/initializers/activity.rb",)
REGISTRATION_GLOBS = ("modules/*/lib/**/engine.rb",)
SIGNATURE_FILE = "config/constants/open_project/project_latest_activity.rb"

_REGISTER_CALL = re.compile(r"\bOpenProject::ProjectLatestActivity\.register\b(?P<args>.*)$")
_SIGNATURE = re.compile(r"^\s*def register\((?P<params>[^)]*)\)\s*$")
_VALUE = r'"[^"]*"|:\w+|%w\([^)]*\)|\[[^\]]*\]'
_ARGUMENT = re.compile(rf"(?P<key>\w+):\s*(?P<value>{_VALUE})")
_PARAMETER = re.compile(rf"^(?P<key>\w+):(?:\s*(?P<value>{_VALUE}))?$")


class UnreadableRegistrationError(RuntimeError):
    """A `ProjectLatestActivity.register` call, or the signature it is read against, that this tool cannot read."""


class UnreadableDefinitionError(RuntimeError):
    """A definition whose header or closing line is not where the tool looks for it."""


@dataclass(frozen=True)
class Definition:
    """One pinned body: the file, the header line, the line that closes it, and whether the file may be
    absent on a release."""

    path: str
    header: str
    closer: str = r"end"
    optional: bool = False


def _class(name: str) -> str:
    return rf"^\s*(?:class|module) (?:[\w:]+::)?{re.escape(name)}\b"


DEFINITIONS: dict[str, Definition] = {
    "Projects::Activity": Definition("app/models/projects/activity.rb", _class("Activity")),
    "OpenProject::ProjectLatestActivity": Definition(SIGNATURE_FILE, _class("ProjectLatestActivity")),
    "LatestActivityAtOrder": Definition(
        "app/models/queries/projects/orders/latest_activity_at_order.rb", _class("LatestActivityAtOrder")
    ),
    "RequiredDiskSpaceOrder": Definition(
        "app/models/queries/projects/orders/required_disk_space_order.rb", _class("RequiredDiskSpaceOrder")
    ),
    "ProjectPhaseOrder": Definition(
        "app/models/queries/projects/orders/project_phase_order.rb", _class("ProjectPhaseOrder")
    ),
    "Project.wiki_storage_sql": Definition("app/models/projects/storage.rb", r"^\s*def wiki_storage_sql\b"),
    "Project.work_package_storage_sql": Definition(
        "app/models/projects/storage.rb", r"^\s*def work_package_storage_sql\b"
    ),
    "ProjectPhaseRepresenter": Definition(
        "lib/api/v3/project_phases/project_phase_representer.rb",
        _class("ProjectPhaseRepresenter"),
        optional=True,
    ),
    "Query.new_default": Definition("app/models/query.rb", r"^\s*def self\.new_default\b"),
    "Query#set_default_sort": Definition("app/models/query.rb", r"^\s*def set_default_sort\b"),
    "WorkPackageCollectionFromQueryParamsService#call": Definition(
        "app/services/api/v3/work_package_collection_from_query_params_service.rb", r"^\s*def call\b"
    ),
    "Query::SortCriteria#criteria_with_default_order": Definition(
        "app/models/query/sort_criteria.rb", r"^\s*def criteria_with_default_order\b"
    ),
    "PropertySelect id entry": Definition(
        "app/models/queries/work_packages/selects/property_select.rb", r"^\s*id: \{\s*$", closer=r"\},?"
    ),
}


def _is_comment_or_blank(line: str) -> bool:
    stripped = line.strip()
    return not stripped or (stripped.startswith("#") and not stripped.startswith("#{"))


def _body(text: str, definition: Definition) -> list[str]:
    """The lines from the header to the closing line, comments and blank lines removed, as written otherwise."""
    lines = text.splitlines()
    headers = [i for i, line in enumerate(lines) if re.search(definition.header, line)]
    if len(headers) != 1:
        raise UnreadableDefinitionError(f"{definition.path}: {len(headers)} lines match {definition.header!r}")
    start = headers[0]
    indent = len(lines[start]) - len(lines[start].lstrip())
    for end in range(start + 1, len(lines)):
        line = lines[end]
        if len(line) - len(line.lstrip()) == indent and re.fullmatch(definition.closer, line.strip()):
            return [item.rstrip() for item in lines[start : end + 1] if not _is_comment_or_blank(item)]
    raise UnreadableDefinitionError(f"{definition.path}: no closing line for {definition.header!r}")


def read_definition(root: Path, definition: Definition) -> list[str] | None:
    """The body of a definition in one checkout, or None where the file is absent and the definition is optional."""
    path = root / definition.path
    if not path.is_file():
        if definition.optional:
            return None
        raise UnreadableDefinitionError(f"{definition.path}: missing")
    return _body(path.read_text(), definition)


def _value(raw: str) -> str | list[str]:
    if raw.startswith('"'):
        return raw[1:-1]
    if raw.startswith(":"):
        return raw[1:]
    if raw.startswith("%w("):
        return raw[3:-1].split()
    return [item.strip().strip("\"'") for item in raw[1:-1].split(",") if item.strip()]


def _chain(value: str | list[str]) -> list[str]:
    return [value] if isinstance(value, str) else list(value)


def read_signature_defaults(root: Path) -> dict[str, str | list[str]]:
    """The keyword defaults of `ProjectLatestActivity.register`; a keyword without a default is absent."""
    path = root / SIGNATURE_FILE
    if not path.is_file():
        raise UnreadableRegistrationError(f"{SIGNATURE_FILE}: missing")
    signatures = [m for line in path.read_text().splitlines() if (m := _SIGNATURE.match(line))]
    if len(signatures) != 1:
        raise UnreadableRegistrationError(f"{SIGNATURE_FILE}: {len(signatures)} `def register(...)` lines")
    defaults: dict[str, str | list[str]] = {}
    for parameter in (item.strip() for item in _split_top_level(signatures[0]["params"])):
        match = _PARAMETER.match(parameter)
        if not match:
            raise UnreadableRegistrationError(f"{SIGNATURE_FILE}: cannot read the parameter {parameter!r}")
        if match["value"] is not None:
            defaults[match["key"]] = _value(match["value"])
    if "attribute" not in defaults:
        raise UnreadableRegistrationError(f"{SIGNATURE_FILE}: `register` has no default for `attribute`")
    return defaults


def _split_top_level(text: str) -> list[str]:
    parts, depth, quote, current = [], 0, "", ""
    for char in text:
        if quote:
            quote = "" if char == quote else quote
        elif char in "\"'":
            quote = char
        elif char in "([":
            depth += 1
        elif char in ")]":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(current)
            current = ""
            continue
        current += char
    return [*parts, current] if current.strip() else parts


def _calls(path: Path) -> list[str]:
    """The text of every `ProjectLatestActivity.register` call of a file: the line, and each following line while
    the call so far ends with a comma."""
    lines = path.read_text().splitlines()
    calls = []
    for index, line in enumerate(lines):
        if line.strip().startswith("#") or not _REGISTER_CALL.search(line):
            continue
        text = line.strip()
        while text.endswith(",") and index + 1 < len(lines):
            index += 1
            text += " " + lines[index].strip()
        calls.append(text)
    return calls


def _parse_call(text: str, defaults: dict[str, str | list[str]], where: str) -> dict:
    args = _REGISTER_CALL.search(text)["args"].strip()  # type: ignore[index]
    if args.startswith("(") and args.endswith(")"):
        args = args[1:-1]
    keywords = {m["key"]: _value(m["value"]) for m in _ARGUMENT.finditer(args)}
    if re.sub(r"[,\s]", "", _ARGUMENT.sub("", args)):
        raise UnreadableRegistrationError(f"{where}: cannot read the arguments of {text!r}")
    model = keywords.get("on")
    if not isinstance(model, str):
        raise UnreadableRegistrationError(f"{where}: no `on:` model in {text!r}")
    return {
        "model": model,
        "attribute": keywords.get("attribute", defaults["attribute"]),
        "chain": _chain(keywords.get("chain", defaults.get("chain", []))),
        "project_id_attribute": keywords.get("project_id_attribute", defaults.get("project_id_attribute")),
    }


def read_registrations(root: Path) -> list[dict]:
    """Every provider one checkout registers, in file order, each with the file it sits in."""
    defaults = read_signature_defaults(root)
    missing = [name for name in REGISTRATION_FILES if not (root / name).is_file()]
    if missing:
        raise UnreadableRegistrationError(f"{missing[0]}: missing")
    files = [root / name for name in REGISTRATION_FILES]
    files += sorted(path for pattern in REGISTRATION_GLOBS for path in root.glob(pattern))
    found = []
    for path in files:
        relative = path.relative_to(root).as_posix()
        found += [{**_parse_call(call, defaults, relative), "file": relative} for call in _calls(path)]
    return found


def read_release(root: Path, definitions: dict[str, Definition] = DEFINITIONS) -> dict:
    return {
        "registrations": read_registrations(root),
        "definitions": {name: read_definition(root, definition) for name, definition in definitions.items()},
    }


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _sorted(versions: list[str]) -> list[str]:
    return sorted(versions, key=op_sources.version_key)


def build(
    pins: dict[str, str], sources: Path = op_sources.SOURCES, definitions: dict[str, Definition] = DEFINITIONS
) -> dict:
    per_release = {version: read_release(sources / version, definitions) for version in pins}
    registrations: dict[str, dict] = {}
    for version, data in per_release.items():
        for call in data["registrations"]:
            entry = registrations.setdefault(json.dumps(call, sort_keys=True), {**call, "versions": []})
            entry["versions"].append(version)
    pinned: dict[str, dict] = {}
    for name, definition in definitions.items():
        variants: dict[str | None, dict] = {}
        for version, data in per_release.items():
            body = data["definitions"][name]
            text = None if body is None else "\n".join(body)
            variant = variants.setdefault(text, {"text": text, "versions": []})
            variant["versions"].append(version)
        pinned[name] = {
            "path": definition.path,
            "variants": [
                {"sha256": None if v["text"] is None else _digest(v["text"]), **v, "versions": _sorted(v["versions"])}
                for v in sorted(variants.values(), key=lambda v: op_sources.version_key(_sorted(v["versions"])[0]))
            ],
        }
    return {
        "pins": pins,
        "registrations": [
            {k: v for k, v in entry.items() if k != "versions"}
            | ({} if len(entry["versions"]) == len(pins) else {"versions": _sorted(entry["versions"])})
            for entry in sorted(registrations.values(), key=lambda e: (e["model"], e["attribute"], e["file"]))
        ],
        "definitions": pinned,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    pins = error_keys.read_tags(list(op_sources.pinned_versions()))
    text = json.dumps(build(pins, op_sources.SOURCES, DEFINITIONS), indent=1) + "\n"
    if args.write:
        SNAPSHOT.write_text(text)
        return 0
    if not SNAPSHOT.is_file() or SNAPSHOT.read_text() != text:
        print(f"{SNAPSHOT.name} is stale: run tools/api-check/project_orders.py --write", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
