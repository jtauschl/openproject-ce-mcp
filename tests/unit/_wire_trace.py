"""The trace behind the wire test: run a write tool over a recording mock transport, record every guard call of the
policy layer, and attribute the leaves of the write requests to the parameter that changes them (differential trace).
"""

from __future__ import annotations

import contextlib
import email
import email.policy
import inspect
import json
import sys
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from _tools_test_helpers import FakeContext
from _wire_types import WireCase

import openproject_ce_mcp.tools  # noqa: F401  (registers the tool functions)
from openproject_ce_mcp.app.policies import hidden_fields
from openproject_ce_mcp.client import OpenProjectClient
from openproject_ce_mcp.tools_runtime import _TOOL_FUNCTIONS


@dataclass(frozen=True)
class Req:
    method: str
    path: str
    query: tuple[tuple[str, str], ...]
    body: Any


@dataclass(frozen=True)
class GuardCall:
    """One call of a guard of the policy layer. `before` is the number of requests (reads included) sent so far."""

    kind: str  # "declared" (a preflight), "walk" (the backstop at a hand-over) or "old" (ensure_field_writable)
    entity: str
    key: str
    send: str | None
    before: int


@dataclass
class Run:
    requests: list[Req] = field(default_factory=list)
    guards: list[GuardCall] = field(default_factory=list)
    result: Any = None
    error: BaseException | None = None

    @property
    def sent(self) -> list[tuple[int, Req]]:
        """The write requests (everything but GET) with their position among all requests."""
        return [(index, request) for index, request in enumerate(self.requests) if request.method != "GET"]


@dataclass(frozen=True)
class Landing:
    """A leaf that differs between two runs. `kind` is body, link, path, query or multipart; `name` is the key for all
    kinds but path (a path landing carries its position in the route pattern instead)."""

    method: str
    route: str
    instance: int
    kind: str
    name: str
    index: int  # position of the request among all requests of the first run


def _decode_body(request: httpx.Request) -> Any:
    content = request.content
    if not content:
        return None
    content_type = request.headers.get("content-type", "")
    if content_type.startswith("multipart/"):
        message = email.message_from_bytes(
            b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + content, policy=email.policy.HTTP
        )
        parts: dict[str, Any] = {}
        for part in message.iter_parts():
            name = part.get_param("name", header="content-disposition")
            content = part.get_payload(decode=True)
            if name == "metadata":
                metadata = json.loads(content)
                assert isinstance(metadata, dict), "the metadata part of an upload is a JSON object"
                for key, value in metadata.items():
                    parts[f"multipart.{name}.{key}"] = value
            else:
                parts[f"multipart.{name}"] = (part.get_filename(), part.get_content_type(), content)
        return {"__multipart__": parts}
    return json.loads(content)


def record_request(request: httpx.Request) -> Req:
    return Req(request.method, request.url.path, tuple(request.url.params.multi_items()), _decode_body(request))


@contextlib.contextmanager
def _spied(run: Run) -> Iterator[None]:
    real_old = hidden_fields.ensure_field_writable
    real_declared = hidden_fields.ensure_payload_key_writable
    walk_code = hidden_fields.guard_built_payload.__code__

    def old(entity: str, field_name: str, **kwargs: Any) -> Any:
        run.guards.append(GuardCall("old", entity, field_name, None, len(run.requests)))
        return real_old(entity, field_name, **kwargs)

    def declared(entity: str, key: str, *, send: str | None = None, **kwargs: Any) -> Any:
        # The stack, not the way the service reached the walk, decides: a walk held by a pre-bound reference, or one
        # that delegates each key to a helper, is a walk. No service frame runs inside a walk.
        frame = sys._getframe(1)
        kind = "declared"
        while frame is not None:
            if frame.f_code is walk_code:
                kind = "walk"
                break
            frame = frame.f_back  # type: ignore[assignment]
        run.guards.append(GuardCall(kind, entity, key, send, len(run.requests)))
        return real_declared(entity, key, send=send, **kwargs)

    hidden_fields.ensure_field_writable = old  # type: ignore[assignment]
    hidden_fields.ensure_payload_key_writable = declared  # type: ignore[assignment]
    try:
        yield
    finally:
        hidden_fields.ensure_field_writable = real_old  # type: ignore[assignment]
        hidden_fields.ensure_payload_key_writable = real_declared  # type: ignore[assignment]


