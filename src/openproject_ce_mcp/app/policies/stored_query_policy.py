"""A saved query cannot select or order by a hidden field either.

`execute_query` runs the filters, the sort and the group-by the query stores, so the server selects and orders the
rows by values the caller never typed and the hide settings still hide. The rule is the one the typed parameters
follow (`work_package_query_policy`), applied to the stored definition: a filter, a sort column or a group column is
refused when a field that shows its value is hidden, whether the work package field (`COLUMN_RESULT_FIELDS`) or the
field of another entity (`OTHER_ENTITY_OWNERS_OF_COLUMN`, `STORED_FILTER_OWNERS`).

The server names a filter by the API name of its key, and may add filters, operators, sort columns and group columns. A
name or an operator of a key this table does not know is refused while any hide setting is active (fail closed), like a
definition the adapter could not read; with nothing hidden nothing is refused. The keys, their operators and the operator
classes come from the server sources of every pinned release (`tools/api-check/query_filter_keys.py`,
`stored_filter_operators`). Pure, no I/O.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from ...config import HIDE_FIELD_ENV_BY_ENTITY, Settings
from ...work_package_columns import (
    COLUMN_RESULT_FIELDS,
    COLUMNS_WITHOUT_RESULT_FIELD,
    OTHER_ENTITY_OWNERS_OF_COLUMN,
    PROJECT_HIERARCHY_OWNERS,
)
from ..errors import InvalidInputError
from ..link_titles import collection_of
from ..stored_query import StoredQuery, StoredValue, UnidentifiedValue, link_slug
from . import hidden_fields
from .stored_filter_operator_reads import KEY_VALUE_OPERATORS
from .stored_filter_operators import STORED_FILTER_OPERATORS

Owners = tuple[tuple[str, str], ...]


def _wp(*fields: str) -> Owners:
    return tuple(("work_package", field) for field in fields)


_RELATION: Owners = (("relation", "type"), ("relation", "from_id"), ("relation", "to_id"))
_HIERARCHY: Owners = _wp("parent_id", "ancestors", "children")
_VERSION_STATES: Owners = (("version", "status"),)
# The storage filters select through the project of the work package and the storage the project is paired with
# (a file link joins `project_storages` on its storage id); a url filter compares the host of that storage.
_STORAGE_PAIRING: Owners = _wp("project") + (
    ("project_storage", "project_id"),
    ("project_storage", "project"),
    ("project_storage", "storage_id"),
    ("project_storage", "storage_name"),
)
_FILE_LINK_STORAGE: Owners = (("file_link", "storage_id"), ("file_link", "storage_name"))
_STORAGE_HOST: Owners = (("storage", "host"),)

# Stored filter (API name of its key) -> the (entity, field) pairs whose value it selects by. The rule of
# `OTHER_ENTITY_OWNERS_OF_FILTER`: the work package field when the row shows the value, a field of another entity when
# the row does not and that entity shows it.
STORED_FILTER_OWNERS: dict[str, Owners] = {
    # `ancestor` and `relatable` drop the ids they were given from the result (`where.not`), so the id selects too.
    "ancestor": _HIERARCHY + _wp("id"),
    "assignedToRole": _wp("assignee")
    + (("membership", "principal_id"), ("membership", "role_ids"), ("membership", "role_names")),
    "assignee": _wp("assignee"),
    "assigneeOrGroup": _wp("assignee") + (("group", "members"),),
    "attachmentFileName": (("attachment", "file_name"), ("attachment", "title")),
    "author": _wp("author"),
    "backlogBucket": (("backlog_bucket", "name"),),
    "backlogInbox": _wp("sprint") + (("backlog_bucket", "name"),),
    "backlogsWorkPackageType": _wp("type") + _HIERARCHY + _RELATION,
    "blocked": _RELATION,
    "blocks": _RELATION,
    "category": _wp("category"),
    "comment": (("activity", "comment"),),
    "createdAt": _wp("created_at"),
    "datesInterval": _wp("start_date", "due_date"),
    "description": _wp("description"),
    "dueDate": _wp("due_date"),
    "duplicated": _RELATION,
    "duplicates": _RELATION,
    "duration": _wp("duration", "type") + (("type", "is_milestone"),),
    "estimatedTime": _wp("estimated_time"),
    "fileLinkOrigin": _STORAGE_PAIRING + _FILE_LINK_STORAGE,
    "follows": _RELATION,
    "id": _wp("id"),
    "includes": _RELATION,
    "isMilestone": _wp("type") + (("type", "is_milestone"),),
    "linkableToStorage": _STORAGE_PAIRING,
    "linkableToStorageUrl": _STORAGE_PAIRING + _STORAGE_HOST,
    "memberOfGroup": _wp("assignee") + (("group", "members"),),
    "observedInVersion": (("version", "name"),),
    "onlySubproject": _wp("project") + PROJECT_HIERARCHY_OWNERS,
    "parent": _wp("parent_id", "children"),
    "partof": _RELATION,
    "percentageDone": _wp("percentage_done"),
    "precedes": _RELATION,
    "priority": _wp("priority"),
    "project": _wp("project"),
    "projectPhaseDefinition": _wp("project_phase"),
    "relatable": _RELATION + _HIERARCHY + _wp("project", "id"),
    "relates": _RELATION,
    "required": _RELATION,
    "requires": _RELATION,
    "responsible": _wp("responsible"),
    "search": _wp("subject", "description", "custom_fields")
    + (("activity", "comment"), ("attachment", "file_name"), ("attachment", "title")),
    "sprint": _wp("sprint"),
    "startDate": _wp("start_date"),
    "status": _wp("status"),
    "storage": _STORAGE_PAIRING + _FILE_LINK_STORAGE,
    "storageUrl": _STORAGE_PAIRING + _FILE_LINK_STORAGE + _STORAGE_HOST,
    "subject": _wp("subject"),
    "subjectOr": _wp("subject", "id"),
    "subprojectId": _wp("project") + PROJECT_HIERARCHY_OWNERS,
    "targetVersion": _wp("version", "target_versions"),
    "type": _wp("type"),
    "typeahead": _wp("subject", "id", "display_id", "project", "type", "status") + (("status", "is_closed"),),
    "updatedAt": _wp("updated_at"),
    "version": _wp("version", "target_versions"),
    "watcher": (("watcher", "id"), ("watcher", "name"), ("watcher", "login")),
}

# The filter of a custom field is one key whatever its id: the operators of every format are stored under it.
CUSTOM_FIELD_FILTER_KEY = "customField<N>"

# The operators of a filter that name a state of a record the row does not show (an open status, a locked version).
STATE_OPERATOR_OWNERS: dict[tuple[str, str], Owners] = {
    **{("status", operator): (("status", "is_closed"),) for operator in ("o", "c")},
    **{
        (key, operator): _VERSION_STATES
        for key in ("version", "targetVersion", "observedInVersion")
        for operator in ("o", "c", "l")
    },
}

# An operator after which a filter selects by no hidden value: `!*` on the subproject filter keeps the bound project alone,
# whatever its descendants are.
OPERATORS_WITHOUT_OWNERS: frozenset[tuple[str, str]] = frozenset({("subprojectId", "!*")})

_RELATION_OPERATORS = (
    "blocked",
    "blocks",
    "child",
    "children",
    "duplicated",
    "duplicates",
    "follows",
    "includes",
    "parent",
    "partof",
    "precedes",
    "relates",
    "required",
    "requires",
)
_RELATED_REASON = (
    "it selects the work packages that may be related to one work package and leaves out those already related: the "
    "relation, the hierarchy and the work package itself, which are the owners of the key"
)
_SEARCH_REASON = "the search evaluates it over the columns its key lists, which are the key's owners"
# The (key, operator) pairs whose operator is not judged by the field of the key alone (`KEY_DEPENDENT_OPERATORS`) and
# that no table above names, with the reason the owners of the key still cover what they select by.
OPERATORS_OF_THE_KEY: dict[tuple[str, str], str] = {
    (
        "manualSort",
        "ow",
    ): (
        "it selects the work packages of the stored manual order, which no caller value names, and the position is shown "
        "by no field; the key owns nothing else (NOT_HIDEABLE_FILTERS)"
    ),
    **dict.fromkeys((("relatable", operator) for operator in _RELATION_OPERATORS), _RELATED_REASON),
    **dict.fromkeys((("search", "**"), ("subjectOr", "**"), ("typeahead", "**")), _SEARCH_REASON),
    (
        "sharedWithUser",
        "&=",
    ): "it selects the work packages shared with all of the users, shown by no field (NOT_HIDEABLE_FILTERS)",
    (CUSTOM_FIELD_FILTER_KEY, "&="): "it selects the records holding all of the values of the custom field itself",
    (CUSTOM_FIELD_FILTER_KEY, "eq_with_descendants"): (
        "it adds the descendants of a hierarchy item, a tree no entity of this server shows, so only the custom field decides"
    ),
}

# The filters no entity shows a value of, with the reason: they select by something no tool returns.
NOT_HIDEABLE_FILTERS: dict[str, str] = {
    "attachmentContent": "the extracted text of an attachment is returned only by get_attachment_content, which no hide setting names",
    "bcfIssueAssociated": "whether a work package has a BCF issue is shown by no field",
    "budget": "the budget of a work package is shown by no field",
    "manualSort": "the position in the manual order is shown by no field",
    "sharedWithMe": "the sharing of a work package with a user is shown by no field",
    "sharedWithUser": "the sharing of a work package with a user is shown by no field",
}

# Sort and group columns of the server that the work package row does not carry and no entity shows, with the reason.
STORED_ONLY_COLUMNS: dict[str, str] = {
    "manual_sorting": "the order the user dragged the rows into is a stored position, shown by no field",
    "exact_match": "it ranks by the term of a typeahead filter and is a constant without one, and that filter is judged on its own",
}

# Columns of the server that the work package row does not carry, ordered by a value a field shows: the typeahead sort
# is `updated_at`.
STORED_COLUMN_OWNERS: dict[str, Owners] = {
    "typeahead": _wp("updated_at"),
}

# The collection a linked value points into -> the (entity, field) pairs that show the id it holds. A stored filter
# selects by the ids it holds while the work package row shows the name of a record, so the id of the entity is an owner
# of the value (`work_package_columns.OTHER_ENTITY_OWNERS_OF_COLUMN` lists the same ids for the sorts). `users` also
# names the watching user and the principal; a placeholder user is listed by the principal list only.
COLLECTION_ID_OWNERS: dict[str, Owners] = {
    "users": (("user", "id"), ("principal", "id"), ("watcher", "id")),
    "groups": (("group", "id"), ("principal", "id")),
    "placeholder_users": (("principal", "id"),),
    "versions": (("version", "id"),),
    "projects": (("project", "id"),),
    "programs": (("project", "id"),),
    "portfolios": (("project", "id"),),
    "statuses": (("status", "id"),),
    "types": (("type", "id"),),
    "priorities": (("priority", "id"),),
    "categories": (("category", "id"),),
    "sprints": (("sprint", "id"),),
    "backlog_buckets": (("backlog_bucket", "id"),),
    "roles": (("role", "id"),),
    "custom_options": (("custom_option", "id"),),
    "project_phase_definitions": (("project_phase_definition", "id"),),
    "work_packages": (("work_package", "id"),),
}

_MEMBERSHIP_READS: Owners = (("membership", "principal_id"), ("membership", "project_id"))
# A permission check on a project joins the roles of the membership.
_PERMISSION_READS: Owners = (*_MEMBERSHIP_READS, ("membership", "role_ids"))
_PROJECT_STATE_READS: Owners = (("project", "active"), ("project", "public"))
_PRINCIPAL_READS: Owners = (
    ("user", "status"),
    ("user", "locked"),
    *_MEMBERSHIP_READS,
    *_PROJECT_STATE_READS,
    ("group", "members"),
)

# The collection a linked value points into -> the (entity, field) pairs whose values the server reads to decide whether
# the value survives: it renders `_links.values` through the filter class's `value_objects` and drops the values of a
# filter that are not valid for the caller (`valid_subset!`) before the definition reaches this server. A value that
# is shown therefore tells the caller the outcome of those reads. The union over every filter class that holds values of
# the collection, down to the terminal scope, so a filter is refused when a field is hidden that only another class
# of the same collection reads. A value the server removed is not in the definition and is not judged here.
COLLECTION_REDUCTION_OWNERS: dict[str, Owners] = {
    "users": _PRINCIPAL_READS,
    "groups": _PRINCIPAL_READS,
    "placeholder_users": _PRINCIPAL_READS,
    "work_packages": (
        *_PERMISSION_READS,
        *_PROJECT_STATE_READS,
        *PROJECT_HIERARCHY_OWNERS,
        ("work_package", "project"),
    ),
    "versions": (
        ("version", "sharing"),
        ("version", "defining_project"),
        *_PERMISSION_READS,
        *_PROJECT_STATE_READS,
        *PROJECT_HIERARCHY_OWNERS,
        ("work_package", "project"),
        ("work_package", "version"),
        ("work_package", "target_versions"),
    ),
    "projects": (*_MEMBERSHIP_READS, *_PROJECT_STATE_READS, *PROJECT_HIERARCHY_OWNERS),
    "programs": (*_MEMBERSHIP_READS, *_PROJECT_STATE_READS, *PROJECT_HIERARCHY_OWNERS),
    "portfolios": (*_MEMBERSHIP_READS, *_PROJECT_STATE_READS, *PROJECT_HIERARCHY_OWNERS),
    "types": (("project", "active"), *PROJECT_HIERARCHY_OWNERS, ("project_work_package_context", "available_types")),
    "priorities": (("priority", "is_active"),),
    "categories": (("category", "project_id"), ("category", "project")),
    "sprints": (
        ("sprint", "defining_workspace"),
        ("sprint", "defining_workspace_id"),
        *_PERMISSION_READS,
        *_PROJECT_STATE_READS,
        *PROJECT_HIERARCHY_OWNERS,
        ("work_package", "project"),
        ("work_package", "sprint"),
    ),
    "backlog_buckets": (
        ("backlog_bucket", "defining_workspace"),
        ("backlog_bucket", "defining_workspace_id"),
        *_PERMISSION_READS,
        *_PROJECT_STATE_READS,
    ),
}

# Collections whose values the server keeps or drops by no read of a hideable field, with the reason.
COLLECTIONS_WITHOUT_REDUCTION_OWNER: dict[str, str] = {
    "statuses": "the status filter offers every status",
    "roles": "the role filter reads the role permissions, which no hide setting covers",
    "custom_options": "the options of a list custom field are kept by id with no read of another record",
    "project_phase_definitions": "the phase filter is decided by the caller's permission only",
    "custom_field_items": "the items of a hierarchy field are kept by id and the hierarchy strategies do not reduce",
    "budgets": "no budget entity on this line: the budget filter reads the budgets of the project, a record no hide setting covers",
    "backlogs_types": "the backlogs type filter renders constants of the backlogs module, kept by no read of a record",
}

# Collections a stored value may point into whose records no hide setting gives an id, with the reason.
COLLECTIONS_WITHOUT_ID_OWNER: dict[str, str] = {
    "custom_field_items": "the items of a hierarchy field are no entity of this server",
    "budgets": "no budget entity on this line",
    "backlogs_types": "the story, task and impediment types of the backlogs are no entity of this server",
}

_NO_STORED_VALUE = (
    "no stored filter holds an id of this entity: the object filters of 16.0 to 17.9 point only into the collections "
    "above"
)
# Hide entities whose result carries an `id` and that no collection above owns, with the reason. A new entity with an
# id needs a collection or a reason here.
ENTITIES_WITHOUT_ID_COLLECTION: dict[str, str] = {
    **dict.fromkeys(
        (
            "action",
            "activity",
            "attachment",
            "board",
            "capability",
            "cost_entry",
            "cost_type",
            "document",
            "file_link",
            "github_pull_request",
            "gitlab_issue",
            "gitlab_merge_request",
            "grid",
            "help_text",
            "job_status",
            "meeting",
            "meeting_agenda_item",
            "meeting_outcome",
            "meeting_section",
            "membership",
            "news",
            "notification",
            "post",
            "project_phase",
            "project_storage",
            "query_column",
            "query_filter",
            "query_filter_instance_schema",
            "query_operator",
            "query_sort_by",
            "recurring_meeting",
            "relation",
            "reminder",
            "time_entry",
            "time_entry_activity",
            "user_non_working_time",
            "user_working_hours",
            "view",
            "wiki_page",
            "wiki_page_link",
        ),
        _NO_STORED_VALUE,
    ),
    "current_user": "the id is the caller's user id: a `me` value is nameless and a numeric id belongs to `users`",
    "storage": "the storage filters hold scalar ids, owned by `SCALAR_ID_FILTER_OWNERS`",
}

# The two filters whose values the server renders as scalars (they are not `ar_object_filter?`): the ids of storages.
SCALAR_ID_FILTER_OWNERS: dict[str, Owners] = {
    "storage": (("storage", "id"),),
    "linkableToStorage": (("storage", "id"),),
}

# A value that stands for the caller or for a work package of the caller's choosing, not for an id.
_NAMELESS_VALUES = frozenset({("users", "me"), ("work_packages", "{id}")})
# The values the server expands by group membership under a custom field filter: users and groups (a placeholder user
# is in no group and has no members).
_USER_VALUE_COLLECTIONS = frozenset({"users", "groups"})

_CUSTOM_FIELD_FILTER = re.compile(r"customField(\d+)\Z")
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def is_custom_field_filter(key: str) -> bool:
    return _CUSTOM_FIELD_FILTER.match(key) is not None


def column_name(api_name: str) -> str:
    """The snake_case name `COLUMN_RESULT_FIELDS` uses for a column the server names in camelCase; a custom field
    (`customField5`) is the `cf_5` of the typed parameters."""
    custom_field = _CUSTOM_FIELD_FILTER.match(api_name)
    if custom_field:
        return f"cf_{custom_field.group(1)}"
    return _CAMEL_BOUNDARY.sub("_", api_name).lower()


def _hidden(owners: Iterable[tuple[str, str]], *, settings: Settings) -> tuple[str, str] | None:
    return next(
        ((entity, field) for entity, field in owners if hidden_fields.field_hidden(entity, field, settings=settings)),
        None,
    )


def _refuse_owner(entity: str, field: str, subject: str) -> InvalidInputError:
    return InvalidInputError(
        f"OpenProject {entity.replace('_', ' ')} field '{field}' is hidden by {HIDE_FIELD_ENV_BY_ENTITY[entity]} "
        f"and cannot be used by the saved query ({subject})."
    )


def _owners_refusal(owners: Owners, subject: str, *, settings: Settings) -> InvalidInputError | None:
    hidden = _hidden(owners, settings=settings)
    return None if hidden is None else _refuse_owner(*hidden, subject)


def _ensure_owners(owners: Owners, subject: str, *, settings: Settings) -> None:
    refusal = _owners_refusal(owners, subject, settings=settings)
    if refusal is not None:
        raise refusal


def _custom_field_refusal(column: str, subject: str, *, settings: Settings) -> InvalidInputError | None:
    if hidden_fields.custom_field_column_hidden(column, entity="work_package", settings=settings):
        return InvalidInputError(
            f"OpenProject custom field '{column}' is hidden by OPENPROJECT_HIDE_CUSTOM_FIELDS or by the custom_fields "
            f"field of the work package hide setting and cannot be used by the saved query ({subject})."
        )
    return None


def _ensure_custom_field(column: str, subject: str, *, settings: Settings) -> None:
    refusal = _custom_field_refusal(column, subject, settings=settings)
    if refusal is not None:
        raise refusal


def _unknown(subject: str) -> InvalidInputError:
    return InvalidInputError(
        f"The saved query uses a part this MCP does not know ({subject}). It is refused while a field is hidden, "
        "because it could select or order by a hidden value."
    )


def filter_key_refusal(key: str, *, settings: Settings) -> InvalidInputError | None:
    """Why a filter of this key cannot be used while a field is hidden, or None: a hidden owner of its key, a hidden
    custom field, the text `search` while a custom field is hidden, or a key this MCP does not know. The key alone,
    whatever the operator; the caller decides whether any setting is active."""
    subject = f"filter '{key}'"
    custom_field = _CUSTOM_FIELD_FILTER.match(key)
    if custom_field:
        return _custom_field_refusal(f"cf_{custom_field.group(1)}", subject, settings=settings)
    if key in STORED_FILTER_OWNERS:
        if key == "search" and settings.hide_custom_fields:
            return InvalidInputError(
                f"OpenProject custom fields are hidden by OPENPROJECT_HIDE_CUSTOM_FIELDS and the saved query's text "
                f"search ({subject}) matches their values."
            )
        return _owners_refusal(STORED_FILTER_OWNERS[key], subject, settings=settings)
    return None if key in NOT_HIDEABLE_FILTERS else _unknown(subject)


def filter_values_withheld(key: str, *, settings: Settings) -> bool:
    """True when the values of a stored filter of this key are not shown: a setting is active and the key's own owners
    are hidden (or the key is not known). The operators that add owners (`o`, `c`, `l`) and `!*` of the subproject
    filter carry no values, so the key alone decides."""
    return hidden_fields.any_hide_active(settings) and filter_key_refusal(key, settings=settings) is not None


def filter_value_refusal(
    key: str, values: tuple[StoredValue, ...] | None, *, settings: Settings
) -> InvalidInputError | None:
    """Why the values of a stored filter cannot be used while a field is hidden, or None: the id of an entity a value
    names is hidden, a user, group or `me` value of a custom field filter while the group membership is hidden, or a
    value nothing is known about (an unknown collection, a record without an href, a shape the reader did not know:
    `values` None) while any setting is active. The key decides only the two cases that depend on it: the scalar ids
    of the storage filters and the group expansion of a custom field filter. A filter without values has none to judge."""
    subject = f"filter '{key}'"
    if values is None:
        return _unknown(subject) if hidden_fields.any_hide_active(settings) else None
    custom_field = is_custom_field_filter(key)
    owners: list[tuple[str, str]] = []
    unknown = False
    for value in values:
        if isinstance(value, str):
            owners.extend(SCALAR_ID_FILTER_OWNERS.get(key, ()))
        elif isinstance(value, UnidentifiedValue):
            unknown = True
        else:
            collection = collection_of(value.href)
            if collection is None:
                unknown = True
                continue
            nameless = (collection, link_slug({"href": value.href})) in _NAMELESS_VALUES
            if custom_field and collection in _USER_VALUE_COLLECTIONS:
                owners.extend(hidden_fields.CUSTOM_FIELD_FILTER_OWNERS)
            if not nameless:
                if collection in COLLECTION_ID_OWNERS:
                    owners.extend(COLLECTION_ID_OWNERS[collection])
                elif collection not in COLLECTIONS_WITHOUT_ID_OWNER:
                    unknown = True
    refusal = _owners_refusal(tuple(owners), subject, settings=settings)
    if refusal is None and unknown and hidden_fields.any_hide_active(settings):
        return _unknown(subject)
    return refusal


def filter_reduction_refusal(
    key: str, values: tuple[StoredValue, ...] | None, *, settings: Settings
) -> InvalidInputError | None:
    """Why the values of a stored filter cannot be used while a field is hidden because the server decided which of
    them to keep by reading that field, or None. Only values that name a record are judged: a nameless value, a
    scalar, a value nothing is known about (the id rule refuses that) and a collection without a read pass."""
    if values is None:
        return None
    owners: list[tuple[str, str]] = []
    for value in values:
        if isinstance(value, str | UnidentifiedValue):
            continue
        collection = collection_of(value.href)
        if collection is None or (collection, link_slug({"href": value.href})) in _NAMELESS_VALUES:
            continue
        owners.extend(COLLECTION_REDUCTION_OWNERS.get(collection, ()))
    return _owners_refusal(tuple(owners), f"filter '{key}'", settings=settings)


def rendered_filter_refusal(
    key: str, values: tuple[StoredValue, ...] | None, *, settings: Settings
) -> InvalidInputError | None:
    """The refusal of a filter the server rendered: the id owners of its values, then the reads that decided which values
    survive. A stored widget filter is not rendered by the server, so the grid echo judges the ids alone."""
    return filter_value_refusal(key, values, settings=settings) or filter_reduction_refusal(
        key, values, settings=settings
    )


def _operator_refusal(key: str, operator: str, *, settings: Settings) -> InvalidInputError | None:
    """Why this operator of this filter cannot be used while a field is hidden, or None. The key's own owners decide
    first; then the pair must be one the sources list, and a pair of a symbol the key does not decide alone must have a row."""
    subject = f"filter '{key}'"
    stored_key = CUSTOM_FIELD_FILTER_KEY if _CUSTOM_FIELD_FILTER.match(key) else key
    pair = (stored_key, operator)
    if pair in OPERATORS_WITHOUT_OWNERS:
        return None
    refusal = filter_key_refusal(key, settings=settings)
    if refusal is not None:
        return refusal
    if operator not in STORED_FILTER_OPERATORS.get(stored_key, ()):
        return _unknown(f"operator '{operator}' of {subject}")
    if pair in STATE_OPERATOR_OWNERS:
        return _owners_refusal(STATE_OPERATOR_OWNERS[pair], subject, settings=settings)
    if operator in KEY_VALUE_OPERATORS or pair in OPERATORS_OF_THE_KEY:
        return None
    return _unknown(f"operator '{operator}' of {subject}")


def _ensure_filter(key: str, operator: str, values: tuple[StoredValue, ...] | None, *, settings: Settings) -> None:
    refusal = _operator_refusal(key, operator, settings=settings) or rendered_filter_refusal(
        key, values, settings=settings
    )
    if refusal is not None:
        raise refusal


def _ensure_column(use: str, api_name: str, *, settings: Settings) -> None:
    subject = f"{use} '{api_name}'"
    column = column_name(api_name)
    if column.startswith("cf_"):
        _ensure_custom_field(column, subject, settings=settings)
        _ensure_owners(hidden_fields.CUSTOM_FIELD_ORDER_OWNERS, subject, settings=settings)
        return
    known = (
        COLUMN_RESULT_FIELDS.keys()
        | COLUMNS_WITHOUT_RESULT_FIELD.keys()
        | STORED_ONLY_COLUMNS.keys()
        | STORED_COLUMN_OWNERS.keys()
    )
    if column not in known:
        raise _unknown(subject)
    owners = (
        _wp(*COLUMN_RESULT_FIELDS.get(column, ()))
        + OTHER_ENTITY_OWNERS_OF_COLUMN.get(column, ())
        + STORED_COLUMN_OWNERS.get(column, ())
    )
    _ensure_owners(owners, subject, settings=settings)


def ensure_stored_query_allowed(definition: StoredQuery | None, *, settings: Settings) -> None:
    """Raises when the stored definition selects, orders or groups by a field a hide setting hides. `None` is a
    definition the adapter could not read: nothing is known about it, so it is refused while any setting is active."""
    if not hidden_fields.any_hide_active(settings):
        return
    if definition is None:
        raise _unknown("the definition could not be read")
    for stored in definition.filters:
        _ensure_filter(stored.key, stored.operator, stored.values, settings=settings)
    for sort in definition.sort_by:
        _ensure_column("sort", sort.column, settings=settings)
    if definition.group_by is not None:
        _ensure_column("group", definition.group_by, settings=settings)
    if definition.project_scoped:
        _ensure_owners(_wp("project"), "it is bound to a project", settings=settings)
    keys = {stored.key for stored in definition.filters}
    # The flag adds the descendants of a project filter always, and those of the bound project unless an explicit
    # subproject filter takes its place (that filter is judged above); a global query without a project filter ignores it.
    if definition.include_subprojects and (
        "project" in keys or (definition.project_scoped and "subprojectId" not in keys)
    ):
        _ensure_owners(PROJECT_HIERARCHY_OWNERS, "it includes subprojects", settings=settings)
