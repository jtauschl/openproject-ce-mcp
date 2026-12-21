"""Every result member that carries a person's formatted name is listed, with the setting that governs it.

The formatted name of a person is composed of other members (first name, last name, or the login under the username
format), and the name appears in many records: the assignee of a work package, the author of a news item, the
participants of a meeting. A hide setting removes a member by name and never edits a value, so hiding `firstname`
leaves the same text inside `name` and inside every member below, each of which follows the setting of its own entity.
`docs/field-hiding.md` ("A person's name in other fields") says so and lists the members; this census keeps that
list complete.

Stated boundary: a member counts when its name matches the person vocabulary below (`author`, `user`, `assignee`,
`principal_name`, ...) in any result model, or is one of the members listed by hand (`name`, and the containers
`custom_fields` and `filters`, which hold values of any kind). A person member under another name is outside the
sweep. A record nested inside a result (a participant of a meeting) is not stamped on its own: its members follow the
member that holds it. The links an adapter reads the title of are classified once, by `test_link_title_audit.py`;
here each of them is also sorted into a person or not.
"""

from __future__ import annotations

import dataclasses
import inspect
import re
from pathlib import Path

import pytest
from test_link_title_audit import CLASSIFIED

from openproject_ce_mcp import models
from openproject_ce_mcp.config import HIDE_FIELD_ENV_BY_ENTITY

DOC = Path(__file__).resolve().parents[2] / "docs" / "field-hiding.md"
SECTION = "## A person's name in other fields"

# (result model, member, hide setting entity that governs it)
PERSON_MEMBERS: tuple[tuple[str, str, str], ...] = (
    ("UserSummary", "name", "user"),
    ("UserDetail", "name", "user"),
    ("PrincipalSummary", "name", "principal"),
    ("CurrentUser", "name", "current_user"),
    ("ProjectAccessSummary", "current_user_name", "current_user"),
    ("GroupDetail", "members", "group"),
    ("MembershipSummary", "principal_name", "membership"),
    ("CapabilitySummary", "principal_name", "capability"),
    ("WorkPackageSummary", "custom_fields", "work_package"),
    ("WorkPackageSummary", "assignee", "work_package"),
    ("WorkPackageSummary", "responsible", "work_package"),
    ("WorkPackageSummary", "author", "work_package"),
    ("WorkPackageDetail", "custom_fields", "work_package"),
    ("WorkPackageDetail", "assignee", "work_package"),
    ("WorkPackageDetail", "responsible", "work_package"),
    ("WorkPackageDetail", "author", "work_package"),
    ("TimeEntrySummary", "user", "time_entry"),
    ("CostEntrySummary", "user", "cost_entry"),
    ("ActivitySummary", "user", "activity"),
    ("WatcherSummary", "name", "watcher"),
    ("MeetingSummary", "author", "meeting"),
    ("MeetingSummary", "participants", "meeting"),
    ("MeetingAgendaItemSummary", "author", "meeting_agenda_item"),
    ("MeetingAgendaItemSummary", "presenter", "meeting_agenda_item"),
    ("MeetingOutcomeSummary", "author", "meeting_outcome"),
    ("RecurringMeetingSummary", "author", "recurring_meeting"),
    ("AttachmentSummary", "author", "attachment"),
    ("NewsSummary", "author", "news"),
    ("NewsDetail", "author", "news"),
    ("WikiPageLinkSummary", "author", "wiki_page_link"),
    ("ReminderSummary", "creator", "reminder"),
    ("RevisionSummary", "author_name", "revision"),
    ("ProjectStorageDetail", "creator", "project_storage"),
    ("EmojiReactionSummary", "users", "emoji_reaction"),
    ("UserNonWorkingTimeSummary", "user_name", "user_non_working_time"),
    ("UserWorkingHoursSummary", "user_name", "user_working_hours"),
    ("CategorySummary", "default_assignee", "category"),
    ("ProjectSummary", "custom_fields", "project"),
    ("BoardDetail", "filters", "board"),
)

# Members the vocabulary does not match: a plain `name`, and containers whose values are of any kind and keep the
# title of a link into users or groups (a custom field of the user format, a board filter value).
LISTED_BY_HAND = frozenset({"name", "custom_fields", "filters"})

_EXTERNAL_ACCOUNT = "the login of an account on GitHub or GitLab, not a person of the instance"
NOT_A_PERSON_MEMBERS: dict[tuple[str, str], str] = {
    ("GithubPullRequestSummary", "author"): _EXTERNAL_ACCOUNT,
    ("GithubPullRequestSummary", "merged_by"): _EXTERNAL_ACCOUNT,
    ("GitlabIssueSummary", "author"): _EXTERNAL_ACCOUNT,
    ("GitlabMergeRequestSummary", "author"): _EXTERNAL_ACCOUNT,
    ("GitlabMergeRequestSummary", "merged_by"): _EXTERNAL_ACCOUNT,
}

