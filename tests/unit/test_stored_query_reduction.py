"""A stored filter value that survived a server-side reduction is judged by the fields that reduction read.

The server renders the values of an object filter through the filter class (often a scope such as the active
priorities or the versions visible to the caller) and drops the values of a filter that are not valid for the caller. A
value that is shown therefore tells the caller the outcome of reads on fields an operator can hide. The expectations are
literal tables here, not read from the policy: a removed or changed row fails a test instead of removing its own case.

Stated boundary: a value the server removed is not in the definition and is not judged; the owner sets were read in
the server sources of 16.0 to 17.9 and are the union over every filter class that holds values of a collection.
"""

from __future__ import annotations

import dataclasses

import pytest
from _client_test_helpers import make_settings
from _entity_fields import entity_fields
from _reduction_cases import EXEMPT, EXPECTED_OWNERS, KEY_OF, TUPLES

from openproject_ce_mcp.app.errors import InvalidInputError
from openproject_ce_mcp.app.policies.stored_query_policy import (
    COLLECTION_ID_OWNERS,
    COLLECTION_REDUCTION_OWNERS,
    COLLECTIONS_WITHOUT_ID_OWNER,
    COLLECTIONS_WITHOUT_REDUCTION_OWNER,
    ensure_stored_query_allowed,
    filter_reduction_refusal,
    filter_value_refusal,
    rendered_filter_refusal,
)
from openproject_ce_mcp.app.services._payload_masking import without_hidden_filter_values
from openproject_ce_mcp.app.stored_query import LinkValue, StoredFilter, StoredQuery, UnidentifiedValue
from openproject_ce_mcp.config import HIDE_FIELD_ENV_BY_ENTITY

UNRELATED = ("work_package", "zzz_unrelated")


def _hiding(*pairs: tuple[str, str]):
    hidden: dict[str, tuple[str, ...]] = {}
    for entity, field in pairs:
        hidden[entity] = (*hidden.get(entity, ()), field)
    return dataclasses.replace(make_settings(), hidden_fields=hidden)


def _link(collection: str, ident: str = "7") -> LinkValue:
    return LinkValue(f"/api/v3/{collection}/{ident}")


def _definition(key: str, *values: object) -> StoredQuery:
    return StoredQuery(
        filters=(StoredFilter(key, "=", tuple(values)),),  # type: ignore[arg-type]
        sort_by=(),
        group_by=None,
        include_subprojects=False,
        project_href=None,
    )


def _match(entity: str, field: str) -> str:
    return f"{entity.replace('_', ' ')} field '{field}' is hidden by {HIDE_FIELD_ENV_BY_ENTITY[entity]}"


# --- the table --------------------------------------------------------------------------------------------------------


def test_the_reduction_table_is_the_one_written_here() -> None:
    assert COLLECTION_REDUCTION_OWNERS == EXPECTED_OWNERS
    assert tuple(COLLECTIONS_WITHOUT_REDUCTION_OWNER) == EXEMPT


def test_every_collection_a_stored_value_may_name_is_judged_for_the_reduction_or_says_why_not() -> None:
    classified_for_ids = set(COLLECTION_ID_OWNERS) | set(COLLECTIONS_WITHOUT_ID_OWNER)

    assert set(COLLECTION_REDUCTION_OWNERS) | set(COLLECTIONS_WITHOUT_REDUCTION_OWNER) == classified_for_ids
    assert not set(COLLECTION_REDUCTION_OWNERS) & set(COLLECTIONS_WITHOUT_REDUCTION_OWNER)
    assert all(owners for owners in COLLECTION_REDUCTION_OWNERS.values())
    assert all(reason.strip() for reason in COLLECTIONS_WITHOUT_REDUCTION_OWNER.values())


@pytest.mark.parametrize(
    ("collection", "owner"), TUPLES, ids=lambda item: "/".join(item) if isinstance(item, tuple) else item
)
def test_every_owner_names_a_field_a_hide_setting_can_hide(collection: str, owner: tuple[str, str]) -> None:
    entity, field = owner

    assert entity in HIDE_FIELD_ENV_BY_ENTITY
    assert field in entity_fields(entity)


# --- the refusal of each owner ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("collection", "owner"), TUPLES, ids=lambda item: "/".join(item) if isinstance(item, tuple) else item
)
def test_a_value_is_refused_by_each_hidden_owner_of_its_collection(collection: str, owner: tuple[str, str]) -> None:
    definition = _definition(KEY_OF[collection], _link(collection))

    ensure_stored_query_allowed(definition, settings=make_settings())
    ensure_stored_query_allowed(definition, settings=_hiding(UNRELATED))
    with pytest.raises(InvalidInputError, match=_match(*owner)):
        ensure_stored_query_allowed(definition, settings=_hiding(owner))


