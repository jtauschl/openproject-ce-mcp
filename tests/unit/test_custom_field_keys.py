"""The one grammar of a custom field key, in strict mode (what a server named) and caller mode (what a person typed),
and the guard that nothing else compiles it."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from openproject_ce_mcp.app.policies.custom_field_keys import (
    CustomKey,
    is_custom_comment_key,
    is_typed_custom_comment_key,
    parse_custom_key,
    parse_typed_custom_key,
)

SRC = Path(__file__).resolve().parents[2] / "src" / "openproject_ce_mcp"


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("customField1", CustomKey("customField", "1")),
        ("customField12", CustomKey("customField", "12")),
        ("customComment12", CustomKey("customComment", "12")),
    ],
)
def test_strict_mode_reads_the_exact_spelling(key: str, expected: CustomKey) -> None:
    assert parse_custom_key(key) == expected


@pytest.mark.parametrize(
    "key",
    [
        "",
        "customField",
        "customField0",
        "customField012",
        "customField1x",
        " customField12",
        "customField12 ",
        "customField12\n",
        "customfield12",
        "CUSTOMFIELD12",
        "customcomment12",
        "CUSTOMCOMMENT12",
        "customField١٢",
        "customField1١",
        "customComment٣",
        "customComment2٣",
        "subject",
        "_links",
    ],
)
def test_strict_mode_refuses_every_other_spelling(key: str) -> None:
    assert parse_custom_key(key) is None


@pytest.mark.parametrize(
    "typed",
    ["customField12", "customfield12", "CUSTOMFIELD12", "CustomField12", " customField12 ", "\tCUSTOMFIELD12\n"],
)
def test_caller_mode_strips_and_reads_the_field_prefix_in_any_case(typed: str) -> None:
    assert parse_typed_custom_key(typed) == CustomKey("customField", "12")


@pytest.mark.parametrize("typed", ["customComment12", " customComment12 "])
def test_caller_mode_strips_a_comment_key(typed: str) -> None:
    assert parse_typed_custom_key(typed) == CustomKey("customComment", "12")


@pytest.mark.parametrize(
    "typed",
    [
        "customcomment12",
        "CUSTOMCOMMENT12",
        "customField0",
        "customField012",
        "customField1x",
        "customField",
        "cuſtomfield12",
        "customField١٢",
        "customField1١",
        "customfield1١",
        "Story points",
    ],
)
def test_caller_mode_keeps_the_comment_prefix_exact_and_refuses_what_is_no_key(typed: str) -> None:
    assert parse_typed_custom_key(typed) is None


def test_a_key_knows_its_field_and_whether_it_is_a_comment() -> None:
    comment = CustomKey("customComment", "12")

    assert comment.is_comment and comment.field_key == "customField12" and comment.key == "customComment12"
    assert not CustomKey("customField", "12").is_comment


def test_the_comment_predicates_split_strict_and_caller_mode() -> None:
    assert is_custom_comment_key("customComment12") and not is_custom_comment_key(" customComment12")
    assert is_typed_custom_comment_key(" customComment12 ") and not is_typed_custom_comment_key("customcomment12")
    assert not is_custom_comment_key("customField12") and not is_typed_custom_comment_key("customField12")


def _compiled_patterns(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: list[str] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "compile"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            found.append(node.args[0].value)
    return found


# Patterns that read a custom key for a different purpose and stay apart on purpose: the raw-key test of a hide
# pattern, the two filter-key grammars (they also take `cf_<N>`), and the stored query filter name.
SEPARATE_ON_PURPOSE = {
    ("app/policies/hidden_fields.py", r"custom(?:field|comment)\d+"),
    ("tools_validation.py", r"^(cf_|customField)([1-9]\d*)$"),
    ("app/services/_custom_field_filters.py", r"^(cf_|customField)([1-9]\d*)$"),
    ("app/policies/stored_query_policy.py", r"customField(\d+)\Z"),
}
HOME = "app/policies/custom_field_keys.py"


def test_no_module_but_the_home_compiles_the_custom_key_grammar() -> None:
    found = {
        (path.relative_to(SRC).as_posix(), pattern)
        for path in SRC.rglob("*.py")
        for pattern in _compiled_patterns(path)
        if "custom" in pattern.casefold()
    }

    assert {entry for entry in found if entry[0] != HOME} == SEPARATE_ON_PURPOSE
    assert {pattern for path, pattern in found if path == HOME} == {
        r"(customField|customComment)([1-9]\d*)",
        r"(?i:customfield)([1-9]\d*)",
    }
