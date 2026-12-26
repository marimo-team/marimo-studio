"""Build and export a view for a browser or snapshot host."""

from __future__ import annotations

import itertools
import shutil
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from functools import partial
from pathlib import Path
from typing import TypeAlias

import anyio
from marimo_export import RecordingPlan

from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._delivery.export import (
    ExportResult,
    browser_files,
    destination,
    recorded_files,
    recording_directory,
    snapshot_files,
    write_export,
)
from marimo_studio._delivery.pages.assets import (
    browser_assets_path,
    validate_browser_sources,
)
from marimo_studio._delivery.pages.browser import BrowserWheel
from marimo_studio._delivery.pages.browser import configuration as browser_configuration
from marimo_studio._delivery.progress import (
    StaticExportProgress,
    StaticExportStepKind,
    StaticHost,
)
from marimo_studio._delivery.published import grant_for
from marimo_studio._delivery.recording import (
    FRESH,
    RECORD_TIMEOUT,
    Source,
    cells_of,
    reads_of,
    record_view,
)
from marimo_studio._processes.cancellation import run_provider_operation
from marimo_studio._views.build import build_view_project_sync
from marimo_studio._views.plan import load_plan
from marimo_studio._workspace.config import load_studio
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio.errors import ExportError

OpenSource: TypeAlias = Callable[
    [StudioWorkspace, str, ArtifactLease], AbstractAsyncContextManager[Source]
]
"""Open the notebook a view's recording reads, from the view's publication."""


async def export_view(
    notebook: Path,
    view: str,
    output: Path,
    *,
    force: bool,
    open_source: OpenSource,
    attached: bool = False,
    progress: Callable[[StaticExportProgress], None] | None = None,
    record_timeout: float = RECORD_TIMEOUT,
) -> ExportResult:
    """Export view `view` of `notebook` as static files in `output`.

    Builds the view's production publication when it has none that is
    current. A notebook whose host is `browser` runs in the page: the folder
    holds its source and the view's grant, and nothing runs at export.
    A snapshot export records the notebook `open_source` opens: its state and
    each state in the view's `states.yaml`, each within `record_timeout`
    seconds. The `snapshot` host serves requests from that recording. An
    `attached` notebook was already running, and is recorded in the state it
    has. Raises `ExportError` for a destination `destination` refuses, a view
    whose hosts read values the export cannot list, a run that fails, a
    recording that fails or takes longer, and an attached notebook whose view
    runs in the browser or whose plan sets controls,
    `BrowserConfigurationTooLargeError` for a `browser` configuration above
    its limit, and `ProtocolError` when a source checkout's browser assets
    are older than its sources.
    """
    report = progress or (lambda _event: None)
    await anyio.to_thread.run_sync(validate_browser_sources)
    studio = await anyio.to_thread.run_sync(load_studio, notebook)
    host: StaticHost = "browser" if studio.default_host == "browser" else "snapshot"

    if attached and host == "browser":
        raise ExportError(
            f'{notebook.name} sets host = "browser", so its page runs the saved '
            "notebook and shows no running one's results",
            hint="Export without --attach.",
        )

    def step(kind: StaticExportStepKind, message: str | None = None) -> None:
        report(
            StaticExportProgress.from_step(kind, view=view, host=host, message=message)
        )

    target = await anyio.to_thread.run_sync(
        partial(destination, output, studio, force=force)
    )
    project = studio.view(view)
    step("build_started")
    lease = await run_provider_operation(
        partial(build_view_project_sync, project, profile="production"),
        discard=lambda built: built.close(),
    )
    if host == "browser":
        try:
            artifact = lease.artifact
            step("build_finished", artifact.artifact_revision)
            step("bundle_started")
            wheel = await anyio.to_thread.run_sync(
                lambda: BrowserWheel.read(browser_assets_path())
            )
            configuration = await anyio.to_thread.run_sync(
                partial(
                    browser_configuration,
                    view,
                    artifact.artifact_revision,
                    grant_for(artifact),
                    notebook,
                    wheel,
                    # The configuration sits one directory below the assets'.
                    f"../assets/{wheel.path.as_posix()}",
                )
            )
            files, size = await anyio.to_thread.run_sync(
                write_export, target, browser_files(lease, configuration, wheel)
            )
            step("bundle_finished", f"{files} files")
        finally:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(lease.close)
        return ExportResult(
            notebook=notebook,
            view=view,
            revision=artifact.artifact_revision,
            output=target.path,
            files=files,
            size=size,
            warnings=(),
        )
    try:
        artifact = lease.artifact
        step("build_finished", artifact.artifact_revision)
        reads = reads_of(artifact.sites, artifact.declared)
        plan = (
            await anyio.to_thread.run_sync(load_plan, project.root) or RecordingPlan()
        )
        if attached and plan.states is not None and any(plan.states.states.values()):
            raise ExportError(
                f"{view} records states that set controls, which would move the "
                "controls of the running notebook",
                hint=FRESH,
            )
        step(
            "record_started",
            "Reading the running notebook"
            if attached
            else "Running the notebook's cells",
        )
        staging = recording_directory(target.path)
        await anyio.to_thread.run_sync(
            partial(staging.parent.mkdir, parents=True, exist_ok=True)
        )
        try:
            async with open_source(studio, view, lease) as source:
                # Each recorded state moves the deadline, so the limit
                # bounds one state, however many states the plan declares.
                deadline = anyio.CancelScope()

                def recorded_state(done: int, state: str, took: float) -> None:
                    deadline.deadline = anyio.current_time() + record_timeout
                    report(
                        StaticExportProgress.from_step(
                            "state_recorded",
                            view=view,
                            host=host,
                            completed=done,
                            elapsed_seconds=took,
                            message=state,
                        )
                    )

                recorded = None
                deadline.deadline = anyio.current_time() + record_timeout
                with deadline:
                    recorded = await record_view(
                        source,
                        view,
                        staging,
                        reads=reads,
                        cells=cells_of(artifact.sites),
                        plan=plan,
                        renders=()
                        if artifact.template is None
                        else artifact.template.renders,
                        progress=recorded_state,
                    )
                if recorded is None:
                    raise ExportError(
                        "Recording one state of the view took longer than "
                        f"{record_timeout:g} seconds",
                        hint="Pass a larger --record-timeout.",
                        details={"code": "record-timeout"},
                    )
            step("record_finished")
            step("bundle_started")
            files, size = await anyio.to_thread.run_sync(
                partial(
                    write_export,
                    target,
                    itertools.chain(
                        recorded_files(recorded.recording), snapshot_files(lease)
                    ),
                    staging=staging,
                )
            )
        finally:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(
                    partial(shutil.rmtree, staging, ignore_errors=True)
                )
        step("bundle_finished", f"{files} files")
    finally:
        with anyio.CancelScope(shield=True):
            await anyio.to_thread.run_sync(lease.close)
    return ExportResult(
        notebook=notebook,
        view=view,
        revision=artifact.artifact_revision,
        output=target.path,
        files=files,
        size=size,
        warnings=recorded.warnings,
    )
