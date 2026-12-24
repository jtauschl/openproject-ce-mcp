"""The collections whose stored values a server-side reduction decides, as literal tables for the reduction tests.

Written by hand, not read from the policy: a removed or changed row fails a test instead of removing its own case.
"""

from __future__ import annotations

_MEMBERSHIP = (("membership", "principal_id"), ("membership", "project_id"))
_PERMISSION = (*_MEMBERSHIP, ("membership", "role_ids"))
_PROJECT_STATE = (("project", "active"), ("project", "public"))
_HIERARCHY = (("project", "parent_id"), ("project", "parent_name"), ("project", "ancestors"))
_PRINCIPAL = (
    ("user", "status"),
    ("user", "locked"),
    ("membership", "principal_id"),
    ("membership", "project_id"),
    ("project", "active"),
    ("project", "public"),
    ("group", "members"),
)

EXPECTED_OWNERS: dict[str, tuple[tuple[str, str], ...]] = {
    "users": _PRINCIPAL,
    "groups": _PRINCIPAL,
    "placeholder_users": _PRINCIPAL,
    "work_packages": (*_PERMISSION, *_PROJECT_STATE, *_HIERARCHY, ("work_package", "project")),
    "versions": (
        ("version", "sharing"),
        ("version", "defining_project"),
        *_PERMISSION,
        *_PROJECT_STATE,
        *_HIERARCHY,
        ("work_package", "project"),
        ("work_package", "version"),
        ("work_package", "target_versions"),
    ),
    "projects": (*_MEMBERSHIP, *_PROJECT_STATE, *_HIERARCHY),
    "programs": (*_MEMBERSHIP, *_PROJECT_STATE, *_HIERARCHY),
    "portfolios": (*_MEMBERSHIP, *_PROJECT_STATE, *_HIERARCHY),
    "types": (("project", "active"), *_HIERARCHY, ("project_work_package_context", "available_types")),
    "priorities": (("priority", "is_active"),),
    "categories": (("category", "project_id"), ("category", "project")),
    "budgets": (("budget", "project_id"), ("budget", "project")),
    "sprints": (
        ("sprint", "defining_workspace"),
        ("sprint", "defining_workspace_id"),
        *_PERMISSION,
        *_PROJECT_STATE,
        *_HIERARCHY,
        ("work_package", "project"),
        ("work_package", "sprint"),
    ),
    "backlog_buckets": (
        ("backlog_bucket", "defining_workspace"),
        ("backlog_bucket", "defining_workspace_id"),
        *_PERMISSION,
        *_PROJECT_STATE,
    ),
}
EXEMPT = (
    "statuses",
    "roles",
    "custom_options",
    "project_phase_definitions",
    "custom_field_items",
    "backlogs_types",
)

# A filter key whose class holds values of the collection, so the whole definition path is exercised.
KEY_OF = {
    "users": "assignee",
    "groups": "assignee",
    "placeholder_users": "assignee",
    "work_packages": "parent",
    "versions": "version",
    "projects": "project",
    "programs": "project",
    "portfolios": "project",
    "types": "type",
    "priorities": "priority",
    "categories": "category",
    "budgets": "budget",
    "sprints": "sprint",
    "backlog_buckets": "backlogBucket",
    "statuses": "status",
    "roles": "assignedToRole",
    "custom_options": "customField5",
    "project_phase_definitions": "projectPhaseDefinition",
}

TUPLES = [(collection, owner) for collection, owners in EXPECTED_OWNERS.items() for owner in owners]
