"""Every list tool states what its order follows and how its cut is reached.

A list the caller does not sort comes back in the order the server gives it, and the server orders by a member that a
hide setting can hide (`id`, `position`, the journal `version`, `start_time`). The order and a cut by it show the
relative order of that member, and with a `total` the rank of a record is its value when the member counts from 1
(the journal `version`, a `position`); `docs/field-hiding.md` ("Order of a list") declares that for every list.
The census makes the declaration complete: a read tool whose result has a `results` list fails here until it
is classified, and a list whose order follows a member other than `id` has to be named in that section.

Stated boundary: the census reads the registered read tools (their return type, a `results` member of the result
or of a member of a union). A list nested inside a record (`members` of a group, `participants` of a meeting, the
`available_*` options of a context) follows the same rule and is not listed. The server column names the file or
association the order was read from, on the OpenProject 17.9 sources; `unspecified` means that neither the model nor
the endpoint set an order. The query framework fallback and the attachment order were read on 16.0 as well; the
other rows were read on 17.9 only. A row classed `full set` is asserted by name, not compared with the service.
"""

from __future__ import annotations

import dataclasses
import inspect
import re
import typing
from pathlib import Path

import pytest

from openproject_ce_mcp import tools, tools_runtime

DOC = Path(__file__).resolve().parents[2] / "docs" / "field-hiding.md"
SECTION = "## Order of a list"

ID = "id"
CALLER = "the caller's sort or the stored sort (judged by the sort policies)"
INPUT = "the order of the ids the caller named"
UNSPECIFIED = "unspecified"

PAGED = "paged"
FULL = "full set"
FIRST_N = "first N by `limit`"

# The orders that are not a member of the record: they are not named in the docs section.
NOT_A_MEMBER = {ID, CALLER, INPUT, UNSPECIFIED}

