"""Hidden-field masking policy. Pure, no I/O."""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterable, Mapping
from dataclasses import fields as dataclass_fields
from dataclasses import is_dataclass
from fnmatch import fnmatchcase
from typing import Any, NamedTuple, Protocol, TypeVar, cast

from ...config import HIDE_FIELD_ENV_BY_ENTITY, Settings
from ..errors import InvalidInputError
from . import write_keys
from .custom_field_keys import looks_like_custom_key, parse_custom_key, parse_typed_custom_key
from .identity_fields import (
    IDENTITY_BY_ACTION,
    IDENTITY_FIELDS,
    PARENT_ROW_KEYS,
    PAYLOAD_COPIES,
    READ_IDENTITY_FIELDS,
    ROW_KEYS,
)
from .payload_fields import COUPLED_FIELDS, NO_FIELD, PAYLOAD_KEYS
from .write_key_types import GUARDED_SOURCES, UndeclaredWriteKeyError, WriteKey, owner_pair


def normalize_hide_token(value: str) -> str:
    return value.casefold().replace("-", "_").replace(" ", "_")


def hidden_patterns(entity: str, *, settings: Settings) -> tuple[str, ...]:
    configured = tuple(settings.hidden_fields.get(entity, ()))
    legacy = {
        "project": settings.hide_project_fields,
        "work_package": settings.hide_work_package_fields,
        "activity": settings.hide_activity_fields,
    }.get(entity, ())
    if not configured:
        return legacy
    if not legacy:
        return configured
    combined = list(configured)
    for item in legacy:
        if item not in combined:
            combined.append(item)
    return tuple(combined)


def any_hide_active(settings: Settings) -> bool:
    """True when any hide setting is set: an entity's field list, a legacy list or a custom field pattern.
    A server error text can name a field of any entity, so this is the one predicate the error redaction uses
    (the registrar's own `hide_active` knows no custom field pattern and only decides about trimming)."""
    return bool(settings.hide_custom_fields) or any(
        hidden_patterns(entity, settings=settings) for entity in HIDE_FIELD_ENV_BY_ENTITY
    )


def field_hidden(entity: str, field_name: str, *, settings: Settings) -> bool:
    patterns = hidden_patterns(entity, settings=settings)
    if not patterns:
        return False
    normalized = normalize_hide_token(field_name)
    candidates = {normalized, normalized.replace("_", "")}
    return any(
        fnmatchcase(candidate, normalize_hide_token(pattern)) for pattern in patterns for candidate in candidates
    )


def field_or_coupled_hidden(entity: str, field_name: str, *, settings: Settings) -> bool:
    for group in COUPLED_FIELDS.get(entity, ()):
        if field_name in group:
            return any(field_hidden(entity, member, settings=settings) for member in group)
    return field_hidden(entity, field_name, settings=settings)


def payload_key_hidden(entity: str, key: str, *, settings: Settings) -> bool:
    """True for a key of a write form's `payload` that carries a field the settings hide.

    A key the entity's table does not know is hidden as soon as the entity has any hide pattern: the
    server renders keys the sources do not show (module patches, newer versions), and a key nobody
    classified must not be the way a hidden value leaves. `NO_FIELD` names the keys that carry no
    field and stay visible. Custom field keys are judged elsewhere (`without_hidden_custom_fields`)."""
    table = PAYLOAD_KEYS.get(entity)
    if table is None:
        return False
    carried_by = table.get(key)
    if carried_by is None:
        return key not in NO_FIELD[entity] and bool(hidden_patterns(entity, settings=settings))
    return any(field_or_coupled_hidden(entity, name, settings=settings) for name in carried_by)


def hidden_identity_keys(result_class: str, *, action: str | None = None, settings: Settings) -> frozenset[str]:
    """The members of a result of this class that repeat the value of a field the settings hide."""
    table = (
        IDENTITY_FIELDS.get(result_class, {})
        | READ_IDENTITY_FIELDS.get(result_class, {})
        | IDENTITY_BY_ACTION.get((result_class, action or ""), {})
    )
    if not table:
        return frozenset()
    return frozenset(
        member
        for member, owners in table.items()
        if any(field_or_coupled_hidden(entity, name, settings=settings) for entity, name in owners)
    )


