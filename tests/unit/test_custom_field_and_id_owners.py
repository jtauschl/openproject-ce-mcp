"""The owners of a custom field selector and of the ids a stored filter holds.

A sort or a group by a custom field orders by columns of other records that depend on the field's format (a user field
by the mail of the user), and a custom field filter on a user field selects through group membership; a stored filter
selects by the ids it holds, which the work package row does not show. The expectations are literal tables here, not
read from the policy: a removed or changed row fails a test instead of removing its own case.

Stated boundary: the owner sets were read in the server sources of 16.0 to 17.9 (the Step 0 tables of the plan); no
format is looked up, so a sort or typed filter of any custom field is closed by the union of the owners of the formats.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest
from _client_test_helpers import make_settings
from test_read_results_hide_values_everywhere import _entity_fields

from openproject_ce_mcp.app.errors import InvalidInputError
from openproject_ce_mcp.app.policies import project_query_policy, work_package_query_policy
from openproject_ce_mcp.app.policies.stored_query_policy import (
    COLLECTION_ID_OWNERS,
    COLLECTIONS_WITHOUT_ID_OWNER,
    ENTITIES_WITHOUT_ID_COLLECTION,
    ensure_stored_query_allowed,
    filter_value_refusal,
)
from openproject_ce_mcp.app.services._custom_field_filters import append_custom_field_filters
from openproject_ce_mcp.app.services._payload_masking import without_hidden_filter_values
from openproject_ce_mcp.app.stored_query import LinkValue, StoredFilter, StoredQuery, StoredSort, UnidentifiedValue
from openproject_ce_mcp.config import HIDE_FIELD_ENV_BY_ENTITY

UNRELATED = ("work_package", "zzz_unrelated")


def _hiding(*pairs: tuple[str, str]):
    hidden: dict[str, tuple[str, ...]] = {}
    for entity, field in pairs:
        hidden[entity] = (*hidden.get(entity, ()), field)
    return dataclasses.replace(make_settings(), hidden_fields=hidden)


def _definition(
    *, filters: tuple[StoredFilter, ...] = (), sort_by: tuple[StoredSort, ...] = (), group_by: str | None = None
) -> StoredQuery:
    return StoredQuery(
        filters=filters, sort_by=sort_by, group_by=group_by, include_subprojects=False, project_href=None
    )


def _refusal(entity: str, field: str, subject: str) -> str:
    return (
        f"OpenProject {entity.replace('_', ' ')} field '{field}' is hidden by {HIDE_FIELD_ENV_BY_ENTITY[entity]} "
        f"and cannot be used by the saved query ({subject})."
    )


def _link(collection: str, ident: str = "7") -> LinkValue:
    return LinkValue(f"/api/v3/{collection}/{ident}")


# --- the sort and the group by a custom field ------------------------------------------------------------------------

CUSTOM_FIELD_ORDER_OWNERS = (("user", "email"), ("principal", "email"))


@pytest.mark.parametrize("owner", CUSTOM_FIELD_ORDER_OWNERS, ids=lambda owner: ".".join(owner))
@pytest.mark.parametrize("use", ["sort", "group"])
def test_a_stored_sort_and_group_by_a_custom_field_are_closed_by_each_owner_of_the_user_order(
    owner: tuple[str, str], use: str
) -> None:
    definition = (
        _definition(sort_by=(StoredSort("customField5", "asc"),))
        if use == "sort"
        else _definition(group_by="customField5")
    )

    with pytest.raises(InvalidInputError) as refusal:
        ensure_stored_query_allowed(definition, settings=_hiding(owner))

    assert str(refusal.value) == _refusal(*owner, f"{use} 'customField5'")


def test_a_stored_sort_by_a_custom_field_is_not_closed_by_the_owner_of_the_group_expansion() -> None:
    ensure_stored_query_allowed(
        _definition(sort_by=(StoredSort("customField5", "asc"),), group_by="customField5"),
        settings=_hiding(("group", "members")),
    )


@pytest.mark.parametrize("owner", CUSTOM_FIELD_ORDER_OWNERS, ids=lambda owner: ".".join(owner))
def test_a_typed_sort_and_group_by_a_custom_field_are_closed_by_each_owner_of_the_user_order(
    owner: tuple[str, str],
) -> None:
    settings = _hiding(owner)
    entity, field = owner
    expected = f"OpenProject {entity} field '{field}' is hidden by {HIDE_FIELD_ENV_BY_ENTITY[entity]}"

    for call in (
        lambda: work_package_query_policy.ensure_query_allowed(
            settings=settings, filters=[], sort_fields=["cf_5"], group_by=None
        ),
        lambda: work_package_query_policy.ensure_query_allowed(
            settings=settings, filters=[], sort_fields=[], group_by="cf_5"
        ),
        lambda: project_query_policy.ensure_query_allowed(settings=settings, filters=[], sort_fields=["cf_5"]),
    ):
        with pytest.raises(InvalidInputError, match=expected):
            call()


def test_a_typed_sort_by_a_custom_field_is_not_closed_by_the_owner_of_the_group_expansion() -> None:
    settings = _hiding(("group", "members"))

    work_package_query_policy.ensure_query_allowed(settings=settings, filters=[], sort_fields=["cf_5"], group_by="cf_5")
    project_query_policy.ensure_query_allowed(settings=settings, filters=[], sort_fields=["cf_5"])


def test_nothing_is_closed_while_the_owners_of_the_custom_field_order_are_not_hidden() -> None:
    settings = _hiding(UNRELATED)

    ensure_stored_query_allowed(
        _definition(sort_by=(StoredSort("customField5", "asc"),), group_by="customField5"), settings=settings
    )
    work_package_query_policy.ensure_query_allowed(settings=settings, filters=[], sort_fields=["cf_5"], group_by="cf_5")


# --- the typed filter by a custom field ------------------------------------------------------------------------------


def test_a_typed_custom_field_filter_is_closed_by_the_group_expansion_whatever_the_format() -> None:
    spec = {"cf_5": {"operator": "=", "values": ["1"]}}

    with pytest.raises(InvalidInputError, match="group field 'members' is hidden"):
        append_custom_field_filters([], spec, settings=_hiding(("group", "members")))


def test_a_typed_custom_field_filter_is_not_closed_by_the_owners_of_the_order() -> None:
    filters: list[dict[str, Any]] = []

    append_custom_field_filters(
        filters,
        {"cf_5": {"operator": "=", "values": ["1"]}},
        settings=_hiding(("user", "email"), ("principal", "email")),
    )

    assert filters == [{"cf_5": {"operator": "=", "values": ["1"]}}]


# --- the group expansion of a stored custom field filter, by its values ------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [_link("users"), _link("groups"), _link("users", "me")],
    ids=["a user", "a group", "me"],
)
def test_a_stored_custom_field_filter_holding_a_user_group_or_me_is_closed_by_the_group_expansion(
    value: LinkValue,
) -> None:
    definition = _definition(filters=(StoredFilter("customField5", "=", (value,)),))

    with pytest.raises(InvalidInputError) as refusal:
        ensure_stored_query_allowed(definition, settings=_hiding(("group", "members")))

    assert str(refusal.value) == _refusal("group", "members", "filter 'customField5'")


@pytest.mark.parametrize(
    "values",
    [(_link("custom_options"),), (_link("versions"),), ("5",), ()],
    ids=["a list option", "a version", "a scalar", "no value"],
)
def test_a_stored_custom_field_filter_of_another_value_kind_is_not_closed_by_the_group_expansion(
    values: tuple[Any, ...],
) -> None:
    ensure_stored_query_allowed(
        _definition(filters=(StoredFilter("customField5", "=", values),)), settings=_hiding(("group", "members"))
    )


def test_a_group_value_of_a_filter_that_does_no_expansion_is_not_closed_by_the_group_expansion() -> None:
    ensure_stored_query_allowed(
        _definition(filters=(StoredFilter("assignee", "=", (_link("groups"),)),)),
        settings=_hiding(("group", "members")),
    )


# --- the ids a stored filter holds ---------------------------------------------------------------------------------------

COLLECTION_OWNERS = {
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
COLLECTION_CASES = [(collection, owner) for collection, owners in COLLECTION_OWNERS.items() for owner in owners]


@pytest.mark.parametrize(("collection", "owner"), COLLECTION_CASES, ids=lambda case: str(case))
@pytest.mark.parametrize("key", ["assignee", "customField5", "sharedWithUser"])
def test_a_stored_filter_is_closed_by_the_id_of_each_entity_a_value_names(
    collection: str, owner: tuple[str, str], key: str
) -> None:
    definition = _definition(filters=(StoredFilter(key, "=", (_link(collection),)),))

    with pytest.raises(InvalidInputError) as refusal:
        ensure_stored_query_allowed(definition, settings=_hiding(owner))

    assert str(refusal.value) == _refusal(*owner, f"filter '{key}'")


@pytest.mark.parametrize("collection", ["users", "versions", "work_packages"])
def test_a_stored_filter_is_not_closed_by_the_id_of_an_entity_none_of_its_values_names(collection: str) -> None:
    other = next(owner for name, owners in COLLECTION_OWNERS.items() if name != collection for owner in owners[:1])
    assert other not in COLLECTION_OWNERS[collection]

    ensure_stored_query_allowed(
        _definition(filters=(StoredFilter("assignee", "=", (_link(collection),)),)), settings=_hiding(other)
    )


@pytest.mark.parametrize(
    "value",
    [
        _link("users", "me"),
        LinkValue("/api/v3/work_packages/{id}"),
        _link("custom_field_items"),
        _link("budgets"),
        _link("backlogs_types", "story"),
        "5",
    ],
    ids=["me", "a templated id", "a hierarchy item", "a budget", "a backlog type", "a scalar"],
)
def test_a_value_that_is_no_id_of_a_hideable_entity_is_not_refused(value: Any) -> None:
    every_id = tuple(owner for owners in COLLECTION_OWNERS.values() for owner in owners)

    ensure_stored_query_allowed(
        _definition(filters=(StoredFilter("assignee", "=", (value,)),)), settings=_hiding(*every_id)
    )


@pytest.mark.parametrize("key", ["storage", "linkableToStorage"])
def test_the_scalar_ids_of_the_storage_filters_are_closed_by_the_id_of_the_storage(key: str) -> None:
    with pytest.raises(InvalidInputError) as refusal:
        ensure_stored_query_allowed(
            _definition(filters=(StoredFilter(key, "=", ("12",)),)), settings=_hiding(("storage", "id"))
        )

    assert str(refusal.value) == _refusal("storage", "id", f"filter '{key}'")


def test_a_scalar_of_another_filter_names_no_storage() -> None:
    ensure_stored_query_allowed(
        _definition(filters=(StoredFilter("subject", "~", ("12",)),)), settings=_hiding(("storage", "id"))
    )


@pytest.mark.parametrize(
    "value",
    [_link("frobs", "1"), UnidentifiedValue("Deleted user"), LinkValue("/api/v3/users/7?x=1")],
    ids=["an unknown collection", "a record without an href", "a longer href"],
)
def test_a_value_nothing_is_known_about_is_refused_only_while_a_setting_is_active(value: Any) -> None:
    definition = _definition(filters=(StoredFilter("assignee", "=", (value,)),))

    ensure_stored_query_allowed(definition, settings=make_settings())
    with pytest.raises(InvalidInputError, match="does not know"):
        ensure_stored_query_allowed(definition, settings=_hiding(UNRELATED))


def test_the_value_rule_refuses_an_unknown_value_only_while_a_setting_is_active() -> None:
    nothing_hidden = make_settings()

    assert filter_value_refusal("assignee", (UnidentifiedValue("Deleted user"),), settings=nothing_hidden) is None
    assert filter_value_refusal("assignee", None, settings=nothing_hidden) is None
    assert filter_value_refusal("assignee", None, settings=_hiding(UNRELATED)) is not None


@pytest.mark.parametrize(
    ("href", "owner"),
    [("/api/v3/statuses/me", ("status", "id")), ("/api/v3/users/{id}", ("user", "id"))],
    ids=["me outside users", "a template outside work packages"],
)
def test_the_nameless_values_belong_to_their_own_collection(href: str, owner: tuple[str, str]) -> None:
    definition = _definition(filters=(StoredFilter("assignee", "=", (LinkValue(href),)),))

    ensure_stored_query_allowed(definition, settings=make_settings())
    with pytest.raises(InvalidInputError, match=f"{owner[0]} field 'id' is hidden"):
        ensure_stored_query_allowed(definition, settings=_hiding(owner))


def test_a_placeholder_user_value_is_closed_by_its_id_but_not_by_the_group_expansion() -> None:
    definition = _definition(filters=(StoredFilter("customField5", "=", (_link("placeholder_users"),)),))

    ensure_stored_query_allowed(definition, settings=_hiding(("group", "members")))
    with pytest.raises(InvalidInputError, match="principal field 'id' is hidden"):
        ensure_stored_query_allowed(definition, settings=_hiding(("principal", "id")))


def test_every_hide_entity_with_an_id_is_owned_by_a_collection_or_says_why_not() -> None:
    """The universe is the hide entities whose result carries an `id`, not the tables: a new entity needs a
    decision."""
    with_id = {entity for entity in HIDE_FIELD_ENV_BY_ENTITY if "id" in _entity_fields(entity)}
    owned = {entity for owners in COLLECTION_ID_OWNERS.values() for entity, field in owners if field == "id"}
    without = set(ENTITIES_WITHOUT_ID_COLLECTION)

    assert sorted(with_id - owned - without) == [], "an entity with an id that no collection owns and no reason covers"
    assert sorted((owned | without) - with_id) == [], "a table entry of an entity that has no id field"
    assert sorted(owned & without) == [], "an entity that is both owned and excused"
    assert all(reason.strip() for reason in ENTITIES_WITHOUT_ID_COLLECTION.values())


def test_a_collection_without_an_id_owner_names_no_hide_entity() -> None:
    for collection, reason in COLLECTIONS_WITHOUT_ID_OWNER.items():
        assert reason.strip(), collection
        assert collection not in COLLECTION_ID_OWNERS, collection
        assert collection.removesuffix("s") not in HIDE_FIELD_ENV_BY_ENTITY, collection


def test_every_id_the_sort_tables_name_for_another_entity_owns_a_collection_of_stored_values() -> None:
    from openproject_ce_mcp.work_package_columns import OTHER_ENTITY_OWNERS_OF_COLUMN

    sort_ids = {owner for owners in OTHER_ENTITY_OWNERS_OF_COLUMN.values() for owner in owners if owner[1] == "id"}
    stored_ids = {owner for owners in COLLECTION_ID_OWNERS.values() for owner in owners}

    assert sort_ids == {("version", "id"), ("user", "id"), ("principal", "id"), ("group", "id")}
    assert sort_ids <= stored_ids


def test_a_value_is_judged_under_an_operator_that_needs_no_owner() -> None:
    definition = _definition(filters=(StoredFilter("subprojectId", "!*", (_link("projects"),)),))

    with pytest.raises(InvalidInputError, match="project field 'id' is hidden"):
        ensure_stored_query_allowed(definition, settings=_hiding(("project", "id")))
    ensure_stored_query_allowed(definition, settings=_hiding(UNRELATED))


def test_a_filter_without_values_is_not_refused_by_the_value_rule() -> None:
    ensure_stored_query_allowed(
        _definition(filters=(StoredFilter("assignee", "!*"),)), settings=_hiding(("user", "id"), ("principal", "id"))
    )


def test_nothing_is_refused_while_the_ids_are_not_hidden() -> None:
    ensure_stored_query_allowed(
        _definition(filters=(StoredFilter("assignee", "=", (_link("users"), _link("groups"))),)),
        settings=_hiding(UNRELATED),
    )


# --- the echo of a board write ----------------------------------------------------------------------------------------


def _echo(key: str, *values: Any) -> dict[str, Any]:
    links = [value if isinstance(value, dict) else {"href": f"/api/v3/{value}"} for value in values if value != 5]
    scalars = [value for value in values if value == 5]
    item: dict[str, Any] = {
        "_links": {
            "filter": {"href": f"/api/v3/queries/filters/{key}"},
            "operator": {"href": "/api/v3/queries/operators/%3D"},
            "values": links,
        },
        "values": scalars,
    }
    return {"name": "Board", "filters": [item]}


def _shown_values(payload: dict[str, Any]) -> tuple[Any, Any]:
    item = payload["filters"][0]
    return item["_links"].get("values"), item.get("values")


def test_the_echo_withholds_the_values_of_a_filter_that_holds_the_id_of_a_hidden_entity() -> None:
    settings = _hiding(("user", "id"))

    shown = without_hidden_filter_values(_echo("assignee", "users/7"), settings=settings)

    assert _shown_values(shown) == (None, None)
    assert shown["filters"][0]["_links"]["filter"] == {"href": "/api/v3/queries/filters/assignee"}


def test_the_echo_keeps_the_values_of_a_filter_whose_ids_are_not_hidden() -> None:
    settings = _hiding(("version", "id"))
    payload = _echo("assignee", "users/7")

    assert without_hidden_filter_values(payload, settings=settings) == payload


def test_the_echo_withholds_the_whole_filter_when_only_one_of_its_values_names_a_hidden_entity() -> None:
    shown = without_hidden_filter_values(
        _echo("assigneeOrGroup", "users/7", "groups/8"), settings=_hiding(("group", "id"))
    )

    assert _shown_values(shown) == (None, None)


def test_the_echo_withholds_the_scalar_storage_ids_of_a_storage_filter() -> None:
    payload = _echo("storage", 5)
    payload["filters"][0]["values"] = ["12"]
    payload["filters"][0]["_links"]["values"] = []

    shown = without_hidden_filter_values(payload, settings=_hiding(("storage", "id")))

    assert _shown_values(shown) == (None, None)


@pytest.mark.parametrize("value", ["users/7", "groups/8", "users/me"], ids=["a user", "a group", "me"])
def test_the_echo_withholds_the_values_of_a_user_custom_field_filter_while_the_group_expansion_is_hidden(
    value: str,
) -> None:
    shown = without_hidden_filter_values(_echo("customField5", value), settings=_hiding(("group", "members")))

    assert _shown_values(shown) == (None, None)


def test_the_echo_keeps_the_values_of_a_list_custom_field_filter_while_the_group_expansion_is_hidden() -> None:
    payload = _echo("customField5", "custom_options/9")

    assert without_hidden_filter_values(payload, settings=_hiding(("group", "members"))) == payload


def test_the_echo_withholds_a_value_without_an_href_only_while_a_setting_is_active() -> None:
    payload = _echo("assignee", {"href": None})

    assert without_hidden_filter_values(payload, settings=make_settings()) == payload
    assert _shown_values(without_hidden_filter_values(payload, settings=_hiding(UNRELATED))) == (None, None)
