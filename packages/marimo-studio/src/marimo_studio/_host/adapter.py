"""`StudioAdapter`: bind marimo-export's drivers to Studio's host operations.

A host that serves Studio's operations, such as a view surface or a marimo
server running Studio's extension, answers value reads and widget writes
itself. The adapter claims those slots at priority 10, above marimo-export's
built-in `MarimoAdapter`:

- `values`: `StudioValueReader`, when the notebook permits
  `studio.value.read`.
- `inputs`: `MarimoWidgetDriver` over `StudioWidgetChannel`, when the
  notebook permits `studio.widget.read`. The channel sends only when the
  notebook also permits `studio.widget.send`, so a notebook that permits
  reads alone records its widget state and refuses writes.

When the host offers an operation that the notebook does not permit, the
adapter binds a `DeniedDriver`, so the read or write stays denied instead of
falling back to marimo's native mechanisms.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any
from urllib.parse import quote

import anyio
import msgspec
from marimo_export import ReadSpec, Rules, Transform, is_text
from marimo_export.host import (
    HostCapabilities,
    HostClient,
    HostError,
    MediaHandle,
    Revision,
    ValueMedia,
    ValueRead,
    WidgetState,
)
from marimo_export.host.experimental import (
    AdapterContext,
    DeniedDriver,
    HostDrivers,
    MarimoWidgetDriver,
    UnsupportedDriver,
    check_reads,
    deny_operation,
    validate_widget_request,
)
from marimo_export.values import Size

from marimo_studio._host import operations
from marimo_studio._host.values import DISPLAY_ACCEPT, Values, host_name
from marimo_studio._protocol import protocol

MEDIA_BYTES = 64 * 1024 * 1024
"""The bytes a read may answer with when its caller names no limit."""

ANY_SELECTOR = Values(any_selector=True)
"""The grant of a client that reads any selector, with no declared values
and no rules."""

_STUDIO_PROBLEM_PREFIX = "urn:marimo-studio:problem:"

# HTTP statuses that reject a command cleanly before it reaches the kernel.
_REFUSED = frozenset({400, 401, 403, 404, 409, 422, 501})


def _check_inline_size(mimetype: str, data: str, max_bytes: int) -> None:
    normalized = mimetype.partition(";")[0].strip().lower()
    if is_text(normalized):
        size = len(data.encode("utf-8"))
    else:
        prefix = f"data:{normalized};base64,"
        encoded = data[len(prefix) :] if data[: len(prefix)].lower() == prefix else data
        if len(encoded) > ((max_bytes + 2) // 3) * 4:
            raise HostError("too-large", "The host media exceeds the read limit.")
        try:
            size = len(base64.b64decode(encoded, validate=True))
        except ValueError:
            raise HostError(
                "invalid-response", "The host returned invalid base64 media."
            ) from None
    if size > max_bytes:
        raise HostError("too-large", "The host media exceeds the read limit.")


def _path(operation: operations.Operation, **parameters: str) -> str:
    return operations.route_path(operation, **parameters).removeprefix("/")


def require_operation(
    capabilities: HostCapabilities, operation: operations.Operation
) -> None:
    """Require an offered operation and the notebook's permission to use it."""
    if operation in capabilities.permitted:
        return
    if operation in capabilities.offered:
        deny_operation(operation)
    raise HostError("unsupported-operation", f"The host does not offer {operation}.")


def _wire_budget(max_bytes: int) -> int:
    # JSON may spend six bytes on one character of embedded text, and the
    # revision and handle need room when the value itself is empty.
    return min(max_bytes * 6 + 65536, 2**53 - 1)


# A selector's bracket index is at most this. A larger decimal token is a
# quoted key, which spells the same pointer token.
_MAX_INDEX = 2**53 - 1


def selector_name(variable: str, pointer: str) -> str:
    """The selector that reads `variable` at the RFC 6901 `pointer`, the name
    a host gives the value it selects."""
    steps = [variable]
    for token in pointer.split("/")[1:] if pointer else ():
        token = token.replace("~1", "/").replace("~0", "~")
        if token.isidentifier() and token.isascii() and not token.startswith("_"):
            steps.append(f".{token}")
        elif (
            token.isascii()
            and token.isdecimal()
            and (token == "0" or token[0] != "0")
            and int(token) <= _MAX_INDEX
        ):
            steps.append(f"[{token}]")
        else:
            steps.append(f"[{json.dumps(token, ensure_ascii=False)}]")
    return "".join(steps)


