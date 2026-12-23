"""What the server does with the stored values of each filter key and custom field format, written by hand.

Read from the pinned OpenProject sources (16.0 to 17.9), not from the snapshot generator or from the
policy tables the tests check against it. Per key and per custom field format (`customField<N>:<format>`):

- `representation`: `linked` (the server renders `_links.values` from `value_objects`), `scalar` (it renders the stored
  values as they are) or `valueless` (an object filter whose `value_objects` is the inherited `[]`).
- `collections`: the collections the rendered links can point into over every release, with the file and line of the
  read that yields the records (`association`, line numbers of 17.9 unless a release is named).
- `reads`: the (entity, field) pairs of the hide vocabulary whose values the server reads to decide whether a value
  survives, either when it renders the value (`value_objects`) or when `valid_values!` drops the values that are not in
  `allowed_values`, down to the terminal scope. Or `reason`: why no such read exists.
- `availability`: the pairs `available?` reads, which decide whether the whole filter is kept (a stated limit, never
  judged per value).

A pair stands for the field that holds the data the server reads. A relation that has no entity of its own (the types
a project enables) is the field that shows it. A caller permission (`allowed_in_project?`, `allowed_globally?`) and a
role permission read nothing that a hide setting names, so they appear in no row.

Stated boundary: the `reads` are written from the terminal scopes of the releases and the tests compare them with the
owner table of the policy, so a read that both leave out (and a scope that changes after it was read) is not caught by
a test; the collections and the representations, in contrast, are checked against the generated data.
"""

from __future__ import annotations

from dataclasses import dataclass, field

Pair = tuple[str, str]

_MEMBER: tuple[Pair, ...] = (("membership", "principal_id"), ("membership", "project_id"))
# A permission check on a project (`Project.allowed_to`) joins the roles of the membership.
_MEMBER_ROLES: tuple[Pair, ...] = (*_MEMBER, ("membership", "role_ids"))
_PROJECT_STATE: tuple[Pair, ...] = (("project", "active"), ("project", "public"))
_HIERARCHY: tuple[Pair, ...] = (("project", "parent_id"), ("project", "parent_name"), ("project", "ancestors"))

_FILTER = "app/models/queries/work_packages/filter"
_BACKLOGS_FILTER = "modules/backlogs/app/models/queries/work_packages/filter"

# `Principal.visible.not_builtin` (global) and `project.principals` (project) in `principal_loader.rb:60-66`: the
# principals in a visible project (`principal.rb:165-167` reads the members of `Project.visible`, `visible.rb:40-46`
# of the projects: active and public, or one the caller is a member of) or in a group of the caller (`principal.rb:180`),
# and the members of a project that are not locked (`project.rb:59`, 16.0 to 17.7 `member_principals`); a deleted
# principal is dropped by the default scope (`principal.rb:35`).
_PRINCIPAL_READS: tuple[Pair, ...] = (
    ("user", "status"),
    ("user", "locked"),
    *_MEMBER,
    *_PROJECT_STATE,
    ("group", "members"),
)
# `Version.visible` (`version.rb:64-71`), `project.shared_versions` (`versions/scopes/shared_with.rb:39-82`, the
# `sharing` of a version, its defining project, the active projects of its tree) and, from 16.3, the versions that a work
# package the caller may see holds (`version.rb:75-80`; before 17.8 through `version_id`).
_VERSION_READS: tuple[Pair, ...] = (
    ("version", "sharing"),
    ("version", "defining_project"),
    *_MEMBER_ROLES,
    *_PROJECT_STATE,
    *_HIERARCHY,
    ("work_package", "project"),
    ("work_package", "version"),
    ("work_package", "target_versions"),
)
# `WorkPackage.visible` (`work_package.rb:87`, `work_packages/scopes/allowed_to.rb`) restricted to the project and its
# descendants of the query (`filter_for_wp_mixin.rb:103-111`).
_WORK_PACKAGE_READS: tuple[Pair, ...] = (
    *_MEMBER_ROLES,
    *_PROJECT_STATE,
    *_HIERARCHY,
    ("work_package", "project"),
)

