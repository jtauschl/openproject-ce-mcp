"""MCP output/context-reduction presentation policy.

Relocated out of the tool layer: this is presentation/serialization policy
(hides confirmed payloads, drops derived fields, applies `select`, filters
hidden fields) rather than a model definition, so it does not belong in
models.py either. Package-root module (not under app/) -- the tool layer must
never import from app/ directly (see tests/test_architecture_boundaries.py),
and this is needed by tools_runtime.py's registration wrapper.
"""

from __future__ import annotations

from dataclasses import dataclass, is_dataclass
from dataclasses import fields as dataclass_fields
from typing import Any

from pydantic import TypeAdapter
from pydantic_core import PydanticSerializationError

from .models import (
    BatchWorkPackageReadItemResult,
    BulkMeetingAgendaItemRow,
    BulkWorkPackageItemResult,
    WorkPackageWriteResult,
)

# One adapter for every tool result: building it once keeps serialisation a call into pydantic's Rust encoder.
_RESULT_ENCODER: TypeAdapter[Any] = TypeAdapter(Any)


class ResultSerializationError(Exception):
    """A tool result holds a value the encoder cannot render.

    Deliberately not a ``ValueError``: pydantic's own error is one, and the tool-call wrapper would pass its message,
    which can carry the failing value's text, to the client as a validation failure instead of sanitising it.
    """


def dump_payload(payload: Any) -> str:
    """Serialise a trimmed tool result as compact JSON text.

    Compact on purpose: indentation and the space after ``,`` and ``:`` are tokens a model pays for and no reader
    benefits from. The encoder and ``fallback=str`` are what the MCP SDK applied to a dict result, so values the
    trimming leaves untouched (datetimes, decimals, enums, sets) serialise as before; the one difference is that
    ``NaN`` and ``Infinity`` become ``null`` instead of the tokens that are not valid JSON.
    """
    try:
        return _RESULT_ENCODER.dump_json(payload, fallback=str).decode()
    except PydanticSerializationError as exc:
        raise ResultSerializationError("tool result is not serialisable") from exc


@dataclass
class ContentBundle:
    """A tool result that is a normal dataclass PLUS native MCP content blocks.

    The one shape in this codebase whose response is not exhausted by JSON:
    an attachment's image or text has to reach the model as an ImageContent/
    TextContent block, or the model cannot see it at all — a base64 string
    inside a JSON field is just tokens.

    Rather than letting such a tool bypass the trimming seam entirely (no
    ``select``, no hidden-field masking, no confirmed-payload drop), the
    bundle keeps ``body`` on exactly the normal path: ``tools_runtime``'s
    wrapper trims it with ``_to_payload`` like any other result, serializes
    that to one leading JSON text block, and appends ``blocks`` after it. A
    tool returning a bundle therefore still honours every presentation policy;
    only the extra blocks travel outside it, which is the part JSON cannot
    carry.

    ``blocks`` is typed ``Any`` on purpose: the blocks are ``mcp`` SDK objects,
    and this module — like everything under ``app/`` — stays free of an ``mcp``
    import. They are built in the tool layer, which already depends on the SDK.
    """

    body: Any
    blocks: tuple[Any, ...] = ()


def _attr(value: Any, name: str) -> Any:
    """The member of a result as shown: the dict rows keep the keys the stamp did not list in `_hidden_row_keys`,
    a row that carries no value any more is dropped, and a member whose every row went reads as unset."""
    child = getattr(value, name)
    hidden = getattr(value, "_hidden_row_keys", {}).get(name)
    if not hidden or not isinstance(child, list):
        return child
    rows = [
        {key: item for key, item in row.items() if key not in drop} for row, drop in zip(child, hidden, strict=True)
    ]
    return [row for row in rows if any(value is not None for value in row.values())] or None


