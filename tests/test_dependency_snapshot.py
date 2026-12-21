from __future__ import annotations

import importlib.util
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("tomllib", reason="the script runs on the CI runner's Python 3.12; tomllib needs 3.11")
import tomllib  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
_PATH = ROOT / "tools" / "dependency_snapshot.py"
_spec = importlib.util.spec_from_file_location("dependency_snapshot", _PATH)
assert _spec is not None and _spec.loader is not None
dependency_snapshot = importlib.util.module_from_spec(_spec)
sys.modules["dependency_snapshot"] = dependency_snapshot
_spec.loader.exec_module(dependency_snapshot)

ENVIRONMENT = {
    "GITHUB_SHA": "0123abc",
    "GITHUB_REF": "refs/heads/main",
    "GITHUB_RUN_ID": "42",
    "GITHUB_SERVER_URL": "https://github.com",
    "GITHUB_REPOSITORY": "owner/repo",
}
SCANNED = datetime(2026, 10, 10, 12, 30, 5, tzinfo=UTC)
ROOT_PACKAGE = 'name = "app"\nversion = "1.0.0"\nsource = { editable = "." }\n'
TOOLS_ROOT_PACKAGE = 'name = "lint"\nversion = "0"\nsource = { virtual = "." }\n'
PYPI = 'source = { registry = "https://pypi.org/simple" }\n'
LOCK_PATH = "uv.lock"
TOOLS_LOCK_PATH = "tools/lint/uv.lock"
BUILD_LOCK_PATH = "tools/build/uv.lock"
BUILD_ROOT_PACKAGE = 'name = "build"\nversion = "0"\nsource = { virtual = "." }\n'


def _lock(*packages: str, version: int = 1) -> str:
    return f"version = {version}\nrevision = 3\n" + "".join(f"\n[[package]]\n{package}" for package in packages)


def _package(name: str, version: str = "1.0.0", extra: str = "") -> str:
    return f'name = "{name}"\nversion = "{version}"\n{PYPI}{extra}'


def _build_lock() -> str:
    return _lock(
        BUILD_ROOT_PACKAGE + 'dependencies = [{ name = "backend" }]\n',
        _package("backend", extra='dependencies = [{ name = "plugin" }]\n'),
        _package("plugin"),
    )


def _tools_lock() -> str:
    return _lock(
        TOOLS_ROOT_PACKAGE + 'dependencies = [{ name = "tool" }]\n',
        _package("tool", extra='dependencies = [{ name = "helper" }]\n'),
        _package("helper"),
    )


def _names(purls: list[str]) -> set[str]:
    return {purl.removeprefix("pkg:pypi/").split("@")[0] for purl in purls}


@pytest.fixture(scope="module")
def real_lock() -> dict[str, Any]:
    return tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def real_resolved() -> dict[str, dict[str, Any]]:
    return dependency_snapshot.resolved_dependencies((ROOT / "uv.lock").read_text(encoding="utf-8"))


def _entries(resolved: dict[str, dict[str, Any]], name: str) -> dict[str, dict[str, Any]]:
    """Every resolved version of a package: a lock that forks on `requires-python` holds several."""
    found = {purl: entry for purl, entry in resolved.items() if _names([purl]) == {name}}
    assert found, name
    return found


def _entry(resolved: dict[str, dict[str, Any]], name: str) -> dict[str, Any]:
    (entry,) = _entries(resolved, name).values()
    return entry


def _classification(resolved: dict[str, dict[str, Any]], name: str) -> set[tuple[str, str]]:
    return {(entry["relationship"], entry["scope"]) for entry in _entries(resolved, name).values()}


def test_every_locked_package_except_the_project_is_resolved(
    real_lock: dict[str, Any], real_resolved: dict[str, dict[str, Any]]
) -> None:
    locked = {
        f"pkg:pypi/{package['name']}@{package['version']}"
        for package in real_lock["package"]
        if package["source"] != {"editable": "."}
    }

    assert set(real_resolved) == locked


@pytest.mark.parametrize(
    ("name", "relationship", "scope"),
    [
        ("mcp", "direct", "runtime"),
        ("httpx", "direct", "runtime"),
        # Reachable only through the socks extra of httpx.
        ("socksio", "indirect", "runtime"),
        # trustme (development) needs it too; the runtime path wins.
        ("cryptography", "indirect", "runtime"),
        ("pytest", "direct", "development"),
        ("ruff", "direct", "development"),
        ("trustme", "direct", "development"),
        ("tiktoken", "direct", "development"),
        ("pluggy", "indirect", "development"),
    ],
)
def test_real_lock_classification(
    real_resolved: dict[str, dict[str, Any]], name: str, relationship: str, scope: str
) -> None:
    assert _classification(real_resolved, name) == {(relationship, scope)}