def hidden_row_keys(result_class: str, member: str, *, parent_row: bool, settings: Settings) -> frozenset[str]:
    """The keys of a dict row of a list member (`children`, `ancestors`) that repeat a field the settings hide;
    `parent_row` adds the keys that repeat the parent fields of the record."""
    tables = [ROW_KEYS.get((result_class, member), {})]
    if parent_row:
        tables.append(PARENT_ROW_KEYS.get((result_class, member), {}))
    return frozenset(
        key
        for table in tables
        for key, owners in table.items()
        if any(field_or_coupled_hidden(entity, name, settings=settings) for entity, name in owners)
    )


def hidden_payload_copies(result_class: str, *, settings: Settings) -> frozenset[str]:
    """The keys of a hand-built payload of this write result class that copy a field the settings hide."""
    return frozenset(
        key
        for key, owners in PAYLOAD_COPIES.get(result_class, {}).items()
        if any(field_or_coupled_hidden(entity, name, settings=settings) for entity, name in owners)
    )


def _hidden_field_error(entity: str, field_name: str, consequence: str) -> InvalidInputError:
    env_name = HIDE_FIELD_ENV_BY_ENTITY.get(entity)
    source = env_name if env_name else "the configured hidden-field settings"
    return InvalidInputError(f"OpenProject field '{field_name}' is hidden by {source} and {consequence}.")


def ensure_field_writable(entity: str, field_name: str, *, settings: Settings) -> None:
    if field_hidden(entity, field_name, settings=settings):
        raise _hidden_field_error(entity, field_name, "cannot be written")


def ensure_field_options_readable(entity: str, field_name: str, *, settings: Settings) -> None:
    if field_hidden(entity, field_name, settings=settings):
        raise _hidden_field_error(entity, field_name, "its allowed values are not available")


def _declaration(entity: str, key: str) -> WriteKey:
    declaration = write_keys.WRITE_KEYS.get(entity, {}).get(key)
    if declaration is None:
        raise UndeclaredWriteKeyError(f"the write key {entity}.{key} is not declared")
    return declaration


def _hidden_owner(entity: str, key: str, *, settings: Settings) -> tuple[str, str] | None:
    """The first `(entity, name)` owner or alias of the declared key that is hidden, coupled partners included."""
    declaration = _declaration(entity, key)
    pairs = [owner_pair(entity, owner) for owner in declaration.owners]
    pairs.extend(write_keys.WRITE_ALIASES.get((entity, key), ()))
    return next(
        (
            (owner_entity, name)
            for owner_entity, name in pairs
            if field_or_coupled_hidden(owner_entity, name, settings=settings)
        ),
        None,
    )


def key_hidden(entity: str, key: str, *, settings: Settings) -> bool:
    """True when an owner, an alias or a coupled partner of the declared write key is hidden, whatever send makes it."""
    return _hidden_owner(entity, key, settings=settings) is not None


def ensure_payload_key_writable(entity: str, key: str, *, send: str | None = None, settings: Settings) -> None:
    """Refuse a write that sends the declared key `entity.key` while an owner, an alias or a coupled partner is
    hidden. `send` names the send the call makes, by its source, or by its public name where several sends of the key
    share a source (`write_key_types`); it may be left out only where the key has one send. A preserving, protocol or
    locator send never refuses. An undeclared key or send is a bug of the caller of this function and raises. The
    refusal names the send's public name and the setting of the entity whose field is hidden, nothing else."""
    declaration = _declaration(entity, key)
    if send is None:
        if len(declaration.sends) != 1:
            raise UndeclaredWriteKeyError(f"the write key {entity}.{key} has several sends and the call names none")
        chosen = declaration.sends[0]
    else:
        by_source = [candidate for candidate in declaration.sends if candidate.source == send]
        by_public = [candidate for candidate in declaration.sends if candidate.public == send]
        matches = by_source if len(by_source) == 1 else by_public if not by_source else []
        if len(matches) != 1:
            raise UndeclaredWriteKeyError(f"the write key {entity}.{key} declares no unambiguous {send} send")
        chosen = matches[0]
    hidden = _hidden_owner(entity, key, settings=settings) if chosen.source in GUARDED_SOURCES else None
    if hidden is None:
        return
    source = HIDE_FIELD_ENV_BY_ENTITY.get(hidden[0]) or "the configured hidden-field settings"
    raise InvalidInputError(f"OpenProject field '{chosen.public}' is hidden by {source} and cannot be written.")


