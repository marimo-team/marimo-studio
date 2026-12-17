"""Record one view with marimo-export's recorder, through the view's surface.

`record_view` hands marimo-export's `record` a `HostClient` on the view's
own origin, holding the view's session, so every answer the recording keeps
passed the view's grant, the relay, the value reader, and the media store as
the page's own requests do. The recording keeps:

- each value the view declares, `reads_of`, as a named read under the
  value's name, read with the view's rules as the session's rules: the
  values of `view.toml`, and the selectors the page's hosts show, each in
  the media types its hosts read it in
- the outputs of the cells the page's cell hosts show, `cells_of`, and the
  structure of every cell
- the widget state, when the view's grant reads it
- each state of the view's recording plan, by setting its controls through
  `studio.widget.send` as a page does
- the record of each render the view declares, once it rendered a state,
  under the extension `RENDERS`

The manifest extension `VALUES` holds `{"names": [...]}`, every value
name the page reads. A recorded state omits a value no variable binds in
it, so a replay answers such a name `not-found` and any other `forbidden`.

The renders extension's `data` holds `{"renders": [Render, ...]}`, the
records the view's stream served. A bundle file's `url` is the name of its
bytes in the extension's `media`, `<bundle id>/<path>`.

A host whose selector changes at runtime, `data-marimo-allow="*"`, can read
any value, so a view with one cannot be recorded. `reads_of` refuses it
before anything runs.

The view's origin reads a value by name and runs its transform where the
value lives. `StudioAdapter` with the view's values names each read the
recorder makes.
"""

from __future__ import annotations

import json
import math
import time
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Callable,
    Collection,
    Iterable,
    Mapping,
    Sequence,
)
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote

import anyio
import httpx
import msgspec
from marimo_export import RecordingPlan
from marimo_export.errors import MarimoExportError
from marimo_export.host import HostClient, HostError, HostEvent
from marimo_export.recorder import ExtensionContext, record
from marimo_export.recording import Extension, Recording, RecordingError

from marimo_studio._artifacts.records import ViewArtifact, view_values
from marimo_studio._delivery.published import grant_for
from marimo_studio._host.adapter import StudioAdapter
from marimo_studio._host.values import Values
from marimo_studio._protocol import protocol
from marimo_studio._renders.service import Renders
from marimo_studio._upstream.port import FrameReader
from marimo_studio.errors import ExportError
from marimo_studio.view_providers._artifact_sites import ArtifactSite, page_sites

RENDERS = "org.marimo.studio.renders"
"""The recording extension that holds the records of a view's renders."""

VALUES = "org.marimo.studio.values"
"""The recording extension that names the values a view declares."""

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
class Snapshot:
    """The authenticated view clients and render service for one recording.

    `plan` is the recording plan of a named source, which a site loads apart
    from another source's plan. A single-view export loads its plan from the
    view project and leaves this as None.
    """

    host: HostClient
    http: httpx.AsyncClient
    renders: Renders | None
    plan: RecordingPlan | None = None


class SourceRecordingHost(HostClient):
    """Supply recorder events with dependency metadata and publication-safe errors."""

    @asynccontextmanager
    async def events(
        self,
        notebook_id: str,
        *,
        kinds: Collection[str] = (),
        cursor: str | None = None,
        run_id: str | None = None,
        headers: Mapping[str, str] | None = None,
        max_event_bytes: int = 40 * 1024 * 1024,
    ) -> AsyncGenerator[AsyncIterator[HostEvent]]:
        async with super().events(
            notebook_id,
            kinds=kinds,
            cursor=cursor,
            run_id=run_id,
            headers=headers,
            max_event_bytes=max_event_bytes,
        ) as events:
            yield _publication_events(events)