def test_real_lock_edges_list_every_child(real_lock: dict[str, Any], real_resolved: dict[str, dict[str, Any]]) -> None:
    versions: dict[str, list[str]] = {}
    for package in real_lock["package"]:
        versions.setdefault(package["name"], []).append(package["version"])

    def purls(entries: list[dict[str, Any]]) -> set[str]:
        return {f"pkg:pypi/{entry['name']}@{entry.get('version') or versions[entry['name']][0]}" for entry in entries}

    mcps = [package for package in real_lock["package"] if package["name"] == "mcp"]
    (httpx,) = [package for package in real_lock["package"] if package["name"] == "httpx"]
    httpx_entries = httpx["dependencies"] + httpx["optional-dependencies"]["socks"]

    assert mcps
    for mcp in mcps:
        resolved = real_resolved[f"pkg:pypi/mcp@{mcp['version']}"]
        assert set(resolved["dependencies"]) == purls(mcp["dependencies"])
    (httpx_resolved,) = _entries(real_resolved, "httpx").values()
    assert set(httpx_resolved["dependencies"]) == purls(httpx_entries)
    assert "socksio" in _names(sorted(purls(httpx_entries)))


def test_a_lock_that_forks_on_the_python_version_resolves_every_fork_with_its_own_edges() -> None:
    old_marker = "marker = \"python_full_version < '3.11'\""
    new_marker = "marker = \"python_full_version >= '3.11'\""
    lock = _lock(
        ROOT_PACKAGE
        + f'dependencies = [{{ name = "m", version = "1.0.0", {old_marker} }},'
        + f' {{ name = "m", version = "2.0.0", {new_marker} }}]\n',
        _package("m", "1.0.0", extra='dependencies = [{ name = "old-only" }]\n'),
        _package("m", "2.0.0", extra='dependencies = [{ name = "new-only" }]\n'),
        _package("old-only"),
        _package("new-only"),
    )

    resolved = dependency_snapshot.resolved_dependencies(lock)

    assert _classification(resolved, "m") == {("direct", "runtime")}
    assert resolved["pkg:pypi/m@1.0.0"]["dependencies"] == ["pkg:pypi/old-only@1.0.0"]
    assert resolved["pkg:pypi/m@2.0.0"]["dependencies"] == ["pkg:pypi/new-only@1.0.0"]


@pytest.mark.parametrize("root_order", [("plain", "extra"), ("extra", "plain")])
def test_extra_requested_after_a_plain_edge_is_still_expanded(root_order: tuple[str, str]) -> None:
    root_dependencies = ", ".join(f'{{ name = "{name}" }}' for name in root_order)
    lock = _lock(
        ROOT_PACKAGE + f"dependencies = [{root_dependencies}]\n",
        _package("plain", extra='dependencies = [{ name = "x" }]\n'),
        _package("extra", extra='dependencies = [{ name = "x", extra = ["e"] }]\n'),
        _package("x", extra='[package.optional-dependencies]\ne = [{ name = "y" }]\n'),
        _package("y"),
    )

    resolved = dependency_snapshot.resolved_dependencies(lock)

    assert "pkg:pypi/y@1.0.0" in resolved
    assert resolved["pkg:pypi/x@1.0.0"]["dependencies"] == ["pkg:pypi/y@1.0.0"]


def test_version_disambiguated_edges_and_directness_follow_the_resolved_package() -> None:
    lock = _lock(
        ROOT_PACKAGE + 'dependencies = [{ name = "p" }, { name = "t", version = "2.0.0" }]\n',
        _package("p", extra='dependencies = [{ name = "t", version = "1.0.0" }]\n'),
        _package("t", "1.0.0"),
        _package("t", "2.0.0"),
    )

    resolved = dependency_snapshot.resolved_dependencies(lock)

    assert resolved["pkg:pypi/p@1.0.0"]["dependencies"] == ["pkg:pypi/t@1.0.0"]
    assert resolved["pkg:pypi/t@2.0.0"]["relationship"] == "direct"
    assert resolved["pkg:pypi/t@1.0.0"]["relationship"] == "indirect"


