"""The table of new write refusals in `docs/field-hiding.md` must list exactly the rows of `NEW_REFUSALS`, in both
directions: a row the fixture has and the page lacks, and a row the page has and the fixture lacks, both fail. The
fixture itself is checked against the write declaration by `test_write_key_tables.py`. The page source is also read
with text patterns that catch the usual ways of hiding or breaking the table and its links; they are heuristics on the
source, not a Markdown parser, and prove nothing about the rendered page. Whether the page renders as a table, whether
the anchor is reachable and whether a link is visible is checked by hand (Pandoc, GFM)."""

from __future__ import annotations

import re
from pathlib import Path

from _write_key_guard_census import NEW_REFUSALS

_ROOT = Path(__file__).resolve().parents[2]
_PAGE = _ROOT / "docs" / "field-hiding.md"
_HEADING = "## Writes: every key a tool sends"
_SLUG = "writes-every-key-a-tool-sends"
_LINKS = {
    _ROOT / "CHANGELOG.md": f"docs/field-hiding.md#{_SLUG}",
    _ROOT / "docs" / "configuration.md": f"field-hiding.md#{_SLUG}",
}

_Row = tuple[str, str, frozenset[tuple[str, str]]]
_ROW = re.compile(r"\| `([^`]+)` \| `([^`]+)` \| (`[^`]+`(?:, `[^`]+`)*) \|")
_HEADER = "| Entity | Key the tool sends | Refused while this field is hidden |"
_SEPARATOR = "| --- | --- | --- |"

_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_ATX = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
_SETEXT = re.compile(r"^ {0,3}(?:=+|-+)[ \t]*$")
_CODE_SPAN = re.compile(r"`[^`\n]*`")
_HTML = re.compile(r"<[A-Za-z/!?]")
_LINK_TARGET = re.compile(r"\]\(([^)\s]*)\)")
# Every character that `str.splitlines` and some renderers treat as a line break besides "\n".
_OTHER_LINE_BREAKS = re.compile(r"[\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029]")


def _owner(entity: str, token: str) -> tuple[str, str]:
    owner_entity, dot, field = token.partition(".")
    return (owner_entity, field) if dot else (entity, token)


def _slug(heading_text: str) -> str:
    return re.sub(r"[^\w\- ]", "", heading_text.lower()).replace(" ", "-")


def _page_lines() -> list[str]:
    """The page split at "\\n" only, read as bytes so that a lone carriage return is not normalised away."""
    text = _PAGE.read_bytes().decode("utf-8")
    assert not _OTHER_LINE_BREAKS.search(text), "the page holds a line break character other than a newline"
    return text.split("\n")


def _headings(lines: list[str]) -> list[tuple[int, int, str]]:
    """(line index, level, text) of every ATX or setext heading outside a fence; a fence that is still open at the end
    of the page fails, because it would turn everything after it into code on the rendered page."""
    headings: list[tuple[int, int, str]] = []
    fence: str | None = None
    for index, line in enumerate(lines):
        marker = _FENCE.match(line)
        if fence is not None:
            if (
                marker
                and marker.group(1)[0] == fence[0]
                and len(marker.group(1)) >= len(fence)
                and line.strip() == marker.group(1)
            ):
                fence = None
            continue
        if marker:
            fence = marker.group(1)
            continue
        atx = _ATX.match(line)
        if atx:
            headings.append((index, len(atx.group(1)), atx.group(2)))
        elif index and _SETEXT.match(line) and lines[index - 1].strip():
            headings.append((index - 1, 1 if line.strip().startswith("=") else 2, lines[index - 1].strip()))
    assert fence is None, "a code fence on the page is never closed"
    return headings


def _section() -> list[str]:
    """The lines under the one heading whose anchor is `_SLUG`, up to the next heading of level 2 or above."""
    lines = _page_lines()
    headings = _headings(lines)
    owners = [h for h in headings if _slug(h[2]) == _SLUG]
    assert len(owners) == 1, f"expected exactly one heading with the anchor #{_SLUG}, found {len(owners)}"
    start, level, _text = owners[0]
    assert lines[start] == _HEADING, f"the heading must read exactly {_HEADING!r}: {lines[start]!r}"
    assert level == 2
    after = [h[0] for h in headings if h[0] > start and h[1] <= 2]
    section = lines[start + 1 : after[0] if after else len(lines)]
    text = "\n".join(section)
    assert not any(_FENCE.match(line) for line in section), "the section must not hold a code fence"
    assert "<!--" not in text and "-->" not in text, "the section must not hold an HTML comment"
    assert not _HTML.search(_CODE_SPAN.sub("", text)), (
        "the section must not hold HTML: a wrapper stops the table rendering"
    )
    return section


def _table_block(section: list[str]) -> list[str]:
    """The one run of consecutive lines that contain a pipe: a blank or text line inside the table splits it in two."""
    blocks: list[list[str]] = []
    previous_had_pipe = False
    for line in section:
        has_pipe = "|" in line
        if has_pipe:
            if previous_had_pipe:
                blocks[-1].append(line)
            else:
                blocks.append([line])
        previous_had_pipe = has_pipe
    assert len(blocks) == 1, f"expected exactly one table block, found {len(blocks)}"
    return blocks[0]


def _rows_of_the_page() -> list[_Row]:
    block = _table_block(_section())
    assert block[:2] == [_HEADER, _SEPARATOR], f"the table must start with its header and separator: {block[:2]!r}"
    rows: list[_Row] = []
    for line in block[2:]:
        match = _ROW.fullmatch(line)
        assert match, f"not a three-cell row of backticked names: {line!r}"
        entity, key, owner_cell = match.groups()
        owners = [_owner(entity, token) for token in re.findall(r"`([^`]+)`", owner_cell)]
        assert len(owners) == len(set(owners)), f"an owner is listed twice: {line!r}"
        rows.append((entity, key, frozenset(owners)))
    return rows


def test_the_page_lists_exactly_the_new_refusals_of_the_census() -> None:
    expected: list[_Row] = [(entity, key, frozenset(owners)) for entity, key, owners in NEW_REFUSALS]
    assert sorted(_rows_of_the_page(), key=repr) == sorted(expected, key=repr)


def test_the_page_lists_no_refusal_twice() -> None:
    rows = [(entity, key) for entity, key, _ in _rows_of_the_page()]
    assert len(rows) == len(set(rows))


def test_the_pages_that_link_the_section_use_its_full_anchor() -> None:
    for path, target in _LINKS.items():
        targets = [t for t in _LINK_TARGET.findall(path.read_text()) if "field-hiding.md#writes" in t]
        assert targets == [target], f"{path.name} must link exactly {target!r}, found {targets!r}"
