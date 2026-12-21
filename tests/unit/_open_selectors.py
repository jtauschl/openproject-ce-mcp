"""The selectors, columns, classes and limits that are deliberately open, as data.

A member of a universe (a tool parameter, a sort or group column, a stored column, a result class) that the hide
settings do not close yet has one entry here; `test_open_selectors_are_pinned.py` checks each entry against the universe,
the owner fields, a probe of the behaviour and the "Known limits" section of `docs/field-hiding.md`. Data only: the
reasons, tickets and sources are strings, so no comment carries a ticket id.

The key is `(universe, member, owner)`:

- universe `parameter`: member `tool.parameter`; `column`: `entity:column` (`project:cf_<id>`);
  `stored-column`: the stored column name; `class`: `Class` or `Class.member`; `design`: a slug-like literal for a recorded design
  limit that has no universe member.
- owner: `entity.field` of a hide entity for a probed entry, `*` for an unprobed one (no owner is named yet), `-` for a
  design limit.

Kinds: `probed` (a concrete owner and a probe: the call completes while the owner is hidden), `unprobed` (owner `*`),
`design` (no probe). `limit` is the slug of the bullet of the docs that states the limit.
"""

from __future__ import annotations

from dataclasses import dataclass

PROBED = "probed"
UNPROBED = "unprobed"
DESIGN = "design"

CONFIRMED_GAP = "confirmed-gap"
PENDING_DECISION = "pending-decision"
UNVERIFIED = "unverified"

ANY_OWNER = "*"
NO_OWNER = "-"


@dataclass(frozen=True)
class Open:
    kind: str
    status: str | None
    ticket: str | None
    source: str
    limit: str
    reason: str


OPEN: dict[tuple[str, str, str], Open] = {}


def _probed(universe: str, member: str, owners: tuple[str, ...], entry: Open) -> None:
    for owner in owners:
        OPEN[(universe, member, owner)] = entry


_probed(
    "parameter",
    "list_recurring_meeting_occurrences.recurring_meeting_id",
    ("meeting.recurring_meeting_id",),
    Open(
        PROBED,
        UNVERIFIED,
        "OPM-962",
        "the occurrences of a series are selected by the id of the series, which the meeting shows as a field",
        "recurring-meeting-selector",
        "a series id typed by the caller selects the occurrences although the meeting field that shows the series is "
        "hidden",
    ),
)
_probed(
    "parameter",
    "get_user.user",
    ("user.login", "user.name"),
    Open(
        PROBED,
        UNVERIFIED,
        "OPM-969",
        "app/services/user_service.py: get_user resolves a login through users/{ref}",
        "user-lookup",
        "a login typed here resolves to a user whose hidden login or name the lookup confirms",
    ),
)

for _flag in (
    "ProjectAccessSummary.inferred_is_project_admin",
    "ProjectAccessSummary.inferred_can_edit_project",
    "ProjectAccessSummary.inferred_can_manage_memberships",
):
    OPEN[("class", _flag, ANY_OWNER)] = Open(
        UNPROBED,
        UNVERIFIED,
        "OPM-971",
        "client.py: the flags are computed here from the role names of the caller's membership, the other two also "
        "from the admin flag (read at the source); that the stamp leaves them while the role names are hidden is "
        "inferred",
        "inferred-project-admin",
        "the flag is derived, in whole or in part, from the role names of the caller's membership, so hiding "
        "`role_names` of the membership does not hide it",
    )

OPEN[("class", "RevisionSummary.author_name", ANY_OWNER)] = Open(
    UNPROBED,
    UNVERIFIED,
    "OPM-973",
    "op-sources: revision_representer.rb renders Changeset#author, which is the mapped user or the committer string "
    "(read at the source); how a user object renders was not read",
    "revision-author-name",
    "the server renders the author of a commit from the changeset, and what it renders for a mapped user is not "
    "known to be only the name",
)

for _member in (
    "HelpTextSummary.attribute_caption",
    "QueryColumnSummary.name",
    "QueryFilterSummary.name",
    "QuerySortBySummary.name",
    "QuerySortBySummary.column",
    "BoardDetail.columns",
    "BoardDetail.sort_by",
    "BoardDetail.group_by",
    "BoardDetail.highlighted_attributes",
    "BoardDetail.filters",
):
    OPEN[("class", _member, ANY_OWNER)] = Open(
        UNPROBED,
        PENDING_DECISION,
        "OPM-972",
        "op-sources: attributes.rb, custom_field_select.rb, filters/shared/custom_fields/base.rb (read at the source, "
        "not shown live)",
        "custom-field-definition-names",
        "the label of a column, a sort, a grouping, a highlighted attribute or a filter is the name of the custom "
        "field definition when the attribute is a custom field, and the metadata and board tools do not apply the "
        "custom field hide patterns to it",
    )

