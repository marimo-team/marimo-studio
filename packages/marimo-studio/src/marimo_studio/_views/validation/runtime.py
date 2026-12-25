"""Validate view projections against one notebook run on a marimo host."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Literal

from marimo_export import Rules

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
    source,
)
from marimo_studio._views.validation.records import CheckResult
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
        resolved = await asyncio.to_thread(
            resolve_studio,
            studio,
            inspect_notebook=inspect_notebook,
            view_name=view_name,
            published_sites=published_sites,
        )
        selected = selected_views(resolved, view_name)
    except MarimoStudioError as error:
        return (error_result("runtime", error, studio),)

    diagnostics = projection_results(resolved, selected)
    if any(result.status == "fail" for result in diagnostics):
        return diagnostics

    cells: dict[str, ResolvedProjection] = {}
    projected: dict[ProjectedKind, dict[str, Bindings]] = {"value": {}, "output": {}}
    rules = {name: resolved.views[name].rules for name in selected}
    for name in selected:
        for projection in resolved.views[name].projections:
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
    try:
        run = await run_notebook(studio.notebook, values=requests, timeout=timeout)
    except MarimoStudioError as error:
        return (error_result("runtime", error, studio),)
    except Exception as error:
        return (
            CheckResult(
                "runtime",
                "fail",
                f"Notebook runtime check failed: {error}",
                code="runtime-check-failed",
                details={"source": source(studio.notebook)},
            ),
        )

    results = _cell_results(studio, resolved, selected, cells, run)
    producers: dict[CellRef, Bindings] = {}
    for kind, targets in projected.items():
        results.extend(_projected_results(studio, kind, targets, run, rules, producers))
    reported = {
        projection.producer
        for projection in cells.values()
        if (cell_run := run.cells.get(projection.producer)) and cell_run.errors
    }
    results.extend(
        _producer_results(studio, resolved, run, producers, reported=reported)
    )
    if not results:
        results.append(CheckResult("runtime", "pass", "Notebook run completed"))
    return tuple(results)


def _producer_results(
    studio: StudioWorkspace,
    resolved: ResolvedStudio,
    run: NotebookRun,
    failed: Mapping[CellRef, Bindings],
    *,
    reported: set[CellRef],
) -> list[CheckResult]:
    """One `cell-execution-error` per failed cell that defines projected
    values or outputs, naming the cell, its line in the notebook, and the
    targets it leaves without a result. A cell a page also projects whole
    is reported by its cell check instead."""
    cells = resolved.notebook.by_ref()
    results: list[CheckResult] = []
    for ref, bindings in failed.items():
        if ref in reported:
            continue
        cell = cells[ref]
        label = cell.name or f"cell {cell.index}"
        cell_run = run.cells[ref]
        targets = ", ".join(
            dict.fromkeys(projection.request.target for _view, projection in bindings)
        )
        views = tuple(dict.fromkeys(view for view, _projection in bindings))
        results.append(
            CheckResult(
                f"runtime-producer:{label}",
                "fail",
                f"Cell {label!r} at line {cell.source.start_line} of "
                f"{studio.notebook.name} failed: {cell_run.errors[0]}. The page "
                f"reads {targets} from it.",
                code="cell-execution-error",
                details=runtime_cell_details(
                    studio,
                    cell.name or label,
                    cell,
                    "Fix the cell in marimo, then rerun the check.",
                    projection="producer",
                    views=views,
                ),
            )
        )
    return results


def _disabled_ancestor(notebook: NotebookSpec, cell: CellSpec) -> bool:
    cells = notebook.by_ref()
    seen: set[CellRef] = set()
    pending = list(cell.upstream)
    while pending:
        ref = pending.pop()
        if ref in seen:
            continue
        seen.add(ref)
        if cells[ref].config.disabled:
            return True
        pending.extend(cells[ref].upstream)
    return False


def _cell_failure(
    notebook: NotebookSpec,
    cell: CellSpec,
    run: CellRun | None,
) -> tuple[str, str, str] | None:
    """The code, message, and hint of a projected cell without a result."""
    if cell.config.disabled:
        return (
            "cell-disabled",
            "Projected cell is disabled",
            "Enable the cell in marimo or remove its projection.",
        )
    if _disabled_ancestor(notebook, cell):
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
        return (
            "cell-execution-error",
            run.errors[0],
            "Fix the cell in marimo, then rerun the check.",
        )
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
    studio: StudioWorkspace,
    resolved: ResolvedStudio,
    selected: tuple[str, ...],
    projections: dict[str, ResolvedProjection],
    run: NotebookRun,
) -> list[CheckResult]:
    cells = resolved.notebook.by_ref()
    results: list[CheckResult] = []
    for target, projection in sorted(projections.items()):
        cell = cells[projection.producer]
        cell_run = run.cells.get(cell.ref)
        name = f"runtime-cell:{target}"
        failure = _cell_failure(resolved.notebook, cell, cell_run)
        if failure is None:
            assert cell_run is not None
            results.append(
                CheckResult(name, "pass", f"Cell completed with {cell_run.output}")
            )
            continue
        code, message, hint = failure
        views = tuple(
            view
            for view in selected
            if any(
                item.kind == "cell" and item.request.target == target
                for item in resolved.views[view].projections
            )
        )
        results.append(
            CheckResult(
                name,
                "fail",
                message,
                code=code,
                details=runtime_cell_details(
                    studio,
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
    producers: dict[CellRef, Bindings],
) -> list[CheckResult]:
    """One check per projected target. A target whose defining cell failed
    gets none: `producers` collects it under that cell, which
    `_producer_results` reports once."""
    hint = runtime_value_hint if kind == "value" else runtime_output_hint
    results: list[CheckResult] = []
    for target, bindings in sorted(targets.items()):
        name = f"runtime-{kind}:{target}"
        producer_ref = bindings[0][1].producer
        producer = run.cells.get(producer_ref)
        failure: tuple[str, str, str] | None = None
        if producer is not None and producer.errors:
            producers.setdefault(producer_ref, []).extend(bindings)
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
            failed = next(
                (item for item in answers if isinstance(item, ValueFailure)), None
            )
            if failed is not None:
                code = _CODES[kind][failed.reason]
                failure = (code, failed.message, hint(code))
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
