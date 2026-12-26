"""Record one view with marimo-export's recorder, as a client of its host.

`record_view` points marimo-export's `record` at the attached host through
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
- the record of each render the view declares, once it rendered a state,
  under the extension `RENDERS`

The manifest extension `VALUES` holds `{"names": [...]}`, every value
name the page reads. A recorded state omits a value no variable binds in
it, so a replay answers such a name `not-found` and any other `forbidden`.

The renders extension's `data` holds `{"renders": [Render, ...]}`, the
records the view's stream serves. A bundle file's `url` is the name of its
bytes in the extension's `media`, `<bundle id>/<path>`.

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
from contextlib import AsyncExitStack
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

from marimo_studio._artifacts.records import view_values
from marimo_studio._delivery.view_host import Decide, ViewHost, view_drivers
from marimo_studio._host.grant import Grant
from marimo_studio._host.values import Values
from marimo_studio._protocol import protocol
from marimo_studio._renders.service import Renders
from marimo_studio._upstream.port import UpstreamHost
from marimo_studio.errors import ExportError
from marimo_studio.view_providers._artifact_sites import ArtifactSite, page_sites

RENDERS = "org.marimo.studio.renders"
"""The recording extension that holds the records of a view's renders."""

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

    def to_dict(self) -> dict[str, object]:
        return {"code": self.code, "message": self.message}


@dataclass(frozen=True)
class Recorded:
    """A published recording and what the export noticed while recording."""

    recording: Recording
    warnings: tuple[ExportWarning, ...]


@dataclass(frozen=True)
class Source:
    """The notebook a recording reads: `notebook` on `host`, with `client` for
    what the host's event streams do not carry. `grant` and `decide` are the
    view's, as the gateway applies them to its page, and `renders` renders
    the view. `attached` tells a notebook that was already running from one
    Studio ran for the export."""

    host: UpstreamHost
    client: HostClient
    notebook: protocol.NotebookId
    grant: Grant
    decide: Decide
    renders: Renders | None
    attached: bool = False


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
        if site.targets is None:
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
        if site.targets is None:
            return None
        names.update(site.targets)
    return tuple(sorted(names))


async def record_view(
    source: Source,
    view: str,
    destination: Path,
    *,
    reads: Values,
    cells: Sequence[str] | None,
    plan: RecordingPlan | None = None,
    renders: Sequence[PurePosixPath] = (),
    progress: Progress | None = None,
) -> Recorded:
    """Record view `view` into the new directory `destination`.

    `reads` holds the values the view declares, each recorded under its
    name. `cells` names the cells whose outputs the page shows, None for all.
    `renders` are the sources of the renders the view declares.

    Raises `ExportError` when a render has no results or fails, or the
    recorder refuses the view's notebook, plan, or reads. The recorder also
    refuses a shown cell whose results are outdated and a run in progress,
    and Studio holds the results a render reads to the same rule. In a
    running notebook, every cell the view shows or renders must have run.
    """
    rendering = source.renders
    if renders and rendering is None:
        raise ExportError(
            f"Studio has no notebook results to render {renders[0]} with",
            hint="Export the view from a host that offers value reads.",
            details={"code": "render-results-unavailable"},
        )
    host = ViewHost(source.host, source.decide)
    outputs = "all" if cells is None else await _shown(source, host, cells)
    started = time.monotonic()
    failures: dict[str, frozenset[str]] = {}
    read_warnings: dict[ExportWarning, None] = {}
    done = 0

    async def extend(context: ExtensionContext) -> dict[str, Extension]:
        nonlocal started, done
        failures[_key(context.inputs)] = _failed(context)
        for name, spec in specs.items():
            unavailable = context.state.read_problems.get(name)
            if unavailable is not None:
                problem = unavailable.problem
                detail = problem.detail or problem.title
                warning = ExportWarning(
                    "value-unavailable",
                    f"{name} read as {', '.join(spec.accept) or '*/*'} answered "
                    f"{problem.status}: {detail}",
                )
            elif name not in context.state.reads:
                warning = ExportWarning(
                    "value-missing",
                    f"No variable binds {spec.variable}, so {name} shows no value",
                )
            else:
                continue
            read_warnings[warning] = None
        extensions = {}
        if renders:
            assert rendering is not None
            rendered = await _renders(source, rendering, view, context, renders)
            extensions[RENDERS] = rendered
            read_warnings.update(dict.fromkeys(_unbound(rendered)))
        done += 1
        if progress is not None:
            progress(done, _label(context.inputs), time.monotonic() - started)
        started = time.monotonic()
        return extensions

    plan = plan or RecordingPlan()
    specs = {name: entry.read for name, entry in sorted(reads.declared.items())}
    async with host, AsyncExitStack() as held:
        if renders and rendering is not None:
            await held.enter_async_context(rendering.acquire(view))
        try:
            recording = await record(
                host,
                source.notebook,
                destination,
                states=plan.states,
                reads=specs,
                rules=reads.rules,
                drivers=await view_drivers(
                    source.client, source.notebook, source.grant
                ),
                outputs=outputs,
                limits=plan.limits,
                widgets=plan.widgets,
                include_code=plan.include_code,
                record_read_problems=True,
                extensions={VALUES: Extension(data={"names": list(specs)}, media={})},
                extend_state=extend,
            )
        except HostError as error:
            detail = error.problem.get("detail") if error.problem is not None else None
            raise ExportError(
                f"Studio could not record {view}: {detail or error}",
                hint=FRESH
                if source.attached and error.code in _RUNNING
                else _hint(error),
                details={"code": error.code},
            ) from error
        except (MarimoExportError, RecordingError) as error:
            raise ExportError(f"Studio could not record {view}: {error}") from error
    return Recorded(recording, (*read_warnings, *_warnings(recording, failures)))