def payload_wire_keys(payload: Mapping[str, Any]) -> list[str]:
    """The keys of a request body the declaration names: every top-level key, with `_links` replaced by one
    `_links.<rel>` per link. A `_meta` object stays one key: the membership create and update add it explicitly and
    are form operations, which no walk judges."""
    keys: list[str] = []
    for name, value in payload.items():
        if name == "_links" and isinstance(value, Mapping):
            keys.extend(f"_links.{rel}" for rel in value)
        else:
            keys.append(name)
    return keys


def guard_built_payload(
    entity: str,
    payload: Mapping[str, Any],
    *,
    sends: Mapping[str, str] | None = None,
    prefix: str = "",
    settings: Settings,
) -> None:
    """The backstop at the hand-over of a request body a service built: every key of the body is guarded through the
    declaration, so a key set by any route is judged and an undeclared key fails loudly. `sends` maps each key that
    has several sends to the source of the send the service made; a multi-send key without an entry raises. `prefix`
    names the part of the request the body is: the declaration names a key of a multipart metadata part
    `multipart.metadata.<key>`, so that part is walked with `prefix="multipart.metadata."`; `sends` is keyed by the
    declared key, prefix included."""
    for wire_key in payload_wire_keys(payload):
        declared_key = prefix + wire_key
        ensure_payload_key_writable(entity, declared_key, send=(sends or {}).get(declared_key), settings=settings)


def custom_field_key_hidden(key: str, *, entity: str, settings: Settings) -> bool:
    """True for a `customField<N>` or `customComment<N>` key the settings hide. A comment is part of its
    field, so it is judged by the field's key (the pairing cannot depend on the field's value being present next
    to it) and by its own key."""
    parsed = parse_custom_key(key)
    if parsed is None:
        return False
    if field_hidden(entity, "custom_fields", settings=settings):
        return True
    if parsed.is_comment and field_hidden(entity, "custom_comments", settings=settings):
        return True
    return custom_field_hidden(parsed.field_key, parsed.field_key, settings=settings) or (
        parsed.is_comment and custom_field_hidden(key, key, settings=settings)
    )


_DISPLAY_NAME_LIMIT = 255


def _display_name(name: str) -> str:
    """The name as the tools list it: runs of spaces collapsed, cut at 255 characters."""
    text = " ".join(name.split())
    return text if len(text) <= _DISPLAY_NAME_LIMIT else text[: _DISPLAY_NAME_LIMIT - 1].rstrip() + "…"


def custom_field_hidden(field_name: str, key: str, *, settings: Settings) -> bool:
    """Matches BOTH the field's name and the key against `settings.hide_custom_fields` glob patterns -- a caller
    might supply either "customField12" or the human-readable name, and either could match a configured hide
    pattern. The name counts as the server sent it, stripped, with its runs of spaces collapsed, and as the tools list it
    (collapsed and cut at 255 characters), so a pattern copied from a listing matches too."""
    patterns = tuple(settings.hide_custom_fields)
    if not patterns:
        return False
    candidates = {
        normalize_hide_token(field_name),
        normalize_hide_token(field_name.strip()),
        normalize_hide_token(" ".join(field_name.split())),
        normalize_hide_token(_display_name(field_name)),
        normalize_hide_token(key),
    }
    return any(
        fnmatchcase(candidate, normalize_hide_token(pattern)) for pattern in patterns for candidate in candidates
    )


_RAW_KEY_PATTERN = re.compile(r"custom(?:field|comment)\d+")
_GLOB = re.compile(r"[*?\[]")


def custom_name_patterns(settings: Settings) -> list[str]:
    """The custom field patterns that are not a raw key (`customField5`) written out: `Secret`, `custom*`, `*`."""
    return [
        pattern
        for pattern in settings.hide_custom_fields
        if _GLOB.search(pattern) or not _RAW_KEY_PATTERN.fullmatch(normalize_hide_token(pattern))
    ]


