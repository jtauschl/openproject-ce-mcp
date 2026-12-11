"""The class guard of the write declaration: every service operation that sends a write calls the preflight of
`hidden_fields` at least once (unless it is listed as sending no key), with literal arguments naming a key the
declaration knows. A form-free operation also contains, for each body candidate the scanner finds in a hand-over to
an adapter, a walk of an expression with the same syntax; a rebinding between the walk and the call, or a display
repeated inline, is not tracked. A helper call passed directly to a write verb with no mapping annotation is not a
candidate, but a name the function binds to a dict anywhere is, even where it is later rebound to a helper's result.
A form operation is a row of `FORM_METHODS`. Which key is the right one for what the operation sends is the wire
test's claim, not this rule's.

The analyser (`tests/_write_key_scan.py`) takes source text, so the rule is shown on planted adapters and services
first and then applied to the real tree. A service file joins `MIGRATED_FILES` in the commit that migrates it and
must then be clean; a file not in the list must still violate the rule, so the list cannot go stale."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import _write_key_scan as scan  # noqa: E402

from openproject_ce_mcp.app.policies import write_keys  # noqa: E402

# Operation -> the form verbs its static closure reaches, compared with the discovered mapping in both directions: a
# new form operation, a stale row and a wrong verb set all fail. Walk and body classification of these operations are
# a named limit (the walk covers form-free operations only).
FORM_METHODS: dict[str, frozenset[str]] = {
    key: frozenset(verbs)
    for key, verbs in {
        "board_service.py:BoardService.create": ["create_form"],
        "board_service.py:BoardService.update": ["update_form"],
        "grid_service.py:GridService.create": ["create_form"],
        "grid_service.py:GridService.update": ["update_form"],
        "meeting_service.py:MeetingService.create": ["create_form"],
        "meeting_service.py:MeetingService.update": ["update_form"],
        "membership_service.py:MembershipService.create": ["create_form"],
        "membership_service.py:MembershipService.update": ["update_form"],
        "project_service.py:ProjectAdminService.get_admin_context": ["get_schema"],
        "project_service.py:ProjectService.copy": ["copy_form", "get_copy_schema", "get_schema"],
        "project_service.py:ProjectService.create": ["create_form", "get_copy_schema", "get_schema"],
        "project_service.py:ProjectService.update": ["get_copy_schema", "get_schema", "update_form"],
        "time_entry_service.py:TimeEntryService.create": ["fetch_activities_for_entity", "validate_create"],
        "time_entry_service.py:TimeEntryService.list_activities": ["fetch_activities_for_entity"],
        "time_entry_service.py:TimeEntryService.update": ["fetch_activities_for_entity", "validate_update"],
        "user_service.py:UserService.create": ["create_form"],
        "user_service.py:UserService.update": ["update_form"],
        "version_service.py:VersionService.create": ["create_form"],
        "version_service.py:VersionService.update": ["update_form"],
        # Reads that probe the update form for the allowed statuses; the body is the server's lockVersion only.
        "work_package_service.py:WorkPackageService.get": ["validate_update"],
        "work_package_service.py:WorkPackageService.get_batch": ["validate_update"],
        "work_package_service.py:WorkPackageService.bulk_create": ["validate_create", "validate_update"],
        "work_package_service.py:WorkPackageService.bulk_update": ["validate_create", "validate_update"],
        "work_package_service.py:WorkPackageService.create": ["validate_create", "validate_update"],
        "work_package_service.py:WorkPackageService.create_subtask": ["validate_create", "validate_update"],
        "work_package_service.py:WorkPackageService.update": ["validate_create", "validate_update"],
    }.items()
}

# The skip sites the rule accepts: the tool-derived closing values of a work package, set only when their field is
# not hidden (`work_package_service.py`, closing a work package). (file, function, entity literal, name literal).
CLOSING_ROWS = frozenset(
    {
        ("work_package_service.py", "update", "work_package", "percentage_done"),
        ("work_package_service.py", "update", "work_package", "remaining_time"),
    }
)
# A read or output mask that the structure of a skip site would match. The run at the pin found none.
MASK_SITES: frozenset[tuple[str, str, str, str]] = frozenset()

# The entities a service file writes beyond the entity of its `@redacted_server_errors`, each with its reason.
FILE_EXTRA_ENTITIES: dict[str, frozenset[str]] = {
    "work_package_service.py": frozenset({"activity"}),  # the comment is written (and hidden) as an activity
    "recurring_meeting_service.py": frozenset({"meeting"}),  # an occurrence is a meeting; the template PATCH
}

# Service files migrated to the declaration: each must be clean. A file not listed must still violate the rule.
MIGRATED_FILES: frozenset[str] = frozenset(
    {
        "meeting_agenda_item_service.py",
        "meeting_outcome_service.py",
        "meeting_section_service.py",
        "meeting_service.py",
        "membership_service.py",
        "project_service.py",
        "recurring_meeting_service.py",
        "relation_service.py",
        "time_entry_service.py",
        "user_non_working_time_service.py",
        "user_preferences_service.py",
        "user_service.py",
        "user_working_hours_service.py",
        "group_service.py",
        "storage_service.py",
        "notification_service.py",
        "work_package_service.py",
        "board_service.py",
        "grid_service.py",
        "reminder_service.py",
        "news_service.py",
        "query_star_service.py",
        "document_service.py",
        "version_service.py",
        "watcher_service.py",
        "emoji_reaction_service.py",
        "attachment_service.py",
        "file_link_service.py",
        "wiki_page_link_service.py",
    }
)

# Operations that send no key of their own (the target's own id is no key): no preflight is required.
NO_PREFLIGHT: dict[str, str] = {
    "meeting_agenda_item_service.py:MeetingAgendaItemService.delete": "the target's own id in the path is the only value",
    "meeting_outcome_service.py:MeetingOutcomeService.delete": "the target's own id in the path is the only value",
    "meeting_section_service.py:MeetingSectionService.delete": "the target's own id in the path is the only value",
    "meeting_service.py:MeetingService.delete": "the target's own id in the path is the only value",
    "membership_service.py:MembershipService.delete": "the target's own id in the path is the only value",
    "project_service.py:ProjectService.delete": "the target's own id in the path is the only value",
    "recurring_meeting_service.py:RecurringMeetingService.delete": "the target's own id in the path is the only value",
    "relation_service.py:RelationService.delete": "the target's own id in the path is the only value",
    "time_entry_service.py:TimeEntryService.delete": "the target's own id in the path is the only value",
    "work_package_service.py:WorkPackageService.delete": "the target's own id in the path is the only value",
    "user_service.py:UserService.delete": "the target's own id in the path is the only value",
    "group_service.py:GroupService.delete": "the target's own id in the path is the only value",
    "storage_service.py:StorageService.delete": "the target's own id in the path is the only value",
    "user_non_working_time_service.py:UserNonWorkingTimeService.delete": "the user and the record id in the path only find the record",
    "user_working_hours_service.py:UserWorkingHoursService.delete": "the user and the record id in the path only find the record",
    "board_service.py:BoardService.delete": "the target's own id in the path is the only value",
    "grid_service.py:GridService.delete": "the target's own id in the path is the only value",
    "reminder_service.py:ReminderService.delete": "the target's own id in the path is the only value",
    "news_service.py:NewsService.delete": "the target's own id in the path is the only value",
    "version_service.py:VersionService.delete": "the target's own id in the path is the only value",
    "watcher_service.py:WatcherService.remove": "the work package and the user in the path only find the watcher to delete",
    "attachment_service.py:AttachmentService.delete": "the target's own id in the path is the only value",
    "file_link_service.py:FileLinkService.delete": "the target's own id in the path is the only value",
    "wiki_page_link_service.py:WikiPageLinkService.delete": "the link id in the path is the only value; the work package only authorizes the delete through the link list",
}

_PREFLIGHT = "ensure_payload_key_writable"
_WALK = "guard_built_payload"


def _entities_of_file(text: str, file: str) -> set[str]:
    entities = set(FILE_EXTRA_ENTITIES.get(file, ()))
    for node in ast.parse(text).body:
        if isinstance(node, ast.ClassDef):
            for decorator in node.decorator_list:
                if (
                    isinstance(decorator, ast.Call)
                    and scan._call_name(decorator) == "redacted_server_errors"
                    and decorator.args
                    and isinstance(decorator.args[0], ast.Constant)
                ):
                    entities.add(str(decorator.args[0].value))
    return entities


def violations(
    operation: scan.Operation,
    *,
    entities: set[str],
    declared: dict[str, dict[str, object]],
    no_preflight: dict[str, str],
) -> list[str]:
    """What the rule finds wrong with one write operation (empty when it is clean)."""
    found: list[str] = []
    preflights = [call for call in operation.guard_calls if scan._call_name(call) == _PREFLIGHT]
    walks = [call for call in operation.guard_calls if scan._call_name(call) == _WALK]
    if not preflights and operation.key not in no_preflight:
        found.append("sends a write without a preflight")
    if preflights and operation.key in no_preflight:
        found.append("is listed as sending no key but calls the preflight")
    for call in (*preflights, *walks):
        entity, key = scan.literal_guard_arguments(call)
        if scan._call_name(call) == _WALK:
            key = None
        if entity is None:
            found.append("a guard call names its entity by a non-literal")
        elif entity not in entities:
            found.append(f"a guard call names the entity {entity}, which the file does not write")
        elif scan._call_name(call) == _PREFLIGHT and key is None:
            found.append("the preflight names its key by a non-literal")
        elif scan._call_name(call) == _PREFLIGHT and key not in declared.get(entity, {}):
            found.append(f"the preflight names the undeclared key {entity}.{key}")
    if not operation.is_form_operation:
        walked = {ast.dump(call.args[1]) for call in walks if len(call.args) > 1}
        for handover in operation.handovers:
            if any(ast.dump(value) not in walked for value in handover.bodies):
                found.append("hands a built body to an adapter without the walk")
    return found


def _clean_adapters() -> dict[str, str]:
    return {
        "httpx_note_api.py": (
            "class HttpxNoteApi:\n"
            "    async def create(self, payload: dict[str, Any]):\n"
            "        return await self._transport.post_json('notes', json_body=payload)\n"
            "    async def create_form(self, payload):\n"
            "        return await self._transport.post_json('notes/form', json_body=payload)\n"
            "    async def create_with_context(self, payload: dict[str, Any], request_context: object):\n"
            "        return await self._transport.post_json('notes', json_body=payload)\n"
            "    async def merge(self, first: dict[str, Any], second: dict[str, Any]):\n"
            "        return await self._transport.post_json('notes/merge', json_body=[first, second])\n"
            "    async def create_plain(self, body):\n"
            "        return await self._transport.post_json('notes', json_body=body)\n"
            "    async def create_kw(self, context: object, *, payload: dict[str, Any]):\n"
            "        return await self._transport.post_json('notes', json_body=payload)\n"
            "    async def create_pos(self, payload: dict[str, Any], /, context: object):\n"
            "        return await self._transport.post_json('notes', json_body=payload)\n"
            "    async def mark(self, note_id):\n"
            "        return await self._transport.post_json(f'notes/{note_id}/read')\n"
            "    async def get(self, note_id):\n"
            "        return await self._transport.get_json(f'notes/{note_id}')\n"
        )
    }


def _service(body: str) -> dict[str, str]:
    return {
        "note_service.py": (
            "@redacted_server_errors('note')\n"
            "class NoteService:\n"
            "    def __init__(self, *, api: NoteApi, settings):\n"
            "        self._api = api\n"
            "        self._settings = settings\n" + body
        )
    }


def _operations(body: str) -> dict[str, scan.Operation]:
    return scan.operations(_service(body), _clean_adapters())


_DECLARED = {"note": {"title": object()}}


_GUARD_FUNCTIONS = frozenset(
    {"ensure_payload_key_writable", "guard_built_payload", "ensure_field_writable", "key_hidden"}
)


def guard_imports_by_name(text: str) -> list[str]:
    """The guard functions a module imports by name from `hidden_fields`. The wire test's recorder patches the module
    attributes, so a service reaches a guard only as `hidden_fields.<function>(...)`: a name bound at import time
    would hold the unpatched function and its calls would not be recorded. The rule sees the direct import only; an
    alias bound elsewhere, a `partial`, or an import in a module outside the services is not found by it, and its
    calls are missing from the trace, so the wire test fails for the tool that relies on them."""
    found: list[str] = []
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[-1] == "hidden_fields":
            found.extend(alias.name for alias in node.names if alias.name in _GUARD_FUNCTIONS)
    return found


class TestTheGuardImportRule:
    def test_a_guard_function_imported_by_name_is_found(self) -> None:
        text = "from ..policies.hidden_fields import ensure_payload_key_writable as guard, custom_key_hidden\n"
        assert guard_imports_by_name(text) == ["ensure_payload_key_writable"]
        assert guard_imports_by_name("from ..policies.hidden_fields import guard_built_payload\n") == [
            "guard_built_payload"
        ]

    def test_the_module_import_and_other_functions_are_clean(self) -> None:
        assert guard_imports_by_name("from ..policies import hidden_fields\n") == []
        assert guard_imports_by_name("from ..policies.hidden_fields import custom_key_hidden\n") == []


class TestTheAnalyser:
    def test_write_verbs_follow_the_adapter_helpers_and_leave_out_reads_and_form_verbs(self) -> None:
        adapters = {
            "httpx_note_api.py": (
                "class HttpxNoteApi:\n"
                "    async def create(self, p):\n"
                "        return await self._send(p)\n"
                "    async def _send(self, p):\n"
                "        return await self._transport.patch_json('notes', json_body=p)\n"
                "    async def create_form(self, p):\n"
                "        return await self._transport.post_json('notes/form', json_body=p)\n"
                "    async def get(self, i):\n"
                "        return await self._transport.get_json('notes')\n"
                "    async def render(self, t):\n"
                "        return await self._transport.post_text('render', t)\n"
            )
        }
        verbs = scan.adapter_write_verbs(adapters)
        assert verbs == {"NoteApi": frozenset({"create", "_send"})}

    def test_request_raw_is_a_write_unless_its_method_is_get(self) -> None:
        adapters = {
            "httpx_note_api.py": (
                "class HttpxNoteApi:\n"
                "    async def mark(self):\n"
                "        await self._transport.request_raw('POST', 'notes/read')\n"
                "    async def peek(self):\n"
                "        await self._transport.request_raw('GET', 'notes')\n"
            )
        }
        assert scan.adapter_write_verbs(adapters) == {"NoteApi": frozenset({"mark"})}

    def test_a_form_post_nobody_classified_is_found(self) -> None:
        adapters = {
            "httpx_note_api.py": (
                "class HttpxNoteApi:\n"
                "    async def probe(self, p):\n"
                "        return await self._transport.post_json('notes/form', json_body=p)\n"
            )
        }
        assert scan.unclassified_form_posts(adapters) == {"NoteApi": frozenset({"probe"})}

    def test_a_call_a_reference_and_a_finalize_all_send_a_write(self) -> None:
        operations = _operations(
            "    async def called(self):\n"
            "        await self._api.create({'title': 1})\n"
            "    async def dispatched(self):\n"
            "        return await run(commit=self._api.create)\n"
            "    async def finalized(self):\n"
            "        return await _finalize_write(lambda: None)\n"
            "    async def read(self):\n"
            "        return await self._api.get(1)\n"
        )
        assert {name: op.sends_write for name, op in ((o.name, o) for o in operations.values())} == {
            "called": True,
            "dispatched": True,
            "finalized": True,
            "read": False,
        }

    def test_the_closure_follows_helpers_lambdas_and_other_public_methods(self) -> None:
        operations = _operations(
            "    async def outer(self):\n"
            "        return await self.inner()\n"
            "    async def inner(self):\n"
            "        return await self._helper()\n"
            "    async def _helper(self):\n"
            "        send = lambda body: self._api.create_form(body)\n"
            "        return await self._api.create({'a': 1})\n"
        )
        outer = operations["note_service.py:NoteService.outer"]
        assert outer.sends_write
        assert outer.form_verbs == frozenset({"create_form"})
        assert outer.is_form_operation

    def test_the_hand_over_of_a_built_body_is_found_by_name_and_by_display(self) -> None:
        operations = _operations(
            "    async def create(self, title):\n"
            "        body = {'title': title}\n"
            "        await self._api.create(body)\n"
            "    async def display(self, title):\n"
            "        await self._api.create({'title': title})\n"
            "    async def primitive(self, title):\n"
            "        await self._api.mark(title)\n"
        )
        counts = {op.name: len(op.handovers) for op in operations.values()}
        assert counts == {"create": 1, "display": 1, "primitive": 0}

    def test_the_hand_over_follows_the_adapter_signature_not_the_shape_of_the_expression(self) -> None:
        operations = _operations(
            "    async def from_helper(self, title):\n"
            "        payload = await self._build(title)\n"
            "        await self._api.create(payload)\n"
            "    async def from_conditional(self, title, fallback):\n"
            "        body = fallback if title is None else {**fallback, 'title': title}\n"
            "        await self._api.create(body)\n"
            "    async def by_keyword(self, title):\n"
            "        await self._api.create(payload=self._build(title))\n"
            "    async def through_private_helper(self, title):\n"
            "        await self._send(self._build(title))\n"
            "    async def _send(self, payload: dict[str, Any]):\n"
            "        await call(lambda: self._api.create(payload))\n"
            "    async def mark_only(self, note_id):\n"
            "        await self._api.mark(note_id)\n"
        )
        counts = {op.name: len(op.handovers) for op in operations.values()}
        assert counts == {
            "from_helper": 1,
            "from_conditional": 1,
            "by_keyword": 1,
            "through_private_helper": 1,
            "mark_only": 0,
        }

    def test_a_skip_site_is_a_hide_test_whose_body_assigns_into_a_subscript(self) -> None:
        sources = {
            "w.py": (
                "def update(settings, payload):\n"
                "    if not hidden_fields.field_hidden('work_package', 'percentage_done', settings=settings):\n"
                "        payload['percentageDone'] = 100\n"
                "    if hidden_fields.field_or_coupled_hidden('work_package', 'remaining_time', settings=s):\n"
                "        pass\n"
                "    else:\n"
                "        payload['remainingTime'] = 0\n"
                "def read(settings, row):\n"
                "    if hidden_fields.field_hidden('work_package', 'status', settings=settings):\n"
                "        row = None\n"
                "    if hidden_fields.field_hidden('work_package', 'id', settings=settings):\n"
                "        return {}\n"
            )
        }
        assert scan.skip_sites(sources) == [
            ("w.py", "update", "work_package", "percentage_done"),
            ("w.py", "update", "work_package", "remaining_time"),
        ]


class TestTheRule:
    def test_a_write_without_a_preflight_is_a_violation_and_a_listed_keyless_one_is_not(self) -> None:
        operations = _operations("    async def delete(self, note_id):\n        await self._api.mark(note_id)\n")
        operation = operations["note_service.py:NoteService.delete"]
        assert violations(operation, entities={"note"}, declared=_DECLARED, no_preflight={}) == [
            "sends a write without a preflight"
        ]
        assert (
            violations(operation, entities={"note"}, declared=_DECLARED, no_preflight={operation.key: "no key"}) == []
        )

    def test_a_stale_no_preflight_row_is_a_violation(self) -> None:
        operations = _operations(
            "    async def create(self, title):\n"
            "        hidden_fields.ensure_payload_key_writable('note', 'title', settings=self._settings)\n"
            "        await self._api.mark(title)\n"
        )
        operation = operations["note_service.py:NoteService.create"]
        assert violations(operation, entities={"note"}, declared=_DECLARED, no_preflight={operation.key: "x"}) == [
            "is listed as sending no key but calls the preflight"
        ]

    def test_the_preflight_must_name_a_declared_key_of_an_entity_the_file_writes(self) -> None:
        body = (
            "    async def create(self, title):\n"
            "        hidden_fields.ensure_payload_key_writable({entity}, {key}, settings=self._settings)\n"
            "        await self._api.mark(title)\n"
        )
        operation = next(iter(_operations(body.format(entity="'note'", key="'title'")).values()))
        assert violations(operation, entities={"note"}, declared=_DECLARED, no_preflight={}) == []
        for entity, key, message in (
            ("'other'", "'title'", "names the entity other"),
            ("'note'", "'nonsense'", "undeclared key note.nonsense"),
            ("'note'", "name", "key by a non-literal"),
            ("entity", "'title'", "entity by a non-literal"),
        ):
            operation = next(iter(_operations(body.format(entity=entity, key=key)).values()))
            found = violations(operation, entities={"note"}, declared=_DECLARED, no_preflight={})
            assert any(message in line for line in found), (entity, key, found)

    def test_a_form_free_operation_must_walk_the_body_it_hands_over(self) -> None:
        unguarded = (
            "    async def create(self, title):\n"
            "        hidden_fields.ensure_payload_key_writable('note', 'title', settings=self._settings)\n"
            "        body = {'title': title}\n"
            "        await self._api.create(body)\n"
        )
        guarded = unguarded.replace(
            "        await self._api.create(body)\n",
            "        hidden_fields.guard_built_payload('note', body, settings=self._settings)\n"
            "        await self._api.create(body)\n",
        )
        bare = next(iter(_operations(unguarded).values()))
        walked = next(iter(_operations(guarded).values()))
        assert violations(bare, entities={"note"}, declared=_DECLARED, no_preflight={}) == [
            "hands a built body to an adapter without the walk"
        ]
        assert violations(walked, entities={"note"}, declared=_DECLARED, no_preflight={}) == []

    def test_the_fallback_serves_only_a_verb_without_a_mapping_parameter(self) -> None:
        operations = _operations(
            "    async def plain(self, title):\n"
            "        body = {'title': title}\n"
            "        await self._api.create_plain(body)\n"
            "    async def keyword_only(self, title):\n"
            "        body = {'title': title}\n"
            "        context = {'x': 1}\n"
            "        await self._api.create_kw(context, payload=body)\n"
            "    async def before_the_slash(self, title):\n"
            "        body = {'title': title}\n"
            "        context = {'x': 1}\n"
            "        await self._api.create_pos(body, context)\n"
        )
        bodies = {
            operation.name: [[ast.unparse(value) for value in handover.bodies] for handover in operation.handovers]
            for operation in operations.values()
        }
        assert bodies == {"plain": [["body"]], "keyword_only": [["body"]], "before_the_slash": [["body"]]}

    def test_a_walk_of_another_expression_does_not_satisfy_the_hand_over(self) -> None:
        source = (
            "    async def create(self, title):\n"
            "        hidden_fields.ensure_payload_key_writable('note', 'title', settings=self._settings)\n"
            "        body = {'title': title}\n"
            "        other = {'x': 1}\n"
            "        hidden_fields.guard_built_payload('note', other, settings=self._settings)\n"
            "        await self._api.create_with_context(body, other)\n"
        )
        operation = next(iter(_operations(source).values()))
        assert [[ast.unparse(value) for value in handover.bodies] for handover in operation.handovers] == [["body"]]
        assert violations(operation, entities={"note"}, declared=_DECLARED, no_preflight={}) == [
            "hands a built body to an adapter without the walk"
        ]

    def test_every_body_of_a_hand_over_needs_its_own_walk(self) -> None:
        source = (
            "    async def merge(self, first, second):\n"
            "        hidden_fields.ensure_payload_key_writable('note', 'title', settings=self._settings)\n"
            "        hidden_fields.guard_built_payload('note', first, settings=self._settings)\n"
            "        await self._api.merge(first, second)\n"
        )
        operation = next(iter(_operations(source).values()))
        assert len(operation.handovers[0].bodies) == 2
        assert violations(operation, entities={"note"}, declared=_DECLARED, no_preflight={}) == [
            "hands a built body to an adapter without the walk"
        ]
        walked_both = source.replace(
            "        await self._api.merge(first, second)\n",
            "        hidden_fields.guard_built_payload('note', second, settings=self._settings)\n"
            "        await self._api.merge(first, second)\n",
        )
        operation = next(iter(_operations(walked_both).values()))
        assert violations(operation, entities={"note"}, declared=_DECLARED, no_preflight={}) == []

    def test_a_positional_only_signature_counts_its_positions_from_the_first_parameter_after_self(self) -> None:
        adapters = {
            "httpx_note_api.py": (
                "class HttpxNoteApi:\n"
                "    async def create(self, note_id: str, /, payload: dict[str, Any]):\n"
                "        return await self._transport.post_json('notes', json_body=payload)\n"
            )
        }
        assert scan.adapter_body_params(adapters) == {"NoteApi": {"create": (frozenset({1}), frozenset({"payload"}))}}

    def test_a_form_operation_needs_no_walk(self) -> None:
        operation = next(
            iter(
                _operations(
                    "    async def create(self, title):\n"
                    "        hidden_fields.ensure_payload_key_writable('note', 'title', settings=self._settings)\n"
                    "        form = await self._api.create_form({'title': title})\n"
                    "        body = {'title': title}\n"
                    "        await self._api.create(body)\n"
                ).values()
            )
        )
        assert operation.is_form_operation
        assert violations(operation, entities={"note"}, declared=_DECLARED, no_preflight={}) == []


@pytest.fixture(scope="module")
def sources() -> tuple[dict[str, str], dict[str, str]]:
    return scan.real_sources(scan.SERVICES), scan.real_sources(scan.ADAPTERS)


@pytest.fixture(scope="module")
def found(sources: tuple[dict[str, str], dict[str, str]]) -> dict[str, scan.Operation]:
    return scan.operations(*sources)


class TestTheRealTree:
    def test_no_service_imports_a_guard_function_by_name(self, sources: tuple[dict[str, str], dict[str, str]]) -> None:
        assert {file: names for file, text in sources[0].items() if (names := guard_imports_by_name(text))} == {}

    def test_every_form_post_is_classified(self, sources: tuple[dict[str, str], dict[str, str]]) -> None:
        assert scan.unclassified_form_posts(sources[1]) == {}

    def test_the_form_operations_are_exactly_the_form_methods_table(self, found: dict[str, scan.Operation]) -> None:
        discovered = {key: operation.form_verbs for key, operation in found.items() if operation.is_form_operation}
        assert discovered == FORM_METHODS, {
            "missing_row": sorted(discovered.keys() - FORM_METHODS.keys()),
            "stale_row": sorted(FORM_METHODS.keys() - discovered.keys()),
            "wrong_verbs": sorted(
                k for k in discovered.keys() & FORM_METHODS.keys() if discovered[k] != FORM_METHODS[k]
            ),
        }

    def test_the_skip_sites_are_exactly_the_closing_rows(self, sources: tuple[dict[str, str], dict[str, str]]) -> None:
        sites = {row for row in scan.skip_sites(sources[0]) if row not in MASK_SITES}
        assert sites == CLOSING_ROWS

    def test_the_scan_reads_the_source_it_claims_to(self, found: dict[str, scan.Operation]) -> None:
        writers = [operation for operation in found.values() if operation.sends_write]
        assert len(writers) >= 80, "the scan found too few write operations to be reading the services"

    def test_a_body_built_by_a_helper_or_a_conditional_is_a_hand_over(self, found: dict[str, scan.Operation]) -> None:
        sites = {
            "meeting_agenda_item_service.py:MeetingAgendaItemService.create",
            "meeting_agenda_item_service.py:MeetingAgendaItemService.update",
            "meeting_outcome_service.py:MeetingOutcomeService.create",
            "meeting_outcome_service.py:MeetingOutcomeService.update",
            "recurring_meeting_service.py:RecurringMeetingService.create",
            "recurring_meeting_service.py:RecurringMeetingService.update",
        }
        missing = sorted(key for key in sites if key not in found or not found[key].handovers)
        assert missing == []

    def test_a_migrated_file_is_clean_and_an_unmigrated_one_still_violates(
        self, sources: tuple[dict[str, str], dict[str, str]], found: dict[str, scan.Operation]
    ) -> None:
        declared = write_keys.WRITE_KEYS
        per_file: dict[str, list[str]] = {}
        for operation in found.values():
            if not operation.sends_write:
                continue
            entities = _entities_of_file(sources[0][operation.file], operation.file)
            problems = violations(operation, entities=entities, declared=declared, no_preflight=NO_PREFLIGHT)
            per_file.setdefault(operation.file, []).extend(f"{operation.key}: {line}" for line in problems)
        dirty_migrated = {f: per_file[f] for f in MIGRATED_FILES if per_file.get(f)}
        assert dirty_migrated == {}
        clean_unmigrated = sorted(f for f, lines in per_file.items() if f not in MIGRATED_FILES and not lines)
        assert clean_unmigrated == [], "these files are clean: add them to MIGRATED_FILES"
        assert MIGRATED_FILES <= per_file.keys()