def resolve(value: Any, tmp_path: Path | None) -> Any:
    return value(tmp_path) if callable(value) else value


async def run_case(
    case: WireCase,
    overrides: Mapping[str, Any] | None = None,
    absent: tuple[str, ...] = (),
    *,
    confirm: bool = True,
    tmp_path: Path | None = None,
) -> Run:
    base, settings = (case.kwargs, case.settings) if case.materialize is None else case.materialize(tmp_path)  # type: ignore[arg-type]
    kwargs = {**base, **{name: resolve(value, tmp_path) for name, value in (overrides or {}).items()}}
    for name in absent:
        kwargs.pop(name, None)
    run = Run()

    async def handler(request: httpx.Request) -> httpx.Response:
        run.requests.append(record_request(request))
        result = case.handler(request)
        if inspect.isawaitable(result):
            result = await result
        return result

    client = OpenProjectClient(settings, transport=httpx.MockTransport(handler))
    try:
        with _spied(run):
            run.result = await _TOOL_FUNCTIONS[case.tool](FakeContext(client), **kwargs, confirm=confirm)
    except BaseException as error:
        error.wire_run = run  # type: ignore[attr-defined]
        raise
    finally:
        await client.aclose()
    return run


def _flatten(value: Any, prefix: tuple[Any, ...] = ()) -> dict[tuple[Any, ...], Any]:
    if isinstance(value, Mapping):
        leaves: dict[tuple[Any, ...], Any] = {}
        for key, child in value.items():
            leaves.update(_flatten(child, (*prefix, key)))
        return leaves or {prefix: {}}
    if isinstance(value, list):
        leaves = {}
        for index, child in enumerate(value):
            leaves.update(_flatten(child, (*prefix, index)))
        return leaves or {prefix: []}
    return {prefix: value}


def _wire_key(path: tuple[Any, ...]) -> tuple[str, str]:
    """(kind, name) of the declared-key form of a leaf path: a top-level body key, or `_links.<rel>`."""
    if path[:2] == ("_embedded", "elements") and len(path) > 3:
        if path[2] != 0:
            raise AssertionError(f"the body envelope holds element {path[2]}: only the first element is attributed")
        path = path[3:]
    if path[0] == "_links" and len(path) > 1:
        return "link", f"_links.{path[1]}"
    if path[0] == "_meta" and len(path) > 1:
        return "body", f"_meta.{path[1]}"
    if "." in str(path[0]):
        raise AssertionError(f"the top-level body key {path[0]!r} collides with the dotted form of a nested key")
    return "body", str(path[0])


def _mask(segments_x: list[str], segments_y: list[str]) -> tuple[str, bool]:
    masked = [seg if seg == other else "{}" for seg, other in zip(segments_x, segments_y, strict=True)]
    return "/".join(masked), masked != segments_x


class SequenceChanged(AssertionError):
    """A parameter changes the write requests of the run (their number, methods or the depth of their routes): the
    case needs a branch of its own for each shape."""


def _value_like(segment: str, values: frozenset[str]) -> bool:
    return segment.isdigit() or segment in values


