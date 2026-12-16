"""Every deliberately open selector is a pinned fact: spelled, probed, and written down in the docs.

`_open_selectors.OPEN` lists what the hide settings do not close yet. The checks:

- each entry is well formed for its kind, and a probed entry names a real `(entity, field)` owner of a hide entity;
- each member exists in its universe (a read tool parameter, a column, a result class or member), so a renamed or
  removed member cannot stay listed;
- each probed entry is run through the real entry point of its universe with a field hidden that no selector depends on
  (the baseline, which must complete; for a parameter it also reaches the server) and then with its owner hidden: the
  call completes while the entry is still open; the refusal that names this owner means the gap is closed and the entry is stale; any other
  exception is an unexpected failure, so an unrelated error can neither keep an entry open nor retire it;
- the "Known limits" section of `docs/field-hiding.md` carries one marker per bullet, and the `(limit, member)` pairs of
  the markers equal those of the registry in both directions, each member of the product (a parameter,
  a column, a class) also named in backticks in its bullet; the members of a recorded design limit or of a universe no
  test compares yet are anchored by their marker alone.

Stated boundary: a wrong or incomplete reading of what a selector depends on is shared by the owners and this guard
(a probe cannot tell a right owner from a wrong one: both complete while the gap is open); deleting an entry, its docs
pair and its probe together is a reviewed diff of tables, not a test failure; a gap closed by withholding a value or
by a service the probe does not run is not seen as closed (the probe of a parameter runs the tool and its service, the
probes of columns run the policy functions); an unprobed entry (owner `*`) is guarded only by its docs pair and the
existence of its member; the docs anchor proves that a bullet names the member, not that its sentence is true; the
anchor compares `(limit, member)` pairs, so deleting one owner of a member that has several keeps the member pinned
(each remaining owner has its own probe).
"""

from __future__ import annotations

import dataclasses
import inspect
import re
from collections.abc import Callable
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

import httpx
import pytest
from _client_test_helpers import make_settings
from _entity_fields import entity_fields
from _open_selectors import (
    ANY_OWNER,
    CONFIRMED_GAP,
    DESIGN,
    NO_OWNER,
    OPEN,
    PENDING_DECISION,
    PROBED,
    UNPROBED,
    UNVERIFIED,
)
from _read_tool_harness import READABLE, item
from test_filter_on_hidden_field_runtime import _call, _refusal_text

from openproject_ce_mcp import models, project_columns, tools, work_package_columns
from openproject_ce_mcp.app.errors import InvalidInputError
from openproject_ce_mcp.app.policies import filter_policy, project_query_policy, work_package_query_policy
from openproject_ce_mcp.app.policies.stored_query_policy import (
    STORED_COLUMN_OWNERS,
    STORED_ONLY_COLUMNS,
    ensure_stored_query_allowed,
)
from openproject_ce_mcp.app.stored_query import StoredQuery, StoredSort
from openproject_ce_mcp.config import HIDE_FIELD_ENV_BY_ENTITY
from openproject_ce_mcp.tool_errors import ToolInputError
from openproject_ce_mcp.tools_runtime import _TOOL_FUNCTIONS

DOC = Path(__file__).resolve().parents[2] / "docs" / "field-hiding.md"
SECTION = "## Known limits"
# A recorded design limit has no member in the product, so it has a slug, not a name a reader could look up, and its
# bullet need not quote it.
PROSE_ONLY_UNIVERSES = frozenset({"design"})
HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
MARKER = re.compile(r"<!--\s*limit:\s*([a-z0-9-]+)\s*\|(.*?)-->", re.DOTALL)
TICKET = re.compile(r"OPM-\d+")
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")

READ_TOOLS = {name for names in tools.READ_TOOLS_BY_SCOPE.values() for name in names}
UNRELATED = {"work_package": ("zzz_unrelated",)}

STATUSES = {PROBED: {CONFIRMED_GAP, PENDING_DECISION, UNVERIFIED}, UNPROBED: {PENDING_DECISION, UNVERIFIED}}


def _parameter_exists(member: str) -> bool:
    tool, _, parameter = member.partition(".")
    return tool in READ_TOOLS and parameter in inspect.signature(_TOOL_FUNCTIONS[tool]).parameters


