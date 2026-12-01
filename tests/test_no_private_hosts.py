"""Committed text names no host that is not reserved or a public service.

A measurement note that says where something was observed ("measured on <host>") is the usual way a private
instance name reaches a public tree. A deny list of private names would have to commit the names it forbids, so the
rule runs the other way: every host-like name in the scanned text must be a reserved example name or belong to a
short list of public services. A new private host fails here without anyone having listed it.

Boundaries, each stated because the check cannot see past it:
- A host is a dotted name whose last label is in `_TLDS`, together with any labels that follow it; an IP address or
  a name under another top-level domain is not read. A label with an underscore is no host label (it is not valid in
  a host name), so a dotted Python module path such as `package_name.app.module` is not taken for a host.
- An e-mail domain (`name@domain`, also written `name%40domain`) is skipped: it is contact data, not an instance.
  The domain of a URL's user information (`https://user@host/`) and of a remote (`git@host:path`) is read.
- In a Python file only comments, docstrings and string literals are read, so an attribute access such as
  a call on a logger is never taken for a host; every other file is read line by line.
- The scan covers the trees and root files below. Git is not asked, because the sdist ships `tests/` without a git
  tree; a file kind that is neither scanned nor exempt fails `test_every_file_of_the_trees_is_scanned_or_exempt`.
"""

from __future__ import annotations

import io
import re
import tokenize
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

_TREES = ("src", "tests", "docs", "docker", "tools", ".github")
_ROOT_FILES = (
    ".editorconfig",
    ".gitignore",
    ".gitleaksignore",
    ".markdownlint-cli2.jsonc",
    ".mcp.json.example",
    "CHANGELOG.md",
    "CODE_OF_CONDUCT.md",
    "CONTRIBUTING.md",
    "LICENSE",
    "README.md",
    "SECURITY.md",
    "configure_mcp.py",
    "dev",
    "glama.json",
    "pyproject.toml",
    "server.json",
    "uv.lock",
)
_TEXT_SUFFIXES = {
    ".py",
    ".md",
    ".toml",
    ".yml",
    ".yaml",
    ".json",
    ".sh",
    ".rb",
    ".txt",
    ".example",
    ".lock",
    ".manifest",
}
_TEXT_NAMES = {"CODEOWNERS", ".gitignore"}
# Not text, or local files the repository ignores: caches of the tools and an environment file.
_BINARY_SUFFIXES = {".png", ".db", ".pyc"}
_LOCAL_PARTS = {".venv", "__pycache__", "node_modules", ".mypy_cache", ".ruff_cache", ".pytest_cache"}

_TLDS = ("com", "org", "net", "de", "io", "dev", "app", "eu", "cloud", "info", "me", "co", "uk", "ch", "at")
_LABEL = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
_HOST = re.compile(
    r"(?<![\w-])(?<!\w\.)(?:" + _LABEL + r"\.)+(?:" + "|".join(_TLDS) + r")(?:\." + _LABEL + r")*(?![\w@-])",
    re.IGNORECASE,
)
_PERCENT_AT = re.compile(r"%40", re.IGNORECASE)
_URL_USER_INFORMATION = re.compile(r"://[^/\s@]*$")
_REMOTE_PATH = re.compile(r":[\w~/]")

# Top-level domains reserved by RFC 2606 for tests and documentation.
_RESERVED_TLDS = {"example", "invalid", "test", "localhost"}

# Reserved for documentation (RFC 2606) and the public services the docs, links, badges and the lock file point at; a
# name matches a domain itself or any subdomain of it.
_ALLOWED_DOMAINS = (
    "example.com",
    "example.org",
    "example.net",
    "github.com",
    "githubusercontent.com",
    "gitlab.com",
    "pypi.org",
    "pythonhosted.org",
    "python.org",
    "pypa.io",
    "openproject.org",
    "modelcontextprotocol.io",
    "shields.io",
    "contributor-covenant.org",
    "semver.org",
    "claude.com",
    "cursor.com",
    "pydantic.dev",
    "semgrep.dev",
)


