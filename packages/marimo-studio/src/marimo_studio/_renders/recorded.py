"""The renders of a page whose notebooks were recorded.

Each notebook is recorded on its own, in its own states. `ReadRecorder`
follows it meanwhile and keeps what the page's renders read in each state.
Once every notebook of a render is recorded, `render_states` renders each
combination of their states and writes the bundles with one index for the
page:

```text
_studio/renders/index.json
_studio/renders/<bundle id>/<file path>
```

```json
{
  "schema": 1,
  "renders": [
    {
      "source": "main.typ",
      "sources": ["lab", "theory"],
      "entries": [{ "states": ["default", "fair"], "record": 0 }]
    }
  ],
  "records": [{ "source": "main.typ", "state": { "status": "ready" }, "bundle": {} }]
}
```

`sources` names the notebooks the render reads, with `null` for the one its
view sits beside. An entry's `states` name one recorded state of each, in the
same order, by the first name its recording gives it. A page shows the entry
whose states its notebooks show. Combinations with the same inputs share one
record.
"""

from __future__ import annotations

import hashlib
import json
import math
import pickle
import shutil
import tempfile
from collections.abc import AsyncGenerator, Callable, Iterable, Iterator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from functools import partial
from itertools import product
from pathlib import Path, PurePosixPath

import anyio
import msgspec
from marimo_export import RecordingPlan

from marimo_studio._artifacts.records import ViewArtifact
from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._processes.cancellation import run_provider_operation
from marimo_studio._protocol import workspace
from marimo_studio._renders.capture import (
    Captured,
    RenderSource,
    Unsettled,
    capture,
    combine,
    render_reads,
)
from marimo_studio._renders.results import Results
from marimo_studio._renders.run import RENDERS_PATH, bundle_record, render_files
from marimo_studio._views.plan import plan_path
from marimo_studio._views.records import DiagnosticsError
from marimo_studio._views.renders import canonical_values
from marimo_studio._workspace_api.port import Views
from marimo_studio.errors import ExportError
from marimo_studio.view_providers import ProjectDiagnostic
from marimo_studio.view_providers._artifact_sites import read_sites

RENDERS_DIRECTORY = PurePosixPath(RENDERS_PATH.strip("/"))
"""The directory below a page's root that holds its recorded renders."""

INDEX = "index.json"

MAX_COMBINATIONS = 10_000
"""The combinations of states one page renders."""


@dataclass(frozen=True)
class RecordedReads:
    """What a page's renders read from one recorded notebook: a file for each
    render in each state. States go by the first name the recording gives
    them, and `default` is the one the page shows first. `inputs` describes the
    control values of each state that sets any, such as `size=3`."""

    default: str
    states: Mapping[str, Mapping[PurePosixPath, Path]]
    inputs: Mapping[str, str] = field(default_factory=dict)

    def read(self, state: str, render: PurePosixPath) -> Captured:
        return _load(self.states[state][render])

    def describe(self, state: str) -> str:
        """The state by its name in the plan and its control values."""
        inputs = self.inputs.get(state)
        return f"{state} ({inputs})" if inputs else state


def _load(path: Path) -> Captured:
    # `ReadRecorder` wrote the file to a directory of Studio's own.
    return pickle.loads(path.read_bytes())


@dataclass(eq=False)
class ReadRecorder:
    """Keep what the renders of `artifact` read from the notebook of `source`,
    below `directory`, while its states are recorded.

    Owner: the recording, which runs `following` around the states.
    """

    artifact: ViewArtifact
    source: str | None
    notebook: RenderSource
    directory: Path
    results: Results = field(default_factory=Results)

    @asynccontextmanager
    async def following(self) -> AsyncGenerator[None]:
        """Follow the notebook's results for the body."""
        stack = AsyncExitStack()
        tasks = await stack.enter_async_context(anyio.create_task_group())
        tasks.start_soon(self._follow)
        try:
            yield
        finally:
            # The body's own error leaves as it is, outside the task group.
            tasks.cancel_scope.cancel()
            await stack.aclose()

    async def _follow(self) -> None:
        await self.results.follow(self.notebook.host, self.notebook.notebook_id)
        self.results.fail("Its connection closed.")

    async def capture(
        self, executions: Mapping[str, str], state: str
    ) -> dict[PurePosixPath, Captured]:
        """What each render reads once the notebook shows `executions`, the
        latest execution of each cell by cell id. `state` describes the state
        the notebook is in, for errors.

        Raises `ExportError` for a value a render cannot read.
        """
        results = self.results

        def caught_up() -> bool:
            return results.settled and all(
                (latest := results.latest(cell)) is not None and latest.id == execution
                for cell, execution in executions.items()
            )

        captured: dict[PurePosixPath, Captured] = {}
        for render, sources in self.artifact.renders.items():
            if self.source not in sources:
                continue
            reads = render_reads(self.artifact, render, self.source)
            while render not in captured:
                # The renders follow the notebook through a stream of their
                # own, which may trail the one `executions` came from.
                await results.changes.until(
                    lambda: caught_up() or results.problem is not None
                )
                if results.problem is not None:
                    raise ExportError(
                        f"Studio has no results to render {render} with. "
                        f"{results.problem}",
                        details={"code": "render-results-unavailable"},
                    )
                epoch = results.epoch
                try:
                    captured[render] = await capture(
                        results, self.notebook.reader, self.notebook.notebook_id, reads
                    )
                except Unsettled:
                    if results.epoch == epoch:
                        await results.changes.until(partial(_moved, results, epoch))
                except DiagnosticsError as error:
                    where = _where({self.source: state}) if state else ""
                    raise _failed(render, error.diagnostics[0], where) from error
        return captured

    def keep(
        self, captured: Mapping[PurePosixPath, Captured]
    ) -> dict[PurePosixPath, Path]:
        """Write one state's captures, and return the file of each render. Equal
        captures share a file."""
        kept = {}
        for render, item in captured.items():
            data = pickle.dumps(item)
            path = self.directory / hashlib.sha256(data).hexdigest()
            if not path.exists():
                path.write_bytes(data)
            kept[render] = path
        return kept


