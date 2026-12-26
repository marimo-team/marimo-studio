"""Notebook inspection and runtime ports."""

from __future__ import annotations

from collections.abc import Collection
from pathlib import Path
from typing import Protocol

from marimo_studio._notebook.records import (
    NotebookRun,
    NotebookSpec,
    ValueRequest,
)

RUNTIME_TIMEOUT = 60.0
"""Seconds a notebook run and its value reads may take by default."""

MAX_RUNTIME_TIMEOUT = 300.0
"""The longest deadline a caller may give a notebook run."""


def check_runtime_timeout(timeout: float) -> None:
    """Refuse a notebook run deadline outside (0, MAX_RUNTIME_TIMEOUT]."""
    if not 0 < timeout <= MAX_RUNTIME_TIMEOUT:
        raise ValueError(
            "runtime_timeout must be a finite number greater than 0 and at most "
            f"{MAX_RUNTIME_TIMEOUT:g}"
        )


class LiveNotebookRunner(Protocol):
    """Report one notebook's results on a marimo host.

    ``path`` is the saved notebook, or None for a notebook that only a running
    host has. ``source`` is its name in its workspace. The results of a
    running host that serves ``path`` are read as they are.
    When no cell has run in its live runtime, or no host serves ``path``, the
    runner starts a host and runs every cell once there. It releases everything
    it started before it returns. It reads each of ``values`` from the results,
    all within ``timeout`` seconds.

    Raises ``NoHostRecordError`` when a started host publishes no record,
    ``ConfigurationError`` when several running hosts serve ``path``,
    ``RuntimeTimeoutError`` past the deadline, and ``ProtocolError`` when the
    host fails a call or cannot run the cells.
    """

    async def __call__(
        self,
        path: Path | None,
        *,
        source: str | None = None,
        values: Collection[ValueRequest] = (),
        timeout: float = RUNTIME_TIMEOUT,
    ) -> NotebookRun: ...


class NotebookInspector(Protocol):
    """Read the static graph for one marimo notebook.

    When ``source`` is given, the inspector compiles it as the content of
    ``path``. Otherwise it reads the saved notebook once.
    """

    def __call__(
        self,
        path: str | Path,
        *,
        include_code: bool = False,
        source: str | None = None,
    ) -> NotebookSpec: ...