class StudioValueReader:
    """Read values through `studio.value.read`, and the bytes behind its
    handles through the host's media route.

    The route reads a value by name and carries no code. `values` holds the
    values and rules the host's grant gives the client, by default any
    selector and no rules.
    A read equal to a declared value's read asks for that value by name, so
    the host runs its transform and the view's rules where the value lives.
    A read without a transform asks for the host name of the selector its
    variable and pointer spell in its accept list, as `host_name` gives it.

    `check` refuses, before anything changes, every read the route would
    refuse: a transform that is not one of a declared value with the same
    variable, pointer, and accept list, rules other than the view's, a
    drawing size, and a name the client's grant does not resolve to the
    read.
    """

    def __init__(self, client: HostClient, values: Values = ANY_SELECTOR) -> None:
        self.client = client
        self._values = values

    def check(self, reads: Mapping[str, ReadSpec], rules: Sequence[Rules]) -> None:
        languages = {
            source.language
            for source in (
                *(
                    entry.read.transform
                    for entry in self._values.declared.values()
                    if entry.read.transform
                ),
                *self._values.rules,
            )
        }
        check_reads(reads, rules, languages=tuple(languages), features=("pointer",))
        if tuple(rules) != self._values.rules:
            raise HostError(
                "unsupported-operation",
                "studio.value.read applies the rules of the client's view, so a "
                "session reads with exactly those rules.",
            )
        for name, read in reads.items():
            selected = self._name(
                read.variable, read.pointer, read.transform, read.accept, name
            )
            granted = self._values.resolve(selected)
            if granted is None or (granted.read.variable, granted.read.pointer) != (
                read.variable,
                read.pointer,
            ):
                raise HostError(
                    "forbidden",
                    f"Read {name!r} asks for {selected}, which the client's view "
                    "does not grant.",
                )

    def _check_rules(self, rules: Sequence[Rules]) -> None:
        if rules and tuple(rules) != self._values.rules:
            raise HostError(
                "unsupported-operation",
                "studio.value.read applies the rules of the client's view.",
            )

    def _name(
        self,
        variable: str | None,
        pointer: str,
        transform: Transform | None,
        accept: Iterable[str],
        read_name: str | None = None,
    ) -> str:
        if variable is None:
            raise HostError(
                "unsupported-operation", "studio.value.read needs the variable's name."
            )
        read = ReadSpec(variable, pointer, transform, tuple(accept))
        for name, declared in self._values.declared.items():
            if declared.read == read:
                return name
        if transform is not None:
            subject = variable if read_name is None else repr(read_name)
            raise HostError(
                "unsupported-operation",
                f"Read {subject} has a transform the client's view does not "
                "declare for it, and studio.value.read runs the transforms of "
                "declared values only.",
            )
        return host_name(
            selector_name(variable, pointer), read.accept or DISPLAY_ACCEPT
        )

    async def read(
        self,
        notebook_id: str,
        variable_id: str,
        *,
        variable_name: str | None = None,
        revision: Revision | None = None,
        pointer: str = "",
        transform: Transform | None = None,
        accept: Iterable[str] = (),
        size: Size | None = None,
        rules: Sequence[Rules] = (),
        max_bytes: int = MEDIA_BYTES,
    ) -> ValueRead:
        if size is not None:
            raise HostError(
                "unsupported-operation",
                "The host value route does not accept a drawing size.",
            )
        accepted = tuple(accept)
        self._check_rules(rules)
        name = self._name(variable_name, pointer, transform, accepted)
        params = {"accept": ",".join(accepted)} if accepted else {}
        if revision is not None:
            params.update(
                execution_id=revision.execution_id, update=str(revision.update)
            )
        try:
            row = await self.client.request(
                "GET",
                _path(operations.VALUE_READ, notebook_id=notebook_id, name=name),
                params=params,
                max_bytes=_wire_budget(max_bytes),
            )
        except HostError as error:
            problem = error.problem
            kind = problem.get("type") if problem is not None else None
            if isinstance(kind, str) and kind.startswith(_STUDIO_PROBLEM_PREFIX):
                # The host client recognizes marimo's problem types. Use the
                # Studio type to give callers the specific read failure code.
                code = kind.removeprefix(_STUDIO_PROBLEM_PREFIX)
                raise HostError(
                    code,
                    f"The host returned HTTP {error.status} ({code}).",
                    status=error.status,
                    problem=problem,
                ) from error
            raise
        try:
            answer = msgspec.convert(row, protocol.ValueAnswer)
        except msgspec.ValidationError as error:
            raise HostError(
                "invalid-response", f"The host returned an invalid value: {error}"
            ) from error
        if answer.variable_id != variable_id:
            raise HostError("conflict", "The variable changed before the read.")
        seen = Revision(answer.revision.execution_id, answer.revision.update)
        if revision is not None and seen != revision:
            raise HostError("conflict", "The variable changed before the read.")
        content = answer.value
        metadata = content.metadata
        width, height = (
            (None, None)
            if isinstance(metadata, msgspec.UnsetType)
            else (metadata.width, metadata.height)
        )
        value: ValueMedia | MediaHandle
        if isinstance(content, protocol.ValueHandle):
            if content.size > max_bytes:
                raise HostError("too-large", "The media handle exceeds the read limit.")
            value = MediaHandle(
                content.media_id, content.mimetype, content.size, width, height
            )
        else:
            media = content.media
            _check_inline_size(media.mimetype, media.data, max_bytes)
            value = ValueMedia(media.mimetype, media.data, width, height)
        if accepted and answer.accepted not in accepted:
            raise HostError(
                "invalid-response", "The host returned an unrequested media type."
            )
        return ValueRead(variable_id, seen, value, answer.accepted)

    async def read_media(
        self, notebook_id: str, handle: MediaHandle, *, max_bytes: int = MEDIA_BYTES
    ) -> bytes:
        if handle.size > max_bytes:
            raise HostError("too-large", "The media handle exceeds the read limit.")
        path = (
            f"notebooks/{quote(notebook_id, safe='')}"
            f"/studio/media/{quote(handle.media_id, safe='')}"
        )
        async with self.client.response("GET", path) as response:
            mimetype = (
                response.headers.get("content-type", "")
                .partition(";")[0]
                .strip()
                .lower()
            )
            if mimetype != handle.mimetype:
                raise HostError(
                    "invalid-response", "The media type disagrees with the handle."
                )
            data = bytearray()
            async for part in response.aiter_bytes():
                if len(data) + len(part) > handle.size:
                    raise HostError(
                        "invalid-response", "The media exceeds its declared size."
                    )
                data.extend(part)
        if len(data) != handle.size:
            raise HostError(
                "invalid-response", "The media ended before its declared size."
            )
        return bytes(data)


