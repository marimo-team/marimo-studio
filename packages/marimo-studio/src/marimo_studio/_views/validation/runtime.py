"""Validate view projections against a run of each notebook they read."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Literal

from marimo_export import Rules

from marimo_studio._notebook.inspection import inspect_cells
from marimo_studio._notebook.ports import LiveNotebookRunner, NotebookInspector
from marimo_studio._notebook.records import (
    CellRef,
    CellRun,
    CellSpec,
    NotebookRun,
    NotebookSpec,
    ValueAnswer,
    ValueFailure,
    ValueFailureReason,
    ValueRequest,
)
from marimo_studio._views.project_inspection import inspect_view_project_sync
from marimo_studio._views.projections.resolution import ResolvedProjection
from marimo_studio._views.projections.studio import ResolvedStudio, resolve_studio
from marimo_studio._views.validation.check_results import (
    error_result,
    projection_results,
    runtime_cell_details,
    runtime_output_hint,
    runtime_projection_details,
    runtime_value_hint,
    selected_views,
)
from marimo_studio._views.validation.check_results import (
    source_location as location,
)
from marimo_studio._views.validation.records import CheckResult
from marimo_studio._workspace.metadata import lacks_listed_package
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio.errors import MarimoStudioError, ViewNotFoundError
from marimo_studio.view_providers._artifact_sites import ArtifactSite, inspection_sites

ProjectedKind = Literal["value", "output"]
Bindings = list[tuple[str, ResolvedProjection]]

_CODES: Mapping[ProjectedKind, Mapping[ValueFailureReason, str]] = {
    "value": {
        "missing": "missing-variable",
        "not-found": "value-path-unavailable",
        "too-large": "value-too-large",
        "unavailable": "not-json-serializable",
    },
    "output": {
        "missing": "missing-variable",
        "not-found": "value-path-unavailable",
        "too-large": "output-too-large",
        "unavailable": "output-format-error",
    },
}


def value_request(
    projection: ResolvedProjection, rules: tuple[Rules, ...] = ()
) -> ValueRequest:
    """The read a page or render makes for a value or output projection,
    with the view's `rules`."""
    assert projection.read is not None
    return ValueRequest(projection.read, rules)


async def run_runtime_checks(
    studio: StudioWorkspace,
    *,
    inspect_notebook: NotebookInspector,
    view_name: str | None,
    run_notebook: LiveNotebookRunner,
    timeout: float,
    published_sites: Mapping[str, tuple[ArtifactSite, ...]] | None = None,
) -> tuple[CheckResult, ...]:
    """Check the projections of the selected views against a run of each
    notebook they read. A notebook that fails leaves the others checked."""
    try:
        if view_name is not None and view_name not in studio.views:
            raise ViewNotFoundError(view_name, available=tuple(studio.views))
        view_names = (view_name,) if view_name is not None else tuple(studio.views)
        if published_sites is None:
            inspections = await asyncio.gather(
                *(
                    asyncio.to_thread(inspect_view_project_sync, studio.views[name])
                    for name in view_names
                )
            )
            published_sites = {
                name: inspection_sites(inspection)
                for name, inspection in zip(view_names, inspections, strict=True)
            }
        read = [
            source
            for source in studio.sources
            if any(source in studio.views[name].sources for name in view_names)
        ]
        results: list[CheckResult] = []
        running: dict[str | None, NotebookSpec] = {}
        for source in read:
            if studio.sources[source].notebook is None:
                listed = await _run(studio, source, run_notebook, (), timeout)
                if isinstance(listed, CheckResult):
                    results.append(listed)
                else:
                    running[source] = inspect_cells(Path(str(source)), listed.listed)
        resolved = await asyncio.to_thread(
            resolve_studio,
            studio,
            inspect_notebook=inspect_notebook,
            view_name=view_name,
            published_sites=published_sites,
            running=running,
        )
        selected = selected_views(resolved, view_name)
    except MarimoStudioError as error:
        return (error_result("runtime", error, studio),)

    diagnostics = projection_results(resolved, selected)
    if any(result.status == "fail" for result in diagnostics):
        return (*results, *diagnostics)
    for source in read:
        if source in resolved.notebooks:
            results += await _source_results(
                studio, resolved, source, selected, run_notebook, timeout
            )
    if not results:
        results.append(CheckResult("runtime", "pass", "Notebook run completed"))
    return tuple(results)


async def _run(
    studio: StudioWorkspace,
    source: str | None,
    run_notebook: LiveNotebookRunner,
    requests: tuple[ValueRequest, ...],
    timeout: float,
) -> NotebookRun | CheckResult:
    """The results of one source's notebook, or the check that says why it has
    none."""
    notebook = studio.sources[source].notebook
    try:
        return await run_notebook(
            notebook, source=source, values=requests, timeout=timeout
        )
    except MarimoStudioError as error:
        return error_result("runtime", error, studio, notebook=source)
    except Exception as error:
        return CheckResult(
            "runtime",
            "fail",
            f"Notebook runtime check failed: {error}",
            code="runtime-check-failed",
            details={"source": location(notebook or studio.path)},
            notebook=source,
        )