# The tests plant private-looking names, and this file is scanned too: the names are assembled so that no literal
# host stands in the source.
_PLANTED = ".".join(("tracker", "acme-corp", "de"))
_PLANTED_IO = ".".join(("pm", "internal-corp", "io"))
_PLANTED_COM = ".".join(("staging", "mycompany", "com"))
_PLANTED_MAIL = ".".join(("mail", "their-company", "de"))
_ATTRIBUTE = "".join(("in", "fo"))
_LOOKALIKE_PREFIX = ".".join(("notgithub", "com"))
_LOOKALIKE_SUBDOMAIN = ".".join(("github", "com", "evil", "net"))
_LOOKALIKE_UNLISTED = ".".join(("github", "com", "evil", "local"))


def _is_contact(text: str, match: re.Match[str]) -> bool:
    start = match.start()
    if start == 0 or text[start - 1] != "@":
        return False
    return not (_URL_USER_INFORMATION.search(text[: start - 1]) or _REMOTE_PATH.match(text, match.end()))


def _hosts(text: str) -> list[str]:
    normalized = _PERCENT_AT.sub("@", text)
    return [match.group(0).lower() for match in _HOST.finditer(normalized) if not _is_contact(normalized, match)]


def _is_allowed(host: str) -> bool:
    return host.rsplit(".", 1)[-1] in _RESERVED_TLDS or any(
        host == domain or host.endswith("." + domain) for domain in _ALLOWED_DOMAINS
    )


def _offending_hosts(text: str) -> list[str]:
    return [host for host in _hosts(text) if not _is_allowed(host)]


def _python_texts(source: str) -> Iterator[tuple[int, str]]:
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if tokenize.tok_name.get(token.type) in {"COMMENT", "STRING", "FSTRING_MIDDLE"}:
            for offset, line in enumerate(token.string.splitlines()):
                yield token.start[0] + offset, line


def _texts(path: Path) -> Iterator[tuple[int, str]]:
    source = path.read_text(encoding="utf-8")
    if path.suffix == ".py":
        yield from _python_texts(source)
    else:
        yield from enumerate(source.splitlines(), start=1)


def _tree_files() -> list[Path]:
    return [
        path
        for tree in _TREES
        for path in sorted((ROOT / tree).rglob("*"))
        if path.is_file() and not _LOCAL_PARTS & set(path.relative_to(ROOT).parts)
    ]


def _is_scanned(path: Path) -> bool:
    return path.suffix in _TEXT_SUFFIXES or path.name in _TEXT_NAMES


def _is_exempt(path: Path) -> bool:
    return path.suffix in _BINARY_SUFFIXES or path.name.startswith(".env")


def _scanned_files() -> list[Path]:
    found = [ROOT / name for name in _ROOT_FILES if (ROOT / name).is_file()]
    return found + [path for path in _tree_files() if _is_scanned(path)]


def _offenders(files: list[Path]) -> list[str]:
    return [
        f"{path.relative_to(ROOT)}:{line}: {host}"
        for path in files
        for line, text in _texts(path)
        for host in _offending_hosts(text)
    ]


def test_committed_text_names_only_reserved_or_public_hosts() -> None:
    assert _offenders(_scanned_files()) == []


def test_the_scan_covers_the_trees_and_the_root_files() -> None:
    names = {path.relative_to(ROOT).as_posix() for path in _scanned_files()}
    assert {"pyproject.toml", "uv.lock", ".gitignore", "LICENSE", "tests/test_no_private_hosts.py"} <= names
    assert {".github/CODEOWNERS", ".github/workflows/test.yml", "dev"} <= names
    for tree in _TREES:
        assert any(name.startswith(tree + "/") for name in names), tree
    for suffix in (".py", ".md", ".sh", ".yml", ".toml", ".rb"):
        assert any(name.endswith(suffix) for name in names), suffix


