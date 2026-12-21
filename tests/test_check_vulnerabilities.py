from __future__ import annotations

import datetime
import importlib.util
import json
import shlex
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# The module imports its sibling check_dependency_floors the way `python tools/...` finds it.
sys.path.insert(0, str(ROOT / "tools"))
_PATH = ROOT / "tools" / "check_vulnerabilities.py"
_spec = importlib.util.spec_from_file_location("check_vulnerabilities", _PATH)
assert _spec is not None and _spec.loader is not None
check_vulnerabilities = importlib.util.module_from_spec(_spec)
sys.modules["check_vulnerabilities"] = check_vulnerabilities
_spec.loader.exec_module(check_vulnerabilities)

AuditError = check_vulnerabilities.AuditError
TODAY = datetime.date(2026, 12, 1)

REGISTRY = "https://pypi.org/simple"
LOCK = f"""\
version = 1
revision = 3

[[package]]
name = "openproject-ce-mcp"
version = "0.4.5"
source = {{ editable = "." }}

[[package]]
name = "mcp"
version = "2.3.0"
source = {{ registry = "{REGISTRY}" }}

[[package]]
name = "Tomli"
version = "2.0.1"
source = {{ registry = "{REGISTRY}" }}
dependencies = [{{ name = "x", marker = "python_full_version < '3.11'" }}]

[[package]]
name = "pytest"
version = "9.1.1"
source = {{ registry = "{REGISTRY}" }}
"""

PYPROJECT = """\
[build-system]
requires = ["hatchling>=1.27"]

[project]
name = "app"
dependencies = ["httpx[socks]>=0.27,<0.29", "mcp>=2.2,<3", "tomli>=2; python_version < '3.11'"]

[project.optional-dependencies]
dev = ["pytest>=9.0.3,<10"]
measure = ["tiktoken>=0.8,<1"]

[dependency-groups]
dev = ["pytest>=9.0.3,<10", "ruff>=0.15.9"]
"""

MCP_ADVISORIES = [
    ("CVE-2026-59951", "GHSA-84m7-p3x7-pcfv"),
    ("CVE-2026-115563", "GHSA-qx49-fqc8-xw99"),
    ("CVE-2026-116684", "GHSA-w4fh-qvv9-3v23"),
    ("CVE-2026-116685", "GHSA-5h93-6whr-6q8j"),
    ("CVE-2026-116686", "GHSA-rwrf-2pqf-9j8j"),
]


def _vuln(vuln_id: str, alias: str) -> dict[str, object]:
    return {"id": vuln_id, "fix_versions": ["2.2.0"], "aliases": [alias], "description": "advisory text"}


def _report(pins: Mapping[str, str], vulns: Mapping[str, list[dict[str, object]]] | None = None) -> str:
    vulns = vulns or {}
    entries = [{"name": name, "version": version, "vulns": vulns.get(name, [])} for name, version in pins.items()]
    return json.dumps({"dependencies": entries, "fixes": []})


