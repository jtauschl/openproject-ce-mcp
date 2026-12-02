"""httpx-backed Transport port implementation.

The only module under app/ allowed to `import httpx` (enforced by the
architecture-boundary test, Slice 6).
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from ...hal import normalize_links
from ..errors import OpenProjectServerError, TransportError
from ..origin import has_dot_segment
from .errors import raise_for_status
from .protocol import BinaryContent, TransportResponse

# No byte of the request has left when one of these is raised.
_BEFORE_SEND_FAILURES = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


def _transport_error(exc: httpx.HTTPError, *, first_request: httpx.Request) -> TransportError:
    """`first_request` is the request the call started with: a failure on a later redirect hop leaves the call
    sent, because the hop before it already reached the server."""
    before_send = isinstance(exc, _BEFORE_SEND_FAILURES) and exc.request is first_request
    return TransportError(
        "OpenProject request timed out." if isinstance(exc, httpx.TimeoutException) else "Could not reach OpenProject.",
        request_sent=not before_send,
    )


# Redirect statuses get_binary follows itself (see Transport.get_binary's
# docstring for why this path does not lean on httpx's client-level
# follow_redirects). 303 is included because OpenProject's own
# `/attachments/{id}/content` answers with a redirect to the storage backend,
# and 307/308 because an object-storage host may answer with either.
_REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
# Enough for OpenProject -> storage backend (one hop) with room for a bucket
# that redirects once more; low enough that a redirect loop fails fast.
_MAX_REDIRECTS = 5
# The only headers a hop to another origin may carry: an allowlist, so no
# credential leaves the origin whatever the request picked up, not only the
# Authorization header this client sets.
_CROSS_ORIGIN_HEADERS = frozenset({"accept", "accept-encoding", "user-agent"})


# Request extension that exempts a request from `confine_to_instance`. Only the redirect hops `get_binary`
# builds carry it: a download may leave the instance for a storage origin. Its value is an object private to this
# module, so a marker set to `True` or a string anywhere else exempts nothing.
UNCONFINED = "openproject_ce_mcp.unconfined"
_UNCONFINED_TOKEN = object()


def _origin_of(url: httpx.URL) -> tuple[str, str, int | None]:
    """Scheme/host/port triple. `url.port` is None for a scheme's default port,
    so http://host and http://host:80 compare equal here only if httpx
    normalized them identically -- which it does, since it drops the default
    port when parsing."""
    return (url.scheme, url.host, url.port)


def _redirect_request(request: httpx.Request, location: str) -> httpx.Request:
    """Build the next hop from the previous request's headers.

    A hop that crosses origins keeps only `_CROSS_ORIGIN_HEADERS`: on an
    S3-backed instance the target is a pre-signed bucket URL, which
    authenticates itself, so any credential sent there leaks for no benefit.
    A same-origin hop, such as an object store served from the instance's own
    host, keeps every header but Host, which httpx recomputes for the new URL.

    Constructed via `httpx.Request(...)` rather than `client.build_request`
    on purpose -- build_request would merge the client's default headers and
    cookies back in, restoring the credentials just removed.
    """
    target = httpx.URL(location)
    if not target.is_absolute_url:
        target = request.url.join(location)
    if _origin_of(target) == _origin_of(request.url):
        headers = [(name, value) for name, value in request.headers.multi_items() if name.lower() != "host"]
    else:
        headers = [
            (name, value) for name, value in request.headers.multi_items() if name.lower() in _CROSS_ORIGIN_HEADERS
        ]
    return httpx.Request("GET", target, headers=headers, extensions={UNCONFINED: _UNCONFINED_TOKEN})


def _describe_origin(url: httpx.URL) -> str:
    host = f"[{url.host}]" if ":" in url.host else url.host
    port = "" if url.port is None else f":{url.port}"
    return f"{url.scheme}://{host}{port}"


def confine_to_instance(base_url: httpx.URL) -> Callable[[httpx.Request], Awaitable[None]]:
    """A `request` hook that refuses every request outside the instance: another origin, or a path that is not
    below the client's base path.

    httpx runs the hook for every hop of a redirect chain after it built the hop and before it sends it, so a
    redirect to another origin is refused before the write body that httpx would replay there leaves. The
    decoded path is checked for dot segments because httpx normalizes only the literal `..`: `%2e%2e` and
    `..%2f` reach the server, where a proxy that decodes first would step out of `/api/v3`.
    """
    origin = _origin_of(base_url)
    prefix = base_url.path

    async def confine(request: httpx.Request) -> None:
        if request.extensions.get(UNCONFINED) is _UNCONFINED_TOKEN:
            return
        url = request.url
        if url.userinfo:
            raise OpenProjectServerError("OpenProject request carried credentials in its URL.")
        if _origin_of(url) != origin:
            raise OpenProjectServerError(
                f"OpenProject request left the instance: {_describe_origin(url)} is not {_describe_origin(base_url)}."
            )
        if not url.path.startswith(prefix) or has_dot_segment(url.path):
            raise OpenProjectServerError("OpenProject request left the API path of the instance.")

    return confine


async def _read_bounded(response: httpx.Response, max_bytes: int) -> BinaryContent:
    """Accumulate the streamed body, stopping as soon as it exceeds `max_bytes`.

    Reading stops at the first chunk that crosses the limit, so an oversized
    attachment costs one chunk of memory and one chunk of transfer past the
    cap -- not the whole file. The returned data is trimmed to exactly
    `max_bytes` in that case, and `truncated` says so; a body that ends
    exactly at the limit is NOT truncated.
    """
    content_type = response.headers.get("content-type")
    buffer = bytearray()
    async for chunk in response.aiter_bytes():
        buffer.extend(chunk)
        if len(buffer) > max_bytes:
            return BinaryContent(data=bytes(buffer[:max_bytes]), content_type=content_type, truncated=True)
    return BinaryContent(data=bytes(buffer), content_type=content_type, truncated=False)


class HttpxTransport:
    """Wraps the SAME httpx.AsyncClient instance OpenProjectClient.__init__ already
    constructs ("httpx confinement") -- one connection pool, not two.
    """

    def __init__(self, client: httpx.AsyncClient, *, redact_server_text: bool) -> None:
        self._client = client
        self._redact_server_text = redact_server_text

    async def get_json(self, path: str, *, params: dict[str, str] | None = None) -> dict[str, Any]:
        return await self._request_json("GET", path, params=params)

    async def get_binary(self, path: str, *, max_bytes: int) -> BinaryContent:
        request = self._client.build_request("GET", path)
        origin = _origin_of(request.url)
        first_request = request
        left_origin = False
        for _ in range(_MAX_REDIRECTS + 1):
            response = await self._send_stream(request, first_request=first_request, client_auth=not left_origin)
            location = response.headers.get("location")
            if response.status_code in _REDIRECT_STATUS_CODES and location:
                await response.aclose()
                request = _redirect_request(request, location)
                left_origin = left_origin or _origin_of(request.url) != origin
                continue
            try:
                if response.status_code >= 400:
                    await self._raise_for_stream_status(response)
                return await _read_bounded(response, max_bytes)
            finally:
                await response.aclose()
        raise OpenProjectServerError("OpenProject redirected the attachment download too many times.")

    async def post_json(
        self, path: str, *, params: dict[str, str] | None = None, json_body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        return await self._request_json("POST", path, params=params, json_body=json_body)

    async def post_text(self, path: str, *, content: bytes, headers: dict[str, str]) -> str:
        response = await self._request("POST", path, content=content, headers=headers)
        return response.text

    async def post_multipart(
        self,
        path: str,
        *,
        metadata: dict[str, Any],
        file_name: str,
        file_bytes: bytes,
        content_type: str,
    ) -> dict[str, Any]:
        response = await self._request(
            "POST",
            path,
            files={
                "metadata": (None, json.dumps(metadata), "application/json"),
                "file": (file_name, file_bytes, content_type),
            },
        )
        return self._parse_json(response)

    async def patch_json(
        self, path: str, *, params: dict[str, str] | None = None, json_body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        return await self._request_json("PATCH", path, params=params, json_body=json_body)

    async def delete(self, path: str, *, params: dict[str, str] | None = None) -> None:
        response = await self._request("DELETE", path, params=params)
        if response.status_code not in {200, 202, 204}:
            raise OpenProjectServerError(f"OpenProject delete request failed with status {response.status_code}.")

    async def delete_json(self, path: str, *, params: dict[str, str] | None = None) -> dict[str, Any]:
        return await self._request_json("DELETE", path, params=params)

    async def request_raw(
        self, method: str, path: str, *, params: dict[str, str] | None = None, json_body: dict[str, Any] | None = None
    ) -> TransportResponse:
        response = await self._request(method, path, params=params, json_body=json_body)
        return TransportResponse(
            status_code=response.status_code,
            headers={k.lower(): v for k, v in response.headers.items()},
            redirect_headers=tuple(
                {k.lower(): v for k, v in redirect.headers.items()} for redirect in response.history
            ),
        )

    async def _send_stream(
        self, request: httpx.Request, *, first_request: httpx.Request, client_auth: bool
    ) -> httpx.Response:
        """Send one hop with the body left unread, mapping transport failures the
        same way `_request` does. `follow_redirects=False`: get_binary walks the
        redirect chain itself so which headers survive a cross-origin hop is
        explicit rather than inherited from the client. `client_auth=False`
        keeps a client-level `auth=` off the hop, which `send` would otherwise
        apply to every request, the stripped ones included."""
        try:
            return await self._client.send(
                request,
                stream=True,
                follow_redirects=False,
                auth=httpx.USE_CLIENT_DEFAULT if client_auth else None,
            )
        except httpx.HTTPError as exc:
            raise _transport_error(exc, first_request=first_request) from exc

    async def _raise_for_stream_status(self, response: httpx.Response) -> None:
        """Read an error response's (small, JSON) body and raise the mapped
        error. Safe to read in full here, unlike the success path: this only
        runs for a >=400 status, whose body is an API error document."""
        try:
            await response.aread()
            payload = response.json()
        except (ValueError, httpx.HTTPError):
            payload = {}
        raise_for_status(response.status_code, payload, redact_server_text=self._redact_server_text)

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        response = await self._request(method, path, params=params, json_body=json_body)
        return self._parse_json(response)

    def _parse_json(self, response: httpx.Response) -> dict[str, Any]:
        try:
            return normalize_links(response.json())
        except ValueError as exc:
            raise OpenProjectServerError("OpenProject returned invalid JSON.") from exc

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
        content: bytes | None = None,
        headers: dict[str, str] | None = None,
        files: dict[str, Any] | None = None,
    ) -> httpx.Response:
        request = self._client.build_request(
            method, path, params=params, json=json_body, content=content, headers=headers, files=files
        )
        try:
            response = await self._client.send(request)
        except httpx.HTTPError as exc:
            raise _transport_error(exc, first_request=request) from exc

        if response.status_code >= 400:
            try:
                payload = response.json()
            except ValueError:
                payload = {}
            raise_for_status(response.status_code, payload, redact_server_text=self._redact_server_text)
        return response
