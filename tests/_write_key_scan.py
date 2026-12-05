"""The static rule of the write declaration: which service operations send a write, whether they are form
operations, and which of them call the guard of `hidden_fields` for what they send.

Every function takes source text, so a test can plant a service and an adapter and see the rule judge them; the
real tree is read through `real_sources`. The rule has these parts:

- the write verbs of each adapter class, derived transitively over its own helpers from the transport verbs;
- the service operations (public methods) whose closure sends a write: a call of such a verb on an adapter-typed
  attribute, a reference to one without a call (callable dispatch), or a call of `_finalize_write`;
- the form operations: the closure reaches a form verb (`FORM_VERBS`);
- the guard calls of an operation, their literal arguments, and the hand-overs of a built body that carry no walk;
- the skip sites: a literal `field_hidden` in the test of an `if` whose body assigns into a subscript target.

A port is matched to its adapter by name (`XApi` to `HttpxXApi`), and `post_text` in `NON_WRITE_VERBS` is inert
because no adapter method carries that name.

What it does not model: a send that does not travel through `self.<attr>.<verb>` of an `__init__` parameter annotated
with a port (a module-level helper that takes the adapter, `getattr`, another service object's method); a method of
another class than the one that owns the operation; an adapter class that is not named `Httpx*`; a request body that
is passed to a verb that declares no mapping parameter and is not a dict display or a name bound to a dict display,
a `dict(...)` call or a dict comprehension; a skip site that is not an
`if` statement. A guard call counts for the whole operation, not per branch, and the analyser cannot tell whether
the key a guard names is the one the operation sends: that is the wire test's claim, not this rule's.
"""

from __future__ import annotations

import ast
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "openproject_ce_mcp"
ADAPTERS = SRC / "app" / "adapters"
SERVICES = SRC / "app" / "services"

# The transport verbs that send a write; `request_raw` sends one when its method argument is not GET.
WRITE_TRANSPORT_VERBS = frozenset({"post_json", "post_multipart", "patch_json", "delete", "delete_json"})
RAW_VERB = "request_raw"

# Adapter verbs that reach a form or schema POST: they send no write of their own, and an operation whose closure
# reaches one is a form operation (its bodies mix the draft, the server's echo and caller-built additions).
FORM_VERBS = frozenset(
    {
        "create_form",
        "update_form",
        "copy_form",
        "validate_create",
        "validate_update",
        "get_schema",
        "get_copy_schema",
        "fetch_activities_for_entity",
    }
)
# Verbs that reach a write transport call and are not writes: the form verbs and the text renderer (`post_text`).
NON_WRITE_VERBS = FORM_VERBS | frozenset({"post_text"})

GUARD_NAMES = frozenset({"ensure_payload_key_writable", "guard_built_payload", "key_hidden"})
FINALIZE = "_finalize_write"


def real_sources(directory: Path) -> dict[str, str]:
    return {path.name: path.read_text() for path in sorted(directory.glob("*.py"))}


def _methods(cls: ast.ClassDef) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    return {node.name: node for node in cls.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}


def _classes(sources: Mapping[str, str]) -> Iterable[tuple[str, ast.ClassDef]]:
    for name, text in sources.items():
        for node in ast.parse(text).body:
            if isinstance(node, ast.ClassDef):
                yield name, node


def _self_calls(function: ast.AST) -> set[str]:
    """Names of the `self.<name>` attributes the function calls or references as callables."""
    return {
        node.attr
        for node in ast.walk(function)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self"
    }


def _sends_transport_write(function: ast.AST) -> bool:
    for node in ast.walk(function):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr in WRITE_TRANSPORT_VERBS:
            return True
        if node.func.attr == RAW_VERB and node.args:
            method = node.args[0]
            if not (isinstance(method, ast.Constant) and method.value == "GET"):
                return True
    return False


