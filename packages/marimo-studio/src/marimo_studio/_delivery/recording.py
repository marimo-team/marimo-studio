"""Record one view with marimo-export's recorder, as a client of its host.

`record_source` points marimo-export's `record` at the attached host through
`_delivery.view_host`, which applies the view's grant to every frame and to
the widget state the recording keeps. The recording keeps:

- each value the view declares, `reads_of`, as a named read under the
  value's name, read with the view's rules as the session's rules: the
  values of `view.toml`, and the selectors the page's hosts show, each in
  the media types its hosts read it in
- the outputs of the cells the page's cell hosts show, `cells_of`, and the
  structure of every cell
- the widget state, when the view's grant reads it
- each state of the view's recording plan, by setting its controls when the
  view's grant sends to them

What the view's renders read in each state goes to a private directory,
from which `_renders/recorded.py` renders the page once every notebook it
reads is recorded.

The manifest extension `VALUES` holds `{"names": [...]}`, every value
name the page reads. A recorded state omits a value no variable binds in
it, so a replay answers such a name `not-found` and any other `forbidden`.

A host whose selector changes at runtime, `data-marimo-allow="*"`, can read
any value, so a view with one cannot be recorded. `reads_of` refuses it
before anything runs.
"""

from __future__ import annotations

import json
import math
import time
from collections.abc import (
    Callable,
    Iterable,
    Mapping,
    Sequence,
)
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

import anyio
import msgspec
from marimo_export import RecordingPlan
from marimo_export.errors import MarimoExportError
from marimo_export.host import HostClient, HostError
from marimo_export.recorder import ExtensionContext, record
from marimo_export.recording import Extension, Recording, RecordingError

from marimo_studio._artifacts.records import ViewArtifact, view_values
from marimo_studio._delivery.view_host import Decide, Shown, ViewHost, view_drivers
from marimo_studio._host.grant import Grant
from marimo_studio._host.values import Values
from marimo_studio._protocol import protocol
from marimo_studio._renders.capture import Captured, RenderSource
from marimo_studio._renders.recorded import ReadRecorder, RecordedReads
from marimo_studio._upstream.port import UpstreamHost
from marimo_studio.errors import ExportError
from marimo_studio.view_providers._artifact_sites import ArtifactSite, page_sites

VALUES = "org.marimo.studio.values"
"""The recording extension that names the values a view declares."""

FRESH = "Export without --attach to run the notebook fresh on a private copy."
"""What to do when a running notebook cannot be recorded as it is."""

_RUNNING = frozenset(
    {
        "conflict",
        "host-error",
        "no-runtime",
        "runtime-changed",
        "unauthorized",
        "unsupported-operation",
    }
)
"""The recorder's error codes for what a fresh run has and a running notebook
may not: settled and current results, a runtime, files, and widget state."""

RECORD_TIMEOUT = 30.0
"""Seconds an export may take to record one state, by default."""


@dataclass(frozen=True)
class ExportWarning:
    """A part of the page that shows a problem in the recording, as it
    showed one on the live page."""

    code: str
    message: str
    view: str | None = None
    """The view, in an export of every one."""
    source: str | None = None
    """The notebook, by the name the workspace gives it."""

    @property
    def place(self) -> dict[str, object] | None:
        named = {"view": self.view, "notebook": self.source}
        return {key: value for key, value in named.items() if value is not None} or None

    def to_dict(self) -> dict[str, object]:
        return {"code": self.code, "message": self.message, **(self.place or {})}


@dataclass(frozen=True)
class Recorded:
    """A published recording, what the export noticed while recording, and
    what the page's renders read from the notebook in each state."""

    recording: Recording
    warnings: tuple[ExportWarning, ...]
    reads: RecordedReads


@dataclass(frozen=True)
class Source:
    """The notebook a recording reads: `notebook` on `host`, with `client` for
    what the host's event streams do not carry. `grant` and `decide` are the
    view's, as the gateway applies them to its page, and `rendering` reads what
    the view's renders read. For a notebook that was already running, `fresh`
    says how to record a fresh run in its place."""

    host: UpstreamHost
    client: HostClient
    notebook: protocol.NotebookId
    grant: Grant
    decide: Decide
    rendering: RenderSource | None
    fresh: str = ""


Progress = Callable[[int, str, float], None]
"""Hears each recorded state: how many are done, the state's names, and the
seconds it took."""