async def _publication_events(
    events: AsyncIterator[HostEvent],
) -> AsyncIterator[HostEvent]:
    async for event in events:
        kind = event.kind
        if kind == "input":
            continue
        if kind == "variable":
            variable = event.data[kind]
            event = replace(event, data={kind: {**variable, "preview": None}})
        elif kind == "document":
            document = event.data[kind]
            event = replace(event, data={kind: {**document, "app_config": {}}})
        elif kind == "execution":
            execution = event.data[kind]
            state = execution["state"]
            outcome = state.get("outcome")
            if outcome is not None and outcome["kind"] == "failed":
                # Exceptions can contain source, absolute paths, and argument values.
                error = {
                    "kind": "internal",
                    "message": "Cell execution failed during recording.",
                    "name": None,
                    "range": None,
                    "related": [],
                    "severity": "error",
                    "source": None,
                    "traceback": None,
                }
                state = {**state, "outcome": {"kind": "failed", "error": error}}
                event = replace(event, data={kind: {**execution, "state": state}})
        elif kind in {"run", "runtime"}:
            work = event.data[kind]
            state = work["state"]
            outcome = state.get("outcome")
            if outcome is not None and outcome["kind"] == "failed":
                state = {**state, "outcome": {"kind": "failed", "message": None}}
                event = replace(event, data={kind: {**work, "state": state}})
        elif kind in {"output", "console"}:
            display = event.data[kind]
            if kind == "console":
                display = display["content"]
            media = display.get("media")
            if (
                media is not None
                and media["mimetype"] == "application/vnd.marimo+traceback"
            ):
                continue
        yield event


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
    host: HostClient,
    http: httpx.AsyncClient,
    view: str,
    destination: Path,
    *,
    reads: Values,
    cells: Sequence[str] | None,
    plan: RecordingPlan | None = None,
    renders: Sequence[PurePosixPath] = (),
    rendering: Renders | None = None,
    progress: Progress | None = None,
    source: str | None = None,
) -> Recorded:
    """Record view `view` into the new directory `destination`.

    `host` and `http` reach the view's origin with the view's session.
    `reads` holds the values the view declares, each recorded under its
    name. `cells` names the cells whose outputs the page shows, None for all.
    `renders` are the sources of the renders the view declares, which
    `rendering` renders. `source` names a site source, which keeps cell code
    private and requires scoped widget state.

    Raises `ExportError` when the catalog does not list one notebook, a
    render has no results or fails, or the recorder refuses the view's
    notebook, plan, or reads.
    """
    if renders and rendering is None:
        raise ExportError(
            f"Studio has no notebook results to render {renders[0]} with",
            hint="Export the view from a host that offers value reads.",
            details={"code": "render-results-unavailable"},
        )
    root = f"/{quote(view, safe='')}"
    if source is not None:
        root += f"/sources/{quote(source, safe='')}"
    catalog = await host.snapshot(kinds=("notebook",))
    notebooks = [
        event.data["notebook"]["id"] for event in catalog if event.kind == "notebook"
    ]
    if len(notebooks) != 1:
        raise ExportError(
            f"The catalog of {view} lists {len(notebooks)} notebooks instead of one"
        )
    (notebook,) = notebooks
    outputs = "all" if cells is None else await _cell_ids(host, notebook, cells)
    started = time.monotonic()
    failures: dict[str, frozenset[str]] = {}
    read_warnings: dict[ExportWarning, None] = {}
    done = 0

    async def extend(context: ExtensionContext) -> dict[str, Extension]:
        nonlocal started, done
        widgets = context.state.widgets
        if source is not None and widgets is not None and widgets.models:
            raise ExportError(
                f"Page {view!r} cannot record widget models for source {source!r}",
                hint=f"Set widgets: false in states.{source}.yaml if the page "
                "does not need widget state.",
            )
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
            settled = await rendering.settled(view, _executions(context))
            extensions[RENDERS] = await _renders(
                http, root, context, [(source, settled[source]) for source in renders]
            )
        done += 1
        if progress is not None:
            progress(done, _label(context.inputs), time.monotonic() - started)
        started = time.monotonic()
        return extensions

    plan = plan or RecordingPlan()
    specs = {name: entry.read for name, entry in sorted(reads.declared.items())}
    async with _held_renders(http, root, bool(renders)):
        try:
            recording = await record(
                host,
                notebook,
                destination,
                states=plan.states,
                reads=specs,
                rules=reads.rules,
                adapters=(StudioAdapter(reads),),
                outputs=outputs,
                limits=plan.limits,
                widgets=plan.widgets,
                include_code=source is None and plan.include_code,
                record_read_problems=True,
                extensions={VALUES: Extension(data={"names": list(specs)}, media={})},
                extend_state=extend,
            )
        except HostError as error:
            detail = error.problem.get("detail") if error.problem is not None else None
            raise ExportError(
                f"Studio could not record {view}: {detail or error}",
                hint=_hint(error),
                details={"code": error.code},
            ) from error
        except (MarimoExportError, RecordingError) as error:
            raise ExportError(f"Studio could not record {view}: {error}") from error
    return Recorded(recording, (*read_warnings, *_warnings(recording, failures)))