# link name (as `test_link_title_audit.CLASSIFIED` spells it) -> whether its title is a person's formatted name
PERSON_LINKS = {"assignee", "author", "defaultAssignee", "presenter", "principal", "responsible", "user"}
NOT_A_PERSON_LINKS: dict[str, str] = {
    "githubUser": _EXTERNAL_ACCOUNT,
    "gitlabUser": _EXTERNAL_ACCOUNT,
    "mergedBy": _EXTERNAL_ACCOUNT,
    **dict.fromkeys(
        (
            "activity",
            "auth_source",
            "category",
            "costType",
            "definingProject",
            "filter",
            "parent",
            "phaseDefinition",
            "operator",
            "priority",
            "project",
            "projectPhase",
            "provider",
            "query",
            "self",
            "status",
            "storage",
            "type",
            "workspace",
            "entity",
            "resource",
            "from",
            "to",
            "column",
            "context",
        ),
        "names a resource, not a person",
    ),
}

_VOCABULARY = re.compile(
    r"(^|_)(author|user|users|creator|assignee|responsible|presenter|principal|participants|members|owner|attendees"
    r"|assigned_to|merged_by|default_assignee)(_name|_names)?$"
)


def _model(name: str) -> type:
    return getattr(models, name)


def _members(model: type) -> list[str]:
    if dataclasses.is_dataclass(model):
        return [field.name for field in dataclasses.fields(model)]
    return list(getattr(model, "model_fields", {}))


def test_every_listed_member_exists_and_names_a_hide_setting() -> None:
    for model, member, entity in PERSON_MEMBERS:
        assert member in _members(_model(model)), f"{model} has no member {member}"
        assert entity in HIDE_FIELD_ENV_BY_ENTITY, f"no hide setting for {entity}"


def test_every_member_of_a_result_model_in_the_person_vocabulary_is_classified() -> None:
    classified = {(model, member) for model, member, _ in PERSON_MEMBERS} | set(NOT_A_PERSON_MEMBERS)
    found = {
        (name, member)
        for name, model in inspect.getmembers(models, inspect.isclass)
        if model.__module__ == models.__name__
        for member in _members(model)
        if _VOCABULARY.search(member)
    }

    assert sorted(found - classified) == []
    assert sorted(classified - found - {(m, n) for m, n, _ in PERSON_MEMBERS if n in LISTED_BY_HAND}) == []


def test_a_member_listed_by_hand_is_not_one_the_vocabulary_already_finds() -> None:
    assert [member for member in LISTED_BY_HAND if _VOCABULARY.search(member)] == []


def test_every_classified_link_is_sorted_into_a_person_or_not() -> None:
    sorted_links = PERSON_LINKS | set(NOT_A_PERSON_LINKS)

    assert PERSON_LINKS.isdisjoint(NOT_A_PERSON_LINKS)
    assert sorted_links == set(CLASSIFIED)


def _section() -> str:
    text = DOC.read_text()
    assert SECTION in text, "the docs have no section on a person's name in other fields"
    return text.split(SECTION, 1)[1].split("\n## ", 1)[0]


@pytest.mark.parametrize("entity", sorted({entity for _, _, entity in PERSON_MEMBERS}))
def test_the_docs_list_every_member_under_the_setting_that_governs_it(entity: str) -> None:
    lines = [line for line in _section().splitlines() if line.startswith(f"- `{entity}`:")]
    assert len(lines) == 1, f"the docs need one line for {entity}"

    missing = sorted(member for _, member, owner in PERSON_MEMBERS if owner == entity and f"`{member}`" not in lines[0])

    assert missing == []


def test_the_docs_list_no_entity_and_no_member_that_the_table_lacks() -> None:
    """The reverse of the test above: a row deleted from the table must not stay promised in the docs. The members of
    a line are the ones named before its first parenthesis or second colon; the rest of the line is prose."""
    in_the_table: dict[str, set[str]] = {}
    for _, member, entity in PERSON_MEMBERS:
        in_the_table.setdefault(entity, set()).add(member)
    in_the_docs: dict[str, set[str]] = {}
    for line in _section().splitlines():
        entry = re.match(r"- `([a-z_]+)`: (.*)", line)
        if entry:
            in_the_docs[entry.group(1)] = set(
                re.findall(r"`([a-z_]+)`", re.split(r"[(:]", entry.group(2), maxsplit=1)[0])
            )

    assert sorted(set(in_the_docs) ^ set(in_the_table)) == []
    assert {entity: sorted(members - in_the_table[entity]) for entity, members in in_the_docs.items()} == {
        entity: [] for entity in in_the_docs
    }
