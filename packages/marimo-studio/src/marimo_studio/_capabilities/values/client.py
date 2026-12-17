"""`ClientValueReader`: read values with marimo-export's `read`.

`read` reads through the value reader the client's adapters bind for the
notebook: marimo-export's `MarimoAdapter` answers with the read program
through `runtime.execute`, under Studio's private request keys, and
`StudioAdapter` forwards to a host that serves `studio.value.read`. It
resolves a handle in its answer to bytes, so the gateway issues its own
handle for the surface that read the value.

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

import msgspec
from marimo_export import ReadSpec, Rules, read
from marimo_export.host import HostClient
from marimo_export.host import HostError as ClientError
from marimo_export.recording import MediaValue, ReadInfo

from marimo_studio._capabilities.values.port import ValueUnavailable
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
    ) -> tuple[ReadInfo, MediaValue]:
        budget = MEDIA_BYTES if self._max_bytes is None else self._max_bytes
        try:
            return await read(
                self._client, notebook_id, spec, rules=rules, max_bytes=budget
            )
        except ClientError as error:
            raise self._error(error) from error

    def _error(self, error: ClientError) -> HostError:
        """The reader's error for a failure the client reports."""
        message = str(error)
        problem = error.problem
        stated = problem.get("detail") if problem is not None else None
        detail = stated if isinstance(stated, str) and stated else message
        match error.code:
            case "not-found":
                return NotFound(detail)
            case "no-runtime":
                return NoRuntime(detail)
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
            case "conflict":
                return ValueUnavailable(message)
        return Unreachable(message)


def _value_problem(problem: Mapping[str, object]) -> ValueProblem:
    fields = {
        key: value
        for key, value in problem.items()
        if key in _VALUE_PROBLEM_FIELDS and value is not None
    }
    return msgspec.convert(fields, ValueProblem)


_VALUE_PROBLEM_FIELDS = frozenset(ValueProblem.__struct_fields__)
