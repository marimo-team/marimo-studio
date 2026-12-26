"""Export the views of a workspace: one as a folder, or every one in a folder
of its own below it.

Each notebook a view reads is recorded, or runs in the page when the
workspace's runtime is `browser` and the notebook has a file. A view keeps what it
holds of its default notebook at its root, and of a named one below
`sources/NAME/`, as a served view answers for them.
"""

from __future__ import annotations

import posixpath
import shutil
import tempfile
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path, PurePosixPath
from typing import TypeAlias

import anyio
from marimo_export import RecordingPlan

from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._delivery.export import (
    ENTRY,
    ExportDestination,
    ExportResult,
    asset_files,
    page_files,
    recorded_files,
    recording_directory,
    stage_files,
    write_export,
)
from marimo_studio._delivery.pages.assets import browser_assets_path
from marimo_studio._delivery.pages.browser import BrowserWheel, configuration
from marimo_studio._delivery.pages.html import (
    BROWSER_CONFIGURATION,
    EXPORT_ASSETS,
    Navigation,
)
from marimo_studio._delivery.progress import (
    StaticExportProgress,
    StaticExportStepKind,
    StaticHost,
)
from marimo_studio._delivery.provenance import PROVENANCE, Files, Provenance
from marimo_studio._delivery.published import PublishedViews, grant_for, source_root
from marimo_studio._delivery.recording import (
    ExportWarning,
    Recorded,
    Source,
    reads_of,
    record_source,
)
from marimo_studio._renders.recorded import (
    RecordedReads,
    check_combinations,
    planned_states,
    render_states,
)
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio.errors import ExportError

Plans: TypeAlias = Mapping[str, Mapping[str | None, RecordingPlan]]
"""The recording plan each view has for each notebook an export records, by
view and source."""

OpenSource: TypeAlias = Callable[[str, str | None], AbstractAsyncContextManager[Source]]
"""Open the notebook of a source, under the grant one view has for it."""

Report: TypeAlias = Callable[[StaticExportProgress], None]


def static_host(studio: StudioWorkspace, view: str | None) -> StaticHost:
    """What answers the pages of `view`, or of every view: a recording, unless
    each notebook runs in the page."""
    views = studio.views.values() if view is None else (studio.view(view),)
    in_page = all(
        studio.runs_in_browser(source) for item in views for source in item.sources
    )
    return "browser" if in_page else "snapshot"


@dataclass(frozen=True)
class Export:
    """What one export writes. `view` is None for every view, each in a folder
    of its name, and `leases` holds the publication of each view it writes.
    `files` holds the notebook of each source that runs from its file."""

    studio: StudioWorkspace
    view: str | None
    leases: Mapping[str, ArtifactLease]
    plans: Plans
    files: Files

    def root(self, view: str) -> PurePosixPath:
        return PurePosixPath() if self.view is not None else PurePosixPath(view)

    def reach(self, source: str | None) -> dict[str, str]:
        """How a page finds the notebook of `source`, relative to its document."""
        root = source_root(source)
        if self.studio.runs_in_browser(source):
            return {"browser": str(root / BROWSER_CONFIGURATION)}
        return {"snapshot": "./" if source is None else f"./{root}/"}