def reads_of(sites: tuple[ArtifactSite, ...], declared: Values) -> Values:
    """The values a view's page reads: those `declared` holds, from its
    `view.toml`, and the selectors its hosts show, with its rules.

    Raises `ExportError` for a host that selects its target at runtime.
    """
    for site in page_sites(sites):
        if site.kind == "cell":
            continue
        if isinstance(site.targets, str):
            location = site.source
            raise ExportError(
                f"{location.path}:{location.line}:{location.column}: a host with "
                'data-marimo-allow="*" can read any value, and an export records '
                "only the values the page declares",
                hint=(
                    "Name each value the host shows in its own literal host, "
                    'then remove data-marimo-allow="*".'
                ),
                details={"source": location.to_dict()},
            )
    return view_values(declared, sites)


def cells_of(sites: Iterable[ArtifactSite]) -> tuple[str, ...] | None:
    """The names of the cells the page's cell hosts show, sorted, or None
    when a host picks its cell at runtime."""
    names: set[str] = set()
    for site in page_sites(sites):
        if site.kind != "cell":
            continue
        if isinstance(site.targets, str):
            return None
        names.update(site.targets)
    return tuple(sorted(names))


async def record_source(
    artifact: ViewArtifact,
    view: str,
    name: str | None,
    source: Source,
    destination: Path,
    *,
    captures: Path,
    plan: RecordingPlan,
    progress: Progress | None = None,
) -> Recorded:
    """Record what view `view` reads from the notebook of `name` into the new
    directory `destination`, and what its renders read into `captures`.

    Reads and cell outputs come from the notebook's own grant and hosts. The
    recording holds the state of the widgets the page shows. The one of a
    named notebook keeps its code private, and needs hosts that name the cells
    they may show.

    Raises `ExportError` when a render cannot read its results, or the
    recorder refuses the view's notebook, plan, or reads. The recorder also
    refuses a shown cell whose results are outdated and a run in progress,
    and Studio holds the results a render reads to the same rule. In a
    running notebook, every cell the view shows or renders must have run.
    """
    sites = artifact.source_sites(name)
    reads = reads_of(sites, artifact.sources[name].values)
    cells = cells_of(sites)
    if cells is None and name is not None:
        raise ExportError(
            f"Page {view!r} has a cell host for source {name!r} "
            f'with data-marimo-allow="{name}:*"',
            hint="Name the cells the host may show before recording the source.",
        )
    rendering = [render for render, read in artifact.renders.items() if name in read]
    recorder = None
    if rendering:
        if source.rendering is None:
            raise ExportError(
                f"Studio has no notebook results to render {rendering[0]} with",
                hint="Export the view from a host that offers value reads.",
                details={"code": "render-results-unavailable"},
            )
        recorder = ReadRecorder(artifact, name, source.rendering, captures)
    host = ViewHost(source.host, source.decide)
    outputs = "all" if cells is None else await _shown(source, host, view, cells)
    declared = [item.read for item in reads.declared.values()]
    shown = None if outputs == "all" else Shown(outputs, declared, reads.rules)
    started = time.monotonic()
    failures: dict[str, frozenset[str]] = {}
    read_warnings: dict[ExportWarning, None] = {}
    kept: dict[str, Mapping[PurePosixPath, Path]] = {}
    done = 0

    async def extend(context: ExtensionContext) -> dict[str, Extension]:
        nonlocal started, done
        failures[_key(context.inputs)] = _failed(context)
        for value, spec in specs.items():
            unavailable = context.state.read_problems.get(value)
            if unavailable is not None:
                problem = unavailable.problem
                detail = problem.detail or problem.title
                warning = ExportWarning(
                    "value-unavailable",
                    f"{value} read as {', '.join(spec.accept) or '*/*'} answered "
                    f"{problem.status}: {detail}",
                )
            elif value not in context.state.reads:
                warning = ExportWarning(
                    "value-missing",
                    f"No variable binds {spec.variable}, so {value} shows no value",
                )
            else:
                continue
            read_warnings[warning] = None
        if recorder is not None:
            captured = await recorder.capture(
                _executions(context), _label(context.inputs)
            )
            for item in captured.values():
                read = {cell[0] for cell in item.producers.values() if cell is not None}
                _check_current(source, context, read)
            kept[_key(context.inputs)] = await anyio.to_thread.run_sync(
                recorder.keep, captured
            )
            read_warnings.update(dict.fromkeys(_unbound(captured)))
        done += 1
        if progress is not None:
            progress(done, _label(context.inputs), time.monotonic() - started)
        started = time.monotonic()
        return {}

    specs = {value: entry.read for value, entry in sorted(reads.declared.items())}
    async with (
        host,
        nullcontext() if recorder is None else recorder.following(),
    ):
        try:
            recording = await record(
                host,
                source.notebook,
                destination,
                states=plan.states,
                reads=specs,
                rules=reads.rules,
                drivers=await view_drivers(
                    source.client, source.notebook, source.grant, shown
                ),
                outputs=outputs,
                limits=plan.limits,
                widgets=plan.widgets,
                include_code=name is None and plan.include_code,
                record_read_problems=True,
                extensions={VALUES: Extension(data={"names": list(specs)}, media={})},
                extend_state=extend,
            )
        except HostError as error:
            detail = error.problem.get("detail") if error.problem is not None else None
            raise ExportError(
                f"Studio could not record {view}: {detail or error}",
                hint=source.fresh
                if source.fresh and error.code in _RUNNING
                else _hint(error),
                details={"code": error.code},
            ) from error
        except (MarimoExportError, RecordingError) as error:
            raise ExportError(f"Studio could not record {view}: {error}") from error
    states = {
        entry.names[0]: kept.get(_key(entry.inputs), {}) for entry in recording.states
    }
    default = next(
        entry.names[0]
        for entry in recording.states
        if recording.default_state in entry.names
    )
    return Recorded(
        recording,
        (*read_warnings, *_warnings(recording, failures)),
        RecordedReads(
            default,
            states,
            {entry.names[0]: _label(entry.inputs) for entry in recording.states},
        ),
    )