def adapter_write_verbs(sources: Mapping[str, str]) -> dict[str, frozenset[str]]:
    """Port name (`ProjectApi`) -> the methods of its adapter (`HttpxProjectApi`) that reach a write transport call,
    transitively over the adapter's own helpers, minus `NON_WRITE_VERBS`."""
    verbs: dict[str, frozenset[str]] = {}
    for _, cls in _classes(sources):
        if not cls.name.startswith("Httpx"):
            continue
        methods = _methods(cls)
        writes = {name for name, method in methods.items() if _sends_transport_write(method)}
        changed = True
        while changed:
            changed = False
            for name, method in methods.items():
                if name not in writes and _self_calls(method) & writes:
                    writes.add(name)
                    changed = True
        verbs[cls.name.removeprefix("Httpx")] = frozenset(writes - NON_WRITE_VERBS)
    return verbs


def _is_mapping_annotation(annotation: ast.expr | None) -> bool:
    if annotation is None:
        return False
    text = ast.unparse(annotation)
    return text in {"dict", "Mapping", "MutableMapping"} or text.startswith(("dict[", "Mapping[", "MutableMapping["))


def adapter_body_params(sources: Mapping[str, str]) -> dict[str, dict[str, tuple[frozenset[int], frozenset[str]]]]:
    """Port name -> method -> the positions (without `self`, positional-only parameters included) and the names of its
    parameters annotated as a recognized mapping (`dict`, `Mapping`, `MutableMapping`, bare or subscripted, and a
    subscripted one as the first member of a union such as `dict[str, Any] | None`; a bare `dict | None`, an
    `Optional[...]` and a leading `None |` are not recognized): what a service passes there to a write verb is a body
    candidate, whatever expression builds it."""
    result: dict[str, dict[str, tuple[frozenset[int], frozenset[str]]]] = {}
    for _, cls in _classes(sources):
        if not cls.name.startswith("Httpx"):
            continue
        port = cls.name.removeprefix("Httpx")
        for name, method in _methods(cls).items():
            positional = [arg for arg in (*method.args.posonlyargs, *method.args.args) if arg.arg != "self"]
            positions = frozenset(
                index for index, arg in enumerate(positional) if _is_mapping_annotation(arg.annotation)
            )
            names = frozenset(
                arg.arg for arg in (*positional, *method.args.kwonlyargs) if _is_mapping_annotation(arg.annotation)
            )
            if names:
                result.setdefault(port, {})[name] = (positions, names)
    return result


def adapter_form_verbs(sources: Mapping[str, str]) -> dict[str, frozenset[str]]:
    """Port name -> the methods of the adapter that are form verbs by `FORM_VERBS` (a form POST is a write transport
    call, so a form verb is found among the transport writers before the exclusion)."""
    forms: dict[str, frozenset[str]] = {}
    for _, cls in _classes(sources):
        if cls.name.startswith("Httpx"):
            forms[cls.name.removeprefix("Httpx")] = frozenset(set(_methods(cls)) & FORM_VERBS)
    return forms


def unclassified_form_posts(sources: Mapping[str, str]) -> dict[str, frozenset[str]]:
    """Adapter methods that POST to a `form` route but are in neither `FORM_VERBS` nor reach one: a form POST verb
    that nobody classified (the rule fails until it is added to `FORM_VERBS`)."""
    found: dict[str, set[str]] = {}
    for _, cls in _classes(sources):
        if not cls.name.startswith("Httpx"):
            continue
        for name, method in _methods(cls).items():
            if name in FORM_VERBS:
                continue
            for node in ast.walk(method):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "post_json"
                    and node.args
                    and _mentions_form(node.args[0])
                ):
                    found.setdefault(cls.name.removeprefix("Httpx"), set()).add(name)
    return {port: frozenset(names) for port, names in found.items()}


def _mentions_form(node: ast.AST) -> bool:
    return any(
        isinstance(part, ast.Constant) and isinstance(part.value, str) and part.value.rstrip("/").endswith("form")
        for part in ast.walk(node)
    )


