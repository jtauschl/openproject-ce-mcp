"""Audit the dependency graph against the PyPI advisory database with pip-audit.

Two inputs, neither needs an installed environment:

  lock    every package pinned in uv.lock (the whole graph: runtime, extras, groups)
  floors  every direct requirement of pyproject.toml at its declared lower bound, plus [build-system] requires
          (the build backend is not in uv.lock on this line, so this input is its only audit)

A floor is a claim the lock cannot check: the lock holds the newest release, so only the floor audit shows that an
install resolving to the oldest allowed version is free of known advisories.

The command fails when pip-audit cannot check a pin (a skip is exit 0 for the scanner), when a pin is missing from the
result, when the database cannot be reached, and when a finding has no disposition in the dispositions file. A
disposition matches by id or alias inside its scope; one whose finding is gone, or whose revisit date has passed, fails
too, so an accepted risk cannot outlive its reason.

Usage: python tools/check_vulnerabilities.py [--dispositions FILE] [--scope NAME] --scanner COMMAND {lock,floors} FILE
"""

from __future__ import annotations

import argparse
import datetime
import json
import shlex
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from check_dependency_floors import FloorError, declared_floor, declared_requirements, tomllib

# Not a declared dependency: pytest brings it in.
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

PYPI = "https://pypi.org/simple"
DEFAULT_DISPOSITIONS = Path(__file__).with_name("vulnerability-dispositions.toml")
DISPOSITION_FIELDS = ("scope", "id", "package", "reason", "owner", "revisit")
MODES = ("lock", "floors")
SCOPES = (*MODES, "lint-lock", "build-lock")

Runner = Callable[[Sequence[str]], "subprocess.CompletedProcess[str]"]


class AuditError(Exception):
    """The audit cannot give a trustworthy answer."""


@dataclass(frozen=True)
class Finding:
    package: str
    version: str
    id: str
    aliases: tuple[str, ...]


@dataclass(frozen=True)
class Disposition:
    scope: str
    id: str
    package: str
    reason: str
    owner: str
    revisit: datetime.date


def lock_pins(lock: Mapping[str, Any]) -> dict[str, str]:
    pins: dict[str, str] = {}
    for package in lock["package"]:
        name, source = package["name"], package["source"]
        # The project row is told by its source: a registry package that shares the project's name is a real package.
        if source.get("editable") == "." or source.get("virtual") == ".":
            continue
        if source.get("registry") != PYPI:
            raise AuditError(f"{name}: source {source} is not {PYPI}, so pip-audit would look the name up on PyPI")
        key = canonicalize_name(name)
        if key in pins:
            raise AuditError(f"{key} is locked twice ({pins[key]} and {package['version']})")
        pins[key] = package["version"]
    return pins


def floor_pins(pyproject: Mapping[str, Any]) -> dict[str, str]:
    extras = list(pyproject["project"].get("optional-dependencies", {}))
    groups = list(pyproject.get("dependency-groups", {}))
    requirements = declared_requirements(pyproject, extras, groups)
    requirements += [Requirement(entry) for entry in pyproject.get("build-system", {}).get("requires", [])]
    pins: dict[str, str] = {}
    for requirement in requirements:
        key, floor = canonicalize_name(requirement.name), str(declared_floor(requirement))
        if pins.setdefault(key, floor) != floor:
            raise AuditError(f"{key} is declared with the floors {pins[key]} and {floor}")
    return pins


def scan(pins: Mapping[str, str], scanner: Sequence[str], run: Runner) -> list[Finding]:
    # A fresh cache every run: the default one answers from an earlier run when the database is unreachable.
    with tempfile.TemporaryDirectory() as work:
        requirements, cache = Path(work, "pins.txt"), Path(work, "cache")
        requirements.write_text("".join(f"{name}=={version}\n" for name, version in pins.items()), encoding="utf-8")
        cache.mkdir()
        argv = [
            *scanner,
            "--disable-pip",
            "--no-deps",
            "--vulnerability-service",
            "pypi",
            "--format",
            "json",
            "--cache-dir",
            str(cache),
            "-r",
            str(requirements),
        ]
        completed = run(argv)
    try:
        report = json.loads(completed.stdout)
        entries = report["dependencies"]
    except (ValueError, KeyError, TypeError):
        detail = completed.stderr.strip()[-500:]
        if completed.returncode:
            raise AuditError(f"pip-audit exit status {completed.returncode} without a report: {detail}") from None
        raise AuditError("pip-audit printed something that is not a pip-audit JSON report") from None
    # pip-audit exits 1 for findings; any other status is a failure of the scanner itself.
    if completed.returncode not in (0, 1):
        raise AuditError(f"pip-audit exit status {completed.returncode}: {completed.stderr.strip()[-500:]}")
    return _findings(pins, entries)


