"""The types of the write declaration. Pure data, no I/O.

A write tool makes a request carry keys: a body key (`title`), a link (`_links.parent`), a path value
(`path.work_package`), a query parameter (`query.notify`), a multipart part, or an action. `write_keys.WRITE_KEYS`
declares each key once: its owners (the result fields whose stored value the request sets) and its sends (the ways
a call can make the key travel: named by the caller, derived from another parameter, a fixed constant, a stored value
sent back, a protocol value, a locator). `hidden_fields.ensure_payload_key_writable` reads that one declaration, so
a hide check can no longer be keyed by a name the writer does not use.
"""

from __future__ import annotations

from dataclasses import dataclass

# An owner is a field name of the declaring entity, or an `(entity, name)` pair for a field of another entity.
Owner = str | tuple[str, str]

CALLER = "caller"
DERIVED = "derived"
CONSTANT = "constant"
PRESERVING = "preserving"
PROTOCOL = "protocol"
LOCATOR = "locator"

SOURCES = frozenset({CALLER, DERIVED, CONSTANT, PRESERVING, PROTOCOL, LOCATOR})
# The sources a hide of an owner refuses. A preserving send puts the stored value back, a protocol send selects a
# target set, fixes a wire format or steers a server side effect, a locator only finds a record: none of them writes
# a field the caller chose, so none refuses.
GUARDED_SOURCES = frozenset({CALLER, DERIVED, CONSTANT})


class UndeclaredWriteKeyError(RuntimeError):
    """A write named a key or a send the declaration does not know: a bug of the service, never a caller error."""


@dataclass(frozen=True)
class Send:
    """One way a call makes a key travel. `public` is the fixed name a refusal prints: the tool parameter for a
    `caller` or `derived` send, a fixed label for the rest and for the few sends that no single parameter names (an
    action tool's own name, several parameters of one tool). It is never a wire key, an alias or a value."""

    source: str
    public: str

    def __post_init__(self) -> None:
        if self.source not in SOURCES:
            raise ValueError(f"unknown send source {self.source!r}")
        if not self.public:
            raise ValueError("a send needs its public name")


@dataclass(frozen=True)
class WriteKey:
    """The declaration of one key: the owners it sets and the sends that can carry it. A key whose sends are not all
    guarded, or that has no owner, says why in `reason` (the data the allow-list of an earlier design held)."""

    owners: tuple[Owner, ...]
    sends: tuple[Send, ...]
    reason: str = ""

    def __post_init__(self) -> None:
        if not self.sends:
            raise ValueError("a key needs at least one send")
        if len(set(self.sends)) != len(self.sends):
            raise ValueError("a key lists each send once")
        if (not self.owners or any(send.source not in GUARDED_SOURCES for send in self.sends)) and not self.reason:
            raise ValueError("a key with no owner or with an unguarded send needs its reason")


def caller(public: str) -> Send:
    return Send(CALLER, public)


def derived(public: str) -> Send:
    return Send(DERIVED, public)


def constant(public: str) -> Send:
    return Send(CONSTANT, public)


def preserving(public: str) -> Send:
    return Send(PRESERVING, public)


def protocol(public: str) -> Send:
    return Send(PROTOCOL, public)


def locator(public: str) -> Send:
    return Send(LOCATOR, public)


def key(owners: tuple[Owner, ...], *sends: Send, reason: str = "") -> WriteKey:
    return WriteKey(owners=owners, sends=sends, reason=reason)


def owner_pair(entity: str, owner: Owner) -> tuple[str, str]:
    """The `(entity, name)` form of an owner of a key declared under `entity`."""
    return (entity, owner) if isinstance(owner, str) else owner
