"""What every write tool sends, declared once. Pure data, no I/O.

`WRITE_KEYS[entity][key]` declares each key a write can make a request carry (`write_key_types`), except the target's
own id in the path of an update or a delete (it names the record the call acts on and sets no field) and a value the
tool takes over from a form echo or sets from the current user (the wiki link `_links.author`). `WRITE_ALIASES`
names, per key, the pre-change guard names that are not owners, so a configuration that refused a write before the
declaration existed keeps refusing it. The tables are written per service family (`_write_keys_*.py`) and merged
here.
"""

from __future__ import annotations

from . import _write_keys_admin, _write_keys_meetings, _write_keys_work_packages
from .write_key_types import WriteKey

_FAMILIES = (_write_keys_meetings, _write_keys_work_packages, _write_keys_admin)


def _merge_keys() -> dict[str, dict[str, WriteKey]]:
    merged: dict[str, dict[str, WriteKey]] = {}
    for family in _FAMILIES:
        for entity, table in family.KEYS.items():
            target = merged.setdefault(entity, {})
            clash = target.keys() & table.keys()
            if clash:
                raise ValueError(f"{entity}: key declared twice: {sorted(clash)}")
            target.update(table)
    return merged


def _merge_aliases() -> dict[tuple[str, str], tuple[tuple[str, str], ...]]:
    merged: dict[tuple[str, str], tuple[tuple[str, str], ...]] = {}
    for family in _FAMILIES:
        clash = merged.keys() & family.ALIASES.keys()
        if clash:
            raise ValueError(f"aliases declared twice: {sorted(clash)}")
        merged.update(family.ALIASES)
    return merged


WRITE_KEYS: dict[str, dict[str, WriteKey]] = _merge_keys()
WRITE_ALIASES: dict[tuple[str, str], tuple[tuple[str, str], ...]] = _merge_aliases()
