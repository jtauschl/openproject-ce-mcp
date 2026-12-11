"""The guard of the write declaration: one function judges every key a write sends against the declared owners,
aliases and coupled partners (`app/policies/hidden_fields.py`, declaration in `write_keys`).

The tables are replaced by a small declaration of the tests' own, so the rows below pin the rule, not the data."""

from __future__ import annotations

import dataclasses

import pytest
from _client_test_helpers import make_settings

from openproject_ce_mcp.app.errors import InvalidInputError
from openproject_ce_mcp.app.policies import hidden_fields, write_keys
from openproject_ce_mcp.app.policies.write_key_types import (
    CALLER,
    CONSTANT,
    DERIVED,
    PRESERVING,
    Send,
    UndeclaredWriteKeyError,
    WriteKey,
    caller,
    constant,
    derived,
    key,
    locator,
    preserving,
    protocol,
)

_ITEM = "meeting_agenda_item"


def _settings(entity: str, *patterns: str):
    return dataclasses.replace(make_settings(), hidden_fields={entity: tuple(patterns)})


@pytest.fixture
def declaration(monkeypatch: pytest.MonkeyPatch) -> None:
    keys = {
        _ITEM: {
            "title": key(("title",), caller("title")),
            "_links.section": key(("meeting_section_id",), caller("section_id")),
            "_links.meeting": key((("meeting", "id"), "meeting_id"), caller("meeting_id")),
            "durationInMinutes": key(("duration_in_minutes",), caller("duration_in_minutes")),
            "notify": key((), protocol("the notification flag"), reason="the server mails nobody that is stored"),
        },
        "user": {
            "status": key(("status",), caller("status"), constant("the default for status")),
            "lock": key(("locked",), caller("locked")),
        },
        "upload": {
            "multipart.metadata.fileName": key(("file_name",), derived("file_path")),
            "multipart.metadata.description": key(("description",), caller("description")),
            "multipart.metadata.title": key(
                ("title",), caller("title"), preserving("the stored title"), reason="the fill keeps the title"
            ),
        },
        "recurring_meeting": {
            "title": key(
                ("title",), caller("title"), preserving("the stored title"), reason="the fill keeps the title"
            ),
            "path.series": key((), locator("series"), reason="finds the series, sets no field"),
            "hours": key(("hours",), caller("hours"), derived("end_time")),
        },
    }
    aliases = {(_ITEM, "_links.section"): (("meeting_agenda_item", "meeting_section"),)}
    monkeypatch.setattr(write_keys, "WRITE_KEYS", keys)
    monkeypatch.setattr(write_keys, "WRITE_ALIASES", aliases)


def test_a_hidden_owner_refuses_the_key(declaration: None) -> None:
    with pytest.raises(InvalidInputError, match="'title' is hidden"):
        hidden_fields.ensure_payload_key_writable(_ITEM, "title", settings=_settings(_ITEM, "title"))


def test_a_hide_of_another_field_does_not_refuse(declaration: None) -> None:
    hidden_fields.ensure_payload_key_writable(_ITEM, "title", settings=_settings(_ITEM, "notes"))
    hidden_fields.ensure_payload_key_writable(_ITEM, "title", settings=make_settings())


def test_every_owner_of_a_key_refuses_not_only_the_first(declaration: None) -> None:
    for hidden in ("meeting_id",):
        with pytest.raises(InvalidInputError):
            hidden_fields.ensure_payload_key_writable(_ITEM, "_links.meeting", settings=_settings(_ITEM, hidden))


def test_a_cross_entity_owner_refuses_under_its_own_entity_setting(declaration: None) -> None:
    settings = _settings("meeting", "id")
    with pytest.raises(InvalidInputError, match="'meeting_id' is hidden by OPENPROJECT_HIDE_MEETING_FIELDS "):
        hidden_fields.ensure_payload_key_writable(_ITEM, "_links.meeting", settings=settings)