# tool -> (what the order follows, how the cut is reached, where the server order was read)
_QUERY_FALLBACK = "`order(id: :desc)` of the query framework (`app/models/queries/base_query.rb`)"
_NO_ORDER = "no `default_scope` order in the model, no order in the endpoint"
_UNPAGINATED = "the server collection is not paginated"
_POSITION_SCOPE = "`default_scope` by position of the model"
LISTS: dict[str, tuple[str, str, str]] = {
    "execute_query": (CALLER, PAGED, "the saved query's own sort"),
    "get_work_package_costs_by_type": (UNSPECIFIED, FULL, "the costs module groups the entries by cost type"),
    "get_work_packages": (INPUT, FULL, "one read per id the caller names"),
    "list_actions": (ID, PAGED, "`app/models/queries/actions/action_query.rb`"),
    "list_available_assignees": (
        ID,
        FULL,
        _QUERY_FALLBACK + "; `available_assignees_api.rb` renders every principal (unpaginated representer)",
    ),
    "list_backlog_buckets": (ID, PAGED, _QUERY_FALLBACK),
    "list_boards": (ID, PAGED, "`lib/api/v3/queries/queries_api.rb`, paged on our side"),
    "list_capabilities": (
        "action, principal and context",
        PAGED,
        "`app/models/queries/capabilities/capability_query.rb`",
    ),
    "list_categories": ("name", FULL, "`app/models/project.rb` (categories ordered by name)"),
    "list_container_attachments": (
        "created_at",
        PAGED,
        "`acts_as_attachable` orders the attachments of a container by `created_at` unless the container names an order",
    ),
    "list_documents": (ID, PAGED, _QUERY_FALLBACK),
    "list_grids": (ID, PAGED, _QUERY_FALLBACK),
    "list_groups": (ID, PAGED, _QUERY_FALLBACK),
    "list_help_texts": (UNSPECIFIED, FULL, _NO_ORDER),
    "list_meeting_agenda_items": ("position", PAGED, "`modules/meeting/app/models/meeting_agenda_item.rb`"),
    "list_meeting_outcomes": (ID, PAGED, "`has_many :outcomes` of the agenda item (`meeting_agenda_item.rb`)"),
    "list_meeting_sections": ("position", PAGED, "`modules/meeting/app/models/meeting_section.rb`"),
    "list_meetings": (ID, PAGED, "`modules/meeting/app/models/queries/meetings/meeting_query.rb`"),
    "list_my_open_work_packages": (CALLER, PAGED, "the work package query, id ascending without a sort"),
    "list_news": (ID, PAGED, _QUERY_FALLBACK),
    "list_non_working_days": ("date", FULL, "`app/models/queries/non_working_days/non_working_day_query.rb`"),
    "list_notifications": (ID, PAGED, _QUERY_FALLBACK),
    "list_principals": (ID, PAGED, _QUERY_FALLBACK),
    "list_priorities": ("position", FULL, _POSITION_SCOPE),
    "list_project_budgets": (
        UNSPECIFIED,
        FULL,
        "`has_many :budgets` of the project and the budget model set no order; the collection is not paginated",
    ),
    "list_project_memberships": (ID, PAGED, _QUERY_FALLBACK),
    "list_project_phase_definitions": ("position", FULL, _POSITION_SCOPE),
    "list_project_storages": (ID, PAGED, _QUERY_FALLBACK),
    "list_projects": (CALLER, PAGED, "the project query, id descending without a sort"),
    "list_query_filter_instance_schemas": (UNSPECIFIED, FULL, _UNPAGINATED),
    "list_recurring_meeting_occurrences": (
        "start_time",
        FIRST_N,
        "upcoming occurrences by start time, the server keeps the first N; the past ones come newest first by start time",
    ),
    "list_recurring_meetings": (ID, PAGED, "`modules/meeting/app/models/queries/recurring_meetings/`"),
    "list_relations": (ID, PAGED, _QUERY_FALLBACK),
    "list_reminders": (UNSPECIFIED, PAGED, "`Reminder.upcoming_and_visible_to` sets no order"),
    "list_roles": (ID, PAGED, _QUERY_FALLBACK + ", paged on our side"),
    "list_sprints": (ID, PAGED, _QUERY_FALLBACK),
    "list_statuses": ("position", FULL, _POSITION_SCOPE),
    "list_storages": (ID, PAGED, _QUERY_FALLBACK),
    "list_time_entries": (ID, PAGED, _QUERY_FALLBACK),
    "list_time_entry_activities": ("position", FULL, _POSITION_SCOPE),
    "list_types": ("position", FULL, _POSITION_SCOPE),
    "list_user_non_working_times": (
        "start_date",
        PAGED,
        "`non_working_times_by_user_api.rb` orders by start date, paged on our side",
    ),
    "list_user_working_hours": (
        "valid_from",
        PAGED,
        "`working_hours_by_user_api.rb` orders by the date it is valid from, newest first, paged on our side",
    ),
    "list_users": (ID, PAGED, _QUERY_FALLBACK),
    "list_version_projects": (
        ID,
        PAGED,
        "`workspaces_by_version_api.rb`: the project query, id descending without a sort",
    ),
    "list_versions": (ID, PAGED, _QUERY_FALLBACK),
    "list_views": (ID, PAGED, _QUERY_FALLBACK),
    "list_work_package_activities": (
        "version",
        PAGED,
        "journals ordered by `version` (`acts_as_journalized.rb`); the service reverses the full history and pages it",
    ),
    "list_work_package_attachments": (
        "file_name",
        PAGED,
        "`acts_as_attachable order: file` of the work package; the other containers order by `created_at`",
    ),
    "list_work_package_available_projects": (
        ID,
        PAGED,
        "`available_projects_on_edit_api.rb`: the project query, id descending without a sort",
    ),
    "list_work_package_available_relation_candidates": (
        ID,
        FIRST_N,
        "`available_relation_candidates_api.rb`: the work package query sends no sort, so the default sort of the "
        "query, id ascending, applies; the server keeps the first `limit`",
    ),
    "list_work_package_available_watchers": (
        ID,
        PAGED,
        "`watchers_api.rb` (`SqlFallbackedIndex` of the user query): " + _QUERY_FALLBACK,
    ),
    "list_work_package_cost_entries": (UNSPECIFIED, FULL, _UNPAGINATED),
    "list_work_package_file_links": (ID, PAGED, "`join_origin_status_to_file_links_relation.rb` orders by id"),
    "list_work_package_github_pull_requests": (UNSPECIFIED, FULL, _UNPAGINATED),
    "list_work_package_gitlab_issues": (UNSPECIFIED, FULL, _UNPAGINATED),
    "list_work_package_gitlab_merge_requests": (UNSPECIFIED, FULL, _UNPAGINATED),
    "list_work_package_meeting_agenda_items": (
        "start_time",
        PAGED,
        "the start time of the meeting (`meeting_agenda_items_by_work_package_api.rb`), paged on our side",
    ),
    "list_work_package_reactions": (
        "first_created_at",
        FULL,
        "`EmojiReactions::GroupedQueries` orders the groups by the time of their first reaction",
    ),
    "list_work_package_relations": (ID, PAGED, _QUERY_FALLBACK),
    "list_work_package_revisions": (
        "created_at",
        FULL,
        "`has_and_belongs_to_many :changesets` of the work package orders by `committed_on`, then `id`; the collection "
        "is not paginated",
    ),
    "list_work_package_watchers": (UNSPECIFIED, FULL, _UNPAGINATED),
    "list_work_package_wiki_links": (ID, PAGED, _QUERY_FALLBACK),
    "list_work_packages": (CALLER, PAGED, "the work package query, id ascending without a sort"),
    "list_working_days": (UNSPECIFIED, FULL, _UNPAGINATED),
    "search_work_packages": (CALLER, PAGED, "the work package query, id ascending without a sort"),
}


