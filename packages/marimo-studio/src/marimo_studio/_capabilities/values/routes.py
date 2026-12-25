"""`studio.value.read` on the gateway.

The gateway has already authorized the operation for the caller's surface.
The handler resolves the name through the caller's grant: a name its view
does not declare is `forbidden`. A declared value reads with the view's
transform and rules, in the media types the request asks for. A value whose
declaration lists `accept` answers in the types both lists allow, and
`not-acceptable` when they share none. Text up to `EMBED_BYTES` is embedded, and other
bytes stay in the media store behind a handle of the caller's surface. The
handler reports the HTML of each control an export sets, whose state the
export then reads.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from urllib.parse import parse_qsl

import msgspec
from marimo_export import is_text
from marimo_export.values import MAX_ACCEPTED_MEDIA_TYPES, normalize_accept
from msgspec import UNSET

from marimo_studio._capabilities.values.port import ValueReader, ValueUnavailable
from marimo_studio._host import operations
from marimo_studio._host.capability import Caller, Handler, Receive, Scope, Send
from marimo_studio._host.errors import Forbidden, Invalid, Rejected, ValueProblem
from marimo_studio._host.media import MediaStore, Origin
from marimo_studio._host.values import shared_types
from marimo_studio._protocol import protocol
from marimo_studio._protocol.routes import Route

EMBED_BYTES = 1_000_000
"""The largest text value the response embeds."""


def routes(reader: ValueReader, media: MediaStore) -> Mapping[Route, Handler]:
    """The handler of the read route, reading through `reader`."""

    async def read(caller: Caller, scope: Scope, _receive: Receive, send: Send) -> None:
        parameters = scope["path_params"]
        notebook_id = protocol.NotebookId(parameters["notebook_id"])
        name = parameters["name"]
        query = _query(scope)
        requested = _accepted(query.get("accept") or "")
        expected = _revision(query)
        declared = caller.grant.values.resolve(name)
        if declared is None:
            raise Forbidden(f"This view does not declare the value {name}")
        spec = declared.read
        if requested and declared.fixed_accept:
            accept = shared_types(declared, requested)
            if not accept:
                raise Rejected(
                    ValueProblem(
                        type="urn:marimo-studio:problem:not-acceptable",
                        status=406,
                        title="Not acceptable",
                        available=spec.accept,
                        detail=f"{name} answers in {', '.join(spec.accept)}.",
                    )
                )
            spec = replace(spec, accept=accept)
        elif requested:
            spec = replace(spec, accept=requested)
        info, value = await reader.read(
            notebook_id, spec, rules=caller.grant.values.rules, revision=expected
        )
        metadata = (
            UNSET
            if value.width is None or value.height is None
            else protocol.MediaMetadata(height=value.height, width=value.width)
        )
        content: protocol.ValueMedia | protocol.ValueHandle
        variable_id = info.variable_id
        revision = info.revision
        if expected is not None and expected != revision:
            raise ValueUnavailable("The variable changed during the read.")
        if (
            spec.variable in caller.grant.values.roots
            and not spec.pointer
            and spec.transform is None
            and value.mimetype == "text/html"
        ):
            caller.answered.control(
                notebook_id,
                spec.variable,
                revision.execution_id,
                protocol.Media(
                    data=value.bytes.decode("utf-8", "replace"), mimetype=value.mimetype
                ),
            )
        text = _text(value.mimetype, value.bytes)
        if text is not None:
            content = protocol.ValueMedia(
                media=protocol.Media(data=text, mimetype=value.mimetype),
                metadata=metadata,
            )
        else:
            origin = Origin(caller.surface, notebook_id, variable_id, revision)
            content = protocol.ValueHandle(
                media_id=media.put(origin, value.mimetype, value.bytes),
                mimetype=value.mimetype,
                size=value.size,
                metadata=metadata,
            )
        body = msgspec.json.encode(
            protocol.ValueAnswer(
                accepted=info.accepted,
                revision=revision,
                value=content,
                variable_id=variable_id,
            )
        )
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"cache-control", b"no-store"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    return {operations.ROUTE_BY_OPERATION[operations.VALUE_READ]: read}


def _text(mimetype: str, data: bytes) -> str | None:
    """The value as text to embed, or None for bytes behind a handle."""
    if not is_text(mimetype) or len(data) > EMBED_BYTES:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _query(scope: Scope) -> dict[str, str]:
    query: dict[str, str] = {}
    for name, value in parse_qsl(
        scope.get("query_string", b"").decode("latin-1"), keep_blank_values=True
    ):
        if name in query:
            raise Invalid(f"{name} is given more than once")
        query[name] = value
    return query


def _revision(query: Mapping[str, str]) -> protocol.Revision | None:
    if "execution_id" not in query and "update" not in query:
        return None
    execution = query.get("execution_id")
    update = query.get("update", "")
    if not execution or not update:
        raise Invalid("A revision requires both execution_id and update.")
    if (
        len(update) > 16
        or not update.isascii()
        or not update.isdecimal()
        or (len(update) > 1 and update.startswith("0"))
        or int(update) > 2**53 - 1
    ):
        raise Invalid("Use a nonnegative safe integer for update.")
    return protocol.Revision(
        execution_id=protocol.ExecutionId(execution), update=int(update)
    )


def _accepted(accept: str) -> tuple[str, ...]:
    """The media types of an `accept` parameter in order, lowercased and
    without parameters. Raises `Invalid` for an entry that is not a media
    type, or more than `MAX_ACCEPTED_MEDIA_TYPES` of them."""
    accepted: list[str] = []
    for entry in accept.split(","):
        media_type = entry.split(";")[0].strip().lower()
        if not media_type or media_type in accepted:
            continue
        try:
            normalize_accept((media_type,))
        except ValueError:
            raise Invalid(
                f"accept lists {media_type!r}, which is not a media type."
            ) from None
        accepted.append(media_type)
    if len(accepted) > MAX_ACCEPTED_MEDIA_TYPES:
        raise Invalid(f"accept lists more than {MAX_ACCEPTED_MEDIA_TYPES} media types.")
    return tuple(accepted)
