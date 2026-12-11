"""The tables of the write declaration are consistent with the models, the old guard sites and the other tables.

`GUARD_CENSUS` (`_write_key_guard_census.py`) is the record of the guard sites the declaration replaced, written from
the census of release/0.4.6 `27fc2cb7` and not read from the code under test: the sites disappear when a service is
migrated, so this file is the only place that still knows which name each of them checked."""

from __future__ import annotations

import dataclasses
import re

import pytest
from _write_key_guard_census import GUARD_CENSUS, NEW_REFUSALS

from openproject_ce_mcp import models
from openproject_ce_mcp.app.policies.error_fields import ERROR_ATTRIBUTES, ERROR_KEYS
from openproject_ce_mcp.app.policies.payload_fields import COUPLED_FIELDS, PAYLOAD_KEYS
from openproject_ce_mcp.app.policies.write_key_types import GUARDED_SOURCES, owner_pair
from openproject_ce_mcp.app.policies.write_keys import WRITE_ALIASES, WRITE_KEYS
from openproject_ce_mcp.config import HIDE_FIELD_ENV_BY_ENTITY

# Entities whose results carry no model of their own under the entity's name: the models that hold the owners.
_MODEL_NAMES: dict[str, tuple[str, ...]] = {
    "activity": ("ActivitySummary",),
    "notification": ("NotificationSummary",),
}

# The file each census row belongs to writes these entities beyond the one of its error decorator.
_FILE_ENTITY: dict[str, str] = {
    "time_entry_service": "time_entry",
    "work_package_service": "work_package",
    "recurring_meeting_service": "recurring_meeting",
}


# The wire keys both `PAYLOAD_KEYS` (the echo) and `WRITE_KEYS` (the write) model, per entity as (payload key, write key):
# their owner sets must be equal. A key in one table only (`createdAt`, `id`) needs no tie.
TIE_PAIRS: dict[str, tuple[tuple[str, str], ...]] = {
    "user": (
        ("login", "login"),
        ("admin", "admin"),
        ("firstName", "firstName"),
        ("lastName", "lastName"),
        ("email", "email"),
        ("status", "status"),
        ("language", "language"),
    ),
    "project": (
        ("name", "name"),
        ("identifier", "identifier"),
        ("description", "description"),
        ("public", "public"),
        ("active", "active"),
        ("statusExplanation", "statusExplanation"),
        ("_links.parent", "_links.parent"),
        ("_links.status", "_links.status"),
    ),
    "version": (
        ("name", "name"),
        ("description", "description"),
        ("startDate", "startDate"),
        ("endDate", "endDate"),
        ("status", "status"),
        ("sharing", "sharing"),
        ("_links.definingProject", "_links.definingProject"),
    ),
    "membership": (
        ("_links.project", "_links.project"),
        ("_links.principal", "_links.principal"),
        ("_links.roles", "_links.roles"),
    ),
    "board": (
        ("name", "name"),
        ("public", "public"),
        ("starred", "starred"),
        ("includeSubprojects", "includeSubprojects"),
        ("showHierarchies", "showHierarchies"),
        ("timelineVisible", "timelineVisible"),
        ("filters", "filters"),
        ("_links.project", "_links.project"),
        ("_links.columns", "_links.columns"),
        ("_links.sortBy", "_links.sortBy"),
        ("_links.groupBy", "_links.groupBy"),
        ("_links.highlightedAttributes", "_links.highlightedAttributes"),
    ),
    "grid": (
        ("rowCount", "rowCount"),
        ("columnCount", "columnCount"),
        ("_links.scope", "_links.scope"),
    ),
    "meeting": (
        ("title", "title"),
        ("location", "location"),
        ("duration", "duration"),
        ("state", "state"),
        ("startTime", "startTime"),
        ("notify", "notify"),
        ("sharing", "sharing"),
        ("lockVersion", "lockVersion"),
        ("_links.project", "_links.project"),
        ("_links.participants", "_links.participants"),
    ),
    "time_entry": (
        ("ongoing", "ongoing"),
        ("comment", "comment"),
        ("spentOn", "spentOn"),
        ("hours", "hours"),
        ("startTime", "startTime"),
        ("_links.project", "_links.project"),
        ("_links.workPackage", "_links.workPackage"),
        ("_links.user", "_links.user"),
        ("_links.activity", "_links.activity"),
    ),
    "relation": (
        ("type", "type"),
        ("description", "description"),
        ("_links.to", "_links.to"),
    ),
    "work_package": (
        ("subject", "subject"),
        ("description", "description"),
        ("startDate", "startDate"),
        ("dueDate", "dueDate"),
        ("estimatedTime", "estimatedTime"),
        ("remainingTime", "remainingTime"),
        ("duration", "duration"),
        ("percentageDone", "percentageDone"),
        ("lockVersion", "lockVersion"),
        ("_links.type", "_links.type"),
        ("_links.status", "_links.status"),
        ("_links.priority", "_links.priority"),
        ("_links.category", "_links.category"),
        ("_links.project", "_links.project"),
        ("_links.parent", "_links.parent"),
        ("_links.assignee", "_links.assignee"),
        ("_links.responsible", "_links.responsible"),
        ("_links.version", "_links.version"),
        ("_links.targetVersions", "_links.targetVersions"),
        ("_links.observedInVersions", "_links.observedInVersions"),
        ("_links.projectPhase", "_links.projectPhase"),
        ("_links.sprint", "_links.sprint"),
    ),
}