# The typed sort and group columns of each entity, and the pattern keys that stand for a family of columns.
COLUMNS_OF = {
    "project": project_columns.SORTABLE_FIELDS | {"cf_<id>", "project_phase_<id>"},
    "work_package": work_package_columns.SORTABLE_FIELDS | work_package_columns.GROUPABLE_FIELDS | {"cf_<id>"},
}
STORED_COLUMNS = (
    work_package_columns.COLUMN_RESULT_FIELDS.keys()
    | work_package_columns.COLUMNS_WITHOUT_RESULT_FIELD.keys()
    | STORED_ONLY_COLUMNS.keys()
    | STORED_COLUMN_OWNERS.keys()
)


def _column_exists(member: str) -> bool:
    entity, _, column = member.partition(":")
    return column in COLUMNS_OF.get(entity, set())


def _class_exists(member: str) -> bool:
    name, _, attribute = member.partition(".")
    model = getattr(models, name, None)
    if not dataclasses.is_dataclass(model):
        return False
    return not attribute or any(fnmatchcase(field.name, attribute) for field in dataclasses.fields(model))


# The universes whose members are checked for existence; every universe an entry uses needs a check.
MEMBER_CHECKS: dict[str, Callable[[str], bool]] = {
    "parameter": _parameter_exists,
    "column": _column_exists,
    "stored-column": lambda member: member in STORED_COLUMNS,
    "class": _class_exists,
    "design": lambda member: SLUG.fullmatch(member.replace("_", "-")) is not None,
}
# The universes whose probed entries have a probe below.
PROBED_UNIVERSES = {"parameter", "column", "stored-column"}


def _owner(owner: str) -> tuple[str, str]:
    entity, _, field = owner.partition(".")
    return entity, field


def test_every_entry_is_well_formed_for_its_kind() -> None:
    problems: list[str] = []
    for (universe, member, owner), entry in sorted(OPEN.items()):
        label = f"{universe}:{member}:{owner}"
        if (universe == "design") != (entry.kind == DESIGN):
            problems.append(f"{label}: the design universe and the design kind go together")
        if entry.kind == PROBED and owner in (ANY_OWNER, NO_OWNER):
            problems.append(f"{label}: a probed entry names a concrete owner")
        if entry.kind == UNPROBED and owner != ANY_OWNER:
            problems.append(f"{label}: an unprobed entry has owner {ANY_OWNER}")
        if entry.kind == DESIGN and owner != NO_OWNER:
            problems.append(f"{label}: a design limit has owner {NO_OWNER}")
        if entry.kind not in STATUSES and entry.kind != DESIGN:
            problems.append(f"{label}: unknown kind {entry.kind!r}")
        if entry.kind in STATUSES and entry.status not in STATUSES[entry.kind]:
            problems.append(f"{label}: status {entry.status!r} is not allowed for a {entry.kind} entry")
        if entry.kind == DESIGN and entry.status is not None:
            problems.append(f"{label}: a design limit has no status")
        if entry.kind != DESIGN and not (entry.ticket and TICKET.fullmatch(entry.ticket)):
            problems.append(f"{label}: an open entry names its ticket")
        if entry.ticket is not None and not TICKET.fullmatch(entry.ticket):
            problems.append(f"{label}: the ticket {entry.ticket!r} is no ticket id")
        if not SLUG.fullmatch(entry.limit):
            problems.append(f"{label}: the limit {entry.limit!r} is no docs slug")
        for name in ("source", "reason"):
            if not getattr(entry, name).strip():
                problems.append(f"{label}: empty {name}")
        if universe not in MEMBER_CHECKS:
            problems.append(f"{label}: no existence check for the universe {universe!r}")
        elif not MEMBER_CHECKS[universe](member):
            problems.append(f"{label}: the member is not in its universe")

    assert problems == []


def test_every_probed_owner_is_a_field_of_a_hide_entity() -> None:
    problems = []
    for (universe, member, owner), entry in sorted(OPEN.items()):
        if entry.kind != PROBED:
            continue
        entity, field = _owner(owner)
        if entity not in HIDE_FIELD_ENV_BY_ENTITY or field not in entity_fields(entity):
            problems.append(f"{universe}:{member}: {owner} is no (entity, field) of a hide entity")

    assert problems == []


