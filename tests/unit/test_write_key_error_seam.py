"""The error release of the nine entities and the echo of the entities without a payload table, at the seams a row
test cannot show: that every entity of the error table is the entity some service renders its errors by (the class
guard ties the entity of a decorator to the file it sits in), that a rendered text keeps the visible reason and drops
the hidden one, and that a rejected write of the agenda item (the entity of the ticket) shows the visible attribute
under a hide of a field it does not name."""

from __future__ import annotations

import ast
import dataclasses
from pathlib import Path

import pytest
from _client_test_helpers import make_settings
from test_app_meeting_agenda_item_service import _FakeMeetingAgendaItemApi, _service

from openproject_ce_mcp.app.errors import (
    GENERIC_HIDDEN_FIELD,
    InvalidInputError,
    OpenProjectError,
    ServerErrorEntry,
    render_entries,
)
from openproject_ce_mcp.app.policies import hidden_fields
from openproject_ce_mcp.app.policies.error_fields import ERROR_ATTRIBUTES
from openproject_ce_mcp.app.policies.payload_fields import PAYLOAD_KEYS
from openproject_ce_mcp.app.policies.write_keys import WRITE_KEYS
from openproject_ce_mcp.app.services._error_masking import redacted_server_error

_SERVICES = Path(__file__).resolve().parents[2] / "src" / "openproject_ce_mcp" / "app" / "services"
_UNRELATED = "created_at"
_SENTINEL = "the visible reason of the server"


def _decorated_entities() -> set[str]:
    entities: set[str] = set()
    for path in sorted(_SERVICES.glob("*_service.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ClassDef):
                for decorator in node.decorator_list:
                    if (
                        isinstance(decorator, ast.Call)
                        and getattr(decorator.func, "id", None) == "redacted_server_errors"
                        and decorator.args
                        and isinstance(decorator.args[0], ast.Constant)
                    ):
                        entities.add(str(decorator.args[0].value))
    return entities


def _settings(entity: str, *patterns: str):
    return dataclasses.replace(make_settings(), hidden_fields={entity: tuple(patterns)})


def _error(*entries: ServerErrorEntry) -> OpenProjectError:
    return InvalidInputError(render_entries(entries), entries=entries)


_ROWS = [
    (entity, attribute, owners)
    for entity, table in sorted(ERROR_ATTRIBUTES.items())
    for attribute, owners in sorted(table.items())
    if owners
]


def test_every_entity_of_the_error_table_is_the_decorator_entity_of_some_service() -> None:
    assert set(ERROR_ATTRIBUTES) <= _decorated_entities()


@pytest.mark.parametrize(("entity", "attribute", "owners"), _ROWS)
def test_a_rendered_error_keeps_its_reason_under_an_unrelated_hide_and_loses_it_under_the_hide_of_an_owner(
    entity: str, attribute: str, owners: tuple[str, ...]
) -> None:
    error = _error(ServerErrorEntry(attribute=attribute, code="blank", message=_SENTINEL))

    unrelated = redacted_server_error(error, entity=entity, settings=_settings(entity, _UNRELATED))
    assert str(unrelated) == _SENTINEL

    for owner in owners:
        hidden = redacted_server_error(error, entity=entity, settings=_settings(entity, owner))
        assert str(hidden) == GENERIC_HIDDEN_FIELD, owner


def test_a_base_error_of_a_released_entity_is_replaced_by_the_generic_sentence_under_any_active_hide() -> None:
    base = ServerErrorEntry(attribute="base", code="invalid", message="names another record's value")
    for entity in sorted(ERROR_ATTRIBUTES):
        for settings in (_settings(entity, _UNRELATED), _settings("work_package", "subject")):
            shown = redacted_server_error(_error(base), entity=entity, settings=settings)
            assert str(shown) == GENERIC_HIDDEN_FIELD, entity


@pytest.mark.asyncio
async def test_a_rejected_agenda_item_create_shows_the_visible_reason_under_a_hide_of_an_unrelated_field() -> None:
    entries = (
        ServerErrorEntry(attribute="title", code="blank", message="Title can't be blank"),
        ServerErrorEntry(attribute="meetingSection", code="invalid", message="Section 7 is invalid"),
    )

    class _Rejecting(_FakeMeetingAgendaItemApi):
        async def create(self, payload: dict):
            raise _error(*entries)

    service = _service(api=_Rejecting(), settings=_settings("meeting_agenda_item", "presenter"))

    with pytest.raises(InvalidInputError) as raised:
        await service.create(meeting_id=12, title="x", confirm=True)

    assert str(raised.value) == f"Title can't be blank; {GENERIC_HIDDEN_FIELD}"


@pytest.mark.asyncio
async def test_a_rejected_agenda_item_create_drops_the_error_of_a_hidden_owner() -> None:
    entries = (ServerErrorEntry(attribute="title", code="blank", message="Title can't be blank"),)

    class _Rejecting(_FakeMeetingAgendaItemApi):
        async def create(self, payload: dict):
            raise _error(*entries)

    service = _service(api=_Rejecting(), settings=_settings("meeting_agenda_item", "item_type"))

    with pytest.raises(InvalidInputError) as raised:
        await service.create(meeting_id=12, title="x", confirm=True)

    assert "Title can't be blank" not in str(raised.value)
    assert GENERIC_HIDDEN_FIELD in str(raised.value)


_UNTABLED = [
    (entity, key) for entity, table in sorted(WRITE_KEYS.items()) if entity not in PAYLOAD_KEYS for key in sorted(table)
]


@pytest.mark.parametrize(("entity", "key"), _UNTABLED)
def test_a_declared_key_of_an_entity_without_a_payload_table_is_never_hidden_in_a_preview(
    entity: str, key: str
) -> None:
    assert not hidden_fields.payload_key_hidden(entity, key, settings=_settings(entity, "*"))
