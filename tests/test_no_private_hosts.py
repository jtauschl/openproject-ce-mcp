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
  The domain of a URL's user information (`https://user@host/`) and of a remote (`git@host:path`) is read. The
  guard fails closed: an `@` that follows a `://` in the same run of non-whitespace characters belongs to user
  information, so a contact written without whitespace after a URL (`https://example.com?contact=a@host`,
  `{"url":"https://u@x","mail":"a@host"}`) is reported; put a space before it.
- In a Python file only comments, docstrings and string literals are read, so an attribute access such as
  a call on a logger is never taken for a host; every other file is read line by line.
- The scan covers the trees and root files below. It reads the working tree and does not ask git; only the top-level
  inventory asks git which entries a commit could hold (tracked, or untracked and not ignored), so a local file the
  repository ignores needs no entry here. The tests run from a git checkout, not from an unpacked sdist (which ships
  `tests/` but not `.github/`, `docker/`, `tools/` or `dev`). A file kind that is neither scanned nor exempt fails
  `test_every_file_of_the_trees_is_scanned_or_exempt`, and a top-level entry that is neither scanned nor a binary-asset
  directory fails `test_every_top_level_entry_is_scanned_or_exempt`.
"""

from __future__ import annotations

import io
import re
import subprocess
import tokenize
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

_TREES = ("src", "tests", "docs", "docker", "tools", ".github", "skills")
_ROOT_FILES = (
    ".editorconfig",
    ".gitignore",
    ".gitleaksignore",
    ".markdownlint-cli2.jsonc",
    ".mcp.json.example",
    ".python-version",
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
_BINARY_ASSET_SUFFIXES = _BINARY_SUFFIXES | {".jpg"}
_LOCAL_PARTS = {".venv", "__pycache__", ".mypy_cache", ".ruff_cache", ".pytest_cache"}
# Top-level directories that hold binary assets only; `test_a_binary_asset_directory_holds_binary_files_only` keeps a
# text file from hiding below one. Their suffixes are not exempt in the scanned trees: a `*.jpg` there fails
# `test_every_file_of_the_trees_is_scanned_or_exempt` instead of passing unread.
_BINARY_ASSET_DIRS = ("img",)

_TLDS = ("com", "org", "net", "de", "io", "dev", "app", "eu", "cloud", "info", "me", "co", "uk", "ch", "at")
_LABEL = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
_HOST = re.compile(
    r"(?<![\w-])(?<!\w\.)(?:" + _LABEL + r"\.)+(?:" + "|".join(_TLDS) + r")(?:\." + _LABEL + r")*(?![\w@-])",
    re.IGNORECASE,
)
_PERCENT_AT = re.compile(r"%40", re.IGNORECASE)
# A host after an `@` is read as user information when a `://` stands before the `@` in the same run of non-whitespace
# characters: a password may hold a quote, a `?` or a placeholder (`p^ss`, `"$TOKEN"`, `"${TOKEN:?required}"`), so no
# character but whitespace may end the authority. The price is stated in the module docstring.
_URL_USER_INFORMATION = re.compile(r"://\S*$")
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


# `.gitignore` ignores `.env*` except the template `.env.example`, which is tracked and must be read.
def _is_local_env_file(name: str) -> bool:
    return name.startswith(".env") and name != ".env.example"


def _is_exempt(path: Path) -> bool:
    return path.suffix in _BINARY_SUFFIXES or _is_local_env_file(path.name)


def _scanned_files() -> list[Path]:
    found = [ROOT / name for name in _ROOT_FILES if (ROOT / name).is_file()]
    return found + [path for path in _tree_files() if _is_scanned(path)]


def _top_level_names_a_commit_could_hold(root: Path) -> set[str]:
    listing = subprocess.run(
        ["git", "-C", str(root), "ls-files", "--cached", "--others", "--exclude-per-directory=.gitignore", "-z"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return {entry.split("/", 1)[0] for entry in listing.split("\0") if entry}


def _unaccounted_top_level_entries(root: Path) -> list[str]:
    declared = {*_TREES, *_ROOT_FILES, *_BINARY_ASSET_DIRS}
    of_the_wrong_type = {name for name in _ROOT_FILES if (root / name).is_dir()} | {
        name for name in (*_TREES, *_BINARY_ASSET_DIRS) if (root / name).is_file()
    }
    return sorted(_top_level_names_a_commit_could_hold(root) - declared | of_the_wrong_type)


def _non_binary_files_below_binary_asset_dirs(root: Path) -> list[str]:
    return sorted(
        path.relative_to(root).as_posix()
        for directory in _BINARY_ASSET_DIRS
        if (root / directory).is_dir()
        for path in (root / directory).rglob("*")
        if path.is_file() and path.suffix not in _BINARY_ASSET_SUFFIXES
    )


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


def test_every_top_level_entry_is_scanned_or_exempt() -> None:
    assert _unaccounted_top_level_entries(ROOT) == []


def test_a_binary_asset_directory_holds_binary_files_only() -> None:
    assert _non_binary_files_below_binary_asset_dirs(ROOT) == []


def _git_repository(path: Path) -> None:
    subprocess.run(["git", "-C", str(path), "init", "-q"], check=True)
    (path / ".gitignore").write_text((ROOT / ".gitignore").read_text(encoding="utf-8"), encoding="utf-8")


def test_a_new_top_level_entry_is_unaccounted_but_declared_and_ignored_entries_are_not(tmp_path: Path) -> None:
    _git_repository(tmp_path)
    for name in (*_ROOT_FILES, "GEMINI.md", "CONTINUE.md", "SELF_REVIEW.md", "local.properties", ".env.local"):
        if name != ".gitignore":
            (tmp_path / name).write_text("", encoding="utf-8")
    for name in (*_TREES, *_BINARY_ASSET_DIRS, ".venv", "dist"):
        (tmp_path / name).mkdir(exist_ok=True)
        (tmp_path / name / "file.txt").write_text("", encoding="utf-8")
    assert _unaccounted_top_level_entries(tmp_path) == []
    (tmp_path / "notes.txt").write_text("", encoding="utf-8")
    (tmp_path / "scratch").mkdir()
    (tmp_path / "scratch" / "file.txt").write_text("", encoding="utf-8")
    (tmp_path / ".env.example").write_text("", encoding="utf-8")
    assert _unaccounted_top_level_entries(tmp_path) == [".env.example", "notes.txt", "scratch"]


def test_a_tracked_entry_is_unaccounted_even_when_ignored_or_deleted_and_personal_excludes_do_not_count(
    tmp_path: Path,
) -> None:
    _git_repository(tmp_path)
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "wheel.txt").write_text("", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-f", "dist/wheel.txt"], check=True)
    (tmp_path / "dist" / "wheel.txt").unlink()
    (tmp_path / "notes.txt").write_text("", encoding="utf-8")
    (tmp_path / ".git" / "info").mkdir(exist_ok=True)
    (tmp_path / ".git" / "info" / "exclude").write_text("notes.txt\n", encoding="utf-8")
    assert _unaccounted_top_level_entries(tmp_path) == ["dist", "notes.txt"]


@pytest.mark.parametrize("part", sorted(_LOCAL_PARTS))
def test_a_directory_the_tree_walk_skips_is_ignored_by_the_repository(part: str) -> None:
    ignored = subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", "--no-index", f"docs/{part}/probe.txt"])
    assert ignored.returncode == 0, part


def test_a_declared_name_of_the_wrong_entry_type_is_unaccounted(tmp_path: Path) -> None:
    _git_repository(tmp_path)
    (tmp_path / ".gitleaksignore").mkdir()
    (tmp_path / ".gitleaksignore" / "notes.txt").write_text("", encoding="utf-8")
    (tmp_path / "docs").write_text("", encoding="utf-8")
    assert _unaccounted_top_level_entries(tmp_path) == [".gitleaksignore", "docs"]


def test_a_text_file_below_a_binary_asset_directory_is_found_but_a_local_directory_is_not_walked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "img" / "nested").mkdir(parents=True)
    (tmp_path / "img" / "logo.jpg").write_bytes(b"\xff\xd8")
    (tmp_path / "img" / "nested" / "note.md").write_text(f"measured on {_PLANTED}\n", encoding="utf-8")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "readme.txt").write_text("text\n", encoding="utf-8")
    walked: list[str] = []
    original = Path.rglob

    def recording(self: Path, *args: object, **kwargs: object) -> object:
        walked.append(self.relative_to(tmp_path).as_posix())
        return original(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "rglob", recording)
    assert _non_binary_files_below_binary_asset_dirs(tmp_path) == ["img/nested/note.md"]
    assert walked == ["img"]


def test_a_jpg_outside_a_binary_asset_directory_is_not_exempt_from_the_scan() -> None:
    assert not _is_exempt(ROOT / "docs" / "notes.jpg")
    assert not _is_exempt(ROOT / ".env.example")
    assert _is_exempt(ROOT / ".env.local")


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


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(f"https://user%40example.com@{_PLANTED}/x", [_PLANTED], id="encoded-at-then-at"),
        pytest.param(f"https://user%40example.com%40{_PLANTED}/x", [_PLANTED], id="two-encoded-ats"),
        pytest.param(f"https://user@a@{_PLANTED}/x", [_PLANTED], id="two-plain-ats"),
        pytest.param(f"https://user@x%40{_PLANTED}/x", [_PLANTED], id="at-then-encoded-at"),
        pytest.param(f"https://example.com?contact=name@{_PLANTED_MAIL}", [_PLANTED_MAIL], id="limit-contact-in-query"),
        pytest.param(
            f"https://example.com?contact=name%40{_PLANTED_MAIL}", [_PLANTED_MAIL], id="limit-encoded-contact-in-query"
        ),
        pytest.param(
            f"https://example.com#contact=name@{_PLANTED_MAIL}", [_PLANTED_MAIL], id="limit-contact-in-fragment"
        ),
        pytest.param(
            f"https://example.com#contact=name%40{_PLANTED_MAIL}",
            [_PLANTED_MAIL],
            id="limit-encoded-contact-in-fragment",
        ),
        pytest.param(f"https://example.com/path name@{_PLANTED_MAIL}", [], id="contact-after-path"),
        pytest.param(f"[name@{_PLANTED_MAIL}](https://example.com)", [], id="contact-in-link-text"),
        pytest.param(
            f'{{"url":"https://user@example.com","contact":"ada@{_PLANTED_MAIL}"}}',
            [_PLANTED_MAIL],
            id="limit-contact-in-next-json-field",
        ),
        pytest.param(
            f"contacts: ['https://user@example.com','ada@{_PLANTED_MAIL}']",
            [_PLANTED_MAIL],
            id="limit-contact-in-next-single-quoted-item",
        ),
        pytest.param(f'https://user:"$TOKEN"@{_PLANTED}/x', [_PLANTED], id="quoted-password-placeholder"),
        pytest.param(
            f'curl https://user%40example.com:"$TOKEN"@{_PLANTED}/x', [_PLANTED], id="encoded-user-and-quoted-password"
        ),
        pytest.param(f"https://user:p'ss@{_PLANTED}/x", [_PLANTED], id="password-with-apostrophe"),
        pytest.param(
            f'curl https://user:"${{TOKEN:?required}}"@{_PLANTED}/x', [_PLANTED], id="password-with-required-expansion"
        ),
        pytest.param(
            f'curl https://user%40example.com:"${{TOKEN:?required}}"@{_PLANTED}/x',
            [_PLANTED],
            id="encoded-user-and-required-expansion",
        ),
        pytest.param(f"https://user:p^ss@{_PLANTED}/x", [_PLANTED], id="password-with-caret"),
        pytest.param(f"https://user:${{TOKEN}}@{_PLANTED}/x", [_PLANTED], id="password-placeholder-with-braces"),
        pytest.param(f"https://user:<TOKEN>@{_PLANTED}/x", [_PLANTED], id="password-placeholder-with-angle-brackets"),
        pytest.param(f"https://user@{_PLANTED}/x", [_PLANTED], id="control-user-information"),
        pytest.param(f"https://user%40{_PLANTED}/x", [_PLANTED], id="control-encoded-user-information"),
    ],
)
def test_user_information_is_everything_before_the_last_at_of_the_authority(text: str, expected: list[str]) -> None:
    assert _offending_hosts(text) == expected


def test_a_host_in_an_f_string_literal_is_found(tmp_path: Path) -> None:
    sample = tmp_path / "sample.py"
    sample.write_text(f'X = f"{{a}} lit-host.{_PLANTED}"\n', encoding="utf-8")
    assert [(line, host) for line, text in _texts(sample) for host in _hosts(text)] == [(1, f"lit-host.{_PLANTED}")]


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