async def _shown(
    source: Source, host: HostClient, view: str, names: Sequence[str]
) -> tuple[str, ...]:
    """The ids of the cells named `names`. A name no cell has shows nothing.

    In a running notebook, a cell that has not run would leave its place on
    the page empty, so it is refused. A disabled cell never runs.
    """
    cells: dict[str, dict[str, Any]] = {}
    ran: set[str] = set()
    for event in await host.snapshot(source.notebook, kinds=("cell", "execution")):
        if event.kind == "cell":
            cell = event.data["cell"]
            if isinstance(cell.get("name"), str):
                cells.setdefault(cell["name"], cell)
        elif event.kind == "execution":
            ran.add(event.data["execution"]["cell_id"])
    for name in names:
        cell = cells.get(name)
        if (
            source.fresh
            and cell is not None
            and cell["id"] not in ran
            and not cell["config"]["disabled"]
        ):
            raise ExportError(
                f"{view} shows cell {name!r}, which has not run in the running "
                "notebook",
                hint=source.fresh,
            )
    return tuple(cells[name]["id"] for name in names if name in cells)


def _hint(error: HostError) -> str:
    if error.code == "too-large":
        return "Raise limits.member_bytes in states.yaml or reduce the data."
    if error.code in {"unsupported-operation", "forbidden"}:
        return (
            'Add "controls" to the capabilities in the view\'s view.toml for a '
            'plan that sets controls, and "values" for a page that reads values.'
        )
    if error.code in {"not-found", "invalid-control", "value-rejected"}:
        return (
            "Name notebook variables that hold marimo controls in states.yaml, "
            "with values their frontends send, such as [North] for a dropdown."
        )
    return ""


def _key(inputs: Mapping[str, object]) -> str:
    return json.dumps(_plain(inputs), sort_keys=True, separators=(",", ":"))


def _plain(value: object) -> object:
    """`value`, a recording's read-only JSON, as `json` writes it."""
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _label(inputs: Mapping[str, object]) -> str:
    return ", ".join(
        f"{name}={json.dumps(_plain(value), separators=(',', ':'))}"
        for name, value in inputs.items()
    )


def _rows(context: ExtensionContext, kind: str) -> Iterable[dict[str, object]]:
    return (event.data[kind] for event in context.state.notebook if event.kind == kind)


def _executions(context: ExtensionContext) -> dict[str, str]:
    """The id of the latest execution of each cell in the captured state, by
    cell id."""
    return {cell: str(execution.id) for cell, execution in _latest(context).items()}


def _latest(context: ExtensionContext) -> dict[str, protocol.Execution]:
    """The latest execution of each cell in the captured state: the one not yet
    completed when there is one, otherwise the newest."""
    latest: dict[str, protocol.Execution] = {}
    for row in _rows(context, "execution"):
        execution = msgspec.convert(row, protocol.Execution)
        if execution.cell_id is None:
            continue
        held = latest.get(execution.cell_id)
        if held is None or _later(execution, held):
            latest[execution.cell_id] = execution
    return latest


def _later(execution: protocol.Execution, than: protocol.Execution) -> bool:
    pending = not isinstance(execution.state, protocol.ExecutionCompleted)
    if pending != (not isinstance(than.state, protocol.ExecutionCompleted)):
        return pending
    return (execution.created_at or _NEVER) > (than.created_at or _NEVER)


_NEVER = datetime.min.replace(tzinfo=timezone.utc)