def test_a_cross_entity_alias_names_the_setting_of_the_alias_entity_not_of_the_key(
    declaration: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    aliases = {**write_keys.WRITE_ALIASES, (_ITEM, "title"): (("meeting", "heading"),)}
    monkeypatch.setattr(write_keys, "WRITE_ALIASES", aliases)
    with pytest.raises(InvalidInputError, match="'title' is hidden by OPENPROJECT_HIDE_MEETING_FIELDS "):
        hidden_fields.ensure_payload_key_writable(_ITEM, "title", settings=_settings("meeting", "heading"))


def test_a_same_entity_owner_names_the_setting_of_the_key_entity(declaration: None) -> None:
    with pytest.raises(InvalidInputError, match="hidden by OPENPROJECT_HIDE_MEETING_AGENDA_ITEM_FIELDS "):
        hidden_fields.ensure_payload_key_writable(_ITEM, "title", settings=_settings(_ITEM, "title"))


def test_an_alias_refuses_so_an_old_configuration_keeps_refusing(declaration: None) -> None:
    settings = _settings(_ITEM, "meeting_section")
    with pytest.raises(InvalidInputError, match="'section_id' is hidden"):
        hidden_fields.ensure_payload_key_writable(_ITEM, "_links.section", settings=settings)


def test_a_coupled_partner_of_an_owner_refuses(declaration: None) -> None:
    with pytest.raises(InvalidInputError, match="'locked'"):
        hidden_fields.ensure_payload_key_writable("user", "lock", settings=_settings("user", "status"))
    with pytest.raises(InvalidInputError, match="'status'"):
        hidden_fields.ensure_payload_key_writable("user", "status", send=CALLER, settings=_settings("user", "locked"))


def test_the_refusal_names_the_public_name_the_hint_and_nothing_else(declaration: None) -> None:
    with pytest.raises(InvalidInputError) as raised:
        hidden_fields.ensure_payload_key_writable(_ITEM, "_links.section", settings=_settings(_ITEM, "meeting_section"))
    text = str(raised.value)
    assert (
        text
        == "OpenProject field 'section_id' is hidden by OPENPROJECT_HIDE_MEETING_AGENDA_ITEM_FIELDS and cannot be written."
    )
    assert "meeting_section" not in text
    assert "_links" not in text

    with pytest.raises(InvalidInputError, match="OPENPROJECT_HIDE_USER_FIELDS"):
        hidden_fields.ensure_payload_key_writable("user", "lock", settings=_settings("user", "locked"))


def test_an_undeclared_key_fails_loudly_not_as_a_refusal(declaration: None) -> None:
    with pytest.raises(UndeclaredWriteKeyError, match="meeting_agenda_item.nonsense"):
        hidden_fields.ensure_payload_key_writable(_ITEM, "nonsense", settings=make_settings())
    with pytest.raises(UndeclaredWriteKeyError):
        hidden_fields.ensure_payload_key_writable("no_such_entity", "title", settings=make_settings())
    assert not issubclass(UndeclaredWriteKeyError, InvalidInputError)


def test_a_key_with_several_sends_needs_the_call_to_name_one(declaration: None) -> None:
    settings = _settings("user", "status")
    with pytest.raises(UndeclaredWriteKeyError, match="several sends"):
        hidden_fields.ensure_payload_key_writable("user", "status", settings=settings)
    with pytest.raises(UndeclaredWriteKeyError, match="no unambiguous derived send"):
        hidden_fields.ensure_payload_key_writable("user", "status", send=DERIVED, settings=settings)
    for source, public in ((CALLER, "status"), (CONSTANT, "the default for status")):
        with pytest.raises(InvalidInputError, match=f"'{public}' is hidden"):
            hidden_fields.ensure_payload_key_writable("user", "status", send=source, settings=settings)


def test_two_caller_sends_of_one_key_are_told_apart_by_their_public_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        write_keys,
        "WRITE_KEYS",
        {"work_package": {"x": key(("version",), caller("version"), caller("target_versions"))}},
    )
    monkeypatch.setattr(write_keys, "WRITE_ALIASES", {})
    settings = _settings("work_package", "version")
    with pytest.raises(UndeclaredWriteKeyError, match="unambiguous"):
        hidden_fields.ensure_payload_key_writable("work_package", "x", send=CALLER, settings=settings)
    with pytest.raises(InvalidInputError, match="'target_versions' is hidden"):
        hidden_fields.ensure_payload_key_writable("work_package", "x", send="target_versions", settings=settings)