# A census row whose guard used one entity and whose key is declared under another: the time entry comment was guarded
# through the comment of an activity too.
_ROW_ENTITY: dict[tuple[str, str, str], str] = {("time_entry_service", "activity", "comment"): "time_entry"}


def _camel(entity: str) -> str:
    return "".join(part.capitalize() for part in entity.split("_"))


def _fields(entity: str) -> set[str]:
    names = _MODEL_NAMES.get(entity) or (
        _camel(entity),
        f"{_camel(entity)}Summary",
        f"{_camel(entity)}Detail",
    )
    fields: set[str] = set()
    for name in names:
        model = getattr(models, name, None)
        if model is not None:
            fields |= {field.name for field in dataclasses.fields(model)}
    return fields


def _partners(entity: str, name: str) -> set[str]:
    for group in COUPLED_FIELDS.get(entity, ()):
        if name in group:
            return set(group)
    return {name}


def _declared_owner_names(entity: str, key: str) -> set[tuple[str, str]]:
    return {owner_pair(entity, owner) for owner in WRITE_KEYS[entity][key].owners}


def _expanded(pairs: set[tuple[str, str]]) -> set[tuple[str, str]]:
    return {(entity, partner) for entity, name in pairs for partner in _partners(entity, name)}


@pytest.mark.parametrize("entity", sorted(WRITE_KEYS))
def test_every_declared_entity_has_a_hide_setting(entity: str) -> None:
    assert entity in HIDE_FIELD_ENV_BY_ENTITY


@pytest.mark.parametrize("entity", sorted(WRITE_KEYS))
def test_every_owner_is_a_field_of_the_models_of_its_entity(entity: str) -> None:
    unknown: list[str] = []
    for key in WRITE_KEYS[entity]:
        for owner_entity, name in _declared_owner_names(entity, key):
            if name not in _fields(owner_entity):
                unknown.append(f"{entity}.{key}: {owner_entity}.{name}")
    assert unknown == [], "owners no model field carries (a computed or misspelt name)"


def test_a_key_that_declares_no_entity_is_not_empty_by_accident() -> None:
    empty = sorted(entity for entity, table in WRITE_KEYS.items() if not table)
    assert empty == ["file_link"], "an entity with no key must be a delete-only service, named here with its reason"


def test_every_alias_belongs_to_a_declared_key_and_is_neither_an_owner_nor_a_partner_of_one() -> None:
    for (entity, key), aliases in WRITE_ALIASES.items():
        assert key in WRITE_KEYS.get(entity, {}), (entity, key)
        owners = _expanded(_declared_owner_names(entity, key))
        assert len(set(aliases)) == len(aliases)
        assert not owners & set(aliases), f"{entity}.{key}: an alias that an owner already covers"


def _census_by_key() -> dict[tuple[str, str], set[tuple[str, str]]]:
    by_key: dict[tuple[str, str], set[tuple[str, str]]] = {}
    for file, entity, old_name, key in GUARD_CENSUS:
        key_entity = _ROW_ENTITY.get((file, entity, key)) or (
            entity if key in WRITE_KEYS.get(entity, {}) else _FILE_ENTITY.get(file, entity)
        )
        by_key.setdefault((key_entity, key), set()).add((entity, old_name))
    return by_key


def test_every_census_row_names_a_declared_key() -> None:
    missing = sorted(
        {
            f"{file}: {entity}.{old_name} -> {key}"
            for file, entity, old_name, key in GUARD_CENSUS
            if key not in WRITE_KEYS.get(entity, {}) and key not in WRITE_KEYS.get(_FILE_ENTITY.get(file, entity), {})
        }
    )
    assert missing == []