def test_no_entry_stays_open_for_a_parameter_that_a_filter_row_guards() -> None:
    """A parameter with a row in `FILTER_FIELDS` is refused by the row, so an entry for it is stale: an unprobed entry
    (owner `*`) names no owner the row could not list, and a probed entry names an owner the row does not list yet."""
    problems = []
    for universe, member, owner in sorted(OPEN):
        tool, _, parameter = member.partition(".")
        row = filter_policy.FILTER_FIELDS.get((tool, parameter))
        if universe != "parameter" or row is None:
            continue
        if owner == ANY_OWNER:
            problems.append(f"{member}: the row guards the parameter, an unprobed entry is stale")
        elif _owner(owner) in row.owners:
            problems.append(f"{member}: the row lists {owner}, a probed entry for it is stale")

    assert problems == []


def test_every_probed_entry_has_a_probe_for_its_universe() -> None:
    assert {universe for (universe, _, _), entry in OPEN.items() if entry.kind == PROBED} <= PROBED_UNIVERSES


# ---- the docs anchor ----------------------------------------------------------------------------------------------


def _bullets() -> list[str]:
    text = DOC.read_text()
    assert f"\n{SECTION}\n" in text, "the docs have no Known limits section"
    section = text.split(f"\n{SECTION}\n", 1)[1].split("\n## ", 1)[0]
    opening = re.search(r"(?m)^- ", section)
    assert opening, "the Known limits section has no bullet"
    first = opening.start()
    assert not MARKER.search(section[:first]), "a limit marker before the first bullet belongs to no bullet"
    body = section[first:]
    stray = [line for line in body.splitlines() if re.match(r"\s{0,3}((\*|\+|\d+[.)])\s|-\t)", line)]
    assert stray == [], f"a list line of another style is not read as a bullet: {stray}"
    return [bullet.strip() for bullet in re.split(r"\n(?=- )", body)]


def _doc_pairs() -> tuple[set[tuple[str, str]], list[str]]:
    pairs: set[tuple[str, str]] = set()
    problems: list[str] = []
    slugs: list[str] = []
    named_in_prose = {member for (universe, member, _) in OPEN if universe not in PROSE_ONLY_UNIVERSES}
    for bullet in _bullets():
        markers = MARKER.findall(bullet)
        visible = HTML_COMMENT.sub("", bullet)
        head = bullet.split("\n", 1)[0][:60]
        if len(markers) != 1:
            problems.append(f"{len(markers)} markers in the bullet {head!r}: every limit carries exactly one")
        for slug, members in markers:
            slugs.append(slug)
            for member in (part.strip() for part in members.split(",")):
                pairs.add((slug, member))
                if member in named_in_prose and f"`{member}`" not in visible:
                    problems.append(f"{member} is not named in backticks in the bullet of {slug}")
    problems += [f"the slug {slug} marks two bullets" for slug in sorted({s for s in slugs if slugs.count(s) > 1})]
    return pairs, problems


def test_the_known_limits_markers_equal_the_registry_pair_for_pair() -> None:
    pairs, problems = _doc_pairs()
    registry = {(entry.limit, member) for (_, member, _), entry in OPEN.items()}

    assert problems == []
    assert sorted(registry - pairs) == [], "a registry entry whose limit is not written down in the docs"
    assert sorted(pairs - registry) == [], "a docs limit that no registry entry lists"


# ---- the probes ---------------------------------------------------------------------------------------------------

# A value that makes the selector carry the case the entry is about, where the shared `VALUE` of the filter harness
# would not (a login is not an id), and a fake that serves it.
PROBE_VALUE: dict[str, Any] = {"get_user.user": "jdoe"}


def _serve_login(request: httpx.Request) -> httpx.Response | None:
    if request.url.path == "/api/v3/users/jdoe":
        return httpx.Response(200, json=item("User", 7, READABLE, "readable"), request=request)
    return None


PROBE_HANDLER: dict[str, Callable[[httpx.Request], httpx.Response | None]] = {"get_user.user": _serve_login}

PARAMETER_CASES = sorted(
    (member, owner)
    for (universe, member, owner), entry in OPEN.items()
    if universe == "parameter" and entry.kind == PROBED
)