_NO_READ_BOOLEAN = (
    "rendered as the stored values; `valid_values!` of `BooleanList` keeps the values that are in the constant yes and "
    "no list (`strategies/boolean_list.rb:41-42`, `shared/boolean_filter.rb:32-35`)"
)
_NO_READ_BASE = (
    "rendered as the stored values; its strategy is a `BaseStrategy` whose `valid_values!` does nothing "
    "(`strategies/base_strategy.rb:53`) and whose `validate` reads the values only"
)
_NO_READ_STORAGE = (
    "rendered as the stored values; `allowed_values` is the stored values themselves (`storages_filter_mixin.rb:57`), "
    "so `List#valid_values!` (`strategies/list.rb:56-57`) drops nothing"
)


@dataclass(frozen=True)
class Expected:
    representation: str
    collections: frozenset[str] = frozenset()
    association: str = ""
    reads: tuple[Pair, ...] = ()
    reason: str = ""
    availability: tuple[Pair, ...] = field(default=())


def _scalar(reason: str, *, availability: tuple[Pair, ...] = ()) -> Expected:
    return Expected("scalar", reason=reason, availability=availability)


def _linked(
    collections: set[str],
    association: str,
    reads: tuple[Pair, ...] = (),
    *,
    reason: str = "",
    availability: tuple[Pair, ...] = (),
) -> Expected:
    return Expected("linked", frozenset(collections), association, reads, reason, availability)


_PRINCIPALS = {"users", "groups", "placeholder_users"}
_PROJECTS = {"projects", "programs", "portfolios"}

_PRINCIPAL = _linked(
    _PRINCIPALS,
    f"{_FILTER}/me_value_filter_mixin.rb:44 `Principal.where(id:)`, any principal id renders as its class: User, Group "
    "or PlaceholderUser (`users`, `groups`, `placeholder_users`); the `me` value renders as `users/me`",
    _PRINCIPAL_READS,
)
_WORK_PACKAGE = _linked(
    {"work_packages"},
    f"{_FILTER}/filter_for_wp_mixin.rb:62 `visible_scope.find`, `:103-111` `WorkPackage.visible`; the `{{id}}` template "
    "value renders as `work_packages`",
    _WORK_PACKAGE_READS,
)
_VERSIONS = _linked(
    {"versions"},
    f"{_FILTER}/filter_on_versions_mixin.rb:103-109 (17.9) `project.shared_versions` or `Version.visible`; 17.7 to 17.8 "
    "`filter_on_target_versions_mixin.rb`, 16.0 to 17.6 `version_filter.rb` (same two reads)",
    _VERSION_READS,
)
_SUBPROJECT = _linked(
    _PROJECTS,
    f"{_FILTER}/subproject_filter.rb:104-107 `project.descendants.visible.active` (`only_subproject_filter.rb` inherits "
    "it); from 17.4 a project renders as `projects`, `programs` or `portfolios` by its workspace type",
    (*_MEMBER, *_PROJECT_STATE, *_HIERARCHY),
    availability=(*_MEMBER, *_PROJECT_STATE, *_HIERARCHY),
)
_HIERARCHY_ITEMS = _linked(
    {"custom_field_items"},
    "app/models/queries/filters/shared/custom_fields/hierarchy.rb:63-65 `CustomField::Hierarchy::Item.where(id:)` "
    "wrapped in `HierarchyItemAdapter`, which `path_helper.rb` forwards to `custom_field_item`",
    reason=(
        "the items are found by id in the field's own tree with no other record read, and the hierarchy strategy "
        "has no `valid_values!` (`strategies/hierarchy.rb:34-45`, `cf_hierarchy.rb`)"
    ),
)