async def export_views(
    export: Export,
    target: ExportDestination,
    *,
    open_source: OpenSource,
    record_timeout: float,
    progress: Report,
) -> ExportResult:
    """Record the notebooks of each view in turn, render the view from the
    recordings, and publish the folder once it is complete.

    Each recorded state may take `record_timeout` seconds. Raises
    `ExportError` for a view whose hosts read values the export cannot list, a
    recording that fails or takes longer, and an input that changed meanwhile,
    and `BrowserConfigurationTooLargeError` for a notebook too large to run in
    the page.
    """
    studio, leases = export.studio, export.leases
    for view, lease in leases.items():
        artifact, plans = lease.artifact, export.plans[view]
        for source in plans:
            # A host that can read any value stops the export before a run.
            reads_of(artifact.source_sites(source), artifact.sources[source].values)
        check_combinations(view, artifact, planned_states(artifact, plans.get))
    provenance = None
    if export.view is None:
        provenance = await anyio.to_thread.run_sync(
            partial(Provenance, studio, leases, export.files)
        )
    warnings = [
        warning
        for view, lease in leases.items()
        for warning in _unrendered(studio, lease, view if export.view is None else None)
    ]
    # Views that read one notebook run it alike, so each of its cells fails once.
    failures: dict[ExportWarning, None] = {}
    staging = recording_directory(target.path)
    captures = Path(
        await anyio.to_thread.run_sync(
            partial(tempfile.mkdtemp, prefix="marimo-studio-captures-")
        )
    )
    try:
        for view, lease in leases.items():
            root = export.root(view)
            step = partial(
                StaticExportProgress.from_step,
                view=view,
                host=static_host(studio, view),
            )
            reads: dict[str | None, RecordedReads] = {}
            for source, plan in export.plans[view].items():
                path = root / source_root(source)
                progress(step("record_started", message=_started(export, source)))
                async with open_source(view, source) as opened:
                    recorded = await _record(
                        lease,
                        view,
                        source,
                        opened,
                        staging / path,
                        captures=captures,
                        plan=plan,
                        timeout=record_timeout,
                        progress=lambda done, state, took, step=step, source=source: (
                            progress(
                                step(
                                    "state_recorded",
                                    completed=done,
                                    elapsed_seconds=took,
                                    message=f"{source or ''} {state}".strip(),
                                )
                            )
                        ),
                    )
                progress(step("record_finished", message=source))
                reads[source] = recorded.reads
                failures |= dict.fromkeys(
                    replace(failure, source=source) for failure in recorded.failures
                )
                named = view if export.view is None else None
                warnings += [
                    replace(warning, view=named, source=source)
                    for warning in recorded.warnings
                ]
                if provenance is not None:
                    provenance.recorded(view, source, path, recorded.recording)
                await anyio.to_thread.run_sync(
                    stage_files,
                    staging,
                    (
                        (path / file, data)
                        for file, data in recorded_files(recorded.recording)
                    ),
                )
            if reads and lease.artifact.renders:
                progress(step("render_started"))
                rendered = await render_states(
                    view,
                    PublishedViews(studio, leases),
                    lease,
                    reads,
                    staging / root,
                    plans=export.plans[view].values(),
                    progress=lambda done, total, render, step=step: progress(
                        step(
                            "state_rendered",
                            completed=done,
                            total=total,
                            message=render,
                        )
                    ),
                )
                progress(step("render_finished", message=f"{len(rendered)} renders"))
        step = _bundling(export)
        progress(step("bundle_started", None))
        await anyio.to_thread.run_sync(
            partial(staging.mkdir, parents=True, exist_ok=True)
        )
        count, size = await anyio.to_thread.run_sync(
            partial(
                write_export, target, export_files(export, provenance), staging=staging
            )
        )
        progress(step("bundle_finished", f"{count} files"))
    finally:
        with anyio.CancelScope(shield=True):
            for directory in (staging, captures):
                await anyio.to_thread.run_sync(
                    partial(shutil.rmtree, directory, ignore_errors=True)
                )
    return ExportResult(
        path=studio.path,
        notebook=studio.notebook,
        view=export.view,
        views={
            name: lease.artifact.artifact_revision for name, lease in leases.items()
        },
        output=target.path,
        files=count,
        size=size,
        failures=tuple(failures),
        warnings=tuple(warnings),
    )


def _unrendered(
    studio: StudioWorkspace, lease: ArtifactLease, view: str | None
) -> Iterator[ExportWarning]:
    """A warning for each document no exported page can show: one that reads a
    notebook that runs in the page, where Studio cannot render."""
    for render, read in lease.artifact.renders.items():
        for source in read or tuple(lease.artifact.sources):
            if studio.runs_in_browser(source):
                notebook = "the notebook" if source is None else source
                yield ExportWarning(
                    "render-results-unavailable",
                    f"The page shows no file for {render}, because {notebook} runs in "
                    "the page and Studio renders from the notebooks it runs. Remove "
                    'runtime = "browser" to export the rendered files.',
                    view=view,
                    source=source,
                )
                break