def _moved(results: Results, epoch: int) -> bool:
    return results.epoch != epoch


def _where(states: Mapping[str | None, str]) -> str:
    """The states a render reads, by source, as an error names them."""
    if len(states) == 1:
        (state,) = states.values()
        return f" in the state {state}"
    named = (f"{state} of {name or 'the notebook'}" for name, state in states.items())
    return f" in the states {' and '.join(named)}"


def _failed(
    render: PurePosixPath, problem: ProjectDiagnostic, where: str
) -> ExportError:
    return ExportError(
        f"{render} could not render for the export{where}: {problem.message}",
        hint=problem.hint or "Fix the render's source, then export it again.",
        details={"code": problem.code},
    )


def recorded_renders(
    artifact: ViewArtifact, sources: Mapping[str | None, object]
) -> Iterator[tuple[PurePosixPath, tuple[str | None, ...]]]:
    """The renders that read only `sources`, and the ones each reads."""
    for render, read in artifact.renders.items():
        if all(source in sources for source in read):
            yield render, read


def check_combinations(
    view: str, artifact: ViewArtifact, states: Mapping[str | None, int]
) -> None:
    """Raise `ExportError` when rendering every combination of the `states`
    recorded of each notebook would make more files than an export holds."""
    counts = {
        render: math.prod(states[source] for source in sources)
        for render, sources in recorded_renders(artifact, states)
    }
    total = sum(counts.values())
    if total <= MAX_COMBINATIONS:
        return
    parts = []
    plans: dict[str, None] = {}
    for render, count in counts.items():
        read = artifact.renders[render]
        combined = " and ".join(
            f"{states[source]:,} of {source or 'the notebook'}" for source in read
        )
        parts.append(f"{render} makes {count:,} from {combined}")
        plans.update(
            (str(plan_path(source)), None) for source in read if states[source] > 1
        )
    raise ExportError(
        f"The recorded states of {view} would make {total:,} rendered files, and "
        f"an export holds {MAX_COMBINATIONS:,}. {', '.join(parts)}.",
        hint=f"Record fewer states in {' or '.join(plans)}.",
        details={"code": "render-combinations-too-many", "renders": total},
    )


def planned_states(
    artifact: ViewArtifact, plan: Callable[[str | None], RecordingPlan | None]
) -> dict[str | None, int]:
    """The states `plan` records of each notebook the view reads, counting
    equal ones once. A notebook without a plan is not recorded."""
    planned: dict[str | None, int] = {}
    for source in artifact.sources:
        recording = plan(source)
        if recording is None:
            continue
        states = () if recording.states is None else recording.states.states.values()
        distinct = {json.dumps(dict(state), sort_keys=True) for state in states}
        planned[source] = max(len(distinct), 1)
    return planned