class StudioWidgetChannel:
    """Read widget state through `studio.widget.read` and deliver widget
    requests through `studio.widget.send`, as `capabilities` grants them.

    An operation the notebook does not permit raises `forbidden`, and one the
    host does not offer raises `unsupported-operation`. The host keeps a
    receipt per `Idempotency-Key`, so a retried key returns the first answer.
    Pass the observed runtime ID to the host so it can reject a stale edit.
    """

    def __init__(self, client: HostClient, capabilities: HostCapabilities) -> None:
        self.client = client
        self.capabilities = capabilities

    async def read(self, notebook_id: str) -> WidgetState:
        require_operation(self.capabilities, operations.WIDGET_READ)
        try:
            with anyio.fail_after(self.client.timeout):
                row = await self.client.request(
                    "GET", _path(operations.WIDGET_READ, notebook_id=notebook_id)
                )
        except TimeoutError as error:
            raise HostError(
                "timeout", "Timed out reading the notebook's widgets."
            ) from error
        return WidgetState.from_record(row)

    async def send(
        self,
        notebook_id: str,
        request: dict[str, Any],
        *,
        key: str,
        runtime_id: str | None = None,
        submitted: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        require_operation(self.capabilities, operations.WIDGET_SEND)
        validate_widget_request(request)
        try:
            answer = await self.client.request(
                "POST",
                _path(operations.WIDGET_SEND, notebook_id=notebook_id),
                params={"runtime_id": runtime_id} if runtime_id is not None else None,
                body=request,
                key=key,
            )
        except HostError as error:
            if (
                submitted is not None
                and error.status not in _REFUSED
                and error.code != "closed"
            ):
                submitted()
            raise
        except BaseException:
            if submitted is not None:
                submitted()
            raise
        if submitted is not None:
            submitted()
        return answer


def read_backend(
    client: HostClient, offered: frozenset[str], operation: operations.Operation
) -> operations.Operation | None:
    """Choose the backend before applying a particular notebook's permissions.

    A host without the native operation reads through `runtime.execute`,
    unless its discovery record names an engine other than marimo. Each read
    then resolves its driver against the notebook's runtime, and
    marimo-export binds the scratch reader only to a runtime that reports a
    marimo version or a host whose discovery record names it marimo.
    """
    if operation in offered:
        return operation
    if (
        operation in (operations.VALUE_READ, operations.LENS_READ)
        and client.name in (None, "marimo")
        and operations.RUNTIME_EXECUTE in offered
    ):
        return operations.RUNTIME_EXECUTE
    return None


class StudioAdapter:
    """Bind Studio's value and widget operations ahead of marimo's own.

    `values` holds the values and rules the host's grant gives the client,
    as `StudioValueReader` takes them.
    """

    name = "marimo-studio"
    priority = 10

    def __init__(self, values: Values = ANY_SELECTOR) -> None:
        self._values = values

    def bind(self, context: AdapterContext) -> HostDrivers:
        client = context.client
        offered = context.capabilities.offered
        permitted = context.capabilities.permitted
        backend = read_backend(client, offered, operations.VALUE_READ)
        values: StudioValueReader | DeniedDriver | UnsupportedDriver | None = None
        if backend is None:
            values = UnsupportedDriver(operations.VALUE_READ)
        elif backend not in permitted:
            values = DeniedDriver(backend)
        elif backend == operations.VALUE_READ:
            values = StudioValueReader(client, self._values)
        inputs: MarimoWidgetDriver | DeniedDriver | None = None
        if operations.WIDGET_READ in permitted:
            channel = StudioWidgetChannel(client, context.capabilities)
            inputs = MarimoWidgetDriver(context, channel)
        elif {operations.WIDGET_READ, operations.WIDGET_SEND} & offered:
            denied = (
                operations.WIDGET_READ
                if operations.WIDGET_READ in offered
                else operations.WIDGET_SEND
            )
            inputs = DeniedDriver(denied)
        return HostDrivers(inputs=inputs, values=values)