def test_a_preserving_send_never_refuses_while_the_caller_send_of_the_same_key_does(declaration: None) -> None:
    settings = _settings("recurring_meeting", "title")
    hidden_fields.ensure_payload_key_writable("recurring_meeting", "title", send=PRESERVING, settings=settings)
    with pytest.raises(InvalidInputError, match="'title' is hidden"):
        hidden_fields.ensure_payload_key_writable("recurring_meeting", "title", send=CALLER, settings=settings)


def test_protocol_and_locator_sends_never_refuse(declaration: None) -> None:
    settings = _settings("recurring_meeting", "*")
    hidden_fields.ensure_payload_key_writable("recurring_meeting", "path.series", settings=settings)
    hidden_fields.ensure_payload_key_writable(_ITEM, "notify", settings=_settings(_ITEM, "*"))


def test_the_derived_send_refuses_under_the_owner_with_its_own_public_name(declaration: None) -> None:
    with pytest.raises(InvalidInputError, match="'end_time' is hidden"):
        hidden_fields.ensure_payload_key_writable(
            "recurring_meeting", "hours", send=DERIVED, settings=_settings("recurring_meeting", "hours")
        )


def test_key_hidden_reads_the_same_declaration_without_raising(declaration: None) -> None:
    assert hidden_fields.key_hidden(_ITEM, "title", settings=_settings(_ITEM, "title")) is True
    assert hidden_fields.key_hidden(_ITEM, "_links.section", settings=_settings(_ITEM, "meeting_section")) is True
    assert hidden_fields.key_hidden(_ITEM, "_links.meeting", settings=_settings("meeting", "id")) is True
    assert hidden_fields.key_hidden(_ITEM, "title", settings=_settings(_ITEM, "notes")) is False
    with pytest.raises(UndeclaredWriteKeyError):
        hidden_fields.key_hidden(_ITEM, "nonsense", settings=make_settings())


def test_the_walk_guards_every_top_level_key_and_every_link(declaration: None) -> None:
    body = {"title": "t", "_links": {"section": {"href": "/s"}, "meeting": {"href": "/m"}}}
    hidden_fields.guard_built_payload(_ITEM, body, settings=_settings(_ITEM, "notes"))
    with pytest.raises(InvalidInputError, match="'title' is hidden"):
        hidden_fields.guard_built_payload(_ITEM, body, settings=_settings(_ITEM, "title"))
    with pytest.raises(InvalidInputError, match="'section_id' is hidden"):
        hidden_fields.guard_built_payload(_ITEM, body, settings=_settings(_ITEM, "meeting_section_id"))


def test_the_walk_fails_loudly_on_a_key_nobody_declared(declaration: None) -> None:
    with pytest.raises(UndeclaredWriteKeyError, match="surprise"):
        hidden_fields.guard_built_payload(_ITEM, {"title": "t", "surprise": 1}, settings=make_settings())
    with pytest.raises(UndeclaredWriteKeyError, match="_links.surprise"):
        hidden_fields.guard_built_payload(_ITEM, {"_links": {"surprise": {}}}, settings=make_settings())
    with pytest.raises(UndeclaredWriteKeyError, match="customField5"):
        hidden_fields.guard_built_payload(_ITEM, {"customField5": "x"}, settings=make_settings())


def test_the_walk_takes_the_send_a_multi_send_key_was_made_with(declaration: None) -> None:
    settings = _settings("recurring_meeting", "title")
    # the stored title put back is a preserving send: it passes under a hidden title
    hidden_fields.guard_built_payload(
        "recurring_meeting", {"title": "stored"}, sends={"title": PRESERVING}, settings=settings
    )
    # a title the caller named is a caller send: it refuses
    with pytest.raises(InvalidInputError, match="'title' is hidden"):
        hidden_fields.guard_built_payload(
            "recurring_meeting", {"title": "named"}, sends={"title": CALLER}, settings=settings
        )