def test_development_closure_excludes_runtime_packages() -> None:
    lock = _lock(
        ROOT_PACKAGE
        + 'dependencies = [{ name = "shared" }]\n\n[package.dev-dependencies]\ndev = [{ name = "tool" }]\n',
        _package("shared"),
        _package("tool", extra='dependencies = [{ name = "shared" }]\n'),
    )

    resolved = dependency_snapshot.resolved_dependencies(lock)

    assert resolved["pkg:pypi/shared@1.0.0"]["scope"] == "runtime"
    assert resolved["pkg:pypi/tool@1.0.0"]["scope"] == "development"


def test_the_build_group_of_the_editable_install_is_development() -> None:
    lock = _lock(
        ROOT_PACKAGE + '\n[package.dev-dependencies]\nbuild = [{ name = "backend" }]\n',
        _package("backend"),
    )

    assert dependency_snapshot.resolved_dependencies(lock)["pkg:pypi/backend@1.0.0"]["scope"] == "development"


def test_the_real_lock_classifies_the_backend_of_the_editable_install_as_development() -> None:
    resolved = dependency_snapshot.resolved_dependencies((ROOT / "uv.lock").read_text(encoding="utf-8"))

    assert _entry(resolved, "hatchling")["scope"] == "development"


@pytest.mark.parametrize(
    ("lock", "message"),
    [
        (_lock(ROOT_PACKAGE, version=2), "unsupported uv.lock format version 2"),
        (_lock(_package("lonely")), "expected one editable root package, found 0"),
        (
            _lock(ROOT_PACKAGE, 'name = "g"\nversion = "1.0.0"\nsource = { git = "https://example.com/g" }\n'),
            "g 1.0.0: unsupported source",
        ),
        (_lock(ROOT_PACKAGE + 'dependencies = [{ name = "missing" }]\n'), "dependency missing matches 0 packages"),
        (
            _lock(ROOT_PACKAGE + 'dependencies = [{ name = "t" }]\n', _package("t", "1.0.0"), _package("t", "2.0.0")),
            "dependency t matches 2 packages",
        ),
        (
            _lock(ROOT_PACKAGE + 'dependencies = [{ name = "x", extra = ["nope"] }]\n', _package("x")),
            "x 1.0.0 has no extra 'nope'",
        ),
        (
            _lock(ROOT_PACKAGE + '\n[package.optional-dependencies]\nserver = [{ name = "x" }]\n', _package("x")),
            "unclassified extra(s) ['server']",
        ),
        (
            _lock(ROOT_PACKAGE + '\n[package.dev-dependencies]\nlint = [{ name = "x" }]\n', _package("x")),
            "unclassified dependency group(s) ['lint']",
        ),
    ],
)
def test_unsupported_locks_fail_with_the_reason(lock: str, message: str) -> None:
    with pytest.raises(dependency_snapshot.SnapshotError) as raised:
        dependency_snapshot.resolved_dependencies(lock)

    assert message in str(raised.value)


def test_snapshot_envelope() -> None:
    lock = _lock(ROOT_PACKAGE + 'dependencies = [{ name = "x" }]\n', _package("x"))

    document = dependency_snapshot.snapshot(_all_locks(lock), ENVIRONMENT, SCANNED)

    assert document == {
        "version": 0,
        "job": {
            "correlator": "openproject-ce-mcp uv.lock",
            "id": "42",
            "html_url": "https://github.com/owner/repo/actions/runs/42",
        },
        "sha": "0123abc",
        "ref": "refs/heads/main",
        "detector": {
            "name": "openproject-ce-mcp dependency_snapshot",
            "version": "4",
            "url": "https://github.com/owner/repo/blob/0123abc/tools/dependency_snapshot.py",
        },
        "scanned": "2026-10-10T12:30:05Z",
        "manifests": {
            "uv.lock": {
                "name": "uv.lock",
                "file": {"source_location": "uv.lock"},
                "resolved": {
                    "pkg:pypi/x@1.0.0": {
                        "package_url": "pkg:pypi/x@1.0.0",
                        "relationship": "direct",
                        "scope": "runtime",
                        "dependencies": [],
                    }
                },
            },
            "tools/lint/uv.lock": {
                "name": "tools/lint/uv.lock",
                "file": {"source_location": "tools/lint/uv.lock"},
                "resolved": {
                    "pkg:pypi/tool@1.0.0": {
                        "package_url": "pkg:pypi/tool@1.0.0",
                        "relationship": "direct",
                        "scope": "development",
                        "dependencies": ["pkg:pypi/helper@1.0.0"],
                    },
                    "pkg:pypi/helper@1.0.0": {
                        "package_url": "pkg:pypi/helper@1.0.0",
                        "relationship": "indirect",
                        "scope": "development",
                        "dependencies": [],
                    },
                },
            },
            "tools/build/uv.lock": {
                "name": "tools/build/uv.lock",
                "file": {"source_location": "tools/build/uv.lock"},
                "resolved": {
                    "pkg:pypi/backend@1.0.0": {
                        "package_url": "pkg:pypi/backend@1.0.0",
                        "relationship": "direct",
                        "scope": "development",
                        "dependencies": ["pkg:pypi/plugin@1.0.0"],
                    },
                    "pkg:pypi/plugin@1.0.0": {
                        "package_url": "pkg:pypi/plugin@1.0.0",
                        "relationship": "indirect",
                        "scope": "development",
                        "dependencies": [],
                    },
                },
            },
        },
    }


