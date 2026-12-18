"""Read a variable through the host driver at the revision the view observed.

A failure that carries a problem keeps its title, status, detail, and the
members of a failed read: `path`, `value_type`, `accept`, `available`, and
`fix`. Studio assigns its own problem types to marimo-export's value read
failures. The statuses are `invalid-request` 400 for a transform or rules
source that does not load, `not-found` 404, `not-acceptable` 406,
`nondeterministic` 409, `too-large` 413, and `read-failed` 500 for a
transform, rule, or pointer step that raised.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import anyio
import msgspec
from marimo_export import ReadSpec, Rules
from marimo_export.host import HostClient, MediaHandle, Revision
from marimo_export.host import HostError as ClientError
from marimo_export.host.experimental import require_driver, resolve_drivers
from marimo_export.recording import MediaValue

from marimo_studio._capabilities.values.port import ReadInfo, ValueUnavailable
from marimo_studio._host.adapter import MEDIA_BYTES
from marimo_studio._host.errors import (
    Closed,
    Forbidden,
    HostError,
    Invalid,
    NoRuntime,
    NotFound,
    Rejected,
    TimedOut,
    Unauthorized,
    Unreachable,
    Unsupported,
    ValueProblem,
)
from marimo_studio._protocol import protocol


class ClientValueReader:
    """A `ValueReader` over `client`, which holds nothing between reads that
    Studio relies on. `max_bytes` bounds a value's bytes, 64 MiB by default."""

    def __init__(self, client: HostClient, *, max_bytes: int | None = None) -> None:
        self._client = client
        self._max_bytes = max_bytes

    async def read(
        self,
        notebook_id: protocol.NotebookId,
        spec: ReadSpec,
        *,
        rules: Sequence[Rules] = (),
        revision: protocol.Revision | None = None,
    ) -> tuple[ReadInfo, MediaValue]:
        budget = MEDIA_BYTES if self._max_bytes is None else self._max_bytes
        try:
            client = self._client
            drivers = await resolve_drivers(client, notebook_id)
            if drivers.values is None:
                raise Unsupported(
                    "Studio reads values through runtime.execute only in a "
                    "runtime that reports its marimo version. Start the "
                    "notebook's runtime, or use a host that serves "
                    "studio.value.read."
                )
            reader = require_driver(drivers.values, "read notebook values")
            reader.check({spec.variable: spec}, rules)
            snapshot = await client.snapshot(notebook_id, kinds=("variable",))
            variables = (
                msgspec.convert(event.data, protocol.VariableMessage).variable
                for event in snapshot
                if event.kind == "variable"
            )
            variable = next(
                (item for item in variables if item.name == spec.variable), None
            )
            if variable is None:
                raise NotFound(f"The notebook has no variable {spec.variable!r}.")
            actual = variable.revision
            if revision is not None and revision != actual:
                raise ValueUnavailable("The variable changed before the read.")
            expected = Revision(actual.execution_id, actual.update)
            with anyio.fail_after(client.timeout):
                answer = await reader.read(
                    notebook_id,
                    variable.id,
                    variable_name=spec.variable,
                    revision=expected,
                    pointer=spec.pointer,
                    transform=spec.transform,
                    accept=spec.accept,
                    size=spec.size,
                    rules=rules,
                    max_bytes=budget,
                )
                if answer.variable_id != variable.id or answer.revision != expected:
                    raise ValueUnavailable("The variable changed during the read.")
                content = answer.content
                data = (
                    await reader.read_media(notebook_id, content, max_bytes=budget)
                    if isinstance(content, MediaHandle)
                    else content.decoded()
                )
            info = ReadInfo(variable.id, actual, answer.accepted)
            return info, MediaValue(
                content.mimetype, len(data), data, content.width, content.height
            )
        except msgspec.ValidationError as error:
            raise Unreachable(
                f"The host returned an invalid variable: {error}"
            ) from error
        except TimeoutError as error:
            raise TimedOut("The host timed out reading a value.") from error
        except ClientError as error:
            raise self._error(error) from error

    def _error(self, error: ClientError) -> HostError:
        """The reader's error for a failure the client reports."""
        message = str(error)
        problem = error.problem
        stated = problem.get("detail") if problem is not None else None
        detail = stated if isinstance(stated, str) and stated else message
        match error.code:
            case "unauthorized":
                return Unauthorized(message)
            case "not-found":
                return NotFound(detail)
            case "no-runtime":
                return NoRuntime(detail)
            case "conflict":
                return ValueUnavailable(detail)
            case "forbidden":
                return Forbidden(detail)
            case "unsupported-operation":
                return Unsupported(detail)
            case "invalid-request":
                return Invalid(detail)
            case "timeout":
                return TimedOut(message)
            case "closed":
                return Closed(message)
        if problem is not None:
            answered = _value_problem(problem)
            if error.code in {
                "not-acceptable",
                "nondeterministic",
                "too-large",
                "read-failed",
            }:
                answered = msgspec.structs.replace(
                    answered, type=f"urn:marimo-studio:problem:{error.code}"
                )
            if answered.status >= 500:
                return Unreachable(message, answered)
            return Rejected(answered)
        match error.code:
            case "too-large":
                return Rejected(
                    ValueProblem(
                        type="urn:marimo-studio:problem:too-large",
                        title="Content too large",
                        status=413,
                        detail=message,
                    )
                )
        return Unreachable(message)


def _value_problem(problem: Mapping[str, object]) -> ValueProblem:
    fields = {
        key: value
        for key, value in problem.items()
        if key in _VALUE_PROBLEM_FIELDS and value is not None
    }
    return msgspec.convert(fields, ValueProblem)


_VALUE_PROBLEM_FIELDS = frozenset(ValueProblem.__struct_fields__)
