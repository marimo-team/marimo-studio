"""The check the command line and the Python API share."""

from __future__ import annotations

import asyncio
from pathlib import Path

from marimo_studio._notebook.ports import (
    RUNTIME_TIMEOUT,
    LiveNotebookRunner,
    check_runtime_timeout,
)
from marimo_studio._views.validation.records import CheckReport
from marimo_studio._views.validation.service import validate_studio
from marimo_studio._workspace.config import load_studio
from marimo_studio._workspace.view_owners import require_view_generations


async def validate_workspace(
    path: Path,
    *,
    view: str | None = None,
    runtime_timeout: float = RUNTIME_TIMEOUT,
    run_notebook: LiveNotebookRunner | None = None,
    expected_catalog_generation: str | None = None,
    expected_generation: str | None = None,
) -> CheckReport:
    """Check the views of the workspace `path` names. `run_notebook` runs its
    notebooks to check what the views read as well."""
    check_runtime_timeout(runtime_timeout)
    studio = await asyncio.to_thread(load_studio, path)
    require_view_generations(
        studio,
        view,
        expected_catalog_generation=expected_catalog_generation,
        expected_generation=expected_generation,
    )
    revalidate_owner = (
        expected_catalog_generation is not None or expected_generation is not None
    )
    expected_generations = (
        {view: expected_generation}
        if view is not None and expected_generation is not None
        else None
    )
    report = await validate_studio(
        studio,
        view_name=view,
        expected_generations=expected_generations,
        run_notebook=run_notebook,
        runtime_timeout=runtime_timeout,
    )
    if revalidate_owner:
        current = await asyncio.to_thread(load_studio, path)
        require_view_generations(
            current,
            view,
            expected_catalog_generation=expected_catalog_generation,
            expected_generation=expected_generation,
        )
    return report
