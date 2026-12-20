"""Every member of every entity-bearing read result class has one verdict, and the verdicts agree with the owner table
and the registry of open limits.

The ledger (`_representer_verdicts.py`) records, per member, whether the server fills it from the record itself or from a
second entity. These tests prove that the ledger is complete over the classes and members, and consistent with
`READ_IDENTITY_FIELDS`, `_open_selectors.OPEN` and the docs. They do not prove that a representer was read correctly:
that is the report of the sweep in the companion repository.
"""

from __future__ import annotations

import dataclasses
from fnmatch import fnmatchcase

import op_sources
import pytest
from _open_selectors import ANY_OWNER, OPEN
from _representer_verdicts import LEDGER
from test_open_selectors_are_pinned import DOC, _bullets
from test_read_results_hide_values_everywhere import _entity_of

from openproject_ce_mcp import models
from openproject_ce_mcp.app.policies.identity_fields import READ_IDENTITY_FIELDS

UNIVERSE: dict[str, type] = {
    name: cls
    for name, cls in sorted(vars(models).items())
    if isinstance(cls, type) and dataclasses.is_dataclass(cls) and _entity_of(name)
}

# Read result classes outside the universe that carry owner rows: results about an entity that has no result class of
# its own, or a list result.
OUTSIDE_THE_UNIVERSE = {
    "AttachmentContentResult",
    "BatchWorkPackageReadItemResult",
    "RecurringMeetingOccurrenceListResult",
    "RecurringMeetingOccurrenceSummary",
    "WorkPackageCostsByTypeResult",
}

# The deliberately open lists and echoes of the two context results.
CONTEXT_MEMBERS = {
    "ProjectAdminContext.available_parent_projects",
    "ProjectAdminContext.available_statuses",
    "ProjectAdminContext.fields",
    "ProjectWorkPackageContext.available_categories",
    "ProjectWorkPackageContext.available_priorities",
    "ProjectWorkPackageContext.available_project_phases",
    "ProjectWorkPackageContext.available_statuses",
    "ProjectWorkPackageContext.available_types",
    "ProjectWorkPackageContext.available_versions",
    "ProjectWorkPackageContext.available_versions_truncated",
    "ProjectWorkPackageContext.custom_fields",
    "ProjectWorkPackageContext.fields",
    "ProjectWorkPackageContext.selected_type_id",
    "ProjectWorkPackageContext.selected_type_name",
}

# The slug of the design entry that records each limit, and the members it covers. Written here and not read from the
# ledger, so a limit moved to another member fails.
LIMIT_MEMBERS: dict[str, set[str]] = {
    "copied-values-without-an-owner": {
        "ActivitySummary.details",
        "PostDetail.project",
        "PostDetail.project_id",
        "RevisionSummary.project",
        "RevisionSummary.project_id",
        "UserDetail.identity_url",
        "WikiPageDetail.project",
        "WikiPageDetail.project_id",
        "WorkPackageDetail.has_project_attributes",
        "WorkPackageSummary.has_project_attributes",
    }
}

# The members whose verdict rests on an inference and not on a getter read at the representer.
INFERRED_MEMBERS: set[str] = {
    "DocumentDetail.attachment_count",
    "GridSummary.scope",
    "ProjectDetail.favorited",
    "ProjectSummary.favorited",
    "RenderedText.html",
    "StorageDetail.authorization_state",
    "UserDetail.avatar_url",
    "UserSummary.avatar_url",
    "WorkPackageDetail.sprint",
    "WorkPackageSummary.sprint",
}

BASES = {"own", "own_id", "delegated", "context", "limit", "open"}


def _qualified(cls: str, members: tuple[str, ...]) -> set[str]:
    return {f"{cls}.{member}" for member in members}


def _verdict_sets(cls: str) -> dict[str, set[str]]:
    entry = LEDGER[cls]
    return {kind: set(getattr(entry, kind)) for kind in sorted(BASES)}


def test_every_class_of_the_universe_has_one_entry_and_no_other_class_has_one() -> None:
    assert sorted(set(UNIVERSE) - set(LEDGER)) == []
    assert sorted(set(LEDGER) - set(UNIVERSE)) == []


def test_the_members_of_an_entry_are_the_fields_of_its_class_each_with_one_verdict() -> None:
    problems: list[str] = []
    for name, cls in UNIVERSE.items():
        sets = _verdict_sets(name)
        listed = [member for members in sets.values() for member in members]
        counted = sum(len(getattr(LEDGER[name], kind)) for kind in BASES)
        fields = {field.name for field in dataclasses.fields(cls)}
        if counted != len(listed):
            problems.append(f"{name}: a member has two verdicts of the same kind")
        if len(listed) != len(set(listed)):
            problems.append(
                f"{name}: a member has two verdicts: {sorted(m for m in set(listed) if listed.count(m) > 1)}"
            )
        if set(listed) != fields:
            problems.append(f"{name}: missing {sorted(fields - set(listed))}, unknown {sorted(set(listed) - fields)}")
        if not set(LEDGER[name].inferred) <= fields:
            problems.append(f"{name}: inferred names a member that is no field")
    assert problems == []


