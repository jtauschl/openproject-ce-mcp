"""Data types of the wire test of the write tools.

A `WireCase` runs one write tool (one branch of it) over a mock transport. Each parameter has two valid values; the
trace compares the requests of the run with value A, with value B and, for an optional parameter, without it, and
the leaves that differ are where the parameter lands on the wire. The hand-written `Lands` rows say where each
parameter must land, independent of `WRITE_KEYS`; the test fails when the observed landings and the rows differ in
either direction. Imported bare (no package prefix), like the other `_write_contract_cases_*` modules.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from openproject_ce_mcp.config import Settings

ANY: Any = object()


@dataclass(frozen=True)
class Param:
    """Two valid values of one tool parameter that the case's handler resolves. A value may be a callable of the
    test's temporary directory, for a value that needs a file."""

    a: Any
    b: Any


@dataclass(frozen=True)
class Lands:
    """Where a value lands: the request (method, route with `{}` for each path segment the value changes, the
    instance among equal requests) and the key. `key` is a declared write key of `entity`: a body key, `_links.<rel>`,
    `path.<name>`, `query.<name>` or `multipart.<name>`. `send` is the declared source of the send; `target` marks the
    target's own id in the path of an update or a delete, which is not a write key and has no declaration. `custom_field` marks a
    `customField<N>` body key, which the custom-field writer (not the declaration) guards. `form_path` marks a value in the
    route of a form or validation request (`.../form`) that the commit request carries as a declared key."""

    method: str
    route: str
    key: str
    entity: str
    send: str = "caller"
    instance: int = 0
    # Owner oracle: the field of the tool result (`result` of the write result, else the write result itself; dotted for a nested one, integer parts index a list; its last part is the owner) that must
    # carry the value after the write; it must be an owner of the declared key. Where the mock cannot echo the value
    # (a fixed reply, a derived value, a locator), `no_echo` says why and the row alone decides.
    result_field: str | None = None
    no_echo: str = ""
    # Dotted path into the parameter's value for a landing of one member of a structured value (an item of a bulk
    # list); empty when the whole value lands.
    value_path: str = ""
    # The owner name when the last part of `result_field` is not it (a field inside an object of the result), and the
    # entity of the owner when it is a field of another entity than the row's.
    owner: str = ""
    owner_entity: str = ""
    # What the result must hold for the values A and B when it holds a normalised form of the sent value (a cleared
    # field, a projected id list, a derived duration), written by hand and independent of the parameter's value.
    expected: tuple[Any, Any] | None = None
    # The public name of the declared send when the key declares several sends of the same source (two caller
    # parameters that set one link); empty when the source alone names the send.
    public: str = ""
    # Why the declared key has no owner (an upload part with no result field); the row then names no result field.
    ownerless: str = ""


@dataclass(frozen=True)
class Const:
    """A send no parameter names (constant, derived from other parameters, protocol): it must be present in the base
    run at its request, with `value` unless it is `ANY`."""

    method: str
    route: str
    key: str
    entity: str
    send: str
    instance: int = 0
    value: Any = ANY
    public: str = ""
    # The owner a guarded constant sets, written by hand (the result field that carries it), and the entity of the
    # owner when it is another entity's; `ownerless` says why a constant has none.
    owner: str = ""
    owner_entity: str = ""
    ownerless: str = ""


@dataclass(frozen=True)
class Action:
    """A guarded key that no leaf of the wire carries (the tool's own name selects it: lock, unlock, mark read): the
    guard of `entity.key` with this `send` must precede the write request `method route` (instance) of the case."""

    method: str
    route: str
    entity: str
    key: str
    send: str
    instance: int = 0
    public: str = ""
    owner: str = ""
    owner_entity: str = ""
    ownerless: str = ""


@dataclass(frozen=True)
class WireCase:
    tool: str
    branch: str
    kwargs: Mapping[str, Any]
    settings: Settings
    handler: Callable[[httpx.Request], httpx.Response]
    params: Mapping[str, Param]
    lands: Mapping[str, tuple[Lands, ...]]
    consts: tuple[Const, ...] = ()
    actions: tuple[Action, ...] = ()
    # Parameter of `params` -> why it lands on no write request (a read-only lookup input); the differential probe
    # shows the absence.
    no_landing: Mapping[str, str] = field(default_factory=dict)
    # Parameter -> why its value only selects the branch of the case (it is fixed in `kwargs`, the other branches of
    # the tool carry the other values).
    selects: Mapping[str, str] = field(default_factory=dict)
    # For a case that needs a file under the test's temporary directory: the base kwargs and settings built there
    # (replacing `kwargs` and `settings`).
    materialize: Callable[[Path], tuple[Mapping[str, Any], Settings]] | None = None
    # Parameter -> (a value the tool refuses before it sends any write request, a pattern of the refusal's message);
    # the parameter then has no landing and no A/B pair.
    refused: Mapping[str, tuple[Any, str]] = field(default_factory=dict)
    # Optional parameters that select this branch: their absence is another branch, so they are never run absent here.
    present: frozenset[str] = frozenset()