def test_snapshot_names_missing_environment_variables() -> None:
    environ = {key: value for key, value in ENVIRONMENT.items() if key not in {"GITHUB_SHA", "GITHUB_RUN_ID"}}

    with pytest.raises(dependency_snapshot.SnapshotError, match="GITHUB_SHA, GITHUB_RUN_ID"):
        dependency_snapshot.snapshot(_all_locks(_lock(ROOT_PACKAGE)), environ, SCANNED)


def _all_locks(root_lock: str) -> dict[str, str]:
    return {LOCK_PATH: root_lock, TOOLS_LOCK_PATH: _tools_lock(), BUILD_LOCK_PATH: _build_lock()}


def _write_tool_locks(directory: Path, *, lint: str | None = None, build: str | None = None) -> None:
    """Writes the lint and build locks; `lint` or `build` of None writes the valid fixture, "" leaves the file out."""
    for name, text, valid in (("lint", lint, _tools_lock()), ("build", build, _build_lock())):
        if text == "":
            continue
        (directory / "tools" / name).mkdir(parents=True)
        (directory / "tools" / name / "uv.lock").write_text(valid if text is None else text)


def test_main_reads_the_locks_in_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "uv.lock").write_text(_lock(ROOT_PACKAGE + 'dependencies = [{ name = "x" }]\n', _package("x")))
    _write_tool_locks(tmp_path)
    monkeypatch.chdir(tmp_path)
    for key, value in ENVIRONMENT.items():
        monkeypatch.setenv(key, value)

    dependency_snapshot.main()

    output = capsys.readouterr().out
    assert output.count("\n") == 1
    manifests = json.loads(output)["manifests"]
    assert list(manifests["uv.lock"]["resolved"]) == ["pkg:pypi/x@1.0.0"]
    assert sorted(manifests["tools/lint/uv.lock"]["resolved"]) == ["pkg:pypi/helper@1.0.0", "pkg:pypi/tool@1.0.0"]
    assert sorted(manifests["tools/build/uv.lock"]["resolved"]) == ["pkg:pypi/backend@1.0.0", "pkg:pypi/plugin@1.0.0"]


def test_main_exits_with_the_reason(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "uv.lock").write_text(_lock(ROOT_PACKAGE, version=2))
    _write_tool_locks(tmp_path)
    monkeypatch.chdir(tmp_path)
    for key, value in ENVIRONMENT.items():
        monkeypatch.setenv(key, value)

    with pytest.raises(SystemExit) as raised:
        dependency_snapshot.main()

    assert raised.value.code == "dependency_snapshot: unsupported uv.lock format version 2"


# --- the tools lock: a virtual root, every package development ---------------------------------------------------


def test_tools_lock_packages_are_all_development_and_only_the_roots_dependencies_are_direct() -> None:
    resolved = dependency_snapshot.resolved_tool_dependencies(_tools_lock())

    assert {entry["scope"] for entry in resolved.values()} == {"development"}
    assert {name: _entry(resolved, name)["relationship"] for name in ("tool", "helper")} == {
        "tool": "direct",
        "helper": "indirect",
    }


@pytest.fixture(scope="module")
def real_tools_resolved() -> dict[str, dict[str, Any]]:
    return dependency_snapshot.resolved_tool_dependencies((ROOT / "tools" / "lint" / "uv.lock").read_text("utf-8"))


def test_real_tools_lock_classifies_every_package(real_tools_resolved: dict[str, dict[str, Any]]) -> None:
    lock = tomllib.loads((ROOT / "tools" / "lint" / "uv.lock").read_text(encoding="utf-8"))
    (root,) = [package for package in lock["package"] if package["source"] == {"virtual": "."}]
    locked = {package["name"] for package in lock["package"] if package is not root}
    direct = {entry["name"] for entry in root["dependencies"]}

    assert _names(list(real_tools_resolved)) == locked
    assert {entry["scope"] for entry in real_tools_resolved.values()} == {"development"}
    assert {name for name in locked if _entry(real_tools_resolved, name)["relationship"] == "direct"} == direct
    assert {"bandit", "semgrep", "twine", "pip-licenses"} <= direct