@pytest.mark.asyncio
@pytest.mark.parametrize(("member", "owner"), PARAMETER_CASES, ids=[f"{m}-{o}" for m, o in PARAMETER_CASES])
async def test_an_open_parameter_is_still_open_while_its_owner_is_hidden(member: str, owner: str) -> None:
    tool, _, parameter = member.partition(".")
    entity, field = _owner(owner)
    arguments: dict[str, Any] = {
        "value": PROBE_VALUE.get(member),
        "handler": PROBE_HANDLER.get(member),
        "with_project": False,
    }

    baseline, baseline_requests = await _call(tool, parameter, UNRELATED, **arguments)
    hidden, _ = await _call(tool, parameter, {entity: (field,)}, **arguments)

    assert baseline is None, f"the baseline did not complete: {baseline!r}"
    assert baseline_requests >= 1, "the baseline reached no server: the probe would pass without a request"
    if hidden is None:
        return
    if isinstance(hidden, ToolInputError) and str(hidden) == _refusal_text(entity, field, parameter):
        pytest.fail(f"{member} is refused while {owner} is hidden: the entry is stale, remove it and its docs pair")
    pytest.fail(f"{member} with {owner} hidden raised an unexpected {hidden!r}")


COLUMN_CASES = sorted(
    (universe, member, owner)
    for (universe, member, owner), entry in OPEN.items()
    if universe in ("column", "stored-column") and entry.kind == PROBED
)


def _hiding(hidden: dict[str, tuple[str, ...]]):
    return dataclasses.replace(make_settings(), hidden_fields=hidden)


def _typed_column_call(member: str, hidden: dict[str, tuple[str, ...]]) -> None:
    entity, _, column = member.partition(":")
    column = column.replace("<id>", "5")
    if entity == "project":
        project_query_policy.ensure_query_allowed(settings=_hiding(hidden), filters=[], sort_fields=[column])
    else:
        work_package_query_policy.ensure_query_allowed(
            settings=_hiding(hidden), filters=[], sort_fields=[column], group_by=None
        )


def _stored_column_call(member: str, hidden: dict[str, tuple[str, ...]]) -> None:
    definition = StoredQuery(
        filters=(),
        sort_by=(StoredSort(member, "asc"),),
        group_by=None,
        include_subprojects=False,
        project_href=None,
    )
    ensure_stored_query_allowed(definition, settings=_hiding(hidden))


def _raised(call: Callable[[str, dict[str, tuple[str, ...]]], None], member: str, hidden: dict) -> Exception | None:
    try:
        call(member, hidden)
    except Exception as error:  # noqa: BLE001 -- the outcome is what the probe classifies
        return error
    return None


def _assert_column_is_open(universe: str, member: str, owner: str) -> None:
    call = _typed_column_call if universe == "column" else _stored_column_call
    entity, field = _owner(owner)

    baseline = _raised(call, member, UNRELATED)
    hidden = _raised(call, member, {entity: (field,)})

    assert baseline is None, f"the baseline did not complete: {baseline!r}"
    if hidden is None:
        return
    refusal = f"OpenProject {entity.replace('_', ' ')} field '{field}' is hidden by"
    if isinstance(hidden, InvalidInputError) and str(hidden).startswith(refusal):
        pytest.fail(f"{member} is refused while {owner} is hidden: the entry is stale, remove it and its docs pair")
    pytest.fail(f"{member} with {owner} hidden raised an unexpected {hidden!r}")


def test_every_open_column_is_still_open_while_its_owner_is_hidden() -> None:
    for universe, member, owner in COLUMN_CASES:
        _assert_column_is_open(universe, member, owner)


@pytest.mark.parametrize(
    ("universe", "open_member", "stale_member", "stale_owner"),
    [
        ("column", "work_package:id", "project:name", "project.name"),
        ("stored-column", "id", "project", "work_package.project"),
    ],
)
def test_the_column_probe_passes_an_open_entry_and_fails_a_stale_one(
    universe: str, open_member: str, stale_member: str, stale_owner: str
) -> None:
    _assert_column_is_open(universe, open_member, "project.identifier")

    with pytest.raises(pytest.fail.Exception, match="stale"):
        _assert_column_is_open(universe, stale_member, stale_owner)