def landings(x: Run, y: Run, values: frozenset[str] = frozenset()) -> set[Landing]:
    """The leaves of the write requests that differ between two runs of one case, attributed to request and key. A
    path segment may differ only where it holds an id or one of the compared parameter values (`values`); another
    difference is a different endpoint, not a changed value. The instance counts the requests of the reference run
    `x` with the same method and the same concrete route."""
    sent_x, sent_y = x.sent, y.sent
    if len(sent_x) != len(sent_y) or [r.method for _, r in sent_x] != [r.method for _, r in sent_y]:
        raise SequenceChanged(
            f"write requests differ: {[(r.method, r.path) for _, r in sent_x]} vs {[(r.method, r.path) for _, r in sent_y]}"
        )
    patterns: list[str] = []
    for (_, rx), (_, ry) in zip(sent_x, sent_y, strict=True):
        seg_x, seg_y = rx.path.split("/"), ry.path.split("/")
        if len(seg_x) != len(seg_y):
            raise SequenceChanged(f"route depth differs: {rx.path} vs {ry.path}")
        for segment_x, segment_y in zip(seg_x, seg_y, strict=True):
            if segment_x != segment_y and not (_value_like(segment_x, values) and _value_like(segment_y, values)):
                raise SequenceChanged(f"a route segment differs where no value changes: {rx.path} vs {ry.path}")
        patterns.append(_mask(seg_x, seg_y)[0])
    found: set[Landing] = set()
    seen: dict[tuple[str, str], int] = {}
    for position, ((index, rx), (_, ry)) in enumerate(zip(sent_x, sent_y, strict=True)):
        pattern = patterns[position]
        instance = seen.get((rx.method, rx.path), 0)
        seen[(rx.method, rx.path)] = instance + 1

        def add(
            kind: str, name: str, *, index: int = index, rx: Req = rx, pattern: str = pattern, instance: int = instance
        ) -> None:
            found.add(Landing(rx.method, pattern, instance, kind, name, index))

        if "{}" in pattern:
            add("path", "path")
        query_x, query_y = _by_key(rx.query), _by_key(ry.query)
        for key in query_x.keys() | query_y.keys():
            if query_x.get(key) != query_y.get(key):
                add("query", f"query.{key}")
        body_x, body_y = rx.body, ry.body
        if (
            isinstance(body_x, dict)
            and "__multipart__" in body_x
            or isinstance(body_y, dict)
            and "__multipart__" in (body_y or {})
        ):
            parts_x = (body_x or {}).get("__multipart__", {})
            parts_y = (body_y or {}).get("__multipart__", {})
            for key in parts_x.keys() | parts_y.keys():
                if parts_x.get(key, _MISSING) != parts_y.get(key, _MISSING):
                    add("multipart", key)
            continue
        leaves_x = _flatten(body_x) if body_x is not None else {}
        leaves_y = _flatten(body_y) if body_y is not None else {}
        for path in leaves_x.keys() | leaves_y.keys():
            if path and _typed(leaves_x.get(path, _MISSING)) != _typed(leaves_y.get(path, _MISSING)):
                kind, name = _wire_key(path)
                add(kind, name)
    return found


_MISSING = object()


def _typed(value: Any) -> Any:
    """A leaf with its JSON type: `true` and `1` are different values on the wire."""
    return (type(value) is bool, value) if value is not _MISSING else _MISSING


def _by_key(items: tuple[tuple[str, str], ...]) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = {}
    for key, value in items:
        grouped.setdefault(key, []).append(value)
    return grouped


def body_leaf_keys(run: Run, method: str, route: str, instance: int) -> dict[str, Any]:
    """The declared-key form of every body leaf of the `instance`-th write request with this method and literal route
    (`{}` segments never match here: a constant has a fixed route), key to leaf value."""
    count = 0
    for _, request in run.sent:
        if request.method == method and request.path == route:
            if count == instance:
                leaves: dict[str, Any] = {}
                if isinstance(request.body, dict) and "__multipart__" not in request.body:
                    for path, value in _flatten(request.body).items():
                        if path:
                            leaves.setdefault(_wire_key(path)[1], value)
                for key, value in request.query:
                    leaves[f"query.{key}"] = value
                return leaves
            count += 1
    return {}


def request_index(run: Run, method: str, route: str, instance: int) -> int:
    """The position among all requests of the `instance`-th write request with this method and literal route."""
    count = 0
    for index, request in run.sent:
        if request.method == method and request.path == route:
            if count == instance:
                return index
            count += 1
    raise AssertionError(f"no {instance}-th {method} {route} in {[(r.method, r.path) for _, r in run.sent]}")


def write_body_keys(run: Run) -> set[str]:
    """Every top-level body key of every write request of the run."""
    keys: set[str] = set()
    for _, request in run.sent:
        if isinstance(request.body, dict) and "__multipart__" not in request.body:
            keys.update(str(key) for key in request.body)
    return keys


def declared_form(key: str) -> tuple[str, str]:
    """(kind, name) of a declared key as `Landing` names them."""
    if key.startswith("_links."):
        return "link", key
    if key.startswith("path."):
        return "path", "path"
    if key.startswith("query."):
        return "query", key
    if key.startswith("multipart."):
        return "multipart", key
    return "body", key


def is_optional(tool: str, param: str) -> bool:
    return inspect.signature(_TOOL_FUNCTIONS[tool]).parameters[param].default is not inspect.Parameter.empty


__all__ = [
    "GuardCall",
    "Landing",
    "Req",
    "Run",
    "SequenceChanged",
    "body_leaf_keys",
    "declared_form",
    "is_optional",
    "request_index",
    "write_body_keys",
    "landings",
    "record_request",
    "resolve",
    "run_case",
]