async def _source_results(
    studio: StudioWorkspace,
    resolved: ResolvedStudio,
    source: str | None,
    selected: tuple[str, ...],
    run_notebook: LiveNotebookRunner,
    timeout: float,
) -> list[CheckResult]:
    cells: dict[str, ResolvedProjection] = {}
    projected: dict[ProjectedKind, dict[str, Bindings]] = {"value": {}, "output": {}}
    rules = {name: resolved.views[name].rules.get(source, ()) for name in selected}
    for name in selected:
        for projection in resolved.views[name].by_source.get(source, ()):
            target = projection.request.target
            if projection.kind == "cell":
                cells.setdefault(target, projection)
            elif projection.kind == "value":
                projected["value"].setdefault(target, []).append((name, projection))
            else:
                projected["output"].setdefault(target, []).append((name, projection))
    requests = tuple(
        dict.fromkeys(
            value_request(projection, rules[view])
            for targets in projected.values()
            for bindings in targets.values()
            for view, projection in bindings
        )
    )
    run = await _run(studio, source, run_notebook, requests, timeout)
    if isinstance(run, CheckResult):
        return [run]
    notebook = resolved.notebooks[source]
    failed: dict[CellRef, Bindings] = {}
    results = _cell_results(resolved, source, selected, cells, run, failed)
    for kind, targets in projected.items():
        results.extend(_projected_results(studio, kind, targets, run, rules, failed))
    results.extend(_failures(notebook, run, failed))
    return [replace(result, notebook=source) for result in results]


def _failures(
    notebook: NotebookSpec, run: NotebookRun, failed: Mapping[CellRef, Bindings]
) -> list[CheckResult]:
    """One `cell-execution-error` for each cell that failed first, with its line
    in the notebook and what it leaves the page without. The cells that needed
    it did not run, and repeat its error."""
    cells = notebook.by_ref()
    origins: dict[CellRef, Bindings] = {}
    for ref, bindings in failed.items():
        origins.setdefault(_origin(notebook, run, cells[ref]), []).extend(bindings)
    results: list[CheckResult] = []
    for ref, bindings in origins.items():
        cell = cells[ref]
        error = run.cells[ref].errors[0]
        label = cell.name or f"cell {cell.index}"
        targets = [
            target
            for target in dict.fromkeys(item.request.target for _, item in bindings)
            if target != label
        ]
        needs = f" The page needs it for {', '.join(targets)}." if targets else ""
        ended = "raised" if run.cells[ref].outcome == "failed" else "did not run:"
        results.append(
            CheckResult(
                f"runtime-cell:{label}",
                "fail",
                f"Cell {label!r} at line {cell.source.start_line} of "
                f"{notebook.path.name} {ended} {error.rstrip('.')}.{needs}",
                code="cell-execution-error",
                details=runtime_cell_details(
                    notebook.path,
                    label,
                    cell,
                    "Check again with --sandbox, which installs the packages the "
                    "notebook's script header lists."
                    if run.unsandboxed and lacks_listed_package(notebook.path, error)
                    else "Fix the cell in marimo, then check again.",
                    projection="cell",
                    views=tuple(dict.fromkeys(view for view, _ in bindings)),
                ),
            )
        )
    return results


def _origin(notebook: NotebookSpec, run: NotebookRun, cell: CellSpec) -> CellRef:
    """The cell that raised the error that kept `cell` from its result: the
    first in the notebook when several did, or `cell` itself without one."""
    raised = [
        ancestor
        for ancestor in (cell, *_ancestors(notebook, cell))
        if (found := run.cells.get(ancestor.ref)) is not None
        and found.outcome == "failed"
    ]
    return min(raised, key=lambda item: item.index, default=cell).ref


def _ancestors(notebook: NotebookSpec, cell: CellSpec) -> Iterator[CellSpec]:
    """Every cell that `cell` needs, directly or through another."""
    cells = notebook.by_ref()
    seen: set[CellRef] = set()
    pending = list(cell.upstream)
    while pending:
        ref = pending.pop()
        if ref not in seen:
            seen.add(ref)
            yield cells[ref]
            pending.extend(cells[ref].upstream)


