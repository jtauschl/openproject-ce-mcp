"""Two members of one record that carry the same string are one fact under two names: hiding either removes both.

The own entity's stamp (`apply_hidden_fields`) honours `COUPLED_FIELDS`, so every stamp point of the entity hides the
partner without an alias dict of its own.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest
from _client_test_helpers import _base_settings

from openproject_ce_mcp import models
from openproject_ce_mcp.app.policies import hidden_fields
from openproject_ce_mcp.app.policies.payload_fields import COUPLED_FIELDS
from openproject_ce_mcp.presentation import _to_payload

# (entity, the record classes that carry both members, the two members)
PAIRS = [
    ("view", "ViewSummary", "name", "query"),
    ("view", "ViewDetail", "name", "query"),
    ("project_phase", "ProjectPhase", "name", "phase_definition"),
    ("notification", "NotificationSummary", "subject", "work_package_subject"),
    ("emoji_reaction", "EmojiReactionSummary", "reaction", "emoji"),
]


def _populated(class_name: str) -> Any:
    cls = getattr(models, class_name)
    values = {
        field.name: "x"
        for field in dataclasses.fields(cls)
        if field.default is dataclasses.MISSING and field.default_factory is dataclasses.MISSING
    }
    return cls(**values)


def _hiding(entity: str, field: str):
    return dataclasses.replace(_base_settings(), hidden_fields={entity: (field,)})


@pytest.mark.parametrize(("entity", "class_name", "first", "second"), PAIRS)
def test_the_pair_is_a_coupled_group_of_its_entity(entity: str, class_name: str, first: str, second: str) -> None:
    assert frozenset({first, second}) in COUPLED_FIELDS[entity]


@pytest.mark.parametrize(("entity", "class_name", "first", "second"), PAIRS)
@pytest.mark.parametrize("direction", ["first", "second"])
def test_hiding_either_member_through_the_own_entity_removes_both(
    entity: str, class_name: str, first: str, second: str, direction: str
) -> None:
    hidden_member = first if direction == "first" else second
    record = hidden_fields.apply_hidden_fields(entity, _populated(class_name), settings=_hiding(entity, hidden_member))

    payload = _to_payload(record)
    assert first not in payload
    assert second not in payload


@pytest.mark.parametrize(("entity", "class_name", "first", "second"), PAIRS)
def test_both_members_show_when_neither_is_hidden(entity: str, class_name: str, first: str, second: str) -> None:
    payload = _to_payload(hidden_fields.apply_hidden_fields(entity, _populated(class_name), settings=_base_settings()))

    assert payload[first] == "x"
    assert payload[second] == "x"