def test_every_file_of_the_trees_is_scanned_or_exempt() -> None:
    assert [
        path.relative_to(ROOT).as_posix() for path in _tree_files() if not _is_scanned(path) and not _is_exempt(path)
    ] == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (f"measured on {_PLANTED}, OpenProject 17.9", [_PLANTED]),
        (f"see https://{_PLANTED_IO}/projects/x", [_PLANTED_IO]),
        (f"host: {_PLANTED_COM}", [_PLANTED_COM]),
        (f"the build runs on {_LOOKALIKE_SUBDOMAIN}", [_LOOKALIKE_SUBDOMAIN]),
        (f"the build runs on {_LOOKALIKE_UNLISTED}", [_LOOKALIKE_UNLISTED]),
        (f"measured on {_PLANTED.upper()}", [_PLANTED]),
        (f"NO_PROXY=.{_PLANTED_COM}", [_PLANTED_COM]),
        (f"allow *.{_PLANTED_COM}", [_PLANTED_COM]),
        (f"https://token@{_PLANTED}/x", [_PLANTED]),
        (f"https://user:secret@{_PLANTED}/x", [_PLANTED]),
        (f"git@{_PLANTED}:org/repo.git", [_PLANTED]),
        (f"ssh://git@{_PLANTED}/org/repo", [_PLANTED]),
        (f"https%3A%2F%2F{_PLANTED}", ["2f" + _PLANTED]),
        (f"x {_PLANTED_IO} y {_PLANTED}", [_PLANTED_IO, _PLANTED]),
    ],
)
def test_a_private_host_is_an_offender(text: str, expected: list[str]) -> None:
    assert _offending_hosts(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "op.example.com and evil.example.com",
        "see https://github.com/jtauschl/openproject-ce-mcp and raw.githubusercontent.com",
        "https://community.openproject.org/wp/1",
        f'write to someone@{_PLANTED_MAIL} or `list_users(search="@{_PLANTED_COM}")`',
        f"someone@{_PLANTED_MAIL}: please reply, or first.co@{_PLANTED_MAIL}.",
        f"/api/v3/users/ada%40example.com and %40{_PLANTED_MAIL} and ada%40{_PLANTED_MAIL}",
        "[package.dev-dependencies] and [tool.ruff.lint.per-file-ignores]",
        "no host here, only a file tools.py and a call payload.get",
        "https://example.com. and (see example.org).",
    ],
)
def test_reserved_public_and_contact_names_are_not_offenders(text: str) -> None:
    assert _offending_hosts(text) == []


def test_an_allowed_domain_does_not_cover_a_lookalike() -> None:
    assert _is_allowed("raw.githubusercontent.com")
    assert _is_allowed(".".join(("sub", "example", "com")))
    assert not _is_allowed(_LOOKALIKE_PREFIX)
    assert not _is_allowed(_LOOKALIKE_SUBDOMAIN)
    assert not _is_allowed(_LOOKALIKE_UNLISTED)
    assert _is_allowed(".".join(("anything", "example"))) and _is_allowed(".".join(("host", "invalid")))


def test_a_python_attribute_is_not_read_as_a_host_but_a_docstring_and_a_comment_are(tmp_path: Path) -> None:
    sample = tmp_path / "sample.py"
    sample.write_text(
        f'"""Doc names doc-host.{_PLANTED}."""\n\n\ndef f(logger):\n    logger.{_ATTRIBUTE}("x")  # note note-host.{_PLANTED}\n'
        f'    return "literal-host.{_PLANTED}"\n',
        encoding="utf-8",
    )
    assert [(line, host) for line, text in _texts(sample) for host in _hosts(text)] == [
        (1, f"doc-host.{_PLANTED}"),
        (5, f"note-host.{_PLANTED}"),
        (6, f"literal-host.{_PLANTED}"),
    ]


def test_a_host_in_a_multi_line_python_string_is_found_on_its_line(tmp_path: Path) -> None:
    sample = tmp_path / "sample.py"
    sample.write_text(f'TEXT = """first\nsecond {_PLANTED}\n"""\n', encoding="utf-8")
    assert [(line, host) for line, text in _texts(sample) for host in _hosts(text)] == [(2, _PLANTED)]


def test_a_host_in_a_markdown_file_is_found_on_its_line(tmp_path: Path) -> None:
    sample = tmp_path / "sample.md"
    sample.write_text(f"fine\nmeasured on {_PLANTED}\n", encoding="utf-8")
    assert [(line, host) for line, text in _texts(sample) for host in _hosts(text)] == [(2, _PLANTED)]