for _member in ("WorkPackageSummary.derived_*", "WorkPackageDetail.derived_*"):
    OPEN[("class", _member, ANY_OWNER)] = Open(
        UNPROBED,
        UNVERIFIED,
        "OPM-965",
        "op-sources: update_ancestors_service.rb, derived_dates.rb (read at the source, not shown live)",
        "derived-members",
        "a derived member sums or takes the earliest or latest of the field over the descendants, so hiding the field "
        "of the work package does not hide it",
    )

for _member, _limit, _ticket, _reason in (
    (
        "hierarchy",
        "custom-field-joins",
        None,
        "a custom field of the hierarchy format selects and orders by the item tree and its position, and the "
        "enablement of a custom field is joined by the filter; no setting names them",
    ),
    (
        "weighted_item_list",
        "custom-field-joins",
        None,
        "a custom field of the weighted list format selects and orders by the item tree and its position; no setting "
        "names it",
    ),
    (
        "custom_field_enablement",
        "custom-field-joins",
        None,
        "a filter schema that needs a custom field is available only where the field is enabled for the project; no "
        "result field shows the enablement",
    ),
    (
        "calculated_value",
        "custom-field-joins",
        None,
        "the derivation of a calculated custom field is not judged",
    ),
    (
        "sprint_sharing_setting",
        "project-bound-facts",
        None,
        "the sprints of a project come from its sprint source, chosen by the sharing setting of the project and its "
        "ancestors; no field shows the setting",
    ),
    (
        "caller_facts",
        "project-bound-facts",
        None,
        "a list or a filter schema that exists only for a caller with a permission or a membership in the project "
        "depends on a fact about the caller, which is no field of a hideable record",
    ),
    (
        "lookup_in_project",
        "project-bound-facts",
        None,
        "a type or a version name that a read or write tool resolves inside a project, and the `type` of the context, "
        "confirm whether the record is enabled or visible there while the set that shows it is hidden",
    ),
    (
        "category_existence",
        "project-bound-facts",
        None,
        "the category filter exists only where the project has a category, which list_categories shows for the "
        "project; that list is a required container that no single field hides",
    ),
    (
        "typed_id",
        "typed-ids-and-reductions",
        None,
        "an id a caller types by hand is the caller's own value: the id-to-name link stays open while the id is hidden",
    ),
    (
        "saved_query_reduction",
        "typed-ids-and-reductions",
        "OPM-967",
        "a saved query whose server-side reduction drops values the user may not see is not judged",
    ),
    (
        "cost_sums",
        "cost-sums",
        None,
        "the overallCosts, laborCosts and materialCosts sums add up records no setting of the work package hides",
    ),
    (
        "identity_url",
        "copied-values-without-an-owner",
        None,
        "the identity url of a user is built from the links to the authentication providers of the user, and no hide "
        "entity shows those links",
    ),
    (
        "has_project_attributes",
        "copied-values-without-an-owner",
        None,
        "the flag follows the custom field configuration of the project and the type, which no field of a result shows",
    ),
    (
        "container_project",
        "copied-values-without-an-owner",
        None,
        "the project of a post, a wiki page or a revision is the project of its forum, wiki or repository, which no "
        "hide entity owns",
    ),
    (
        "activity_details",
        "copied-values-without-an-owner",
        None,
        "the details of an activity name every record a journal entry refers to, and the set differs by release and by "
        "custom field format: hiding the name of any of those records does not remove it",
    ),
    (
        "default_order",
        "default-order-and-id-sort",
        None,
        "the default order of a list follows the id unless the docs name another member, and the occurrence list follows "
        "the working days of the instance; with semantic work package identifiers that id is the project identifier and "
        "the sequence number, and an explicit id sort, ascending or descending, shows no order the default order does not",
    ),
    (
        "aggregate_groupings",
        "aggregate-groupings",
        None,
        "the rows of a sum group by the cost type of the cost entries, so the number of types and the count of rows stay "
        "visible while only the units are hidden; a group-by input of an aggregate is no owner of it",
    ),
):
    OPEN[("design", _member, NO_OWNER)] = Open(
        DESIGN, None, _ticket, "docs/field-hiding.md, Known limits", _limit, _reason
    )