def test_real_build_lock_holds_only_the_backend_and_its_dependencies_as_development() -> None:
    text = (ROOT / "tools" / "build" / "uv.lock").read_text(encoding="utf-8")
    resolved = dependency_snapshot.resolved_tool_dependencies(text)
    lock = tomllib.loads(text)
    (root,) = [package for package in lock["package"] if package["source"] == {"virtual": "."}]

    assert _names(list(resolved)) == {package["name"] for package in lock["package"] if package is not root}
    assert {entry["scope"] for entry in resolved.values()} == {"development"}
    assert {name for name in _names(list(resolved)) if _entry(resolved, name)["relationship"] == "direct"} == {
        "hatchling"
    }


@pytest.mark.parametrize(
    ("lock", "message"),
    [
        (_lock(ROOT_PACKAGE), "expected one virtual root package, found 0"),
        (
            _lock(TOOLS_ROOT_PACKAGE, TOOLS_ROOT_PACKAGE.replace("lint", "other")),
            "expected one virtual root package, found 2",
        ),
        (
            _lock(TOOLS_ROOT_PACKAGE + '\n[package.dev-dependencies]\nlint = [{ name = "x" }]\n', _package("x")),
            "the tools lock root has unclassified ['dev-dependencies']",
        ),
        (
            _lock(
                TOOLS_ROOT_PACKAGE + 'dependencies = [{ name = "x" }]\n',
                'name = "x"\nversion = "1"\nsource = { git = "https://example.test/x" }\n',
            ),
            "unsupported source",
        ),
    ],
)
def test_unsupported_tools_locks_fail_with_the_reason(lock: str, message: str) -> None:
    with pytest.raises(dependency_snapshot.SnapshotError) as raised:
        dependency_snapshot.resolved_tool_dependencies(lock)

    assert message in str(raised.value)


def test_the_package_lock_is_not_accepted_as_a_tools_lock_and_the_reverse() -> None:
    with pytest.raises(dependency_snapshot.SnapshotError, match="expected one editable root package, found 0"):
        dependency_snapshot.resolved_dependencies(_tools_lock())


@pytest.mark.parametrize("resolve", ["resolved_dependencies", "resolved_tool_dependencies"])
def test_a_lock_that_is_not_toml_fails_with_the_reason(resolve: str) -> None:
    with pytest.raises(dependency_snapshot.SnapshotError, match="a lock is not valid TOML"):
        getattr(dependency_snapshot, resolve)("version = [")


def test_snapshot_names_a_missing_lock() -> None:
    with pytest.raises(
        dependency_snapshot.SnapshotError, match="missing lock\\(s\\) tools/lint/uv.lock, tools/build/uv.lock"
    ):
        dependency_snapshot.snapshot({LOCK_PATH: _lock(ROOT_PACKAGE)}, ENVIRONMENT, SCANNED)


@pytest.mark.parametrize(
    ("lint", "build", "absent"),
    [("", None, "tools/lint/uv.lock"), (None, "", "tools/build/uv.lock")],
    ids=["lint-lock", "build-lock"],
)
def test_main_exits_when_a_tools_lock_is_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lint: str | None, build: str | None, absent: str
) -> None:
    (tmp_path / "uv.lock").write_text(_lock(ROOT_PACKAGE))
    _write_tool_locks(tmp_path, lint=lint, build=build)
    monkeypatch.chdir(tmp_path)
    for key, value in ENVIRONMENT.items():
        monkeypatch.setenv(key, value)

    with pytest.raises(SystemExit) as raised:
        dependency_snapshot.main()

    assert raised.value.code == f"dependency_snapshot: {absent} not found"


@pytest.mark.parametrize("which", ["lint", "build"])
def test_main_exits_when_a_tools_lock_is_malformed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, which: str) -> None:
    (tmp_path / "uv.lock").write_text(_lock(ROOT_PACKAGE))
    _write_tool_locks(tmp_path, **{which: _lock(TOOLS_ROOT_PACKAGE, version=2)})
    monkeypatch.chdir(tmp_path)
    for key, value in ENVIRONMENT.items():
        monkeypatch.setenv(key, value)

    with pytest.raises(SystemExit) as raised:
        dependency_snapshot.main()

    assert raised.value.code == "dependency_snapshot: unsupported uv.lock format version 2"