async def _shown(
    source: Source, host: HostClient, names: Sequence[str]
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
            source.attached
            and cell is not None
            and cell["id"] not in ran
            and not cell["config"]["disabled"]
        ):
            raise ExportError(
                f"The view shows cell {name!r}, which has not run in the running "
                "notebook",
                hint=FRESH,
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
            if source.attached and not cell.config.disabled:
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


async def _renders(
    source: Source,
    rendering: Renders,
    view: str,
    context: ExtensionContext,
    sources: Sequence[PurePosixPath],
) -> Extension:
    """The renders extension of one state, once each render has rendered it.
    Raises `ExportError` when a render failed."""
    settled = await rendering.settled(view, _executions(context))
    records: list[object] = []
    media = {}
    for path in sources:
        render = msgspec.to_builtins(settled[path])
        state = render["state"]
        if state["status"] == "failed":
            first = state["diagnostics"][0]
            raise ExportError(
                f"{path} could not render for the export: {first['message']}",
                hint=first.get("hint")
                or "Fix the render's source, then export it again.",
                details={"code": first["code"]},
            )
        bundle = render["bundle"]
        read = {item["cell_id"] for item in bundle["reads"] if item["cell_id"]}
        _check_current(source, context, read)
        for item in bundle["files"]:
            name = f"{bundle['id']}/{item['path']}"
            if name not in media:
                data = await anyio.to_thread.run_sync(
                    _rendered, rendering, view, bundle["id"], item["path"]
                )
                mimetype = item["media_type"].partition(";")[0].strip().lower()
                media[name] = context.media(data, mimetype)
            item["url"] = name
        records.append(render)
    return Extension(data={"renders": records}, media=media)


def _unbound(rendered: Extension) -> Iterable[ExportWarning]:
    """A warning for each value a render reads that no variable binds."""
    for render in rendered.data["renders"]:
        for read in render["bundle"]["reads"]:
            if read["kind"] != "cell" and read["cell_id"] is None:
                target = read["target"]
                yield ExportWarning(
                    "value-missing",
                    f"No variable binds {target}, so {render['source']} shows its "
                    "default",
                )


def _rendered(rendering: Renders, view: str, bundle: str, path: str) -> bytes:
    found = rendering.open_file(view, bundle, PurePosixPath(path))
    if found is None:
        raise ExportError(f"Studio no longer holds the rendered file {path}")
    with found.stream:
        return found.stream.read()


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