def service_receivers(cls: ast.ClassDef) -> dict[str, str]:
    """Attribute name -> port name for the adapter-typed attributes a service class sets in `__init__`
    (`self._api = api` where `api` is annotated `MeetingApi`)."""
    init = _methods(cls).get("__init__")
    if init is None:
        return {}
    annotations = {
        arg.arg: arg.annotation.id
        for arg in (*init.args.args, *init.args.kwonlyargs)
        if isinstance(arg.annotation, ast.Name)
    }
    receivers: dict[str, str] = {}
    for node in ast.walk(init):
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Attribute)
            and isinstance(node.targets[0].value, ast.Name)
            and node.targets[0].value.id == "self"
            and isinstance(node.value, ast.Name)
            and node.value.id in annotations
        ):
            receivers[node.targets[0].attr] = annotations[node.value.id]
    return receivers


@dataclass
class Handover:
    """A call of an adapter write verb that passes a request body, and the expressions that are that body."""

    call: ast.Call
    bodies: list[ast.expr]


@dataclass
class Operation:
    """One public service method and what its closure does."""

    file: str
    cls: str
    name: str
    sends_write: bool = False
    form_verbs: frozenset[str] = frozenset()
    guard_calls: list[ast.Call] = field(default_factory=list)
    handovers: list[Handover] = field(default_factory=list)

    @property
    def is_form_operation(self) -> bool:
        return bool(self.form_verbs)

    @property
    def key(self) -> str:
        return f"{self.file}:{self.cls}.{self.name}"


def _call_name(call: ast.Call) -> str | None:
    func = call.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return None


def _receiver_verb(node: ast.AST, receivers: Mapping[str, str]) -> tuple[str, str] | None:
    """`(port, verb)` for `self.<receiver>.<verb>` (called or referenced), else None."""
    if (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Attribute)
        and isinstance(node.value.value, ast.Name)
        and node.value.value.id == "self"
        and node.value.attr in receivers
    ):
        return receivers[node.value.attr], node.attr
    return None


def operations(service_sources: Mapping[str, str], adapter_sources: Mapping[str, str]) -> dict[str, Operation]:
    """Every public method of every service class, with the closure facts the rule needs."""
    writes = adapter_write_verbs(adapter_sources)
    forms = adapter_form_verbs(adapter_sources)
    bodies = adapter_body_params(adapter_sources)
    result: dict[str, Operation] = {}
    for file, cls in _classes(service_sources):
        methods = _methods(cls)
        receivers = service_receivers(cls)
        public = {name for name in methods if not name.startswith("_")}
        for name in public:
            closure_names = _closure(name, methods, public)
            operation = Operation(file=file, cls=cls.name, name=name)
            form_verbs: set[str] = set()
            for member in closure_names:
                function = methods[member]
                for node in ast.walk(function):
                    pair = _receiver_verb(node, receivers)
                    if pair is not None:
                        port, verb = pair
                        if verb in writes.get(port, frozenset()):
                            operation.sends_write = True
                        if verb in forms.get(port, frozenset()):
                            form_verbs.add(verb)
                    if isinstance(node, ast.Call):
                        called = _call_name(node)
                        if called == FINALIZE:
                            operation.sends_write = True
                        if called in GUARD_NAMES:
                            operation.guard_calls.append(node)
                operation.handovers.extend(_built_body_handovers(function, receivers, writes, bodies))
            operation.form_verbs = frozenset(form_verbs)
            result[operation.key] = operation
    return result


def _closure(start: str, methods: Mapping[str, ast.FunctionDef | ast.AsyncFunctionDef], public: set[str]) -> set[str]:
    """`start` plus every method of the class it reaches through `self.<name>`, public methods included."""
    seen = {start}
    stack = [start]
    while stack:
        for called in _self_calls(methods[stack.pop()]):
            if called in methods and called not in seen:
                seen.add(called)
                stack.append(called)
    return seen


