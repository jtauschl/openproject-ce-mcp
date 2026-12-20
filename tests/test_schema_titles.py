"""The schema normaliser drops only what `mcp` 2.4.0 stopped generating, so a real change still shows."""

from __future__ import annotations

from _schema_titles import without_generated_titles


def test_the_generated_titles_of_the_root_and_of_every_member_are_dropped() -> None:
    schema = {
        "title": "list_thingsArguments",
        "type": "object",
        "properties": {
            "search": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Search"},
            "limit": {"type": "integer", "title": "Limit", "description": "Page size."},
        },
    }

    assert without_generated_titles(schema) == {
        "type": "object",
        "properties": {
            "search": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None},
            "limit": {"type": "integer", "description": "Page size."},
        },
    }


def test_a_parameter_called_title_stays_and_keeps_its_own_definition() -> None:
    schema = {
        "title": "create_newsArguments",
        "properties": {"title": {"type": "string", "title": "Title", "description": "Headline.", "maxLength": 60}},
        "required": ["title"],
    }

    assert without_generated_titles(schema) == {
        "properties": {"title": {"type": "string", "description": "Headline.", "maxLength": 60}},
        "required": ["title"],
    }


def test_a_changed_parameter_called_title_is_still_a_difference() -> None:
    before = {"properties": {"title": {"type": "string", "title": "Title"}}}
    after = {"properties": {"title": {"type": "integer", "title": "Title"}}}

    assert without_generated_titles(before) != without_generated_titles(after)


def test_a_changed_description_is_still_a_difference() -> None:
    before = {"properties": {"limit": {"type": "integer", "description": "Page size.", "title": "Limit"}}}
    after = {"properties": {"limit": {"type": "integer", "description": "Other.", "title": "Limit"}}}

    assert without_generated_titles(before) != without_generated_titles(after)


def test_a_title_inside_a_default_or_an_enum_is_data_and_stays() -> None:
    schema = {
        "properties": {
            "mode": {"default": {"title": "x"}, "enum": [{"title": "a"}], "const": {"title": "b"}, "title": "Mode"}
        }
    }

    assert without_generated_titles(schema) == {
        "properties": {"mode": {"default": {"title": "x"}, "enum": [{"title": "a"}], "const": {"title": "b"}}}
    }


def test_nested_object_members_and_definitions_lose_their_member_titles_but_keep_the_class_name() -> None:
    schema = {
        "title": "bulkArguments",
        "$defs": {
            "Item": {
                "title": "Item",
                "type": "object",
                "properties": {"subject": {"type": "string", "title": "Subject"}},
            }
        },
        "properties": {"items": {"type": "array", "title": "Items", "items": {"$ref": "#/$defs/Item"}}},
    }

    assert without_generated_titles(schema) == {
        "$defs": {"Item": {"title": "Item", "type": "object", "properties": {"subject": {"type": "string"}}}},
        "properties": {"items": {"type": "array", "items": {"$ref": "#/$defs/Item"}}},
    }


def test_an_output_schema_keeps_its_class_name_title() -> None:
    schema = {"title": "ListThingsResult", "type": "object", "properties": {"id": {"type": "integer", "title": "Id"}}}

    assert without_generated_titles(schema, keep_root_title=True) == {
        "title": "ListThingsResult",
        "type": "object",
        "properties": {"id": {"type": "integer"}},
    }