def _findings(pins: Mapping[str, str], entries: Sequence[Mapping[str, Any]]) -> list[Finding]:
    problems: list[str] = []
    checked: dict[str, Mapping[str, Any]] = {}
    for entry in entries:
        if "skip_reason" in entry:
            problems.append(f"{entry['name']} {entry.get('version', '')} was not audited: {entry['skip_reason']}")
        else:
            checked[canonicalize_name(entry["name"])] = entry
    for name, version in pins.items():
        entry = checked.get(name)
        if entry is None:
            if not any(canonicalize_name(str(skipped["name"])) == name for skipped in entries):
                problems.append(f"{name} {version} is missing from the pip-audit result")
        elif Version(entry["version"]) != Version(version):
            problems.append(f"{name} was pinned at {version} but audited at {entry['version']}")
    if problems:
        raise AuditError("\n".join(problems))
    findings: dict[tuple[str, str], Finding] = {}
    for name in pins:
        entry = checked[name]
        for vuln in entry["vulns"]:
            finding = Finding(name, entry["version"], vuln["id"], tuple(vuln.get("aliases", ())))
            findings.setdefault((name, finding.id), finding)
    return list(findings.values())


def load_dispositions(text: str) -> list[Disposition]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise AuditError(f"the dispositions file is not valid TOML: {exc}") from None
    if not data:
        return []
    if set(data) != {"disposition"} or not isinstance(data["disposition"], list):
        raise AuditError("the dispositions file holds [[disposition]] tables and nothing else")
    rows: list[Disposition] = []
    for number, raw in enumerate(data["disposition"], start=1):
        for field in DISPOSITION_FIELDS:
            if field not in raw:
                raise AuditError(f"disposition {number}: {field} is missing")
        unknown = sorted(set(raw) - set(DISPOSITION_FIELDS))
        if unknown:
            raise AuditError(f"disposition {number}: unknown field {unknown[0]}")
        for field in DISPOSITION_FIELDS[:-1]:
            if not isinstance(raw[field], str) or not raw[field].strip():
                raise AuditError(f"disposition {number}: {field} must be a non-empty string")
        if raw["scope"] not in SCOPES:
            raise AuditError(f"disposition {number}: scope must be one of {', '.join(SCOPES)}, not {raw['scope']!r}")
        # tomllib parses a date-time as a datetime, which is a date subclass: only a plain date is a revisit date.
        if type(raw["revisit"]) is not datetime.date:
            raise AuditError(f"disposition {number}: revisit must be a TOML date such as 2027-01-15")
        rows.append(Disposition(**raw))
    return rows


def covers(row: Disposition, finding: Finding) -> bool:
    return canonicalize_name(row.package) == finding.package and row.id in (finding.id, *finding.aliases)


def accepted_count(
    findings: Sequence[Finding], dispositions: Sequence[Disposition], scope: str, today: datetime.date
) -> int:
    rows = [row for row in dispositions if row.scope == scope and row.revisit >= today]
    return sum(any(covers(row, finding) for row in rows) for finding in findings)


def judge(
    findings: Sequence[Finding], dispositions: Sequence[Disposition], scope: str, today: datetime.date
) -> list[str]:
    rows = [row for row in dispositions if row.scope == scope]
    problems: list[str] = []
    for finding in findings:
        if not any(covers(row, finding) for row in rows):
            aliases = f" ({', '.join(finding.aliases)})" if finding.aliases else ""
            problems.append(
                f"{finding.package} {finding.version} is affected by {finding.id}{aliases} without a disposition"
            )
    for row in rows:
        if not any(covers(row, finding) for finding in findings):
            problems.append(f"stale disposition {row.id} for {row.package}: no such finding in scope {scope}")
        elif row.revisit < today:
            problems.append(f"disposition {row.id} for {row.package}: the revisit date {row.revisit} has passed")
    return problems


def _run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, capture_output=True, text=True, check=False)


def main(argv: Sequence[str] | None = None, run: Runner = _run, today: datetime.date | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dispositions", type=Path, default=DEFAULT_DISPOSITIONS)
    parser.add_argument("--scope", choices=SCOPES, help="the dispositions scope; defaults to the mode")
    parser.add_argument("--scanner", required=True, help="the pip-audit command, for example 'uvx pip-audit@2.10.1'")
    parser.add_argument("mode", choices=MODES)
    parser.add_argument("source", type=Path, help="uv.lock for lock, pyproject.toml for floors")
    args = parser.parse_args(argv)
    scope = args.scope or args.mode
    try:
        data = tomllib.loads(args.source.read_text(encoding="utf-8"))
        pins = lock_pins(data) if args.mode == "lock" else floor_pins(data)
        dispositions = load_dispositions(args.dispositions.read_text(encoding="utf-8"))
        findings = scan(pins, shlex.split(args.scanner), run)
    except (AuditError, FloorError) as exc:
        print(f"{scope}: {exc}", file=sys.stderr)
        return 1
    today = today or datetime.date.today()
    problems = judge(findings, dispositions, scope, today)
    accepted = accepted_count(findings, dispositions, scope, today)
    print(f"{scope}: audited {len(pins)} pins, {len(findings)} findings, {accepted} accepted")
    for problem in problems:
        print(f"FAIL: {problem}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