def _started(export: Export, source: str | None) -> str:
    if source in export.files:
        named = "the notebook's" if source is None else f"{source}'s"
        return f"Running {named} cells"
    return " ".join(filter(None, ("Reading the running notebook", source)))


def _bundling(
    export: Export,
) -> Callable[[StaticExportStepKind, str | None], StaticExportProgress]:
    host = static_host(export.studio, export.view)
    return lambda kind, message: StaticExportProgress.from_step(
        kind, view=export.view, host=host, message=message
    )


async def _record(
    lease: ArtifactLease,
    view: str,
    name: str | None,
    source: Source,
    destination: Path,
    *,
    captures: Path,
    plan: RecordingPlan,
    timeout: float,
    progress: Callable[[int, str, float], None],
) -> Recorded:
    """Record one notebook of one view. Each recorded state moves the deadline,
    so `timeout` bounds one state, however many the plan declares."""
    deadline = anyio.CancelScope()

    def recorded_state(done: int, state: str, took: float) -> None:
        deadline.deadline = anyio.current_time() + timeout
        progress(done, state, took)

    await anyio.to_thread.run_sync(
        partial(destination.parent.mkdir, parents=True, exist_ok=True)
    )
    recorded = None
    deadline.deadline = anyio.current_time() + timeout
    with deadline:
        recorded = await record_source(
            lease.artifact,
            view,
            name,
            source,
            destination,
            captures=captures,
            plan=plan,
            progress=recorded_state,
        )
    if recorded is None:
        raise ExportError(
            f"Recording one state of the view took longer than {timeout:g} seconds",
            hint="Pass a larger --record-timeout.",
            details={"code": "record-timeout"},
        )
    return recorded


def export_files(
    export: Export, provenance: Provenance | None
) -> Iterator[tuple[PurePosixPath, bytes]]:
    """Each file of the folder beside the recordings."""
    studio = export.studio
    navigation = None
    if export.view is None and studio.title is not None:
        titles = {name: view.title for name, view in studio.views.items()}
        navigation = Navigation(studio.title, titles)
    wheel = None
    for view, lease in export.leases.items():
        root = export.root(view)
        artifact = lease.artifact
        assets = posixpath.relpath(EXPORT_ASSETS, root)
        for path, data in page_files(
            lease,
            export.reach,
            assets=assets,
            navigation=None if navigation is None else (navigation, view),
        ):
            yield root / path, data
        for source in artifact.sources:
            if not studio.runs_in_browser(source):
                continue
            notebook = studio.sources[source].notebook
            assert notebook is not None
            wheel = wheel or BrowserWheel.read(browser_assets_path())
            path = root / source_root(source) / BROWSER_CONFIGURATION
            installed = posixpath.join(EXPORT_ASSETS, wheel.path.as_posix())
            yield (
                path,
                configuration(
                    view,
                    artifact.artifact_revision,
                    grant_for(artifact, source),
                    notebook,
                    wheel,
                    posixpath.relpath(installed, path.parent),
                ),
            )
    yield from asset_files(wheel)
    if export.view is None:
        yield ENTRY, _redirect(studio.default_view)
    if provenance is not None:
        yield PROVENANCE, provenance.encode()


def _redirect(view: str) -> bytes:
    target = f"./{view}/"
    return (
        "<!doctype html>\n"
        '<html><head><meta charset="utf-8">'
        f'<meta http-equiv="refresh" content="0; url={target}">'
        f'<link rel="canonical" href="{target}">'
        f"<title>Redirecting to {target}</title></head>"
        f'<body><a href="{target}">Open the views</a></body></html>\n'
    ).encode()