def _has_member(candidate: object, member: str) -> bool:
    fields = getattr(candidate, "model_fields", None)
    if fields is None and dataclasses.is_dataclass(candidate):
        fields = {field.name for field in dataclasses.fields(candidate)}
    return bool(fields) and member in fields


def _returns_member(function: object, member: str) -> bool:
    returned = typing.get_type_hints(function).get("return")
    return any(_has_member(candidate, member) for candidate in (returned, *typing.get_args(returned)))


def _list_tools() -> dict[str, object]:
    found: dict[str, object] = {}
    for names in tools.READ_TOOLS_BY_SCOPE.values():
        for name in names:
            function = tools_runtime._TOOL_FUNCTIONS[name]
            if _returns_member(function, "results"):
                found[name] = function
    return found


def test_every_list_tool_is_classified() -> None:
    assert sorted(_list_tools()) == sorted(LISTS)


@pytest.mark.parametrize("name", sorted(LISTS))
def test_a_list_with_an_offset_is_paged_and_one_without_names_its_cut(name: str) -> None:
    takes_offset = "offset" in inspect.signature(_list_tools()[name]).parameters  # type: ignore[arg-type]
    _, cut, _ = LISTS[name]

    assert (cut == PAGED) is takes_offset


def test_no_list_leaves_records_the_caller_cannot_ask_for() -> None:
    stranded = {
        name
        for name, function in _list_tools().items()
        if _returns_member(function, "next_offset") and "offset" not in inspect.signature(function).parameters  # type: ignore[arg-type]
    }

    assert stranded == set()


# Lists cut by a limit that say nothing about it yet. The tool exists on the next-release line only and is tracked
# there; an entry leaves this set when the tool gets the signal.
CUT_WITHOUT_SIGNAL_YET = {"list_work_package_available_relation_candidates"}


@pytest.mark.parametrize(
    "name", sorted(name for name, (_, cut, _) in LISTS.items() if cut == FIRST_N and name not in CUT_WITHOUT_SIGNAL_YET)
)
def test_a_list_cut_by_limit_without_an_offset_says_so_when_it_cut(name: str) -> None:
    # not `truncated`: the payload seam drops that member from every list result
    assert _returns_member(_list_tools()[name], "limit_reached")


@pytest.mark.parametrize("name", sorted(CUT_WITHOUT_SIGNAL_YET))
def test_a_list_waiting_for_its_cut_signal_still_lacks_it(name: str) -> None:
    assert LISTS[name][1] == FIRST_N
    assert not _returns_member(_list_tools()[name], "limit_reached")


def _member_bullets() -> list[str]:
    text = DOC.read_text()
    assert SECTION in text, "the docs have no section on the order of a list"
    section = text.split(SECTION, 1)[1].split("\n## ", 1)[0]
    chunk = section.split("other than the `id` are:", 1)[1].strip().split("\n\n", 1)[0]
    return re.split(r"\n(?=- )", chunk)


@pytest.mark.parametrize("name", sorted(name for name, (order, _, _) in LISTS.items() if order not in NOT_A_MEMBER))
def test_the_docs_name_a_list_under_the_member_its_order_follows(name: str) -> None:
    order = LISTS[name][0]
    bullets = [bullet for bullet in _member_bullets() if f"`{name}`" in bullet]

    assert len(bullets) == 1, f"{name} needs exactly one bullet in the docs"
    head = bullets[0].split(":", 1)[0]
    named = re.findall(r"`([a-z_]+)`", head)
    assert named == [token for token in re.findall(r"[a-z_]+", order) if token != "and"], (
        f"the bullet of {name} names {named} for the order {order!r}"
    )