def custom_owner_name_hidden(field_key: str, *, settings: Settings, names: Mapping[str, str] | None) -> bool:
    """The name part of the owner rule: whether the name of the field `field_key` matches a hide pattern.
    `names` maps a field key to its name; an entry with an empty name is a known field without a name (the key is
    still judged), a missing entry is an unknown name, hidden as soon as any name pattern is configured."""
    name = (names or {}).get(field_key)
    if name is not None:
        return custom_field_hidden(name, field_key, settings=settings)
    return bool(custom_name_patterns(settings))


def custom_entry_hidden(attribute: str, *, entity: str, settings: Settings, names: Mapping[str, str] | None) -> bool:
    """The owner rule for a `customField<N>` or `customComment<N>` key a server named: a comment is part of its
    field, so both are judged by the field's key, the entity settings and the field's name, and by the entry's own
    name where `names` holds one."""
    parsed = parse_custom_key(attribute)
    if parsed is None:
        return False
    own_name = (names or {}).get(attribute)
    return (
        custom_field_key_hidden(attribute, entity=entity, settings=settings)
        or custom_owner_name_hidden(parsed.field_key, settings=settings, names=names)
        or (own_name is not None and custom_field_hidden(own_name, attribute, settings=settings))
    )


def custom_key_hidden(key: str, *, entity: str, settings: Settings) -> bool:
    """`custom_field_key_hidden` for a key a server named in a result or a payload: a key that starts like a custom
    key but is none (a padded or differently cased spelling) is hidden as soon as any hide setting is active, as an
    unknown attribute of an error is."""
    if parse_custom_key(key) is None:
        return looks_like_custom_key(key) and any_hide_active(settings)
    return custom_field_key_hidden(key, entity=entity, settings=settings)


def custom_definition_names(definitions: Iterable[tuple[str, Any]]) -> dict[str, str]:
    """Field key to name for the custom fields among (key, name) pairs of a schema or a listing, a nameless one as
    a known empty name; the input is the whole schema, so a field that is not writable still names its comment."""
    return {
        key: str(name) if isinstance(name, str) else ""
        for key, name in definitions
        if (parsed := parse_custom_key(key)) is not None and not parsed.is_comment
    }


def custom_definition_hidden(key: str, name: str, *, entity: str, settings: Settings, names: Mapping[str, str]) -> bool:
    """One visibility decision for a custom definition a listing offers: the owner rule on its key, plus its own
    name. A key that starts like a custom key but is not one (`customField012`) is dropped, not shown as an
    ordinary definition. Anything else is no custom definition and stays."""
    if not looks_like_custom_key(key):
        return False
    if parse_custom_key(key) is None:
        return True
    return custom_entry_hidden(key, entity=entity, settings=settings, names=names) or custom_field_hidden(
        name, key, settings=settings
    )


class _Definition(Protocol):
    @property
    def key(self) -> str: ...

    @property
    def name(self) -> str: ...


D = TypeVar("D", bound=_Definition)


def without_hidden_custom_definitions(
    definitions: Iterable[D], schema: Mapping[str, Any], *, entity: str, settings: Settings
) -> list[D]:
    """The definitions a context tool lists, minus the custom ones the settings hide. A name pattern is judged by
    the name the server sent, not by the trimmed one a listing shows: that is the name a write is judged by."""
    raw_names = {key: entry.get("name") for key, entry in schema.items() if isinstance(entry, dict)}
    owner_names = custom_definition_names(raw_names.items())
    return [
        definition
        for definition in definitions
        if not custom_definition_hidden(
            definition.key,
            raw if isinstance(raw := raw_names.get(definition.key), str) else definition.name,
            entity=entity,
            settings=settings,
            names=owner_names,
        )
    ]


def ensure_custom_field_input_writable(raw_key: str, *, entity: str, settings: Settings) -> None:
    """Checked BEFORE schema resolution, on the key as typed (its stripped spelling is a candidate of the match) and
    the canonical key of the field it names (the schema key isn't known yet at this point in create/update). A
    comment is judged by its field."""
    text = str(raw_key).strip()
    if not normalize_hide_token(text):
        return
    typed = parse_typed_custom_key(text)
    if typed is not None and typed.is_comment:
        ensure_field_writable(entity, "custom_comments", settings=settings)
    if custom_field_hidden(raw_key, raw_key, settings=settings) or (
        typed is not None and custom_field_hidden(typed.field_key, typed.field_key, settings=settings)
    ):
        raise InvalidInputError(
            f"OpenProject custom field '{raw_key}' is hidden by OPENPROJECT_HIDE_CUSTOM_FIELDS and cannot be written."
        )