def _failed(context: ExtensionContext) -> frozenset[str]:
    """The names, or ids, of the cells whose latest execution failed."""
    names = {str(row["id"]): row.get("name") for row in _rows(context, "cell")}
    latest = set(_executions(context).values())
    failed: set[str] = set()
    for row in _rows(context, "execution"):
        execution = msgspec.convert(row, protocol.Execution)
        if (
            str(execution.id) in latest
            and execution.cell_id is not None
            and isinstance(execution.state, protocol.ExecutionCompleted)
            and isinstance(execution.state.outcome, protocol.ExecutionFailedOutcome)
        ):
            failed.add(str(names.get(execution.cell_id) or execution.cell_id))
    return frozenset(failed)


def _check_current(source: Source, context: ExtensionContext, read: set[str]) -> None:
    """Hold the results of the cells `read`, which a render read, to the rule
    the recorder has for the cells and values of a page.

    A result is outdated when its cell was edited since, when a variable it
    was computed from has another revision, or when the cell behind such a
    variable is outdated itself. Raises the recorder's own `conflict`.
    """
    cells = {row["id"]: row for row in _rows(context, "cell")}
    ran = _latest(context)
    owners = {str(execution.id): cell for cell, execution in ran.items()}
    variables = {
        row["name"]: msgspec.convert(row, protocol.Variable)
        for row in _rows(context, "variable")
        if row["execution_id"] in owners
    }
    pending, seen = list(read), set(read)
    while pending:
        cell = msgspec.convert(cells[pending.pop()], protocol.Cell)
        execution = ran.get(cell.id)
        if execution is None:
            if source.fresh and not cell.config.disabled:
                raise HostError("conflict", f"Cell {_named(cell)} has not run.")
            continue
        state = execution.state
        assert isinstance(state, protocol.ExecutionCompleted)
        current = execution.code_fingerprint == cell.code_fingerprint
        for name, revision in state.depends_on.items():
            variable = variables.get(name)
            current &= (None if variable is None else variable.revision) == revision
            if variable is not None:
                owner = owners[variable.execution_id]
                if owner not in seen:
                    seen.add(owner)
                    pending.append(owner)
        if not current:
            raise HostError("conflict", f"Cell {_named(cell)} has outdated results.")


def _named(cell: protocol.Cell) -> str:
    """How an error names a cell: anonymous cells share the name `_`."""
    return repr(cell.id if cell.name == "_" else cell.name)


def _unbound(
    captured: Mapping[PurePosixPath, Captured],
) -> Iterable[ExportWarning]:
    """A warning for each value a render reads that no variable binds."""
    for render, item in captured.items():
        for (kind, target), cell in item.producers.items():
            if kind != "cell" and cell is None:
                yield ExportWarning(
                    "value-missing",
                    f"No variable binds {target}, so {render} shows its default",
                )


def _warnings(
    recording: Recording, failures: Mapping[str, frozenset[str]]
) -> Iterable[ExportWarning]:
    default = recording.state()
    baseline = failures.get(_key(default.inputs), frozenset())
    for entry in recording.states:
        for cell in sorted(failures.get(_key(entry.inputs), frozenset()) - baseline):
            yield ExportWarning(
                "prepared-state-failed",
                f"Cell {cell} fails in the state {_label(entry.inputs)}, and the "
                "export shows its error there",
            )
    for name, control in default.snapshot().controls.items():
        recorded = [_plain(entry.inputs[name]) for entry in recording.states]
        skipped = _skipped(control.domain, recorded)
        if skipped:
            count, examples = skipped
            yield ExportWarning(
                "prepared-states-skip-control-values",
                f"{name} can take {count} value{'s' if count != 1 else ''} no "
                f"state records, such as {', '.join(examples)}. The page keeps "
                "its previous results when a reader picks one",
            )


def _skipped(
    domain: Mapping[str, Any] | None, recorded: Sequence[object]
) -> tuple[int, list[str]] | None:
    """How many values of `domain` no state records, and a few of them."""
    if domain is None:
        return None
    seen = {json.dumps(value, sort_keys=True) for value in recorded}
    if domain["kind"] == "options":
        values = list(domain["values"])
    else:
        start, stop, step = (float(domain[key]) for key in ("start", "stop", "step"))
        if step <= 0:
            return None
        steps = math.floor((stop - start) / step + 1e-6)
        if steps > 10_000:
            return None
        values = [_number(start + index * step) for index in range(steps + 1)]
        seen = {
            json.dumps(_number(float(value)))
            for value in recorded
            if isinstance(value, (int, float)) and not isinstance(value, bool)
        }
    missing = [
        json.dumps(value, sort_keys=True)
        for value in values
        if json.dumps(value, sort_keys=True) not in seen
    ]
    return (len(missing), missing[:5]) if missing else None


def _number(value: float) -> int | float:
    rounded = round(value, 9)
    return int(rounded) if rounded == int(rounded) else rounded