def _completed(stdout: str = "", returncode: int = 0, stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


def _requirements_file(argv: Sequence[str]) -> dict[str, str]:
    path = Path(argv[argv.index("-r") + 1])
    return dict(line.split("==") for line in path.read_text().splitlines())


def _advisory_database(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """A scanner that knows one rule: mcp below 2.2 carries the five advisories, pytest below 9.0.3 one."""
    pins = _requirements_file(argv)
    vulns: dict[str, list[dict[str, object]]] = {}
    if tuple(int(part) for part in pins["mcp"].split(".")[:2]) < (2, 2):
        vulns["mcp"] = [_vuln(vuln_id, alias) for vuln_id, alias in MCP_ADVISORIES]
    if "pytest" in pins and pins["pytest"] == "8.3":
        vulns["pytest"] = [_vuln("PYSEC-2026-1845", "GHSA-6w46-j5rx-g56g")] * 2
    return _completed(_report(pins, vulns), returncode=1 if vulns else 0)


def _row(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "scope": "lock",
        "id": "GHSA-84m7-p3x7-pcfv",
        "package": "mcp",
        "reason": "not reachable: the server speaks stdio only",
        "owner": "maintainer",
        "revisit": datetime.date(2027, 1, 15),
    }
    row.update(overrides)
    return row


def _dispositions(*rows: dict[str, object]) -> list[object]:
    return [check_vulnerabilities.Disposition(**row) for row in rows]


def _finding(
    package: str = "mcp", vuln_id: str = "CVE-2026-59951", aliases: tuple[str, ...] = ("GHSA-84m7-p3x7-pcfv",)
) -> object:
    return check_vulnerabilities.Finding(package=package, version="2.1.0", id=vuln_id, aliases=aliases)


# -- the lock input ----------------------------------------------------------------------------------------------------


def test_lock_pins_every_registry_package_except_the_project() -> None:
    pins = check_vulnerabilities.lock_pins(check_vulnerabilities.tomllib.loads(LOCK))

    assert pins == {"mcp": "2.3.0", "tomli": "2.0.1", "pytest": "9.1.1"}


@pytest.mark.parametrize(
    "source",
    [
        '{ git = "https://github.com/example/mcp", rev = "abc" }',
        '{ registry = "https://example.org/simple" }',
        '{ path = "../mcp" }',
        '{ url = "https://example.org/mcp.whl" }',
        '{ editable = "../other" }',
        '{ directory = "vendored" }',
    ],
)
def test_lock_refuses_a_source_pip_audit_would_look_up_on_pypi(source: str) -> None:
    lock = LOCK + f'\n[[package]]\nname = "foreign"\nversion = "1.0"\nsource = {source}\n'

    with pytest.raises(AuditError, match="foreign"):
        check_vulnerabilities.lock_pins(check_vulnerabilities.tomllib.loads(lock))


def test_lock_refuses_one_package_at_two_versions() -> None:
    lock = LOCK + f'\n[[package]]\nname = "MCP"\nversion = "2.1.0"\nsource = {{ registry = "{REGISTRY}" }}\n'

    with pytest.raises(AuditError, match="mcp.*twice"):
        check_vulnerabilities.lock_pins(check_vulnerabilities.tomllib.loads(lock))


def test_the_project_row_is_recognised_by_its_source_not_its_name() -> None:
    lock = LOCK.replace('source = { editable = "." }', f'source = {{ registry = "{REGISTRY}" }}')

    pins = check_vulnerabilities.lock_pins(check_vulnerabilities.tomllib.loads(lock))

    assert pins["openproject-ce-mcp"] == "0.4.5"


def test_a_virtual_project_row_is_skipped_too() -> None:
    lock = LOCK.replace('source = { editable = "." }', 'source = { virtual = "." }')

    pins = check_vulnerabilities.lock_pins(check_vulnerabilities.tomllib.loads(lock))

    assert "openproject-ce-mcp" not in pins


# -- the floors input --------------------------------------------------------------------------------------------------


def test_floor_pins_cover_dependencies_extras_groups_and_the_build_backend() -> None:
    pins = check_vulnerabilities.floor_pins(check_vulnerabilities.tomllib.loads(PYPROJECT))

    assert pins == {
        "httpx": "0.27",
        "mcp": "2.2",
        "tomli": "2",
        "pytest": "9.0.3",
        "tiktoken": "0.8",
        "ruff": "0.15.9",
        "hatchling": "1.27",
    }


def test_floor_pins_audit_a_requirement_whose_marker_is_false_here() -> None:
    pyproject = {"project": {"dependencies": ["tomli>=2; python_version < '3'"]}}

    assert check_vulnerabilities.floor_pins(pyproject) == {"tomli": "2"}


def test_floor_pins_refuse_two_different_floors_for_one_name() -> None:
    pyproject = {"project": {"dependencies": ["pytest>=8.3"]}, "dependency-groups": {"dev": ["pytest>=9.0.3"]}}

    with pytest.raises(AuditError, match="pytest.*8.3.*9.0.3"):
        check_vulnerabilities.floor_pins(pyproject)


def test_floor_pins_accept_the_same_floor_declared_twice() -> None:
    pyproject = {"project": {"dependencies": ["pytest>=9.0.3,<10"]}, "dependency-groups": {"dev": ["pytest>=9.0.3"]}}

    assert check_vulnerabilities.floor_pins(pyproject) == {"pytest": "9.0.3"}


def test_floor_pins_refuse_a_requirement_without_a_lower_bound() -> None:
    pyproject = {"project": {"dependencies": ["mcp<3"]}}

    with pytest.raises(check_vulnerabilities.FloorError, match="mcp"):
        check_vulnerabilities.floor_pins(pyproject)


# -- running the scanner -----------------------------------------------------------------------------------------------


def test_scan_builds_the_pinned_argv_and_requirements_file() -> None:
    seen: dict[str, object] = {}

    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        seen["argv"] = list(argv)
        seen["pins"] = _requirements_file(argv)
        return _completed(_report({"mcp": "2.3.0", "pytest": "9.1.1"}))

    check_vulnerabilities.scan({"mcp": "2.3.0", "pytest": "9.1.1"}, ["uvx", "pip-audit@2.10.1"], run)

    argv = seen["argv"]
    assert isinstance(argv, list)
    assert argv[:2] == ["uvx", "pip-audit@2.10.1"]
    assert "--disable-pip" in argv
    assert "--no-deps" in argv
    assert argv[argv.index("--vulnerability-service") + 1] == "pypi"
    assert argv[argv.index("--format") + 1] == "json"
    assert seen["pins"] == {"mcp": "2.3.0", "pytest": "9.1.1"}


def test_scan_uses_a_fresh_cache_directory_every_run_and_removes_it() -> None:
    caches: list[Path] = []

    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        cache = Path(argv[argv.index("--cache-dir") + 1])
        assert cache.is_dir()
        assert not any(cache.iterdir())
        caches.append(cache)
        return _completed(_report({"mcp": "2.3.0"}))

    check_vulnerabilities.scan({"mcp": "2.3.0"}, ["pip-audit"], run)
    check_vulnerabilities.scan({"mcp": "2.3.0"}, ["pip-audit"], run)

    assert caches[0] != caches[1]
    assert not any(cache.exists() for cache in caches)


def test_scan_returns_the_findings_once_per_package_and_id() -> None:
    twice = [_vuln("PYSEC-2026-1845", "GHSA-6w46-j5rx-g56g")] * 2

    findings = check_vulnerabilities.scan(
        {"pytest": "8.3"}, ["pip-audit"], lambda argv: _completed(_report({"pytest": "8.3"}, {"pytest": twice}), 1)
    )

    assert findings == [
        check_vulnerabilities.Finding("pytest", "8.3", "PYSEC-2026-1845", ("GHSA-6w46-j5rx-g56g",)),
    ]


def test_scan_fails_on_a_dependency_the_database_could_not_check() -> None:
    entries = [{"name": "ghost", "skip_reason": "Dependency not found on PyPI"}]

    with pytest.raises(AuditError, match=r"ghost.*not found on PyPI"):
        check_vulnerabilities.scan(
            {"ghost": "9.9"}, ["pip-audit"], lambda argv: _completed(json.dumps({"dependencies": entries}))
        )


def test_scan_fails_on_a_pin_missing_from_the_result() -> None:
    with pytest.raises(AuditError, match="mcp.*missing"):
        check_vulnerabilities.scan(
            {"mcp": "2.3.0", "pytest": "9.1.1"},
            ["pip-audit"],
            lambda argv: _completed(_report({"pytest": "9.1.1"})),
        )


def test_scan_fails_when_the_result_names_another_version_than_the_pin() -> None:
    with pytest.raises(AuditError, match=r"mcp.*2\.3\.0.*2\.1\.0"):
        check_vulnerabilities.scan({"mcp": "2.3.0"}, ["pip-audit"], lambda argv: _completed(_report({"mcp": "2.1.0"})))


def test_scan_accepts_a_short_floor_echoed_in_long_form() -> None:
    check_vulnerabilities.scan({"mcp": "2"}, ["pip-audit"], lambda argv: _completed(_report({"mcp": "2.0.0"})))


def test_scan_fails_loudly_when_the_database_is_unreachable() -> None:
    with pytest.raises(AuditError, match="Max retries exceeded"):
        check_vulnerabilities.scan(
            {"mcp": "2.3.0"},
            ["pip-audit"],
            lambda argv: _completed("", returncode=1, stderr="ConnectionError: Max retries exceeded"),
        )


def test_scan_fails_on_output_that_is_not_a_report() -> None:
    with pytest.raises(AuditError, match="not a pip-audit JSON report"):
        check_vulnerabilities.scan({"mcp": "2.3.0"}, ["pip-audit"], lambda argv: _completed("done"))


def test_scan_fails_on_an_exit_status_pip_audit_does_not_use_for_findings() -> None:
    with pytest.raises(AuditError, match="exit status 2"):
        check_vulnerabilities.scan(
            {"mcp": "2.3.0"}, ["pip-audit"], lambda argv: _completed(_report({"mcp": "2.3.0"}), returncode=2)
        )


# -- dispositions ------------------------------------------------------------------------------------------------------

DISPOSITIONS_TOML = """\
[[disposition]]
scope = "lock"
id = "GHSA-84m7-p3x7-pcfv"
package = "mcp"
reason = "not reachable: the server speaks stdio only"
owner = "maintainer"
revisit = 2027-01-15
"""


def test_dispositions_load_every_field() -> None:
    rows = check_vulnerabilities.load_dispositions(DISPOSITIONS_TOML)

    assert rows == [check_vulnerabilities.Disposition(**_row())]


def test_an_empty_file_has_no_dispositions() -> None:
    assert check_vulnerabilities.load_dispositions("") == []


@pytest.mark.parametrize("field", ["scope", "id", "package", "reason", "owner", "revisit"])
def test_a_disposition_without_one_field_is_refused(field: str) -> None:
    text = "\n".join(line for line in DISPOSITIONS_TOML.splitlines() if not line.startswith(f"{field} ="))

    with pytest.raises(AuditError, match=field):
        check_vulnerabilities.load_dispositions(text)


def test_a_disposition_with_a_mistyped_scope_is_refused() -> None:
    text = DISPOSITIONS_TOML.replace('scope = "lock"', 'scope = "lcok"')

    with pytest.raises(AuditError, match=r"scope.*lcok"):
        check_vulnerabilities.load_dispositions(text)


def test_every_scope_the_gate_and_the_committed_dispositions_name_is_a_known_scope() -> None:
    committed = check_vulnerabilities.load_dispositions(
        (ROOT / "tools" / "vulnerability-dispositions.toml").read_text()
    )
    named_by_the_gate = {
        line.split("--scope ", 1)[1].split()[0]
        for line in (ROOT / "dev").read_text().splitlines()
        if "--scope " in line
    }

    assert committed
    assert named_by_the_gate
    assert {row.scope for row in committed} | named_by_the_gate <= set(check_vulnerabilities.SCOPES)


@pytest.mark.parametrize("field", ["scope", "id", "package", "reason", "owner"])
def test_a_disposition_with_a_blank_field_is_refused(field: str) -> None:
    text = DISPOSITIONS_TOML.replace(
        next(line for line in DISPOSITIONS_TOML.splitlines() if line.startswith(f"{field} =")), f'{field} = "  "'
    )

    with pytest.raises(AuditError, match=field):
        check_vulnerabilities.load_dispositions(text)


def test_a_disposition_with_an_unknown_field_is_refused() -> None:
    with pytest.raises(AuditError, match="severity"):
        check_vulnerabilities.load_dispositions(DISPOSITIONS_TOML + 'severity = "low"\n')


def test_a_revisit_that_is_not_a_date_is_refused() -> None:
    with pytest.raises(AuditError, match="revisit"):
        check_vulnerabilities.load_dispositions(DISPOSITIONS_TOML.replace("2027-01-15", '"soon"'))


def test_a_revisit_with_a_time_of_day_is_refused() -> None:
    with pytest.raises(AuditError, match="revisit"):
        check_vulnerabilities.load_dispositions(DISPOSITIONS_TOML.replace("2027-01-15", "2027-01-15T10:00:00"))


def test_a_file_without_the_disposition_table_is_refused() -> None:
    with pytest.raises(AuditError, match="disposition"):
        check_vulnerabilities.load_dispositions('[[exception]]\nid = "x"\n')


# -- judging -----------------------------------------------------------------------------------------------------------


def _judge(findings: list[object], rows: list[object], scope: str = "lock") -> list[str]:
    return check_vulnerabilities.judge(findings, rows, scope, TODAY)


def test_a_finding_without_a_disposition_fails_and_names_it() -> None:
    problems = _judge([_finding()], [])

    assert len(problems) == 1
    assert "mcp 2.1.0" in problems[0]
    assert "CVE-2026-59951" in problems[0]
    assert "GHSA-84m7-p3x7-pcfv" in problems[0]


def test_a_disposition_by_the_primary_id_passes() -> None:
    assert _judge([_finding()], _dispositions(_row(id="CVE-2026-59951"))) == []


def test_a_disposition_by_an_alias_passes() -> None:
    assert _judge([_finding()], _dispositions(_row())) == []


def test_a_disposition_for_another_package_does_not_cover_the_finding() -> None:
    problems = _judge([_finding()], _dispositions(_row(package="pytest")))

    assert any("without a disposition" in problem for problem in problems)


def test_a_disposition_names_the_package_in_any_spelling() -> None:
    assert _judge([_finding(package="typing-extensions")], _dispositions(_row(package="Typing_Extensions"))) == []


def test_a_disposition_of_another_scope_does_not_cover_the_finding() -> None:
    problems = _judge([_finding()], _dispositions(_row(scope="floors")))

    assert any("without a disposition" in problem for problem in problems)


def test_a_disposition_of_another_scope_is_not_judged_stale_here() -> None:
    assert _judge([], _dispositions(_row(scope="floors"))) == []


def test_a_disposition_whose_finding_is_gone_fails_as_stale() -> None:
    problems = _judge([], _dispositions(_row()))

    assert len(problems) == 1
    assert "stale" in problems[0]
    assert "GHSA-84m7-p3x7-pcfv" in problems[0]


def test_a_revisit_date_that_has_passed_fails() -> None:
    problems = _judge([_finding()], _dispositions(_row(revisit=datetime.date(2026, 11, 30))))

    assert len(problems) == 1
    assert "2026-11-30" in problems[0]


def test_a_revisit_date_of_today_still_passes() -> None:
    assert _judge([_finding()], _dispositions(_row(revisit=TODAY))) == []


def test_one_disposition_covers_the_same_finding_in_every_version_it_hits() -> None:
    findings = [_finding(), check_vulnerabilities.Finding("mcp", "2.0.0", "CVE-2026-59951", ("GHSA-84m7-p3x7-pcfv",))]

    assert _judge(findings, _dispositions(_row())) == []


# -- the command -------------------------------------------------------------------------------------------------------


def _plant(tmp_path: Path, lock: str = LOCK, pyproject: str = PYPROJECT, dispositions: str = "") -> dict[str, Path]:
    paths = {
        "lock": tmp_path / "uv.lock",
        "pyproject": tmp_path / "pyproject.toml",
        "dispositions": tmp_path / "dispositions.toml",
    }
    paths["lock"].write_text(lock, encoding="utf-8")
    paths["pyproject"].write_text(pyproject, encoding="utf-8")
    paths["dispositions"].write_text(dispositions, encoding="utf-8")
    return paths


def _main(
    mode: str,
    source: Path,
    dispositions: Path,
    run: Callable[[Sequence[str]], subprocess.CompletedProcess[str]] = _advisory_database,
    scope: str | None = None,
) -> int:
    argv = ["--dispositions", str(dispositions)]
    if scope:
        argv += ["--scope", scope]
    argv += ["--scanner", "pip-audit", mode, str(source)]
    return check_vulnerabilities.main(argv, run=run, today=TODAY)


def test_a_mistyped_scope_argument_is_refused_by_the_parser(tmp_path: Path) -> None:
    paths = _plant(tmp_path)

    with pytest.raises(SystemExit) as raised:
        _main("lock", paths["lock"], paths["dispositions"], scope="lcok")

    assert raised.value.code == 2


def test_a_clean_lock_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    paths = _plant(tmp_path)

    assert _main("lock", paths["lock"], paths["dispositions"]) == 0
    assert "3 pins" in capsys.readouterr().out


def test_a_floors_audit_with_the_old_mcp_floor_reports_the_five_advisories(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    paths = _plant(tmp_path, pyproject=PYPROJECT.replace("mcp>=2.2,<3", "mcp>=2,<3"))

    assert _main("floors", paths["pyproject"], paths["dispositions"]) == 1

    out = capsys.readouterr().out
    assert out.count("FAIL:") == 5
    assert all(vuln_id in out for vuln_id, _ in MCP_ADVISORIES)


def test_a_floors_audit_with_the_raised_mcp_floor_passes(tmp_path: Path) -> None:
    paths = _plant(tmp_path)

    assert _main("floors", paths["pyproject"], paths["dispositions"]) == 0


def test_a_floors_audit_with_the_old_pytest_floor_reports_one_finding(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    paths = _plant(tmp_path, pyproject=PYPROJECT.replace("pytest>=9.0.3,<10", "pytest>=8.3,<10"))

    assert _main("floors", paths["pyproject"], paths["dispositions"]) == 1
    assert capsys.readouterr().out.count("FAIL:") == 1


def test_a_disposed_finding_passes_in_its_scope_only(tmp_path: Path) -> None:
    old = PYPROJECT.replace("mcp>=2.2,<3", "mcp>=2,<3")
    rows = "".join(
        f'[[disposition]]\nscope = "floors"\nid = "{vuln_id}"\npackage = "mcp"\nreason = "accepted for the test"\n'
        f'owner = "maintainer"\nrevisit = 2027-01-15\n\n'
        for vuln_id, _ in MCP_ADVISORIES
    )
    paths = _plant(tmp_path, pyproject=old, dispositions=rows)

    assert _main("floors", paths["pyproject"], paths["dispositions"]) == 0
    assert _main("floors", paths["pyproject"], paths["dispositions"], scope="lock") == 1


def test_a_stale_disposition_fails_the_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    paths = _plant(tmp_path, dispositions=DISPOSITIONS_TOML)

    assert _main("lock", paths["lock"], paths["dispositions"]) == 1
    assert "stale" in capsys.readouterr().out


def test_an_input_the_audit_refuses_fails_with_its_message(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    paths = _plant(tmp_path, lock=LOCK + '\n[[package]]\nname = "foreign"\nversion = "1"\nsource = { path = "x" }\n')

    assert _main("lock", paths["lock"], paths["dispositions"]) == 1
    assert "foreign" in capsys.readouterr().err


def test_an_unreachable_database_fails_the_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    paths = _plant(tmp_path)

    def down(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        return _completed("", returncode=1, stderr="Max retries exceeded")

    assert _main("lock", paths["lock"], paths["dispositions"], run=down) == 1
    assert "Max retries exceeded" in capsys.readouterr().err


def test_the_scope_defaults_to_the_mode(tmp_path: Path) -> None:
    rows = DISPOSITIONS_TOML.replace('"lock"', '"floors"')
    paths = _plant(tmp_path, dispositions=rows)

    assert _main("lock", paths["lock"], paths["dispositions"]) == 0


def test_the_default_runner_executes_the_scanner_command(tmp_path: Path) -> None:
    script = tmp_path / "scanner.py"
    script.write_text(
        "import json, sys\n"
        "pins = open(sys.argv[sys.argv.index('-r') + 1]).read().splitlines()\n"
        "print(json.dumps({'dependencies': [{'name': p.split('==')[0], 'version': p.split('==')[1], 'vulns': []}"
        " for p in pins]}))\n",
        encoding="utf-8",
    )
    paths = _plant(tmp_path)

    code = check_vulnerabilities.main(
        [
            "--dispositions",
            str(paths["dispositions"]),
            "--scanner",
            shlex.join([sys.executable, str(script)]),
            "lock",
            str(paths["lock"]),
        ],
        today=TODAY,
    )

    assert code == 0


def test_a_pin_the_database_skipped_is_not_also_reported_missing() -> None:
    entries = [{"name": "ghost", "skip_reason": "Dependency not found on PyPI"}]

    with pytest.raises(AuditError) as raised:
        check_vulnerabilities.scan(
            {"ghost": "9.9"}, ["pip-audit"], lambda argv: _completed(json.dumps({"dependencies": entries}))
        )

    assert "missing" not in str(raised.value)


def test_the_error_text_of_a_failed_scanner_keeps_the_end_of_stderr() -> None:
    stderr = "x" * 2000 + "THE REAL CAUSE"

    with pytest.raises(AuditError) as raised:
        check_vulnerabilities.scan({"mcp": "2.3.0"}, ["pip-audit"], lambda argv: _completed("", 1, stderr))

    assert str(raised.value).endswith("THE REAL CAUSE")
    assert len(str(raised.value)) < 700


def test_a_floor_without_a_lower_bound_fails_the_command_with_its_message(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    paths = _plant(tmp_path, pyproject=PYPROJECT.replace("mcp>=2.2,<3", "mcp<3"))

    assert _main("floors", paths["pyproject"], paths["dispositions"]) == 1
    assert "mcp" in capsys.readouterr().err


def test_a_dispositions_file_that_is_not_toml_fails_the_command_naming_the_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    paths = _plant(tmp_path, dispositions="[[disposition]\n")

    assert _main("lock", paths["lock"], paths["dispositions"]) == 1
    assert "dispositions file is not valid TOML" in capsys.readouterr().err


def test_the_summary_counts_a_finding_with_a_live_disposition_as_accepted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    old = PYPROJECT.replace("mcp>=2.2,<3", "mcp>=2,<3")
    rows = "".join(
        f'[[disposition]]\nscope = "floors"\nid = "{vuln_id}"\npackage = "mcp"\nreason = "accepted for the test"\n'
        f'owner = "maintainer"\nrevisit = 2027-01-15\n\n'
        for vuln_id, _ in MCP_ADVISORIES
    )
    paths = _plant(tmp_path, pyproject=old, dispositions=rows)

    assert _main("floors", paths["pyproject"], paths["dispositions"]) == 0
    assert "5 findings, 5 accepted" in capsys.readouterr().out


def test_the_summary_does_not_count_a_finding_whose_disposition_has_expired_as_accepted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    old = PYPROJECT.replace("mcp>=2.2,<3", "mcp>=2,<3")
    rows = "".join(
        f'[[disposition]]\nscope = "floors"\nid = "{vuln_id}"\npackage = "mcp"\nreason = "accepted for the test"\n'
        f'owner = "maintainer"\nrevisit = 2026-11-30\n\n'
        for vuln_id, _ in MCP_ADVISORIES
    )
    paths = _plant(tmp_path, pyproject=old, dispositions=rows)

    assert _main("floors", paths["pyproject"], paths["dispositions"]) == 1
    assert "5 findings, 0 accepted" in capsys.readouterr().out


def test_the_error_text_of_an_odd_exit_status_keeps_the_end_of_stderr() -> None:
    stderr = "x" * 2000 + "THE REAL CAUSE"

    with pytest.raises(AuditError) as raised:
        check_vulnerabilities.scan(
            {"mcp": "2.3.0"}, ["pip-audit"], lambda argv: _completed(_report({"mcp": "2.3.0"}), 2, stderr)
        )

    assert str(raised.value).endswith("THE REAL CAUSE")
    assert len(str(raised.value)) < 700


def test_the_summary_does_not_count_a_disposition_of_another_scope_as_accepted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    old = PYPROJECT.replace("mcp>=2.2,<3", "mcp>=2,<3")
    rows = "".join(
        f'[[disposition]]\nscope = "lock"\nid = "{vuln_id}"\npackage = "mcp"\nreason = "accepted for the test"\n'
        f'owner = "maintainer"\nrevisit = 2027-01-15\n\n'
        for vuln_id, _ in MCP_ADVISORIES
    )
    paths = _plant(tmp_path, pyproject=old, dispositions=rows)

    assert _main("floors", paths["pyproject"], paths["dispositions"]) == 1
    assert "5 findings, 0 accepted" in capsys.readouterr().out