def _cell_failure(
    notebook: NotebookSpec,
    cell: CellSpec,
    run: CellRun | None,
) -> tuple[str, str, str] | None:
    """The code, message, and hint of a projected cell that raised nothing and
    has no result."""
    if cell.config.disabled:
        return (
            "cell-disabled",
            "Projected cell is disabled",
            "Enable the cell in marimo or remove its projection.",
        )
    if any(ancestor.config.disabled for ancestor in _ancestors(notebook, cell)):
        return (
            "cell-disabled",
            "Projected cell has a disabled upstream dependency",
            "Enable the disabled upstream cell in marimo or remove this projection.",
        )
    if run is None:
        return (
            "cell-runtime-incomplete",
            "The running notebook holds no cell with this cell's saved source",
            "Save the notebook in marimo, then rerun the check.",
        )
    if run.errors:
        return None
    if run.status is None:
        return (
            "cell-runtime-incomplete",
            "Cell has not run",
            "Run the cell in marimo, then rerun the check.",
        )
    if run.outcome != "succeeded":
        return (
            "cell-runtime-incomplete",
            f"Cell ended in state {run.outcome or run.status}",
            "Run the cell to a terminal state, then rerun the check.",
        )
    if run.output is None:
        return ("projected-cell-empty", "Projected cell displays nothing", "")
    return None


def _cell_results(
    resolved: ResolvedStudio,
    source: str | None,
    selected: tuple[str, ...],
    projections: dict[str, ResolvedProjection],
    run: NotebookRun,
    failed: dict[CellRef, Bindings],
) -> list[CheckResult]:
    """One check per cell the page shows whole. `failed` collects one that
    raised, or that did not run because another did."""
    notebook = resolved.notebooks[source]
    cells = notebook.by_ref()
    results: list[CheckResult] = []
    for target, projection in sorted(projections.items()):
        cell = cells[projection.producer]
        cell_run = run.cells.get(cell.ref)
        name = f"runtime-cell:{target}"
        views = tuple(
            view
            for view in selected
            if any(
                item.kind == "cell" and item.request.target == target
                for item in resolved.views[view].by_source.get(source, ())
            )
        )
        failure = _cell_failure(notebook, cell, cell_run)
        if failure is None:
            assert cell_run is not None
            if cell_run.errors:
                failed.setdefault(cell.ref, []).extend(
                    (view, projection) for view in views
                )
            else:
                results.append(
                    CheckResult(name, "pass", f"Cell completed with {cell_run.output}")
                )
            continue
        code, message, hint = failure
        results.append(
            CheckResult(
                name,
                "fail",
                message,
                code=code,
                details=runtime_cell_details(
                    notebook.path,
                    target,
                    cell,
                    hint or _empty_cell_hint(cell),
                    projection="cell",
                    views=views,
                ),
            )
        )
    return results


def _empty_cell_hint(cell: CellSpec) -> str:
    definitions = tuple(name for name in cell.definitions if not name.startswith("_"))
    if len(definitions) == 1:
        return (
            f'Use <marimo-output value="{definitions[0]}"> to render the defined '
            "Python object. Keep <marimo-cell> when the complete cell displays the "
            "intended result."
        )
    if definitions:
        return (
            'Use <marimo-output value="..."> to render one of the cell\'s defined '
            "Python objects. Keep <marimo-cell> when the complete cell displays the "
            "intended result."
        )
    return (
        "Make the complete cell display the intended result or remove its projection."
    )


def _projected_results(
    studio: StudioWorkspace,
    kind: ProjectedKind,
    targets: dict[str, Bindings],
    run: NotebookRun,
    rules: Mapping[str, tuple[Rules, ...]],
    failed: dict[CellRef, Bindings],
) -> list[CheckResult]:
    """One check per projected target. A target whose defining cell failed
    gets none: `failed` collects it under that cell, which `_failures` reports
    once."""
    hint = runtime_value_hint if kind == "value" else runtime_output_hint
    results: list[CheckResult] = []
    for target, bindings in sorted(targets.items()):
        name = f"runtime-{kind}:{target}"
        producer_ref = bindings[0][1].producer
        producer = run.cells.get(producer_ref)
        failure: tuple[str, str, str] | None = None
        if producer is not None and producer.errors:
            failed.setdefault(producer_ref, []).extend(bindings)
            continue
        answers = [
            run.values.get(value_request(projection, rules[view]))
            for view, projection in bindings
        ]
        if failure is None and None in answers:
            failure = (
                f"missing-{kind}-response",
                f"The notebook run omitted the requested {kind}",
                "Rerun the defining cell, then rerun the check.",
            )
        if failure is None:
            refused = next(
                (item for item in answers if isinstance(item, ValueFailure)), None
            )
            if refused is not None:
                code = _CODES[kind][refused.reason]
                failure = (code, refused.message, hint(code))
        if failure is not None:
            code, message, advice = failure
            results.append(
                CheckResult(
                    name,
                    "fail",
                    message,
                    code=code,
                    details=runtime_projection_details(
                        studio, target, tuple(bindings), advice
                    ),
                )
            )
            continue
        mimetypes = ", ".join(
            dict.fromkeys(
                item.mimetype for item in answers if isinstance(item, ValueAnswer)
            )
        )
        verb = "resolved" if kind == "value" else "rendered"
        results.append(
            CheckResult(name, "pass", f"{kind.title()} {verb} as {mimetypes}")
        )
    return results