EXPECTED: dict[str, Expected] = {
    # principals
    **dict.fromkeys(("assignee", "assigneeOrGroup", "author", "responsible", "sharedWithUser", "watcher"), _PRINCIPAL),
    "memberOfGroup": _linked(
        {"groups"},
        f"{_FILTER}/group_filter.rb:96 `::Group.visible` (17.3 and later; `::Group.all` before, which reads nothing)",
        (("group", "members"), *_MEMBER, *_PROJECT_STATE),
    ),
    # work packages
    **dict.fromkeys(
        (
            "ancestor",
            "blocked",
            "blocks",
            "duplicated",
            "duplicates",
            "follows",
            "id",
            "includes",
            "parent",
            "partof",
            "precedes",
            "relates",
            "required",
            "requires",
        ),
        _WORK_PACKAGE,
    ),
    "relatable": _linked(
        {"work_packages"},
        f"{_FILTER}/filter_for_wp_mixin.rb:62 `visible_scope.find` (`relatable_filter.rb` includes the mixin)",
        _WORK_PACKAGE_READS,
    ),
    # versions
    **dict.fromkeys(("version", "targetVersion", "observedInVersion"), _VERSIONS),
    # one collection of its own
    "priority": _linked(
        {"priorities"},
        f"{_FILTER}/priority_filter.rb:63 `IssuePriority.active` (`enumeration.rb:49`)",
        (("priority", "is_active"),),
    ),
    "status": _linked(
        {"statuses"},
        f"{_FILTER}/status_filter.rb:79 `Status.all`",
        reason="the status filter keeps every status by id; `Status.all` has no scope",
    ),
    "type": _linked(
        {"types"},
        f"{_FILTER}/type_filter.rb:63 `::Type.order` (a query without a project, 17.8 `::Type.roots.order`) or "
        "`project.rolled_up_types` (`projects/types.rb:40`, from 17.7 `projects/enabled_types.rb`): the types the "
        "project and its descendants enable, of the active projects",
        (("project_work_package_context", "available_types"), ("project", "active"), *_HIERARCHY),
        availability=(("project_work_package_context", "available_types"), ("project", "active"), *_HIERARCHY),
    ),
    "category": _linked(
        {"categories"},
        f"{_FILTER}/category_filter.rb:63 `project.categories` (`project.rb` `has_many :categories`)",
        (("category", "project_id"), ("category", "project")),
        availability=(("category", "project_id"), ("category", "project")),
    ),
    "project": _linked(
        _PROJECTS,
        f"{_FILTER}/project_filter.rb:71 `Project.visible.active`; from 17.4 a project renders as `projects`, "
        "`programs` or `portfolios` by its workspace type (`path_helper/project_strategy.rb`)",
        (*_MEMBER, *_PROJECT_STATE),
    ),
    "subprojectId": _SUBPROJECT,
    "onlySubproject": _SUBPROJECT,
    "assignedToRole": _linked(
        {"roles"},
        f"{_FILTER}/role_filter.rb:72 `Role.includes(:role_permissions).where(...)`; a role renders as its class "
        "(`project_role`, `global_role`, `work_package_role`), each a path of `roles`",
        reason="the roles that carry the permission `work_package_assigned`: a role permission, which no hide setting names",
    ),
    "projectPhaseDefinition": _linked(
        {"project_phase_definitions"},
        f"{_FILTER}/project_phase_filter.rb:81 `Project::PhaseDefinition.order` (16.1 and later)",
        reason=(
            "every definition is kept by id, or none when the caller lacks `view_project_phases` "
            "(`project_phase_filter.rb:79`): one caller permission gates the whole list"
        ),
    ),
    "sprint": _linked(
        {"sprints"},
        f"{_BACKLOGS_FILTER}/sprint_filter.rb:72 `Sprint.visible` (17.5 and later, `Agile::Sprint.visible` in 17.3 and "
        "17.4), narrowed by `for_project` of a query with a project",
        (
            ("sprint", "defining_workspace"),
            ("sprint", "defining_workspace_id"),
            *_MEMBER_ROLES,
            *_PROJECT_STATE,
            *_HIERARCHY,
            ("work_package", "sprint"),
            ("work_package", "project"),
        ),
    ),
    "backlogBucket": _linked(
        {"backlog_buckets"},
        f"{_BACKLOGS_FILTER}/backlog_bucket_filter.rb:71 `BacklogBucket.visible` (17.6 and later)",
        (
            ("backlog_bucket", "defining_workspace"),
            ("backlog_bucket", "defining_workspace_id"),
            *_MEMBER_ROLES,
            *_PROJECT_STATE,
        ),
    ),
    "budget": _linked(
        {"budgets"},
        "modules/budgets/app/models/queries/work_packages/filter/budget_filter.rb:70 `Budget.where(project_id:)`",
        reason="the budgets of the project, found by their project: no hide setting names the budget entity on this line",
    ),
    "backlogsWorkPackageType": _linked(
        {"backlogs_types"},
        "modules/backlogs/lib/open_project/backlogs/work_package_filter.rb `BacklogsType.new(*value)` (16.0 `:75`, "
        "17.3 `:77`), rendered as `backlogs_type` (`engine.rb` `add_api_path :backlogs_type`)",
        reason=(
            "the values are the constants story, task, impediment and any (`allowed_values`, 16.0 `:34-39`): no record is read"
        ),
    ),
    # custom field formats
    "customField<N>:list": _linked(
        {"custom_options"},
        "app/models/queries/filters/shared/custom_fields/list_optional.rb:43 `custom_field.custom_options.where(id:)`",
        reason=(
            "the options are found by id and `allowed_values` is the field's own option list "
            "(`custom_field.rb:480-482`): no other record is read"
        ),
    ),
    "customField<N>:version": _linked(
        {"versions"},
        "app/models/queries/filters/shared/custom_fields/list_optional.rb:41 `::Version.where(id:)` renders every "
        "version; `valid_values!` keeps the ones `allowed_values` lists (`custom_field.rb:457-467`, `:514-522`: "
        "`project.shared_versions`, `Version.visible` or `Version.systemwide`)",
        _VERSION_READS,
    ),
    "customField<N>:user": _linked(
        _PRINCIPALS,
        f"{_FILTER}/me_value_filter_mixin.rb:44 `Principal.where(id:)` through `shared/custom_fields/user.rb`; "
        "`allowed_values` is `project.principals` or `Principal.in_visible_project_or_me` (`custom_field.rb:500-508`)",
        (("user", "status"), ("user", "locked"), *_MEMBER, *_PROJECT_STATE),
    ),
    "customField<N>:hierarchy": _HIERARCHY_ITEMS,
    "customField<N>:scored_list": _HIERARCHY_ITEMS,
    "customField<N>:weighted_item_list": _HIERARCHY_ITEMS,
    **dict.fromkeys(
        (
            "customField<N>:string",
            "customField<N>:text",
            "customField<N>:link",
            "customField<N>:int",
            "customField<N>:float",
            "customField<N>:date",
            "customField<N>:empty",
            "customField<N>:calculated_value",
        ),
        _scalar(_NO_READ_BASE),
    ),
    "customField<N>:bool": _scalar(_NO_READ_BOOLEAN),
    # filters that render the stored values
    **dict.fromkeys(
        (
            "attachmentContent",
            "attachmentFileName",
            "comment",
            "createdAt",
            "datesInterval",
            "description",
            "dueDate",
            "duration",
            "estimatedTime",
            "percentageDone",
            "search",
            "startDate",
            "subject",
            "subjectOr",
            "typeahead",
            "updatedAt",
        ),
        _scalar(_NO_READ_BASE),
    ),
    **dict.fromkeys(("backlogInbox", "bcfIssueAssociated", "sharedWithMe"), _scalar(_NO_READ_BOOLEAN)),
    "isMilestone": _scalar(
        _NO_READ_BOOLEAN,
        availability=(("project_work_package_context", "available_types"), ("project", "active"), *_HIERARCHY),
    ),
    **dict.fromkeys(
        ("fileLinkOrigin", "linkableToStorage", "linkableToStorageUrl", "storage", "storageUrl"),
        _scalar(_NO_READ_STORAGE),
    ),
    "manualSort": Expected(
        "valueless",
        reason=(
            "an object filter (`manual_sort_filter.rb:62`) whose `value_objects` is the inherited `[]` "
            "(`queries/filters/base.rb:171`): it renders no value, and its `EmptyValue` strategy reads none"
        ),
    ),
}

# The collections whose records a hide setting gives an id to, and that no collection of the reduction table lists, with
# the reason the reduction table does not (`COLLECTION_ID_OWNERS` against `COLLECTION_REDUCTION_OWNERS`).
ID_OWNER_WITHOUT_REDUCTION_OWNER: dict[str, str] = {
    "statuses": "the status filter keeps every status; an id owner shows the id, no read decides it",
    "roles": "the role filter reads role permissions, which no hide setting names; role id and name are shown",
    "custom_options": "the options are kept by id; the id owner shows the id, no other record is read",
    "project_phase_definitions": "one caller permission gates the list; the id owner shows the id of a definition",
}