def _to_payload(value: Any, *, select: frozenset[str] | None = None, elide_none: bool = True) -> Any:
    """Serialize a tool result to a trimmed plain dict for context reduction.

    Recursively turns dataclass instances into dicts while applying structural
    omissions that would otherwise cost fixed context on every call:

    - **payload**: dropped from a write result once ``state`` is ``"confirmed"``
      (the success case), since the normalized ``result`` already carries the same
      information. It stays on preview/validation-error results, where the agent
      still needs it. Applied recursively, so nested bulk items are trimmed too.
    - **count / truncated**: dropped from list results — both are derivable
      (``count == len(results)``, ``truncated == next_offset is not None``).
    - **next_offset**: never dropped, even when ``None`` — it is the pagination
      control field, and callers page until it comes back ``null``, not until
      it is absent.
    - **lean bulk item**: a bulk work package item that succeeded in a confirmed
      call keeps only its reference, state, resolved targets and the written work
      package's display id and status, unless the caller gave ``select``.
    - **hidden keys**: removed entirely (not nulled) when the client tagged
      the instance with ``_hidden_keys``.
    - **None-valued fields**: dropped when ``elide_none`` is true, kept as an
      explicit ``null`` otherwise. An empty list/dict is always kept regardless
      (it means "present but empty", distinct from "not applicable"). ``elide_none``
      reflects the *calling tool's* serialization policy, not the shape of the
      dataclass currently being serialized: it is set once by the
      ``tools_runtime.py`` registration wrapper — true when the tool accepts a ``select`` parameter
      (so a caller who wants a ``None`` field back can request it explicitly),
      false when it does not (so nothing would otherwise be able to recover an
      elided field). It is threaded unchanged through every recursive call,
      including into nested row lists and nested entities, since a nested
      dataclass never has its own ``select`` — the policy is a property of the
      top-level tool call, not of whichever type happens to be nested inside it.
    - **selected fields**: requesting a field via ``select`` guarantees its
      presence in the response, even when its value is ``None`` — see
      ``_select_fields``. This is how a caller distinguishes "unset" from
      "not requested" for select-capable tools. Three exceptions: a hidden
      field is absent, the ``payload`` of a confirmed write result is dropped
      even when selected, and the own fields of a batch/bulk item follow the
      rule in ``_select_fields``.

    ``select`` is applied to the top-level row list — ``results`` for list reads,
    or ``items`` for bulk write results — keeping just the requested fields per
    row. For a row type registered in ``_SELECT_NESTED_FIELD`` (e.g. a batch-read
    item that wraps a single work package, or a bulk item that wraps a single
    write result, rather than being the entity itself), ``select`` instead trims
    that nested entity and keeps the row's own wrapper fields (see
    ``_select_fields``). When the top-level
    value itself has neither ``results``/``items`` NOR ``payload``/``next_offset``
    (a genuinely bare single-entity result, e.g. ``WorkPackageDetail`` —
    excluding ``payload``/``next_offset`` deliberately keeps a bare
    ``*WriteResult`` like ``WorkPackageWriteResult`` on the normal per-field
    path even though it also lacks ``results``/``items``, so its
    confirmed-payload-drop and next_offset handling stay intact if such a
    type ever gains ``select``), ``select`` instead trims the top-level
    object directly, via the same ``_select_fields`` used for rows — this is
    what lets a single-entity ``get_*`` tool support field selection despite
    not being a list/bulk result.

    Non-dataclass values pass through unchanged, so tools (and test stubs) that
    already return plain dicts are untouched.
    """
    if is_dataclass(value) and not isinstance(value, type):
        if (
            isinstance(value, BulkWorkPackageItemResult)
            and value.result is not None
            and value.result.state == "confirmed"
        ):
            return _select_fields(value, _lean_item_select(value.result), elide_none=elide_none)
        # "results" (list reads) and "items" (bulk writes) are the two row-list
        # field names the seam knows about. count/truncated are results-only —
        # BulkWorkPackageWriteResult carries total/succeeded/failed instead.
        row_field_name = "results" if _has_field(value, "results") else "items" if _has_field(value, "items") else None
        # A bare single-entity result -- no results/items for the
        # row_field_name branch below to act on, AND no payload/next_offset
        # of its own -- has nothing the per-field loop's special-cased
        # fields (drop_payload, next_offset) need to apply to. Hand the
        # whole object to _select_fields instead, so single-entity get_*
        # tools can support select too. The payload/next_offset exclusion is
        # deliberate, not incidental: a bare *WriteResult (e.g.
        # WorkPackageWriteResult) also has no results/items but DOES carry
        # payload/state, and bypassing drop_payload for it would leak a
        # confirmed write's payload back into the response if such a tool
        # ever gains select -- none does today, but the condition must not
        # rely on that being permanent.
        is_bare_entity = (
            row_field_name is None and not _has_field(value, "payload") and not _has_field(value, "next_offset")
        )
        if select is not None and is_bare_entity:
            return _select_fields(value, select, elide_none=elide_none)
        drop_payload = _drops_payload(value)
        is_list_result = row_field_name == "results"
        hidden = getattr(value, "_hidden_keys", ())
        out: dict[str, Any] = {}
        for f in dataclass_fields(value):
            name = f.name
            if name in hidden:
                continue
            if name == "payload" and drop_payload:
                continue
            if is_list_result and name in ("count", "truncated"):
                continue
            child = _attr(value, name)
            if name == "next_offset":
                out[name] = child
                continue
            if child is None:
                if not elide_none:
                    out[name] = None
                continue
            if name == row_field_name and select is not None:
                out[name] = [_select_fields(row, select, elide_none=elide_none) for row in child]
            elif is_list_result and name == "exact_match" and select is not None:
                out[name] = _select_fields(child, select, elide_none=elide_none)
            else:
                out[name] = _to_payload(child, elide_none=elide_none)
        return out
    if isinstance(value, list):
        return [_to_payload(item, elide_none=elide_none) for item in value]
    if isinstance(value, tuple):
        return [_to_payload(item, elide_none=elide_none) for item in value]
    if isinstance(value, dict):
        return {k: _to_payload(v, elide_none=elide_none) for k, v in value.items()}
    return value


def _has_field(value: Any, name: str) -> bool:
    return any(f.name == name for f in dataclass_fields(value))


def _drops_payload(value: Any) -> bool:
    return getattr(value, "state", None) == "confirmed" and _has_field(value, "payload")


