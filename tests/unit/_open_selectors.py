"""The selectors, columns, classes and limits that are deliberately open, as data.

A member of a universe (a tool parameter, a sort or group column, a stored column, a result class) that the hide
settings do not close yet has one entry here; `test_open_selectors_are_pinned.py` checks each entry against the universe,
the owner fields, a probe of the behaviour and the "Known limits" section of `docs/field-hiding.md`. Data only: the
reasons, tickets and sources are strings, so no comment carries a ticket id.

The key is `(universe, member, owner)`:

- universe `parameter`: member `tool.parameter`; `column`: `entity:column` (`work_package:id`, `project:cf_<id>`);
  `stored-column`: the stored column name; `class`: `Class` or `Class.member`; `meta`: a literal that names a universe
  no test compares yet; `design`: a slug-like literal for a recorded design limit that has no universe member.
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


_HIERARCHY = ("project.parent_id", "project.parent_name", "project.ancestors")
_VERSION_LISTS_SOURCE = "op-sources 16.0 to 17.9: app/models/versions/scopes/shared_with.rb:49-84, rolled_up.rb:38-40"
_SPRINT_LISTS_SOURCE = (
    "op-sources 17.9: modules/backlogs/app/models/sprints/scopes/for_project.rb:35-41, receiving_projects.rb:46-80, "
    "projects/sprint_settings.rb:56-57"
)

OPEN: dict[tuple[str, str, str], Open] = {}


def _probed(universe: str, member: str, owners: tuple[str, ...], entry: Open) -> None:
    for owner in owners:
        OPEN[(universe, member, owner)] = entry


_probed(
    "parameter",
    "list_versions.project",
    (*_HIERARCHY, "project.active"),
    Open(
        PROBED,
        CONFIRMED_GAP,
        "OPM-962",
        _VERSION_LISTS_SOURCE,
        "project-bound-version-lists",
        "the versions of a project are selected through the project tree and gated on the activity of the sharing "
        "branches, which the refusal of the row does not list",
    ),
)
_probed(
    "parameter",
    "list_sprints.project",
    (*_HIERARCHY, "project.active", "work_package.sprint", "work_package.project"),
    Open(
        PROBED,
        CONFIRMED_GAP,
        "OPM-962",
        _SPRINT_LISTS_SOURCE,
        "project-bound-version-lists",
        "the sprints of a project are selected through the tree, the sprint sharing setting and the work packages in "
        "the project, none of which the refusal of the row lists",
    ),
)
_probed(
    "parameter",
    "get_project_work_package_context.project",
    ("version.defining_project", "version.sharing"),
    Open(
        PROBED,
        CONFIRMED_GAP,
        "OPM-962",
        "app/services/version_service.py:74-78 (list_for_project_context)",
        "project-bound-version-lists",
        "the project context reads the version list of the project without the refusal that list_versions applies",
    ),
)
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

_probed(
    "column",
    "project:latest_activity_at",
    ("project.updated_at", "work_package.updated_at", "time_entry.updated_at", "meeting.updated_at"),
    Open(
        PROBED,
        CONFIRMED_GAP,
        "OPM-956",
        "op-sources 17.9: queries/projects/orders/latest_activity_at_order.rb:40-46, app/models/projects/activity.rb",
        "project-sort-columns",
        "the sort orders by the latest updated_at of the project, its work packages, time entries and meetings",
    ),
)
_probed(
    "column",
    "project:required_disk_space",
    ("attachment.file_size_bytes",),
    Open(
        PROBED,
        CONFIRMED_GAP,
        "OPM-956",
        "op-sources 17.9: queries/projects/orders/required_disk_space_order.rb:40-57, projects/storage.rb:91-105",
        "project-sort-columns",
        "the sort orders by the sum of the attachment sizes of the project",
    ),
)
_probed(
    "column",
    "project:project_phase_<id>",
    ("project_phase.active",),
    Open(
        PROBED,
        CONFIRMED_GAP,
        "OPM-956",
        "op-sources 17.9: queries/projects/orders/project_phase_order.rb:53-64,101-108",
        "project-sort-columns",
        "the sort joins the phases that are active, which the phase shows as active",
    ),
)
_SEMANTIC_ID_SOURCE = "op-sources 17.5 to 17.9: queries/work_packages/selects/property_select.rb"
_SEMANTIC_ID_REASON = (
    "with semantic work package identifiers the id sort orders by the project identifier and the sequence number"
)
_probed(
    "column",
    "work_package:id",
    ("project.identifier", "work_package.display_id"),
    Open(PROBED, CONFIRMED_GAP, "OPM-958", _SEMANTIC_ID_SOURCE, "default-order-and-id-sort", _SEMANTIC_ID_REASON),
)
_probed(
    "stored-column",
    "id",
    ("project.identifier", "work_package.display_id"),
    Open(PROBED, CONFIRMED_GAP, "OPM-958", _SEMANTIC_ID_SOURCE, "default-order-and-id-sort", _SEMANTIC_ID_REASON),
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

for _member in ("list_types.project", "list_query_filter_instance_schemas.project"):
    OPEN[("parameter", _member, ANY_OWNER)] = Open(
        UNPROBED,
        PENDING_DECISION,
        "OPM-960",
        "op-sources 17.9: lib/api/v3/types/types_by_workspace_api.rb:38, category_filter.rb:37, subproject_filter.rb:41",
        "project-bound-type-lists",
        "the types a project enables and the filter schemas of a project select by project facts no owner row lists; "
        "the plan of that ticket decides the metadata ownership policy",
    )

for _member in ("operators", "cf-formats"):
    OPEN[("meta", _member, ANY_OWNER)] = Open(
        UNPROBED,
        PENDING_DECISION,
        "OPM-968",
        "tools/api-check/query_filter_keys.py: the snapshot cannot yet serve as the universe",
        "stored-filter-operators-and-formats",
        "no test compares the operator rows or the custom field format rows of a stored filter with a list of the "
        "server's own",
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
        "calculated_value",
        "custom-field-joins",
        None,
        "the derivation of a calculated custom field is not judged",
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
        "the working days of the instance",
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
