"""The hand-written expectation of what the server does with stored filter values, against the generated oracle and the
reduction table of the stored query policy.

`_reduction_expectations.py` is written from the pinned OpenProject sources by hand. The snapshot generator derives the
same facts by rule (`tools/api-check/query_filter_keys.py`), and the policy tables
(`COLLECTION_REDUCTION_OWNERS`, `COLLECTIONS_WITHOUT_REDUCTION_OWNER`) state which hide fields judge a collection. The
three have different authors, so a substituted collection, a missing key or a read no table covers shows here.
"""

from __future__ import annotations

import json
from pathlib import Path

from _entity_fields import entity_fields
from _reduction_expectations import EXPECTED, ID_OWNER_WITHOUT_REDUCTION_OWNER, Expected

from openproject_ce_mcp.app.policies.stored_filter_names import REPRESENTATION, VALUE_COLLECTIONS
from openproject_ce_mcp.app.policies.stored_query_policy import (
    COLLECTION_ID_OWNERS,
    COLLECTION_REDUCTION_OWNERS,
    COLLECTIONS_WITHOUT_ID_OWNER,
    COLLECTIONS_WITHOUT_REDUCTION_OWNER,
)

SNAPSHOT = json.loads(
    (Path(__file__).resolve().parents[2] / "tools" / "api-check" / "query_filter_keys.json").read_text()
)
CUSTOM_FIELD_KEY = "customField<N>"


def _snapshot_subjects() -> set[str]:
    return (set(SNAPSHOT["filters"]) - {CUSTOM_FIELD_KEY}) | {
        f"{CUSTOM_FIELD_KEY}:{name}" for name in SNAPSHOT["custom_field_formats"]
    }


LINKED = {key: expected for key, expected in EXPECTED.items() if expected.representation == "linked"}


def _universe() -> set[str]:
    return set().union(*VALUE_COLLECTIONS.values())


def _read_pairs(expected: Expected) -> set[tuple[str, str]]:
    return set(expected.reads)


# --- the expectation is complete and consistent --------------------------------------------------------------------------


def test_the_expectation_has_exactly_the_keys_and_formats_of_the_snapshot() -> None:
    assert sorted(set(EXPECTED) ^ _snapshot_subjects()) == []
    assert sorted(set(EXPECTED) ^ set(REPRESENTATION)) == []


def test_the_representation_of_each_key_is_the_generated_one() -> None:
    assert {key: expected.representation for key, expected in EXPECTED.items()} == REPRESENTATION


def test_the_collections_of_each_linked_key_are_the_generated_ones() -> None:
    assert {key: expected.collections for key, expected in LINKED.items()} == VALUE_COLLECTIONS


def test_a_collection_substituted_between_two_exempt_collections_is_not_the_expectation() -> None:
    """`custom_options` and `custom_field_items` are both exempt from reduction owners: only the expectation tells a
    list custom field from a hierarchy one."""
    assert VALUE_COLLECTIONS["customField<N>:list"] == {"custom_options"}
    assert VALUE_COLLECTIONS["customField<N>:hierarchy"] == {"custom_field_items"}
    assert VALUE_COLLECTIONS["customField<N>:weighted_item_list"] == {"custom_field_items"}


def test_only_linked_keys_have_collections_and_each_names_the_source_of_its_association() -> None:
    for key, expected in EXPECTED.items():
        assert bool(expected.collections) == (expected.representation == "linked"), key
        assert bool(expected.association) == (expected.representation == "linked"), key


def test_every_key_has_reads_or_a_reason_never_both() -> None:
    for key, expected in EXPECTED.items():
        assert bool(expected.reads) != bool(expected.reason), key
        assert expected.reads or expected.reason.strip(), key


def test_every_pair_of_the_expectation_is_a_field_of_a_hide_entity() -> None:
    unknown = sorted(
        {
            (entity, name)
            for expected in EXPECTED.values()
            for entity, name in (*expected.reads, *expected.availability)
            if name not in entity_fields(entity)
        }
    )

    assert unknown == []


