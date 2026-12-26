"""The dependency gate must fail on a stale `uv.lock`, never re-lock it silently.

Four layers, each proving its own claim:

- `./dev` is run against stubbed tools and the recorded calls are compared;
- `uv` itself is run against a scratch project, to pin the behaviour the gate relies on;
- the workflow files and `dev` are read as text;
- `git` is asked how the shell scripts are checked out.

`--no-sync` skips the lock check even next to `--locked` (measured with uv 0.12.24), and `--no-locked` and `--frozen`
switch it off, as do `UV_NO_SYNC` and `UV_FROZEN` in the environment, so none of them may stand on a command line of
`dev` or of a workflow. `--locked` counts only directly after the subcommand: `uv run python -c 1 --locked` hands the
flag to the program and still rewrites a stale lock.

Boundaries of the text rule over the workflows: only `.github/workflows/*.yml` is read, not `*.yaml` or a composite
action; a command is recognised by `uv` followed by one space and `sync`, `run`, `export` or `lock`, so `uv  run`,
`uv --directory . run` and `uv tree` are not read; a command continued on a following line (a backslash continuation or
a folded `run: >` block) is judged on its first line only, so its `--locked` must stand there; a `#` inside a quoted
YAML scalar is taken as the start of a comment; a workflow `env:` that sets `UV_FROZEN` or `UV_NO_SYNC` is not read;
the line a marker stands on is exempt as a whole.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DEV = ROOT / "dev"
WORKFLOWS = ROOT / ".github" / "workflows"
BASH = shutil.which("bash")
UV = shutil.which("uv")

needs_bash = pytest.mark.skipif(
    sys.platform == "win32" or BASH is None, reason="starts ./dev, a bash script, with shell stubs"
)

_BYPASSING_FLAGS = ("--frozen", "--no-sync", "--no-locked")
_BYPASSING_VARIABLES = ("UV_FROZEN", "UV_NO_SYNC")
_RECORD = 'echo "UV_LOCKED=${UV_LOCKED:-unset} %s$*" >> "$UV_STUB_LOG"\n'
_MAKE_ENVIRONMENT = (
    'if [ "$1" = sync ] && [ -n "${UV_PROJECT_ENVIRONMENT:-}" ]; then\n'
    '  mkdir -p "$UV_PROJECT_ENVIRONMENT/bin"\n'
    "  printf '#!/bin/sh\\nexit 0\\n' > \"$UV_PROJECT_ENVIRONMENT/bin/python3\"\n"
    '  chmod +x "$UV_PROJECT_ENVIRONMENT/bin/python3"\n'
    "fi\n"
)
_REQUIRED_SHFMT = re.search(r'^required_shfmt_version="([^"]+)"$', DEV.read_text(encoding="utf-8"), re.MULTILINE)


def _write_stub(directory: Path, name: str, body: str) -> None:
    stub = directory / name
    stub.write_text(f"#!/bin/sh\n{body}", encoding="utf-8")
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)


class Gate:
    """`./dev` with every external tool replaced by a stub that records how it was called."""

    def __init__(self, base: Path) -> None:
        self.log = base / "calls.log"
        bin_dir = base / "bin"
        bin_dir.mkdir()
        self.bin_dir = bin_dir
        # The no-op interpreter lets `licenses`, which runs the interpreter of the environment it syncs, reach its end.
        _write_stub(bin_dir, "uv", _RECORD % "" + _MAKE_ENVIRONMENT)
        _write_stub(bin_dir, "uvx", _RECORD % "uvx ")
        _write_stub(bin_dir, "shellcheck", "exit 0\n")
        assert _REQUIRED_SHFMT is not None
        _write_stub(bin_dir, "shfmt", f'[ "$1" = --version ] && echo {_REQUIRED_SHFMT.group(1)}\nexit 0\n')
        _write_stub(bin_dir, "actionlint", "exit 0\n")

    def run(self, *args: str) -> list[str]:
        assert BASH is not None
        env = {
            **os.environ,
            "PATH": f"{self.bin_dir}{os.pathsep}{os.environ['PATH']}",
            "UV_STUB_LOG": str(self.log),
        }
        for name in ("UV_LOCKED", "UV_FROZEN", "UV_PROJECT_ENVIRONMENT", "VIRTUAL_ENV"):
            env.pop(name, None)
        done = subprocess.run([BASH, str(DEV), *args], cwd=ROOT, env=env, capture_output=True, text=True, check=False)
        assert done.returncode == 0, done.stderr
        return self.log.read_text(encoding="utf-8").splitlines()


@pytest.fixture
def gate(tmp_path: Path) -> Gate:
    return Gate(tmp_path)


@needs_bash
def test_bootstrap_installs_from_the_lockfile(gate: Gate) -> None:
    assert gate.run("bootstrap") == ["UV_LOCKED=1 sync --locked --dev"]


@needs_bash
@pytest.mark.parametrize("command", ["test", "sbom", "audit", "lint", "build", "ci"])
def test_every_uv_call_of_the_gate_runs_with_the_strict_lock_flag(gate: Gate, command: str) -> None:
    calls = gate.run(command)

    assert calls
    assert all(call.startswith("UV_LOCKED=1 ") for call in calls), calls
    assert not [call for call in calls if any(flag in call.split() for flag in _BYPASSING_FLAGS)], calls


@needs_bash
def test_the_sbom_is_exported_from_the_checked_lockfile(gate: Gate) -> None:
    export, check = gate.run("sbom")

    assert export.startswith("UV_LOCKED=1 export --locked ")
    assert check == "UV_LOCKED=1 run --locked python tools/check_sbom.py sbom.json"


@needs_bash
def test_lint_runs_every_step_and_each_uv_call_is_locked(gate: Gate) -> None:
    # `mktemp -d` names the scratch environment of the licenses step; where it lives depends on the platform.
    calls = [re.sub(r"\S*/tmp\.\w+", "<licenses>", call) for call in gate.run("lint")]

    assert calls == [
        "UV_LOCKED=1 run ruff check .",
        "UV_LOCKED=1 run ruff format --check .",
        "UV_LOCKED=1 run mypy",
        "UV_LOCKED=1 uvx bandit -r src/openproject_ce_mcp -ll",
        "UV_LOCKED=1 uvx semgrep --config auto --error src/openproject_ce_mcp",
        "UV_LOCKED=1 sync --locked --all-extras --all-groups --quiet",
        "UV_LOCKED=1 uvx pip-licenses@5.5.5 --python <licenses>/venv/bin/python3 --from=mixed --format=json"
        " --output-file <licenses>/licenses.json",
    ]


@pytest.mark.skipif(UV is None, reason="needs uv")
def test_uv_refuses_a_stale_lockfile_only_when_asked_to_and_otherwise_rewrites_it(tmp_path: Path) -> None:
    """A characterization of the installed uv, not of this repository: the gate's premise.

    The project has no `[build-system]`, so nothing is built and the run needs no network.
    """
    env = {**os.environ}
    for name in ("UV_LOCKED", "UV_FROZEN", "UV_PROJECT_ENVIRONMENT", "VIRTUAL_ENV"):
        env.pop(name, None)
    project = tmp_path / "project"
    project.mkdir()
    pyproject = project / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "lock-probe"\nversion = "0.1.0"\nrequires-python = ">=3.10"\ndependencies = []\n',
        encoding="utf-8",
    )
    uv_run = ["uv", "run", "--offline", "python", "-c", "1"]
    subprocess.run(["uv", "lock", "--offline"], cwd=project, env=env, check=True, capture_output=True)
    lock = project / "uv.lock"
    fresh = lock.read_bytes()
    pyproject.write_text(pyproject.read_text(encoding="utf-8").replace("0.1.0", "0.2.0"), encoding="utf-8")

    strict = subprocess.run(uv_run, cwd=project, env={**env, "UV_LOCKED": "1"}, capture_output=True, check=False)
    assert strict.returncode != 0
    assert b"needs to be updated" in strict.stderr, strict.stderr
    assert lock.read_bytes() == fresh

    lenient = subprocess.run(uv_run, cwd=project, env=env, capture_output=True, check=False)
    assert lenient.returncode == 0, lenient.stderr
    assert lock.read_bytes() != fresh


_COMMAND = re.compile(r"\buv (?:sync|run|export|lock)\b")
_LOCKED_COMMAND = re.compile(r"\buv (?:sync|run|export|lock) --locked\b")
_RUN_STEP = re.compile(r"(?:-\s+)?run:\s*(.*)")

_MARKER = re.compile(r"#\s*lockfile-reresolve:\s*\S")
_JOB = re.compile(r"^  ([A-Za-z0-9_-]+):\s*$")
_BOOTSTRAP_JOBS = {("test.yml", "lint"), ("test.yml", "test-linux"), ("test.yml", "test-macos-windows")}
_RESOLVING_ON_PURPOSE = [("test.yml", "test-newest-deps")]


def _workflow_commands() -> tuple[list[str], list[tuple[str, str]], set[tuple[str, str]]]:
    """Returns the uv lines that lack `--locked` without a reason, the exempt jobs and the bootstrap jobs."""
    offenders: list[str] = []
    exempt: list[tuple[str, str]] = []
    bootstrap: set[tuple[str, str]] = set()
    for path in sorted(WORKFLOWS.glob("*.yml")):
        job = ""
        lines = path.read_text(encoding="utf-8").splitlines()
        for number, raw in enumerate(lines, start=1):
            if match := _JOB.match(raw):
                job = match.group(1)
            line = raw.strip()
            if line.startswith("#"):
                continue
            command = re.split(r"\s#", line, maxsplit=1)[0]
            inline_comment = line[len(command) :]
            run_step = _RUN_STEP.match(command)
            if run_step and run_step.group(1).strip() == "./dev bootstrap":
                bootstrap.add((path.name, job))
            if not _COMMAND.search(command):
                continue
            where = f"{path.name}:{number}: {line}"
            above = lines[number - 2].strip() if number > 1 else ""
            words = command.split()
            if _LOCKED_COMMAND.search(command) and not any(flag in words for flag in _BYPASSING_FLAGS):
                continue
            if _MARKER.search(inline_comment) or (above.startswith("#") and _MARKER.search(above)):
                if re.search(r"\buv sync\b", command) and "--upgrade" in command.split():
                    exempt.append((path.name, job))
                    continue
            offenders.append(where)
    return offenders, exempt, bootstrap


def test_every_workflow_line_that_resolves_uses_the_lockfile_unless_it_re_resolves_on_purpose() -> None:
    """One rule for every workflow: `uv sync|run|export|lock` carries `--locked` and none of the flags that skip it.

    The one exception is a `uv sync --upgrade` line with a `# lockfile-reresolve: <reason>` marker on it or on the line
    directly above, and the set of jobs that hold such a line is pinned. A comment line is not a command.
    """
    offenders, exempt, bootstrap = _workflow_commands()

    assert offenders == []
    assert exempt == _RESOLVING_ON_PURPOSE
    assert bootstrap == _BOOTSTRAP_JOBS


def _top_level_lines(text: str) -> list[tuple[int, str]]:
    depth = 0
    found = []
    for number, line in enumerate(text.splitlines(), start=1):
        if re.match(r"^\w+\(\) \{$", line):
            depth += 1
        elif line == "}":
            depth -= 1
        elif depth == 0:
            found.append((number, line))
    return found


def test_dev_exports_the_strict_lock_flag_for_every_command_and_never_freezes_the_lock() -> None:
    text = DEV.read_text(encoding="utf-8")
    top_level = _top_level_lines(text)
    exports = [(number, line) for number, line in top_level if line.startswith("export UV_LOCKED=")]
    dispatch = next(number for number, line in top_level if line.startswith("case "))

    code = [line for line in text.splitlines() if not line.lstrip().startswith("#")]

    assert [line for _, line in exports] == ["export UV_LOCKED=1"]
    assert exports[0][0] < dispatch
    assert [line for line in code if "UV_LOCKED" in line] == ["export UV_LOCKED=1"]
    assert not [line for line in code if any(name in line for name in (*_BYPASSING_FLAGS, *_BYPASSING_VARIABLES))]


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
@pytest.mark.parametrize("script", ["dev", "docker/test/up.sh", "tools/install-shfmt.sh"])
def test_shell_scripts_are_checked_out_with_unix_line_endings(script: str) -> None:
    """A CRLF checkout (the Windows runners' default) breaks the shebang line of `./dev bootstrap`."""
    done = subprocess.run(
        ["git", "check-attr", "eol", "--", script], cwd=ROOT, capture_output=True, text=True, check=True
    )

    assert done.stdout.strip() == f"{script}: eol: lf"


def test_the_default_interpreter_of_the_checkout_is_the_one_the_handbook_names() -> None:
    assert (ROOT / ".python-version").read_text(encoding="utf-8") == "3.12\n"
