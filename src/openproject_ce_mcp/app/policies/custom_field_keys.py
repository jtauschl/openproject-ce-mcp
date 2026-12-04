"""The one grammar of a custom field key: `customField<N>` or `customComment<N>`, `N` a positive integer
without padding. Strict mode is for what the server names (attributes, schema keys, payload keys): it matches
the exact spelling, so a padded or differently cased attribute stays unknown and fails closed. Caller mode is for
a key a caller typed: it strips the padding and reads the `customField` prefix case-insensitively, while
`customComment` keeps its exact case. Nothing else compiles this pattern."""

from __future__ import annotations

import re
from dataclasses import dataclass

_KEY = re.compile(r"(customField|customComment)([1-9]\d*)", re.ASCII)
_TYPED_FIELD = re.compile(r"(?i:customfield)([1-9]\d*)", re.ASCII)


@dataclass(frozen=True)
class CustomKey:
    kind: str
    number: str

    @property
    def is_comment(self) -> bool:
        return self.kind == "customComment"

    @property
    def field_key(self) -> str:
        return f"customField{self.number}"

    @property
    def key(self) -> str:
        return f"{self.kind}{self.number}"


def parse_custom_key(key: str) -> CustomKey | None:
    """Strict mode: the exact spelling of a server attribute or schema key."""
    match = _KEY.fullmatch(key)
    return None if match is None else CustomKey(*match.groups())


def parse_typed_custom_key(raw: str) -> CustomKey | None:
    """Caller mode: a key as a person or an agent typed it."""
    text = raw.strip()
    match = _TYPED_FIELD.fullmatch(text)
    if match is not None:
        return CustomKey("customField", match.group(1))
    parsed = parse_custom_key(text)
    return parsed if parsed is not None and parsed.is_comment else None


def is_custom_comment_key(key: str) -> bool:
    """Strict mode: a comment key a server named."""
    parsed = parse_custom_key(key)
    return parsed is not None and parsed.is_comment


def is_typed_custom_comment_key(raw: str) -> bool:
    """Caller mode: a comment key a caller typed."""
    parsed = parse_typed_custom_key(raw)
    return parsed is not None and parsed.is_comment


def looks_like_custom_key(key: str) -> bool:
    """A key that starts like a custom key in any case or padding, whether or not it is one: what a server names
    this way is never an ordinary field, so a consumer that cannot read it as a key still treats it as one."""
    return key.strip().casefold().startswith(("customfield", "customcomment"))