async def record_source(
    artifact: ViewArtifact,
    view: str,
    source: str,
    snapshot: Snapshot,
    destination: Path,
) -> Recorded:
    """Record one named source of view `view` into `destination`.

    The source's recording sits below `view/sources/<source>/`, so its
    requests, virtual files, and render media resolve within that source.
    Reads and cell outputs come from the source's own grant and hosts.
    A cell host must name its allowed cells so the recording can scope its
    outputs. Cell source is private.
    """
    grant = grant_for(artifact, source)
    sites = tuple(site for site in artifact.sites if site.notebook == source)
    reads = reads_of(sites, grant.values)
    cells = cells_of(sites)
    if cells is None:
        raise ExportError(
            f"Page {view!r} has a cell host for source {source!r} "
            'with data-marimo-allow="*"',
            hint="Name the cells the host may show before recording the source.",
        )
    return await record_view(
        snapshot.host,
        snapshot.http,
        view,
        destination,
        reads=reads,
        cells=cells,
        plan=snapshot.plan,
        renders=() if artifact.template is None else artifact.template.renders,
        rendering=snapshot.renders,
        source=source,
    )


async def _cell_ids(
    host: HostClient, notebook: str, names: Sequence[str]
) -> tuple[str, ...]:
    """The ids of the cells named `names`. A name no cell has shows nothing."""
    ids: dict[str, str] = {}
    for event in await host.snapshot(notebook, kinds=("cell",)):
        if event.kind == "cell":
            cell = event.data["cell"]
            if isinstance(cell.get("name"), str):
                ids.setdefault(cell["name"], cell["id"])
    return tuple(ids[name] for name in names if name in ids)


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
    cell id: the one not yet completed when there is one, otherwise the newest."""
    latest: dict[str, protocol.Execution] = {}
    for row in _rows(context, "execution"):
        execution = msgspec.convert(row, protocol.Execution)
        if execution.cell_id is None:
            continue
        held = latest.get(execution.cell_id)
        if held is None or _later(execution, held):
            latest[execution.cell_id] = execution
    return {cell: str(execution.id) for cell, execution in latest.items()}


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


async def _renders(
    http: httpx.AsyncClient,
    root: str,
    context: ExtensionContext,
    settled: Sequence[tuple[PurePosixPath, object]],
) -> Extension:
    """The renders extension of one state. Raises `ExportError` when a
    render failed."""
    records: list[object] = []
    media = {}
    for source, settled_record in settled:
        render = msgspec.to_builtins(settled_record)
        state = render["state"]
        if state["status"] == "failed":
            first = state["diagnostics"][0]
            raise ExportError(
                f"{source} could not render for the export: {first['message']}",
                hint=first.get("hint")
                or "Fix the render's source, then export it again.",
                details={"code": first["code"]},
            )
        bundle = render["bundle"]
        for item in bundle["files"]:
            name = f"{bundle['id']}/{item['path']}"
            if name not in media:
                response = await http.get(f"{root}/{item['url']}")
                if response.status_code != 200 or len(response.content) != item["size"]:
                    raise ExportError(
                        f"Studio could not read the rendered file {item['path']} of "
                        f"{source}: status {response.status_code}"
                    )
                mimetype = item["media_type"].partition(";")[0].strip().lower()
                media[name] = context.media(response.content, mimetype)
            item["url"] = name
        records.append(render)
    return Extension(data={"renders": records}, media=media)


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


@asynccontextmanager
async def _held_renders(
    http: httpx.AsyncClient, root: str, held: bool
) -> AsyncGenerator[None]:
    """Hold the view's stream open for the body when `held`, so the gateway
    renders the view's renders as it does while a page shows them."""
    if not held:
        yield
        return
    async with http.stream("GET", f"{root}/_studio/events") as response:
        if response.status_code != 200:
            raise ExportError(
                "Studio could not open the view's stream: "
                f"status {response.status_code}"
            )
        reader = FrameReader()
        ready = anyio.Event()
        ended = False
        stream_error: httpx.HTTPError | UnicodeDecodeError | None = None
        failure: Exception | None = None
        async with anyio.create_task_group() as tasks:

            async def follow() -> None:
                nonlocal ended, stream_error
                try:
                    async for chunk in response.aiter_bytes():
                        for frame in reader.feed(chunk):
                            if frame.event == "ready":
                                ready.set()
                except (httpx.HTTPError, UnicodeDecodeError) as error:
                    stream_error = error
                else:
                    ended = True
                tasks.cancel_scope.cancel()

            tasks.start_soon(follow)
            try:
                await ready.wait()
                yield
            except Exception as error:
                failure = error
            finally:
                tasks.cancel_scope.cancel()
        if failure is not None:
            raise failure
        if stream_error is not None:
            raise ExportError(
                f"Studio could not read the view's stream: {stream_error}"
            ) from stream_error
        if ended:
            raise ExportError(
                "The view's stream ended during recording"
                if ready.is_set()
                else "The view's stream ended before it was ready"
            )
