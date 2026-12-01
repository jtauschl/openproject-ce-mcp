"""Every element of an `allowedValues` collection a schema field links instead of embedding."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from ..errors import OpenProjectServerError
from ..pagination import paginate_all
from ..ports.project_resolution import AllowedValuesCache
from ..transport.protocol import Transport

# An unpaged request returns only the server's default page (20 entries), so an option past it would be
# refused as not allowed. The server caps the size it honours; the walk counts elements against `total`, so a
# smaller page than asked for is fine.
_OPTION_PAGE_SIZE = 100


def _page_path(path: str, offset: int, page_size: int) -> str:
    parts = urlsplit(path)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in ("offset", "pageSize")]
    query += [("offset", str(offset)), ("pageSize", str(page_size))]
    return urlunsplit(parts._replace(query=urlencode(query)))


async def read_linked_options(transport: Transport, path: str) -> list[dict[str, Any]]:
    async def fetch_page(offset: int, page_size: int) -> tuple[list[dict[str, Any]], int]:
        payload = await transport.get_json(_page_path(path, offset, page_size))
        elements = (payload.get("_embedded") or {}).get("elements", [])
        if "total" not in payload:
            raise OpenProjectServerError(f"OpenProject returned a collection without a total for {path}.")
        return elements, int(payload["total"])

    return await paginate_all(
        fetch_page,
        page_size=_OPTION_PAGE_SIZE,
        key=lambda element: str(((element.get("_links") or {}).get("self") or {}).get("href")),
    )


async def field_with_linked_options(
    field: dict[str, Any],
    *,
    transport: Transport,
    to_api_path: Callable[[str], str],
    cache: AllowedValuesCache | None,
) -> dict[str, Any]:
    """The schema field with the collection its `allowedValues` link names embedded; the input is not changed.
    A field that embeds its options or links none comes back as it is, with no request. The
    caller passes the adapter's own `to_api_path`, so a link to another host is refused before any request.
    `cache` is keyed by the href itself: OpenProject generates a different href for a different scope."""
    if (field.get("_embedded") or {}).get("allowedValues") is not None:
        return field
    link = (field.get("_links") or {}).get("allowedValues")
    href = link.get("href") if isinstance(link, dict) else None
    if not isinstance(href, str) or not href:
        return field
    elements = cache.get_allowed_values(href) if cache is not None else None
    if elements is None:
        elements = await read_linked_options(transport, to_api_path(href))
        if cache is not None:
            cache.store_allowed_values(href, elements)
    return {**field, "_embedded": {**(field.get("_embedded") or {}), "allowedValues": elements}}