def test_the_walk_refuses_a_multi_send_key_the_service_did_not_name_a_send_for(declaration: None) -> None:
    with pytest.raises(UndeclaredWriteKeyError, match="several sends"):
        hidden_fields.guard_built_payload("recurring_meeting", {"title": "x"}, settings=make_settings())


def test_the_walk_of_a_multipart_part_names_its_keys_under_the_part_prefix(declaration: None) -> None:
    part = {"fileName": "a.txt", "description": {"raw": "d"}}
    hidden_fields.guard_built_payload(
        "upload", part, prefix="multipart.metadata.", settings=_settings("upload", "notes")
    )
    with pytest.raises(InvalidInputError, match="'file_path' is hidden"):
        hidden_fields.guard_built_payload(
            "upload", part, prefix="multipart.metadata.", settings=_settings("upload", "file_name")
        )
    with pytest.raises(InvalidInputError, match="'description' is hidden"):
        hidden_fields.guard_built_payload(
            "upload", part, prefix="multipart.metadata.", settings=_settings("upload", "description")
        )
    with pytest.raises(UndeclaredWriteKeyError, match="fileName"):
        hidden_fields.guard_built_payload("upload", part, settings=make_settings())


def test_the_walk_of_a_multipart_part_takes_the_send_by_the_declared_key_prefix_included(declaration: None) -> None:
    settings = _settings("upload", "title")
    hidden_fields.guard_built_payload(
        "upload",
        {"title": "stored"},
        sends={"multipart.metadata.title": PRESERVING},
        prefix="multipart.metadata.",
        settings=settings,
    )
    with pytest.raises(InvalidInputError, match="'title' is hidden"):
        hidden_fields.guard_built_payload(
            "upload",
            {"title": "named"},
            sends={"multipart.metadata.title": CALLER},
            prefix="multipart.metadata.",
            settings=settings,
        )
    with pytest.raises(UndeclaredWriteKeyError, match="several sends"):
        hidden_fields.guard_built_payload(
            "upload", {"title": "stored"}, sends={"title": PRESERVING}, prefix="multipart.metadata.", settings=settings
        )


def test_the_walk_of_an_empty_body_guards_nothing(declaration: None) -> None:
    hidden_fields.guard_built_payload(_ITEM, {}, settings=_settings(_ITEM, "*"))


def test_wire_keys_of_a_body_expand_links() -> None:
    assert hidden_fields.payload_wire_keys({"a": 1, "_links": {"x": {}, "y": {}}, "_meta": {}}) == [
        "a",
        "_links.x",
        "_links.y",
        "_meta",
    ]


class TestDeclarationTypes:
    def test_an_unknown_source_is_refused(self) -> None:
        with pytest.raises(ValueError, match="unknown send source"):
            Send("mystery", "x")

    def test_a_send_needs_its_public_name(self) -> None:
        with pytest.raises(ValueError, match="public name"):
            Send(CALLER, "")

    def test_a_key_needs_a_send(self) -> None:
        with pytest.raises(ValueError, match="at least one send"):
            WriteKey(owners=("title",), sends=())

    def test_the_same_send_twice_is_refused(self) -> None:
        with pytest.raises(ValueError, match="each send once"):
            key(("title",), caller("a"), caller("a"))
        key(("title",), caller("a"), caller("b"))
        key(("title",), caller("a"), locator("a"), reason="a locator send never refuses")

    def test_a_key_without_an_owner_needs_its_reason(self) -> None:
        with pytest.raises(ValueError, match="needs its reason"):
            key((), caller("x"))
        key((), caller("x"), reason="no result field carries it")

    def test_an_unguarded_send_needs_its_reason(self) -> None:
        for send in (preserving("p"), protocol("q"), locator("l")):
            with pytest.raises(ValueError, match="needs its reason"):
                key(("title",), send)
            key(("title",), send, reason="stated")