@pytest.mark.parametrize("collection", sorted(EXPECTED_OWNERS))
def test_the_id_rule_alone_does_not_know_the_reads_so_the_two_rules_stay_separate(collection: str) -> None:
    owner = next(owner for owner in EXPECTED_OWNERS[collection] if owner not in COLLECTION_ID_OWNERS[collection])
    values = (_link(collection),)
    settings = _hiding(owner)

    assert filter_value_refusal(KEY_OF[collection], values, settings=settings) is None
    assert filter_reduction_refusal(KEY_OF[collection], values, settings=settings) is not None
    assert rendered_filter_refusal(KEY_OF[collection], values, settings=settings) is not None


@pytest.mark.parametrize("collection", sorted(EXPECTED_OWNERS))
def test_the_id_owner_of_a_collection_still_refuses_through_the_id_rule(collection: str) -> None:
    owner = COLLECTION_ID_OWNERS[collection][0]
    values = (_link(collection),)
    settings = _hiding(owner)

    assert filter_value_refusal(KEY_OF[collection], values, settings=settings) is not None
    assert rendered_filter_refusal(KEY_OF[collection], values, settings=settings) is not None


def test_a_mixed_filter_is_refused_by_its_second_value() -> None:
    definition = _definition("assignee", _link("users", "5"), _link("priorities"))

    with pytest.raises(InvalidInputError, match=_match("priority", "is_active")):
        ensure_stored_query_allowed(definition, settings=_hiding(("priority", "is_active")))


# --- what is not refused ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("collection", EXEMPT[:5])
def test_a_collection_without_a_read_is_not_refused_by_any_owner_of_another_collection(collection: str) -> None:
    every_owner = tuple({owner for owners in EXPECTED_OWNERS.values() for owner in owners})
    definition = _definition(KEY_OF.get(collection, "status"), _link(collection))
    assert (
        filter_reduction_refusal(
            KEY_OF.get(collection, "status"), definition.filters[0].values, settings=_hiding(*every_owner)
        )
        is None
    )


@pytest.mark.parametrize(
    ("key", "value"),
    [("assignee", _link("users", "me")), ("parent", _link("work_packages", "{id}"))],
    ids=["me", "a work package template"],
)
def test_a_nameless_value_is_decided_by_no_read(key: str, value: LinkValue) -> None:
    every_owner = tuple({owner for owners in EXPECTED_OWNERS.values() for owner in owners})

    assert filter_reduction_refusal(key, (value,), settings=_hiding(*every_owner)) is None


@pytest.mark.parametrize(
    "values", [None, ("2024-01-01",), (UnidentifiedValue("Deleted user"),)], ids=["unreadable", "scalar", "no href"]
)
def test_a_value_that_names_no_record_is_left_to_the_id_rule(values: tuple | None) -> None:
    every_owner = tuple({owner for owners in EXPECTED_OWNERS.values() for owner in owners})

    assert filter_reduction_refusal("assignee", values, settings=_hiding(*every_owner)) is None


def test_nothing_is_refused_while_nothing_is_hidden() -> None:
    for collection in EXPECTED_OWNERS:
        assert rendered_filter_refusal(KEY_OF[collection], (_link(collection),), settings=make_settings()) is None


# --- the echo of a board's filters ------------------------------------------------------------------------------------


def _echo(*, key: str, collection: str) -> dict:
    return {
        "filters": [
            {
                "_links": {
                    "filter": {"href": f"/api/v3/queries/filters/{key}"},
                    "values": [{"href": f"/api/v3/{collection}/7", "title": "T"}],
                }
            }
        ]
    }


@pytest.mark.parametrize(
    ("collection", "owner"), TUPLES, ids=lambda item: "/".join(item) if isinstance(item, tuple) else item
)
def test_the_board_echo_leaves_out_the_values_a_hidden_reduction_owner_decided(
    collection: str, owner: tuple[str, str]
) -> None:
    payload = _echo(key=KEY_OF[collection], collection=collection)

    assert without_hidden_filter_values(payload, settings=_hiding(UNRELATED)) == payload
    masked = without_hidden_filter_values(payload, settings=_hiding(owner))
    assert "values" not in masked["filters"][0]["_links"]


# --- a value that names no record does not end the judgement of the values after it -----------------------------------


@pytest.mark.parametrize(
    "skipped",
    [_link("users", "me"), "2024-01-01", UnidentifiedValue("Deleted user"), LinkValue("/api/v3/zzz/1")],
    ids=["me", "scalar", "no href", "unknown collection"],
)
def test_a_value_that_names_no_record_does_not_hide_a_later_value_from_the_reduction_rule(skipped: object) -> None:
    owner = ("user", "locked")

    refusal = filter_reduction_refusal("assignee", (skipped, _link("users", "5")), settings=_hiding(owner))  # type: ignore[arg-type]

    assert refusal is not None
    assert "user field 'locked'" in str(refusal)


def test_a_work_package_template_does_not_hide_a_later_work_package_from_the_reduction_rule() -> None:
    values = (_link("work_packages", "{id}"), _link("work_packages", "12"))

    refusal = filter_reduction_refusal("parent", values, settings=_hiding(("work_package", "project")))

    assert refusal is not None
    assert "work package field 'project'" in str(refusal)
