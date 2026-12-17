"""Inspect a saved notebook with what one run of it on a marimo host produced."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from functools import partial
from pathlib import Path

from marimo_studio._notebook.inspection import inspect_notebook_generation
from marimo_studio._notebook.ports import (
    RUNTIME_TIMEOUT,
    LiveNotebookRunner,
    check_runtime_timeout,
)
from marimo_studio._notebook.records import (
    CellSelector,
    InspectionContext,
    InspectionResult,
)
from marimo_studio._notebook.source_generation import (
    require_notebook_source_generation,
)


async def inspect_runtime(
    notebook: Path,
    *,
    include_code: bool = False,
    selectors: tuple[CellSelector, ...] = (),
    output_expressions: bool = False,
    context: InspectionContext = "selected",
    limit: int | None = None,
    runtime_timeout: float = RUNTIME_TIMEOUT,
    run_notebook: LiveNotebookRunner,
) -> InspectionResult:
    """Return saved cells with their latest execution on a marimo host.

    Raises `ConfigurationError` when the notebook changes during inspection.
    """
    check_runtime_timeout(runtime_timeout)
    result, generation = await asyncio.to_thread(
        partial(
            inspect_notebook_generation,
            notebook,
            include_code=include_code,
            selectors=selectors,
            output_expressions=output_expressions,
            context=context,
            limit=limit,
        )
    )
    path = result.notebook.path
    run = await run_notebook(path, timeout=runtime_timeout)
    await asyncio.to_thread(require_notebook_source_generation, path, generation)
    return replace(result, runtime=run)