def test_alias_completeness_every_old_guard_name_still_refuses_through_an_owner_a_partner_or_an_alias() -> None:
    uncovered: list[str] = []
    for (entity, key), old_names in _census_by_key().items():
        covered = _expanded(_declared_owner_names(entity, key)) | set(WRITE_ALIASES.get((entity, key), ()))
        covered = _expanded(covered)
        uncovered.extend(f"{entity}.{key}: {e}.{n}" for e, n in sorted(old_names - covered))
    assert uncovered == [], "a configuration that refused before would stop refusing: add an alias"


def test_alias_soundness_every_alias_was_a_name_an_old_guard_site_used() -> None:
    census = _census_by_key()
    unsound = [
        f"{entity}.{key}: {alias}"
        for (entity, key), aliases in WRITE_ALIASES.items()
        for alias in aliases
        if alias not in census.get((entity, key), set())
    ]
    assert unsound == [], "an alias no old guard site checked would add a refusal that is no alias"


def test_the_census_is_the_whole_old_guard_inventory_of_its_services() -> None:
    files = {file for file, *_ in GUARD_CENSUS}
    assert len(GUARD_CENSUS) == 155, (
        "the census of the 181 guard sites of 0.4.6 and the 0.5.0 observed_in_versions site changed"
    )
    assert files == {
        "attachment_service",
        "board_service",
        "document_service",
        "grid_service",
        "group_service",
        "meeting_agenda_item_service",
        "meeting_outcome_service",
        "meeting_section_service",
        "meeting_service",
        "membership_service",
        "news_service",
        "project_service",
        "recurring_meeting_service",
        "relation_service",
        "reminder_service",
        "storage_service",
        "time_entry_service",
        "user_non_working_time_service",
        "user_preferences_service",
        "user_service",
        "user_working_hours_service",
        "version_service",
        "wiki_page_link_service",
        "work_package_service",
    }


def test_tied_keys_have_equal_owners_in_both_tables() -> None:
    for entity, ties in TIE_PAIRS.items():
        for payload_key, write_key in ties:
            payload_owners = {(entity, name) for name in PAYLOAD_KEYS[entity][payload_key]}
            assert payload_owners == _declared_owner_names(entity, write_key), (entity, payload_key, write_key)


def test_every_key_both_tables_spell_alike_is_tied_or_a_listed_difference() -> None:
    untied: list[str] = []
    for entity, table in PAYLOAD_KEYS.items():
        tied = {payload_key for payload_key, _ in TIE_PAIRS.get(entity, ())}
        for payload_key in table:
            if payload_key in WRITE_KEYS.get(entity, {}) and payload_key not in tied:
                untied.append(f"{entity}.{payload_key}")
    assert untied == [], "a wire key both tables model must be tied (or renamed)"


def test_error_attribute_owners_are_fields_of_their_entity() -> None:
    unknown = [
        f"{entity}.{attribute}: {name}"
        for entity, table in ERROR_ATTRIBUTES.items()
        for attribute, names in table.items()
        for name in names
        if name not in _fields(entity)
    ]
    assert unknown == []
    assert all(
        ERROR_KEYS[entity][attribute] == names
        for entity, t in ERROR_ATTRIBUTES.items()
        for attribute, names in t.items()
    )


def test_a_send_that_refuses_has_an_owner_or_an_alias_or_a_reason() -> None:
    for entity, table in WRITE_KEYS.items():
        for key, declaration in table.items():
            guarded = [send for send in declaration.sends if send.source in GUARDED_SOURCES]
            if guarded and not declaration.owners:
                assert declaration.reason, (entity, key)


def test_public_names_are_not_wire_keys() -> None:
    wire_like = re.compile(r"^(_links\.|path\.|query\.|multipart\.|action\.)")
    offenders = [
        f"{entity}.{key}: {send.public}"
        for entity, table in WRITE_KEYS.items()
        for key, declaration in table.items()
        for send in declaration.sends
        if wire_like.match(send.public)
    ]
    assert offenders == [], "a refusal must print a parameter name, never a wire key"


def test_the_new_refusals_are_what_the_declaration_adds_to_the_old_guards() -> None:
    census = _census_by_key()
    recomputed = []
    for entity, table in WRITE_KEYS.items():
        for key, declaration in table.items():
            if not any(send.source in GUARDED_SOURCES for send in declaration.sends):
                continue
            effective = _expanded(_declared_owner_names(entity, key)) | _expanded(
                set(WRITE_ALIASES.get((entity, key), ()))
            )
            added = effective - census.get((entity, key), set())
            if added:
                recomputed.append((entity, key, tuple(sorted(added))))
    assert tuple(sorted(recomputed)) == NEW_REFUSALS
