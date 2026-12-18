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
from marimo_studio._delivery.pages.browser import (
    BrowserWheel,
    check_browser_requirements,
)
from marimo_studio._delivery.pages.browser import configuration as browser_configuration
from marimo_studio._delivery.progress import (
    StaticExportProgress,
    StaticExportStepKind,
    StaticHost,
)
from marimo_studio._delivery.published import grant_for
from marimo_studio._delivery.recording import (
    RECORD_TIMEOUT,
    Snapshot,
    reads_of,
    record_view,
)
from marimo_studio._processes.cancellation import run_provider_operation
from marimo_studio._views.build import build_view_project_sync
from marimo_studio._views.plan import load_plan
from marimo_studio._workspace.config import load_studio
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio._workspace.view_owners import (
    PresentViewOwner,
    require_view_generations,
)
from marimo_studio.errors import ExportError

OpenSnapshot: TypeAlias = Callable[
    [Path, StudioWorkspace, str, ArtifactLease, frozenset[str], int],
    AbstractAsyncContextManager[Snapshot],
]


async def export_view(
    notebook: Path,
    view: str,
    output: Path,
    *,
    owner: PresentViewOwner | None = None,
    force: bool,
    open_snapshot: OpenSnapshot,
    progress: Callable[[StaticExportProgress], None] | None = None,
    record_timeout: float = RECORD_TIMEOUT,
) -> ExportResult:
    """Export view `view` of `notebook` as static files in `output`.

    Builds the view's production publication when it has none that is
    current. A notebook whose host is `browser` runs in the page: the folder
    holds its source and the view's grant, and nothing runs at export.
    A snapshot export runs the notebook in a private host and records the
    view's reads through the gateway. The export records the initial state
    and each state in the view's `states.yaml`, each within `record_timeout`
    seconds.
    The `snapshot` host serves requests from that recording. Raises `ExportError` for a
    destination `destination` refuses, a view whose hosts read values the
    export cannot list, a run that fails, a recording that fails or takes
    longer, `StatesError` for states the notebook refuses,
    `BrowserConfigurationTooLargeError` for a `browser` configuration above
    its limit, and `ProtocolError` when a source checkout's browser assets
    are older than its sources.
    """
    report = progress or (lambda _event: None)
    studio = await anyio.to_thread.run_sync(load_studio, notebook)
    if owner is not None:
        require_view_generations(
            studio,
            view,
            expected_catalog_generation=owner.catalog_generation,
            expected_generation=owner.view_generation,
        )
    await anyio.to_thread.run_sync(validate_browser_sources)
    host: StaticHost = "browser" if studio.default_host == "browser" else "snapshot"

    def step(kind: StaticExportStepKind, message: str | None = None) -> None:
        report(
            StaticExportProgress.from_step(kind, view=view, host=host, message=message)
        )

    target = await anyio.to_thread.run_sync(
        partial(destination, output, studio, force=force)
    )
    project = studio.view(view)
    wheel = None
    if host == "browser":
        wheel = await anyio.to_thread.run_sync(
            lambda: BrowserWheel.read(browser_assets_path())
        )
        await anyio.to_thread.run_sync(check_browser_requirements, notebook, wheel)
    step("build_started")
    lease = await run_provider_operation(
        partial(
            build_view_project_sync,
            project,
            profile="production",
            expected_generation=studio.view_generations[view],
        ),
        discard=lambda built: built.close(),
    )
    if wheel is not None:
        try:
            artifact = lease.artifact
            step("build_finished", artifact.artifact_revision)
            step("bundle_started")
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
        grant = grant_for(artifact)
        plan = (
            await anyio.to_thread.run_sync(load_plan, project.root) or RecordingPlan()
        )
        controls = frozenset(
            name
            for state in (() if plan.states is None else plan.states.states.values())
            for name in state
        )
        step("record_started", "Running the notebook's cells")
        staging = recording_directory(target.path)
        await anyio.to_thread.run_sync(
            partial(staging.parent.mkdir, parents=True, exist_ok=True)
        )
        try:
            async with open_snapshot(
                notebook, studio, view, lease, controls, plan.limits.member_bytes
            ) as snapshot:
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
                        snapshot.host,
                        snapshot.http,
                        view,
                        staging,
                        reads=reads,
                        cells=None
                        if grant.cells is None
                        else tuple(sorted(grant.cells)),
                        code=grant.code,
                        plan=plan,
                        renders=()
                        if artifact.template is None
                        else artifact.template.renders,
                        rendering=snapshot.renders,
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