def _lean_item_select(write: WorkPackageWriteResult) -> frozenset[str]:
    """What a caller keeps of a bulk item that succeeded in a confirmed call: the write state, the reference,
    the tickets it resolved to, and the display id and status of the written work package. A field is selected
    only when it has a value, because a selected field is emitted even when it is ``None``."""
    wanted = {
        "work_package_id": write.work_package_id,
        "state": write.state,
        "target": write.target,
        "parent_target": write.parent_target,
    }
    if write.result is not None:
        wanted["result.display_id"] = write.result.display_id
        wanted["result.status"] = write.result.status
    return frozenset(name for name, value in wanted.items() if value is not None)


# Rows that wrap a single nested entity instead of being the entity itself.
# A batch caller needs the row's own fields to correlate results, so `select`
# trims only the entity (the rule is in `_select_fields`).
_SELECT_NESTED_FIELD: dict[type, str] = {
    BatchWorkPackageReadItemResult: "work_package",
    BulkWorkPackageItemResult: "result",
    BulkMeetingAgendaItemRow: "result",
}


def nested_entity_field(row_type: type) -> str | None:
    """The key under which a batch/bulk item row holds its entity, or None for a row that is the entity."""
    return _SELECT_NESTED_FIELD.get(row_type)


def wrapper_field_names(row_type: type) -> tuple[str, ...]:
    """The item's own fields, in declaration order: every field of a nested-entity row except the entity key."""
    entity_key = nested_entity_field(row_type)
    if entity_key is None:
        raise ValueError(f"{row_type.__name__} wraps no entity, so it has no wrapper fields.")
    return tuple(f.name for f in dataclass_fields(row_type) if f.name != entity_key)


def _select_fields(row: Any, select: frozenset[str], *, elide_none: bool) -> Any:
    """Keep only the selected fields of a result row (dataclass), still trimmed.

    Most rows ARE the selectable entity. A row type in ``_SELECT_NESTED_FIELD``
    instead wraps a single nested entity — for those, ``select`` trims the
    nested entity and the row's own non-None, non-hidden fields are kept in
    full (a None-valued wrapper field is elided, same as elsewhere). The
    nested entity's own key is a deliberate exception: when the item has no
    entity at all (a read that failed, a write that raised), that key is
    still emitted as an explicit ``null`` rather than being dropped, so that
    a caller who selected entity fields sees the item has none instead of a
    missing key it could read as trimmed away. A bulk write that was rejected
    has an entity and keeps it. A name that is only a wrapper field selects no
    entity field (the entity is kept in full); one that is also an entity field
    selects that entity field.

    For the plain (non-nested) case below, a field named in ``select`` is
    emitted even when its value is ``None``, except a hidden field and the
    ``payload`` of a confirmed write result — this is what lets a
    caller distinguish "this field is unset" from "this field was never
    requested" for select-capable tools. Fields not in ``select``, or in
    ``hidden``, are omitted entirely regardless of their value. A
    ``<field>.<name>`` entry selects ``<name>`` inside the entity held by
    ``<field>``; naming ``<field>`` itself as well keeps that entity whole. A
    confirmed write's ``payload`` stays dropped even when selected.

    ``elide_none`` has no default, deliberately: it is a required, explicit
    parameter (not silently inherited from ``_to_payload``'s own default) so a
    future call site cannot forget to thread the calling tool's policy through
    and reintroduce a coupling on ``_to_payload``'s ``elide_none=True``
    default happening to coincide with the only value select-capable tools
    currently have.
    """
    if not is_dataclass(row) or isinstance(row, type):
        return _to_payload(row, elide_none=elide_none)
    hidden = getattr(row, "_hidden_keys", ())
    nested_field = _SELECT_NESTED_FIELD.get(type(row))
    if nested_field is not None:
        out = {
            f.name: _to_payload(getattr(row, f.name), elide_none=elide_none)
            for f in dataclass_fields(row)
            if f.name != nested_field and f.name not in hidden and getattr(row, f.name) is not None
        }
        nested = getattr(row, nested_field)
        if nested is None:
            out[nested_field] = None
        else:
            # A name that is only a wrapper field says nothing about the entity,
            # so it must not empty it.
            entity_fields = {f.name for f in dataclass_fields(nested)}
            entity_select = frozenset(name for name in select if name.partition(".")[0] in entity_fields)
            out[nested_field] = (
                _select_fields(nested, entity_select, elide_none=elide_none)
                if entity_select
                else _to_payload(nested, elide_none=elide_none)
            )
        return out
    drop_payload = _drops_payload(row)
    out = {}
    for f in dataclass_fields(row):
        if f.name in hidden or (f.name == "payload" and drop_payload):
            continue
        value = _attr(row, f.name)
        if f.name in select:
            out[f.name] = _to_payload(value, elide_none=elide_none)
            continue
        inner = frozenset(name.partition(".")[2] for name in select if name.startswith(f"{f.name}."))
        if inner:
            out[f.name] = None if value is None else _select_fields(value, inner, elide_none=elide_none)
    return out