def ensure_custom_field_writable(
    field_name: str, key: str, *, settings: Settings, typed: str, names: Mapping[str, str]
) -> None:
    """Checked AFTER schema resolution, using the schema's own field name plus its resolved key; a comment is also
    judged by the name of its field (`names`: field key to name, from the whole schema). The refusal names what the
    caller typed (`typed`), never the schema's title: with a name pattern the title is the hidden field's name,
    which the caller did not pass."""
    parsed = parse_custom_key(key)
    owner_hidden = (
        parsed is not None
        and parsed.is_comment
        and custom_owner_name_hidden(parsed.field_key, settings=settings, names=names)
    )
    if not owner_hidden and not custom_field_hidden(field_name, key, settings=settings):
        return
    raise InvalidInputError(
        f"OpenProject custom field '{typed}' is hidden by OPENPROJECT_HIDE_CUSTOM_FIELDS and cannot be written."
    )


def apply_hidden_fields_with_aliases(entity: str, value: Any, *, settings: Settings, aliases: dict[str, Any]) -> Any:
    """Like `apply_hidden_fields`, but for a set of field names that are
    coupled aliases of each other -- they read from and write to the same
    underlying server data (e.g. work package `version`/`target_versions`).
    Hiding any ONE of the aliased fields must hide all of them, or the
    others trivially leak the "hidden" one back out under a different name.

    `aliases` maps each coupled field's name to the value it should be reset
    to when the group is hidden (e.g. `{"version": None, "target_versions": []}`).
    If any field in `aliases` is hidden, every field in the group is zeroed
    to its given reset value AND tagged into `_hidden_keys` -- not just
    whichever one was actually configured, which is what plain
    `apply_hidden_fields` alone would do.
    """
    if not is_dataclass(value):
        return value
    if any(field_hidden(entity, name, settings=settings) for name in aliases):
        for name, reset_value in aliases.items():
            # is_dataclass() narrows value to DataclassInstance | type[...],
            # which dataclasses.replace()'s _DataclassT TypeVar can't accept
            # -- go through Any explicitly rather than suppressing the
            # narrowing with a broader ignore.
            value = dataclasses.replace(cast(Any, value), **{name: reset_value})
    value = apply_hidden_fields(entity, value, settings=settings)
    if any(field_hidden(entity, name, settings=settings) for name in aliases):
        value._hidden_keys = getattr(value, "_hidden_keys", frozenset()) | frozenset(aliases)  # type: ignore[union-attr]
    return value


def apply_hidden_fields(entity: str, value: Any, *, settings: Settings) -> Any:
    """Tag a result dataclass with the field names hidden for its entity.

    The names are stamped as a private ``_hidden_keys`` attribute (not a
    dataclass field, so it never appears in the schema/output). The
    serialization seam (presentation._to_payload) reads it and drops those
    keys entirely from the response — hidden fields cost neither their key
    name nor a null value. Stamping is possible because the response
    dataclasses are not frozen.
    """
    if not is_dataclass(value):
        return value
    hidden = frozenset(
        field_def.name
        for field_def in dataclass_fields(value)
        if field_or_coupled_hidden(entity, field_def.name, settings=settings)
    )
    if hidden:
        # Dynamic attribute, not a declared dataclass field (see docstring) —
        # mypy's DataclassInstance protocol has no way to express this.
        value._hidden_keys = hidden  # type: ignore[union-attr]
    return value


_CUSTOM_FIELD_COLUMN = re.compile(r"cf_([1-9]\d*)")


def custom_field_column_hidden(column: str, *, entity: str, settings: Settings) -> bool:
    """True when `column` is a `cf_<N>` sort, group or filter column of a custom field that is hidden:
    ordering by it would show its values one query at a time. With no schema, a hide pattern may be
    written in either spelling of the key, so both are checked."""
    match = _CUSTOM_FIELD_COLUMN.fullmatch(column)
    if match is None:
        return False
    return field_hidden(entity, "custom_fields", settings=settings) or custom_field_hidden(
        column, f"customField{match.group(1)}", settings=settings
    )


