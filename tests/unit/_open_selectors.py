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

_ENTITIES_NOT_READ_AT_THE_REPRESENTER = (
    "TimeEntrySummary",
    "CostEntrySummary",
    "RelationSummary",
    "AttachmentSummary",
    "NotificationSummary",
    "StorageSummary",
    "FileLinkSummary",
    "MembershipSummary",
    "CapabilitySummary",
    "CategorySummary",
    "DocumentSummary",
    "NewsSummary",
    "BoardSummary",
    "VersionSummary",
    "SprintSummary",
    "BacklogBucketSummary",
    "GroupSummary",
    "WatcherSummary",
    "ReminderSummary",
    "WikiPageLinkSummary",
    "GridSummary",
    "UserSummary",
)
for _member in _ENTITIES_NOT_READ_AT_THE_REPRESENTER:
    OPEN[("class", _member, ANY_OWNER)] = Open(
        UNPROBED,
        UNVERIFIED,
        "OPM-961",
        "the representer of the entity at op-sources 17.9 was not opened by the copied-member sweep",
        "unchecked-result-classes",
        "the members of the row are judged by the setting of their own entity; whether the server delegates one of "
        "them to a second entity was not read",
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

for _member, _reason in (
    (
        "ViewSummary",
        "the name, public flag, starred flag, project and query label are values of the query the view wraps, which "
        "the board entity shows",
    ),
    ("ViewDetail", "the same members as the view summary"),
    ("ProjectPhase", "the name is the name of the phase definition"),
    (
        "WorkPackageCostsByTypeResult",
        "the rows group by the cost type of the cost entries, so hiding the units alone leaves the type membership "
        "visible",
    ),
):
    OPEN[("class", _member, ANY_OWNER)] = Open(
        UNPROBED,
        PENDING_DECISION,
        "OPM-959",
        "op-sources 16.0 to 17.9: lib/api/v3/views/view_representer.rb:38-52,71-85, app/models/project/phase.rb:43-49, "
        "modules/costs/lib/costs/attributes_helper.rb:40-41",
        "delegated-values",
        _reason,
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
        "unchecked-result-classes",
        None,
        "the overallCosts, laborCosts and materialCosts sums add up records no setting of the work package hides",
    ),
    (
        "default_order",
        "default-order-and-id-sort",
        None,
        "the default order of a list follows the id unless the docs name another member, and the occurrence list follows "
        "the working days of the instance; with semantic work package identifiers that id is the project identifier and "
        "the sequence number, and an explicit id sort equals the default order",
    ),
    (
        "delegated_values",
        "delegated-values",
        None,
        "a value a record delegates to another is judged by the record's own setting, not by the setting of the entity "
        "it was taken from",
    ),
):
    OPEN[("design", _member, NO_OWNER)] = Open(
        DESIGN, None, _ticket, "docs/field-hiding.md, Known limits", _limit, _reason
    )
