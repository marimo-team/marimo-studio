"""Read the bytes of a value at a notebook variable's revision."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from marimo_export import ReadSpec, Rules
from marimo_export.recording import MediaValue

from marimo_studio._host.errors import Conflict
from marimo_studio._protocol import protocol


@dataclass(frozen=True)
class ReadInfo:
    variable_id: protocol.ItemId
    revision: protocol.Revision
    accepted: str


class ValueUnavailable(Conflict):
    """The variable no longer matches the requested revision."""


class ValueReader(Protocol):
    """Read one value of a notebook.

    Owner: the values `compose`, for as long as the gateway serves. Safe for
    concurrent calls. Raises `NotFound` for a variable the notebook does not
    bind and a pointer that selects nothing, `Invalid` for a transform or
    rules source that does not load, `NoRuntime`, `ValueUnavailable` for a
    revision mismatch, `Rejected` with the host's
    problem for a value with no representation in an accepted type
    (`not-acceptable` 406), one beyond the read limit in each (`too-large`
    413), or a transform or rules that gave different bytes for one revision
    (`nondeterministic` 409), `Unreachable` with the host's `read-failed`
    problem for a transform, rule, or pointer step that raised,
    `Unsupported` for a transform or rules language the host cannot run,
    `Uncertain` when the upstream outcome is unknown, and `Closed`.
    Cancelling a read cancels the upstream run it started.
    """

    async def read(
        self,
        notebook_id: protocol.NotebookId,
        spec: ReadSpec,
        *,
        rules: Sequence[Rules] = (),
        revision: protocol.Revision | None = None,
    ) -> tuple[ReadInfo, MediaValue]:
        """Read the value `spec` selects, represented with `rules` first."""
        ...
