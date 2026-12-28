"""Carry a request to the upstream host and its reply back, as bytes."""

from __future__ import annotations

from urllib.parse import parse_qsl, urlencode

import msgspec

from marimo_studio._host.capability import Scope, Send
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import Forward, Reply

# The upstream event kind of marimo's own notifications.
_INTERNAL_KIND = "marimo"

# The Studio token and cookies authenticate a client to Studio and never
# reach the upstream host, whose connection sends its own credential. A
# browser's origin and fetch metadata describe the page's relation to Studio.
_REQUEST_DROPPED = frozenset({b"authorization", b"cookie", b"origin", b"referer"})
_REQUEST_DROPPED_PREFIX = b"sec-fetch-"
# Studio answers no cross-origin request, whatever the upstream host says.
_RESPONSE_DROPPED_PREFIX = b"access-control-"


def request_of(scope: Scope, path: str, body: bytes, *, encoded: bool) -> Forward:
    """The upstream request for `scope`, at `path` below the API base.
    Without `encoded`, it asks for an answer without a content encoding, so
    the gateway can read it."""
    headers = [
        (name.decode("latin-1"), value.decode("latin-1"))
        for name, value in scope["headers"]
        if name.lower() not in _REQUEST_DROPPED
        and not name.lower().startswith(_REQUEST_DROPPED_PREFIX)
        and (encoded or name.lower() != b"accept-encoding")
    ]
    if not encoded:
        headers.append(("accept-encoding", "identity"))
    return Forward(
        method=scope["method"],
        path=path,
        query=scope.get("query_string", b"").decode("latin-1"),
        headers=tuple(headers),
        body=body,
    )


def stream_query(query: str, *, widgets: bool) -> str | protocol.InvalidRequestProblem:
    """The upstream query of an event stream a client opens with `query`.

    `marimo` names no kind of Studio's contract, so a `kinds` list that names
    it is refused. When `widgets` enables widget notification translation,
    `kinds` that select `custom` also select `marimo`. Hosts with native
    widgets already send their messages as `custom` events.
    """
    pairs = parse_qsl(query, keep_blank_values=True)
    kinds = [
        kind for name, value in pairs if name == "kinds" for kind in value.split(",")
    ]
    if _INTERNAL_KIND in kinds:
        return protocol.InvalidRequestProblem(
            detail=f"kinds lists {_INTERNAL_KIND}, which is not an event kind"
        )
    if not widgets or "custom" not in kinds:
        return query
    return urlencode(
        [
            (name, f"{value},{_INTERNAL_KIND}" if name == "kinds" else value)
            for name, value in pairs
        ]
    )


def response_headers(
    reply: Reply, *, dropped: frozenset[bytes] = frozenset()
) -> list[tuple[bytes, bytes]]:
    """The reply's headers to send downstream, without `dropped` ones."""
    headers: list[tuple[bytes, bytes]] = []
    for name, value in reply.headers:
        key = name.lower().encode("latin-1")
        if key in dropped or key.startswith(_RESPONSE_DROPPED_PREFIX):
            continue
        headers.append((key, value.encode("latin-1")))
    return headers


async def pass_through(reply: Reply, send: Send) -> None:
    """Answer with the reply's status, headers, and body bytes unchanged."""
    await send(
        {
            "type": "http.response.start",
            "status": reply.status,
            "headers": response_headers(reply),
        }
    )
    async for chunk in reply.body:
        await send({"type": "http.response.body", "body": chunk, "more_body": True})
    await send({"type": "http.response.body", "body": b""})


async def send_answer(send: Send, status: int, answer: msgspec.Struct) -> None:
    """Answer with `status` and one record as JSON."""
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"cache-control", b"no-store"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": msgspec.json.encode(answer)})