async def render_states(
    view: str,
    views: Views,
    lease: ArtifactLease,
    recorded: Mapping[str | None, RecordedReads],
    page: Path,
    *,
    plans: Iterable[RecordingPlan],
    progress: Callable[[int, int, str], None] = lambda *_: None,
) -> tuple[workspace.Render, ...]:
    """Render every combination of the states `recorded` holds, for each render
    of view `view` that reads only recorded notebooks, below the page's
    directory `page`. Returns the records the index holds.

    The files may take the largest `limits.total_bytes` of `plans`, the budget
    each recording has. `progress` hears each combination: how many are done,
    of how many, and the document.

    Raises `ExportError` when a render fails, or when the states make too many
    files or too large ones.
    """
    artifact = lease.artifact
    renders = dict(recorded_renders(artifact, recorded))
    if not renders:
        return ()
    check_combinations(
        view, artifact, {name: len(item.states) for name, item in recorded.items()}
    )
    directory = page.joinpath(*RENDERS_DIRECTORY.parts)
    await anyio.to_thread.run_sync(partial(directory.mkdir, parents=True))
    scratch = Path(
        await anyio.to_thread.run_sync(
            partial(tempfile.mkdtemp, prefix="marimo-studio-renders-")
        )
    )
    records: list[workspace.Render] = []
    index: list[dict[str, object]] = []
    total = sum(
        math.prod(len(recorded[source].states) for source in sources)
        for sources in renders.values()
    )
    limit = max(plan.limits.total_bytes for plan in plans)
    sizes: dict[str, int] = {}
    done = 0
    try:
        template = scratch / "template"
        await anyio.to_thread.run_sync(lease.copy_template, template)
        for render, sources in renders.items():
            known: dict[object, int] = {}
            entries: list[dict[str, object]] = []
            for states in product(*(recorded[source].states for source in sources)):
                files = {
                    source: recorded[source].states[state][render]
                    for source, state in zip(sources, states, strict=True)
                }
                key = tuple(files.values())
                if key not in known:
                    try:
                        record = await _render(
                            views, artifact, template, render, files, scratch, directory
                        )
                    except DiagnosticsError as error:
                        shown = {
                            source: recorded[source].describe(state)
                            for source, state in zip(sources, states, strict=True)
                        }
                        planned = any(
                            len(recorded[name].states) > 1 for name in sources
                        )
                        raise _failed(
                            render,
                            error.diagnostics[0],
                            _where(shown) if planned else "",
                        ) from error
                    known[key] = len(records)
                    records.append(record)
                    if record.bundle is not None:
                        files_size = sum(file.size for file in record.bundle.files)
                        sizes[record.bundle.id] = files_size
                    if sum(sizes.values()) > limit:
                        raise _too_large(view, artifact, recorded, limit, done, total)
                entries.append({"states": states, "record": known[key]})
                done += 1
                progress(done, total, render.as_posix())
            index.append(
                {"source": render.as_posix(), "sources": sources, "entries": entries}
            )
        document = {
            "schema": 1,
            "renders": index,
            "records": msgspec.to_builtins(records),
        }
        await anyio.to_thread.run_sync(
            (directory / INDEX).write_bytes,
            json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode(),
        )
    finally:
        with anyio.CancelScope(shield=True):
            await anyio.to_thread.run_sync(
                partial(shutil.rmtree, scratch, ignore_errors=True)
            )
    return tuple(records)


def _too_large(
    view: str,
    artifact: ViewArtifact,
    recorded: Mapping[str | None, RecordedReads],
    limit: int,
    done: int,
    total: int,
) -> ExportError:
    read = dict.fromkeys(
        source
        for _, sources in recorded_renders(artifact, recorded)
        for source in sources
    )
    plans = " or ".join(str(plan_path(source)) for source in read)
    return ExportError(
        f"The rendered files of {view} take more than {limit // 2**20:,} MiB after "
        f"{done + 1:,} of {total:,}",
        hint=f"Record fewer states in {plans}, or raise limits.total_bytes there.",
        details={"code": "too-large"},
    )


@dataclass(frozen=True)
class SharedRecordings:
    """The recordings that every reader shares. `directory` holds each view's as
    an export holds them, and the renders made from them below
    `<view>/_studio/renders/`. By view, `reads` holds what renders read from
    each recorded source, and `media_types` the type of each rendered file, by
    `<bundle id>/<file path>`."""

    directory: Path
    reads: Mapping[str, Mapping[str | None, RecordedReads]]
    media_types: Mapping[str, Mapping[str, str]]


def rendered_media_types(records: Iterable[workspace.Render]) -> dict[str, str]:
    """The media type of each file the bundles of `records` hold."""
    return {
        f"{record.bundle.id}/{file.path}": file.media_type
        for record in records
        if record.bundle is not None
        for file in record.bundle.files
    }


async def _render(
    views: Views,
    artifact: ViewArtifact,
    template: Path,
    render: PurePosixPath,
    files: Mapping[str | None, Path],
    scratch: Path,
    directory: Path,
) -> workspace.Render:
    """Render one combination of captures into `directory`, by bundle id.
    Raises `DiagnosticsError` when the render fails."""

    def run() -> workspace.RenderBundle:
        captured = {source: _load(path) for source, path in files.items()}
        inputs = combine(read_sites(artifact.sites, render), captured)
        values, _ = canonical_values(inputs.values)
        pending = scratch / "bundle"
        bundle = render_files(
            views, artifact, template, render, values, inputs, pending
        )
        kept = directory / bundle.id
        if kept.exists():
            shutil.rmtree(pending)
        else:
            shutil.move(pending, kept)
        return bundle_record(bundle, inputs)

    return workspace.Render(
        source=workspace.RenderSource(render.as_posix()),
        state=workspace.RenderReady(),
        bundle=await run_provider_operation(run),
    )