def test_a_member_with_an_owner_row_is_delegated_or_an_own_id_and_the_converse() -> None:
    # An own id is a copy of the id of the record's own entity; every other owner row is a value of a second entity.
    problems: list[str] = []
    for name in UNIVERSE:
        own_id: set[str] = set()
        delegated: set[str] = set()
        for member, owners in READ_IDENTITY_FIELDS.get(name, {}).items():
            (own_id if tuple(owners) == ((_entity_of(name), "id"),) else delegated).add(member)
        sets = _verdict_sets(name)
        if sets["own_id"] != own_id:
            problems.append(f"{name}: own_id {sorted(sets['own_id'])} against the table {sorted(own_id)}")
        if sets["delegated"] != delegated:
            problems.append(f"{name}: delegated {sorted(sets['delegated'])} against the table {sorted(delegated)}")
    assert problems == []


def test_no_class_outside_the_universe_has_owner_rows_but_the_named_five() -> None:
    assert set(READ_IDENTITY_FIELDS) - set(UNIVERSE) == OUTSIDE_THE_UNIVERSE


def test_the_context_verdicts_are_the_literal_set() -> None:
    assert {q for name in UNIVERSE for q in _qualified(name, LEDGER[name].context)} == CONTEXT_MEMBERS


def test_the_inferred_members_are_the_literal_set() -> None:
    assert {q for name in UNIVERSE for q in _qualified(name, LEDGER[name].inferred)} == INFERRED_MEMBERS


def _open_members_of_the_registry() -> set[str]:
    members: set[str] = set()
    for universe, member, owner in OPEN:
        if universe != "class":
            continue
        assert owner == ANY_OWNER
        cls, _, attribute = member.partition(".")
        assert attribute, f"the registry entry {member} names a whole class: give each member its verdict in the ledger"
        members |= {
            f"{cls}.{field.name}"
            for field in dataclasses.fields(getattr(models, cls))
            if fnmatchcase(field.name, attribute)
        }
    return members


def test_open_is_exactly_the_class_entries_of_the_registry() -> None:
    assert {q for name in UNIVERSE for q in _qualified(name, LEDGER[name].open)} == _open_members_of_the_registry()


def test_every_class_entry_of_the_registry_names_a_ticket() -> None:
    assert [key for key, entry in OPEN.items() if key[0] == "class" and not entry.ticket] == []


def test_limit_is_exactly_the_literal_map_and_each_slug_is_a_design_entry_with_a_bullet() -> None:
    ledger = {q for name in UNIVERSE for q in _qualified(name, LEDGER[name].limit)}
    assert ledger == {member for members in LIMIT_MEMBERS.values() for member in members}
    designs = {entry.limit for (universe, _, _), entry in OPEN.items() if universe == "design"}
    assert set(LIMIT_MEMBERS) <= designs
    bullets = _bullets()
    for slug, members in LIMIT_MEMBERS.items():
        bullet = next((text for text in bullets if f"limit: {slug} |" in text), None)
        assert bullet is not None, f"{DOC}: no bullet of {slug}"
        assert [member for member in sorted(members) if f"`{member}`" not in bullet] == []


def test_the_unchecked_result_classes_limit_is_gone() -> None:
    assert [key for key, entry in OPEN.items() if entry.limit == "unchecked-result-classes"] == []


def test_the_releases_are_pinned_releases() -> None:
    pinned = set(op_sources.pinned_versions())
    problems = [
        name
        for name, entry in LEDGER.items()
        if not entry.releases
        or not set(entry.releases) <= pinned
        or list(entry.releases) != sorted(set(entry.releases))
    ]
    assert problems == []


def _representer_checkout_problems() -> list[str]:
    pins = op_sources.pinned_versions()
    wanted = {release for entry in LEDGER.values() for release in entry.releases}
    return op_sources.checkout_problems({release: pins[release] for release in sorted(wanted) if release in pins})


@pytest.mark.skipif(bool(_representer_checkout_problems()), reason="the source checkouts are not under op-sources/")
def test_every_representer_exists_in_each_release_it_was_read_at() -> None:
    missing = [
        f"{name}: {entry.representer} at {release}"
        for name, entry in LEDGER.items()
        for release in entry.releases
        if not (op_sources.SOURCES / release / entry.representer).is_file()
    ]
    assert missing == []
