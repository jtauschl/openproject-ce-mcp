"""The field names a hide entity's result classes carry, shared by the tests that judge owner rows against them."""

from __future__ import annotations

import dataclasses

from openproject_ce_mcp import models


def entity_fields(entity: str) -> set[str]:
    """The fields of `<Entity>Summary`, `<Entity>Detail` and `<Entity>` of `models`, whichever of them exist."""
    camel = "".join(part.capitalize() for part in entity.split("_"))
    names: set[str] = set()
    for suffix in ("Summary", "Detail", ""):
        model = getattr(models, camel + suffix, None)
        if model is not None:
            names |= {field.name for field in dataclasses.fields(model)}
    return names