class FormatOwners(NamedTuple):
    """What a sort (`order`) and a filter (`filter`) by a custom field of one format reads besides the field itself,
    and why."""

    order: tuple[tuple[str, str], ...]
    filter: tuple[tuple[str, str], ...]
    reason: str


_VALUE_SHOWN = "orders by the value, which the row shows"
_NO_POSITION_SHOWN = "orders by the position of the option or item, which no field shows"

# One row per custom field format of the server sources of every pinned release (`custom_field_format.rb`; the oracle test
# compares the keys with the formats of the snapshot). The format of a field is not known where a sort key or a stored
# value is judged (it carries none), so the owners of every format count (`CUSTOM_FIELD_ORDER_OWNERS`,
# `CUSTOM_FIELD_FILTER_OWNERS`): a user field orders by the mail of the user (all releases) and selects through group
# membership (17.1 and later).
CUSTOM_FIELD_FORMAT_OWNERS: dict[str, FormatOwners] = {
    "string": FormatOwners((), (), _VALUE_SHOWN),
    "text": FormatOwners((), (), "has no order statement"),
    "link": FormatOwners((), (), _VALUE_SHOWN),
    "int": FormatOwners((), (), _VALUE_SHOWN),
    "float": FormatOwners((), (), _VALUE_SHOWN),
    "list": FormatOwners((), (), _NO_POSITION_SHOWN),
    "date": FormatOwners((), (), _VALUE_SHOWN),
    "bool": FormatOwners((), (), _VALUE_SHOWN),
    "user": FormatOwners(
        (("user", "email"), ("principal", "email")),
        (("group", "members"),),
        "orders by the last name, first name and mail of the user and selects through the members of a group",
    ),
    "version": FormatOwners((), (), "orders by the name of the version, which the row shows"),
    "empty": FormatOwners((), (), "has no order statement"),
    "hierarchy": FormatOwners((), (), _NO_POSITION_SHOWN),
    "scored_list": FormatOwners((), (), _NO_POSITION_SHOWN),
    "weighted_item_list": FormatOwners((), (), _NO_POSITION_SHOWN),
    "calculated_value": FormatOwners((), (), _VALUE_SHOWN),
}
CUSTOM_FIELD_ORDER_OWNERS: tuple[tuple[str, str], ...] = tuple(
    dict.fromkeys(owner for row in CUSTOM_FIELD_FORMAT_OWNERS.values() for owner in row.order)
)
CUSTOM_FIELD_FILTER_OWNERS: tuple[tuple[str, str], ...] = tuple(
    dict.fromkeys(owner for row in CUSTOM_FIELD_FORMAT_OWNERS.values() for owner in row.filter)
)


def first_hidden_owner(owners: Iterable[tuple[str, str]], *, settings: Settings) -> tuple[str, str] | None:
    return next(((entity, field) for entity, field in owners if field_hidden(entity, field, settings=settings)), None)


def query_refusal(owner: tuple[str, str], use: str, name: str) -> InvalidInputError:
    entity, field = owner
    return InvalidInputError(
        f"OpenProject {entity.replace('_', ' ')} field '{field}' is hidden by {HIDE_FIELD_ENV_BY_ENTITY[entity]} "
        f"and cannot be used to {use} ('{name}')."
    )


def ensure_custom_field_column_usable(column: str, use: str, *, entity: str, settings: Settings) -> None:
    if custom_field_column_hidden(column, entity=entity, settings=settings):
        raise InvalidInputError(
            f"OpenProject custom field '{column}' is hidden by OPENPROJECT_HIDE_CUSTOM_FIELDS "
            f"or by the custom_fields field of the {entity.replace('_', ' ')} hide setting and cannot be used to {use}."
        )
    owner = (
        first_hidden_owner(CUSTOM_FIELD_ORDER_OWNERS, settings=settings)
        if _CUSTOM_FIELD_COLUMN.fullmatch(column)
        else None
    )
    if owner is not None:
        raise InvalidInputError(
            f"OpenProject {owner[0].replace('_', ' ')} field '{owner[1]}' is hidden by {HIDE_FIELD_ENV_BY_ENTITY[owner[0]]} "
            f"and cannot be used to {use} ('{column}')."
        )