# --- the expectation against the reduction table of the policy -----------------------------------------------------------


def _uncovered() -> dict[tuple[str, str], list[str]]:
    """(collection, read) -> the keys that read it where the owners of the collection do not list it."""
    found: dict[tuple[str, str], list[str]] = {}
    for key, expected in LINKED.items():
        for collection in expected.collections:
            owners = set(COLLECTION_REDUCTION_OWNERS.get(collection, ()))
            for pair in _read_pairs(expected) - owners:
                found.setdefault((collection, pair), []).append(key)
    return {row: sorted(keys) for row, keys in sorted(found.items())}


def test_every_read_of_a_key_is_an_owner_of_each_collection_the_key_points_into() -> None:
    uncovered = _uncovered()

    assert uncovered == {}, "owner rows the table lacks (collection, (entity, field)) -> keys that read it"


def _unjustified() -> list[tuple[str, tuple[str, str]]]:
    justified = {
        (collection, pair)
        for expected in LINKED.values()
        for collection in expected.collections
        for pair in expected.reads
    }
    return sorted(
        (collection, pair)
        for collection, owners in COLLECTION_REDUCTION_OWNERS.items()
        for pair in owners
        if (collection, pair) not in justified
    )


def test_every_owner_row_is_read_by_a_key_of_its_collection() -> None:
    assert _unjustified() == [], "owner rows no key of the collection reads"


def test_the_owner_table_names_only_pairs_of_the_hide_vocabulary() -> None:
    unknown = sorted(
        {
            (entity, name)
            for owners in COLLECTION_REDUCTION_OWNERS.values()
            for entity, name in owners
            if name not in entity_fields(entity)
        }
    )

    assert unknown == []


# --- the collection partition --------------------------------------------------------------------------------------------


def test_the_generated_collections_are_exactly_the_owned_and_the_exempt_collections() -> None:
    owned, exempt = set(COLLECTION_REDUCTION_OWNERS), set(COLLECTIONS_WITHOUT_REDUCTION_OWNER)

    assert owned & exempt == set()
    assert _universe() == owned | exempt


def test_an_owned_collection_has_owners_and_an_exempt_one_has_a_reason() -> None:
    assert all(owners for owners in COLLECTION_REDUCTION_OWNERS.values())
    assert all(reason.strip() for reason in COLLECTIONS_WITHOUT_REDUCTION_OWNER.values())


def test_every_exempt_collection_is_read_by_no_hideable_field_in_the_expectation() -> None:
    reading = sorted(
        (collection, key)
        for key, expected in LINKED.items()
        for collection in expected.collections
        if collection in COLLECTIONS_WITHOUT_REDUCTION_OWNER and expected.reads
    )

    assert reading == []


def test_every_owned_collection_has_a_key_that_reads() -> None:
    silent = sorted(
        collection
        for collection in COLLECTION_REDUCTION_OWNERS
        if not any(collection in expected.collections and expected.reads for expected in LINKED.values())
    )

    assert silent == []


def test_the_generated_collections_are_exactly_the_id_owned_and_the_id_exempt_collections() -> None:
    owned, exempt = set(COLLECTION_ID_OWNERS), set(COLLECTIONS_WITHOUT_ID_OWNER)

    assert owned & exempt == set()
    assert _universe() == owned | exempt


def test_the_two_partitions_differ_only_where_the_expectation_says_why() -> None:
    reduction_exempt = set(COLLECTIONS_WITHOUT_REDUCTION_OWNER)
    id_exempt = set(COLLECTIONS_WITHOUT_ID_OWNER)

    assert reduction_exempt - id_exempt == set(ID_OWNER_WITHOUT_REDUCTION_OWNER)
    assert id_exempt - reduction_exempt == set()
    assert all(reason.strip() for reason in ID_OWNER_WITHOUT_REDUCTION_OWNER.values())