def _dict_names(function: ast.AST) -> set[str]:
    """Names the function binds to a dict display, a `dict(...)` call or a dict comprehension: the bodies it builds."""
    names: set[str] = set()
    for node in ast.walk(function):
        targets: list[ast.expr] = []
        value: ast.AST | None = None
        if isinstance(node, ast.Assign):
            targets, value = list(node.targets), node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        if value is None:
            continue
        is_dict = isinstance(value, (ast.Dict, ast.DictComp)) or (
            isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == "dict"
        )
        if is_dict:
            names.update(target.id for target in targets if isinstance(target, ast.Name))
    return names


def _built_body_handovers(
    function: ast.AST,
    receivers: Mapping[str, str],
    writes: Mapping[str, frozenset[str]],
    bodies: Mapping[str, Mapping[str, tuple[frozenset[int], frozenset[str]]]],
) -> list[Handover]:
    """Calls of an adapter write verb that pass a request body: the arguments at the parameters the adapter annotates as
    a recognized mapping, whatever expression builds them; for a verb that declares no such parameter, a dict display
    or a name this function binds to a dict display, a `dict(...)` call or a dict comprehension (the same call or
    comprehension passed directly is not a candidate)."""
    built = _dict_names(function)
    found: list[Handover] = []
    for node in ast.walk(function):
        if not isinstance(node, ast.Call):
            continue
        pair = _receiver_verb(node.func, receivers)
        if pair is None or pair[1] not in writes.get(pair[0], frozenset()):
            continue
        positions, names = bodies.get(pair[0], {}).get(pair[1], (frozenset(), frozenset()))
        passed = [value for index, value in enumerate(node.args) if index in positions]
        passed.extend(keyword.value for keyword in node.keywords if keyword.arg in names)
        if not (positions or names):
            values = [*node.args, *(keyword.value for keyword in node.keywords)]
            passed.extend(
                value
                for value in values
                if isinstance(value, ast.Dict) or (isinstance(value, ast.Name) and value.id in built)
            )
        if passed:
            found.append(Handover(node, passed))
    return found


def literal_guard_arguments(call: ast.Call) -> tuple[str | None, str | None]:
    """The literal entity and key a guard call names (None for an argument that is not a string literal)."""

    def literal(index: int) -> str | None:
        if len(call.args) > index and isinstance(call.args[index], ast.Constant):
            value = call.args[index].value  # type: ignore[attr-defined]
            return value if isinstance(value, str) else None
        return None

    return literal(0), literal(1)


def skip_sites(sources: Mapping[str, str]) -> list[tuple[str, str, str, str]]:
    """The structural skip sites of `app/services`: `(file, function, entity literal, name literal)` for every call of
    `field_hidden`, `custom_field_hidden` or `field_or_coupled_hidden` that is part of the test of an `if` whose body
    (searched recursively, `orelse` included) assigns into a subscript target. A hide check that decides whether a
    request key is set; read and output masks assign no request key and are not matched."""
    found: list[tuple[str, str, str, str]] = []
    for file, text in sources.items():
        tree = ast.parse(text)
        for function in ast.walk(tree):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(function):
                if not isinstance(node, ast.If) or not _assigns_subscript([*node.body, *node.orelse]):
                    continue
                for call in ast.walk(node.test):
                    if isinstance(call, ast.Call) and _call_name(call) in {
                        "field_hidden",
                        "custom_field_hidden",
                        "field_or_coupled_hidden",
                    }:
                        entity, name = literal_guard_arguments(call)
                        found.append((file, function.name, entity or "?", name or "?"))
    return sorted(set(found))


def _assigns_subscript(statements: list[ast.stmt]) -> bool:
    for statement in statements:
        for node in ast.walk(statement):
            targets: list[ast.expr] = []
            if isinstance(node, ast.Assign):
                targets = list(node.targets)
            elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
                targets = [node.target]
            if any(isinstance(target, ast.Subscript) for target in targets):
                return True
    return False
