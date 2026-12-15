"""The filter names a running server lists are the names the stored query policy knows.

A saved query stores a filter by the API name of its key, and `tools/api-check/query_filter_keys.json` is read from
the server sources. This compares the two on the instance under test: the comparison is not an equality, because the
server leaves a filter out of its schema when its module is off or it is not available in the project, so every name
the instance lists must be in the snapshot (or be a custom field), and the names of the snapshot it does not list are
only counted. The operators are compared the same way: each filter schema lists the operators the filter offers as the
keys of its operator dependencies (the standalone schema endpoint leaves the allowed values of `operator` out), read
from the raw response because the tool summary only counts them, and every one must be in the snapshot's operators for
that name (a custom field filter: in the union over the custom field formats). A filter without a dependency
representer lists none, so the control is the three core filters below, which must list one operator each.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import unquote

import httpx
import pytest

from openproject_ce_mcp.app.policies.stored_filter_operators import STORED_FILTER_OPERATORS
from openproject_ce_mcp.app.policies.stored_query_policy import (
    CUSTOM_FIELD_FILTER_KEY,
    NOT_HIDEABLE_FILTERS,
    STORED_FILTER_OWNERS,
)
from openproject_ce_mcp.client import OpenProjectClient

pytestmark = pytest.mark.integration

CONTROL_FILTERS = {"status": "=", "subject": "~", "author": "="}

SNAPSHOT = json.loads(
    (Path(__file__).resolve().parents[2] / "tools" / "api-check" / "query_filter_keys.json").read_text()
)


def _is_custom_field(name: str) -> bool:
    return re.fullmatch(r"customField\d+", name) is not None


async def test_every_filter_the_instance_lists_is_in_the_snapshot_and_known_to_the_policy(
    client: OpenProjectClient,
) -> None:
    listed = await client.query_metadata.list_filter_instance_schemas()
    names = {row.id for row in listed.results}

    missing_from_snapshot = {n for n in names if n not in SNAPSHOT["filters"] and not _is_custom_field(n)}
    unknown_to_policy = {
        n for n in names if n not in STORED_FILTER_OWNERS and n not in NOT_HIDEABLE_FILTERS and not _is_custom_field(n)
    }
    assert names
    assert missing_from_snapshot == set(), "a listed filter the extractor does not know"
    assert unknown_to_policy == set(), "a listed filter the policy neither owns nor lists as not hideable"


async def _listed_operators(client: OpenProjectClient) -> dict[str, set[str]]:
    settings = client.settings
    async with httpx.AsyncClient(auth=("apikey", settings.api_token), timeout=settings.timeout) as http:
        response = await http.get(f"{settings.base_url.rstrip('/')}/api/v3/queries/filter_instance_schemas")
    response.raise_for_status()
    listed: dict[str, set[str]] = {}
    for element in response.json()["_embedded"]["elements"]:
        name = element["_links"]["self"]["href"].rsplit("/", 1)[-1]
        listed[name] = {
            unquote(path.rsplit("/", 1)[-1])
            for dependency in element.get("_dependencies", [])
            for path in dependency.get("dependencies", {})
        }
    return listed


async def test_every_operator_the_instance_offers_is_in_the_snapshot(client: OpenProjectClient) -> None:
    listed = await _listed_operators(client)

    keys = {name: CUSTOM_FIELD_FILTER_KEY if _is_custom_field(name) else name for name in listed}
    outside_snapshot = {
        name: operators - set(SNAPSHOT["filters"].get(keys[name], {}).get("operators", ()))
        for name, operators in listed.items()
    }
    outside_module = {
        name: operators - STORED_FILTER_OPERATORS.get(keys[name], frozenset()) for name, operators in listed.items()
    }

    missing = {name for name, operator in CONTROL_FILTERS.items() if operator not in listed.get(name, set())}
    assert missing == set(), "the read found no operators of a core filter"
    assert {name: extra for name, extra in outside_snapshot.items() if extra} == {}
    assert {name: extra for name, extra in outside_module.items() if extra} == {}
