"""Turn one current view project into a verified published artifact.

Studio checks provider availability, inspects the live project, captures the
declared inputs into an immutable snapshot, and runs the provider with bounded
commands and cancellation. Provider output stays in staging until artifact
validation succeeds.

Immediately before publication, Studio confirms that the live source still
matches the snapshot that was built. Matching published output may be reused
after the same check. A failed, cancelled, or superseded build records its
diagnostics while preserving the last successful publication when one exists.
This service backs direct builds, live development, validation, serving, and
static export.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Protocol

from marimo_studio._artifacts.codec import receipt_diagnostics
from marimo_studio._artifacts.inputs import (
    BuildInputState,
    build_input_state,
    project_revision_snapshot,
    snapshot_revision,
)
from marimo_studio._artifacts.lock import build_lock
from marimo_studio._artifacts.publication import (
    BUILD_CANCELLED,
    ArtifactCommitRejected,
    TemplateCandidate,
    capture_artifact_candidate,
    prepare_artifact_build,
    prepare_artifact_publication,
    project_build_error,
    publish_artifact_candidate,
    record_build_failure,
    record_build_started,
    restore_cached_artifact,
)
from marimo_studio._artifacts.records import ArtifactSource
from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._host.values import NO_VALUES
from marimo_studio._processes.cancellation import (
    ProviderOperationControl,
    current_provider_operation,
    provider_cancellation,
    run_provider_operation,
)
from marimo_studio._processes.provider_runner import (
    DEFAULT_PROVIDER_COMMAND_TIMEOUT,
    create_provider_runner,
)
from marimo_studio._processes.supervisor import (
    ProcessCleanupError,
    raise_process_cleanup,
)
from marimo_studio._providers.host.identity import ProviderProvenance
from marimo_studio._providers.host.registry import provider_registry
from marimo_studio._views.instrumentation import (
    authored_diagnostics,
    instrument_sites,
    missing_site_diagnostics,
    unknown_render_diagnostics,
)
from marimo_studio._views.plan import PlanError, load_plan
from marimo_studio._views.project_inspection import inspection_request
from marimo_studio._views.provider_cache import provider_cache_root
from marimo_studio._views.publication_hold import read_publication_hold
from marimo_studio._views.records import DiagnosticsError, ViewBuild
from marimo_studio._views.renders import Renderer, renderer_missing
from marimo_studio._views.values import ValuesError, load_values
from marimo_studio._workspace.config import load_studio
from marimo_studio._workspace.generation import view_generation
from marimo_studio._workspace.mutation_lock import view_build_lock, view_mutation_lock
from marimo_studio._workspace.project_manifest import (
    CatalogProject,
    decode_view_manifest,
    load_view_project,
)
from marimo_studio._workspace.toml import read_toml
from marimo_studio._workspace.tools import notebook_tools
from marimo_studio._workspace.view_owners import require_view_generations
from marimo_studio.errors import (
    ConfigurationError,
    ViewGenerationConflictError,
    ViewProjectError,
)
from marimo_studio.view_providers import (
    BuildProfile,
    BuildRequest,
    BuildResult,
    InspectionRequest,
    ProjectDiagnostic,
    ProjectInspection,
    ProviderAvailability,
    ProviderCancellation,
    ViewProject,
)
from marimo_studio.view_providers._artifact_sites import render_sites


class BuildProvider(Renderer, Protocol):
    def availability(self) -> ProviderAvailability: ...

    def inspect(self, request: InspectionRequest) -> ProjectInspection: ...

    def build(self, request: BuildRequest) -> BuildResult: ...

    def provenance(self) -> ProviderProvenance: ...


def _inspection_failures(
    inspection: ProjectInspection,
) -> tuple[ProjectDiagnostic, ...]:
    return tuple(
        diagnostic
        for diagnostic in inspection.diagnostics
        if diagnostic.severity == "error"
    )


def _require_buildable_inspection(
    project: CatalogProject,
    profile: BuildProfile,
    inspection: ProjectInspection,
    started: float,
    project_revision: str | None = None,
) -> ProjectInspection:
    failures = _inspection_failures(inspection)
    if failures:
        record_build_failure(
            project,
            profile,
            failures,
            started,
            project_revision,
        )
    return inspection


def _require_available_provider(
    project: CatalogProject,
    profile: BuildProfile,
    provider: BuildProvider,
    started: float,
) -> None:
    availability = provider.availability()
    if not availability.available:
        detail = f": {availability.reason.rstrip('.')}" if availability.reason else ""
        message = f"View provider {project.provider!r} is unavailable{detail}."
        record_build_failure(
            project,
            profile,
            (
                ProjectDiagnostic(
                    code="provider-unavailable",
                    severity="error",
                    message=message,
                    hint=availability.action or "",
                ),
            ),
            started,
        )


def _inspect_provider(
    project: CatalogProject,
    profile: BuildProfile,
    provider: BuildProvider,
    started: float,
    cancellation: ProviderCancellation,
) -> ProjectInspection:
    _require_available_provider(project, profile, provider, started)
    try:
        inspection = provider.inspect(inspection_request(project))
    except Exception as error:
        raise_process_cleanup(error)
        record_build_failure(
            project,
            profile,
            (
                BUILD_CANCELLED
                if cancellation.cancelled
                else ProjectDiagnostic(
                    code="provider-inspection-failed",
                    severity="error",
                    message=f"View provider inspection failed: {error}",
                    hint="Fix the provider project or reinstall its dependencies.",
                ),
            ),
            started,
        )
    return _require_buildable_inspection(
        project,
        profile,
        inspection,
        started,
    )


def _inspect_snapshot(
    project: CatalogProject,
    snapshot: ViewProject,
    profile: BuildProfile,
    provider: BuildProvider,
    started: float,
    cancellation: ProviderCancellation,
) -> ProjectInspection:
    try:
        inspection = provider.inspect(inspection_request(snapshot))
    except Exception as error:
        raise_process_cleanup(error)
        record_build_failure(
            project,
            profile,
            (
                BUILD_CANCELLED
                if cancellation.cancelled
                else ProjectDiagnostic(
                    code="provider-snapshot-inspection-failed",
                    severity="error",
                    message=f"View input snapshot inspection failed: {error}",
                    hint="Restore provider-declared inputs, then build the view again.",
                ),
            ),
            started,
        )
    return _require_buildable_inspection(
        project,
        profile,
        inspection,
        started,
    )


def _project_stability_failure(
    project: CatalogProject,
    inspection: ProjectInspection,
    expected_state: BuildInputState,
) -> ProjectDiagnostic | None:
    try:
        actual_state = build_input_state(
            project,
            inspection,
            observed=expected_state,
        )
    except Exception as error:
        return ProjectDiagnostic(
            code="project-stability-check-failed",
            severity="error",
            message=f"View project stability check failed: {error}",
        )
    if actual_state != expected_state:
        return ProjectDiagnostic(
            code="project-changed-during-build",
            severity="error",
            message=(
                "View project changed while its artifact was built. Build it again."
            ),
        )
    return None


def _capture_commit_state(
    project: CatalogProject,
    profile: BuildProfile,
    inspection: ProjectInspection,
    expected_revision: str,
    started: float,
    provider: BuildProvider,
) -> BuildInputState:
    """Hash live inputs outside the mutation lock and retain cheap identities."""
    try:
        captured = project_revision_snapshot(
            project,
            inspection,
            provider.provenance(),
        )
    except Exception as error:
        record_build_failure(
            project,
            profile,
            (
                ProjectDiagnostic(
                    code="project-stability-check-failed",
                    severity="error",
                    message=f"View project stability check failed: {error}",
                ),
            ),
            started,
            expected_revision,
        )
    if captured.revision != expected_revision:
        record_build_failure(
            project,
            profile,
            (
                ProjectDiagnostic(
                    code="project-changed-during-build",
                    severity="error",
                    message=(
                        "View project changed while its artifact was built. "
                        "Build it again."
                    ),
                ),
            ),
            started,
            expected_revision,
        )
    return captured.state


@contextmanager
def _stable_artifact_commit(
    project: CatalogProject,
    profile: BuildProfile,
    inspection: ProjectInspection,
    expected_revision: str,
    expected_state: BuildInputState,
    started: float,
    expected_generation: str | None,
    *,
    build_started: bool,
) -> Generator[Callable[[], ProjectDiagnostic | None]]:
    """Keep Studio source writes out of the final identity and receipt transaction."""
    with view_mutation_lock(project.root.parent, project.name):
        _require_build_generation(project, expected_generation)

        def confirm_current() -> ProjectDiagnostic | None:
            _require_build_generation(project, expected_generation)
            return _project_stability_failure(
                project,
                inspection,
                expected_state,
            )

        try:
            yield confirm_current
        except ArtifactCommitRejected as rejection:
            if not build_started:
                raise project_build_error(
                    project, (rejection.diagnostic,)
                ) from rejection
            record_build_failure(
                project,
                profile,
                (rejection.diagnostic,),
                started,
                expected_revision,
            )


def _require_build_generation(
    project: CatalogProject,
    expected_generation: str | None,
) -> None:
    if expected_generation is None:
        return
    try:
        current_generation = view_generation(project)
    except (ConfigurationError, OSError) as error:
        raise ViewGenerationConflictError(project.name, None) from error
    if current_generation != expected_generation:
        raise ViewGenerationConflictError(project.name, current_generation)


def _publication_hold_diagnostic(project: CatalogProject) -> ProjectDiagnostic | None:
    hold = read_publication_hold(project.root)
    if hold is None or hold.status != "active":
        return None
    return ProjectDiagnostic(
        code="publication-held",
        severity="error",
        message=f"Publication is held by {hold.owner!r} until {hold.expiry}.",
        hint=(
            "Release the hold with its token, which view inspection reports, or "
            "wait for it to expire. Then build the view again."
        ),
    )


def _load_build_owner(
    project: CatalogProject,
    profile: BuildProfile,
) -> tuple[CatalogProject, BuildProfile, BuildProvider]:
    registry = provider_registry()
    with view_mutation_lock(project.root.parent, project.name):
        selected = registry.validate_project(
            load_view_project(project.root, locations=project.locations)
        )
        selected_profile = registry.validate_profile(selected.provider, profile)
        provider = registry.get(selected.provider)
        current = registry.validate_project(
            load_view_project(selected.root, locations=selected.locations)
        )
        if current != selected:
            raise ConfigurationError(
                f"View project {selected.name!r} changed before its build started"
            )
    return current, selected_profile, provider


def publish_view(
    project: CatalogProject,
    profile: BuildProfile,
    *,
    inspection: ProjectInspection | None = None,
    input_id: str | None = None,
    expected_generation: str | None = None,
) -> ArtifactLease:
    """Build one profile through provider and artifact owners."""
    if (inspection is None) != (input_id is None):
        raise ConfigurationError(
            "Prepared view builds require both inspection and input_id"
        )
    with (
        notebook_tools(project.locations.notebook),
        view_build_lock(project.root.parent, project.name),
    ):
        current, profile, provider = _load_build_owner(project, profile)
        _require_build_generation(current, expected_generation)
        with build_lock(current) as acquired:
            if not acquired:
                raise RuntimeError("Blocking artifact build lock was not acquired")
            return _publish_locked(
                current,
                profile,
                provider,
                inspection=inspection,
                input_id=input_id,
                expected_generation=expected_generation,
            )


def _publish_locked(
    project: CatalogProject,
    profile: BuildProfile,
    provider: BuildProvider,
    *,
    inspection: ProjectInspection | None,
    input_id: str | None,
    expected_generation: str | None,
) -> ArtifactLease:
    started = time.monotonic()
    control = current_provider_operation() or ProviderOperationControl()
    cancellation = control.cancellation
    if inspection is not None:
        assert input_id is not None
        try:
            current = project_revision_snapshot(
                project, inspection, provider.provenance()
            )
        except (ConfigurationError, OSError) as error:
            raise_process_cleanup(error)
            raise ViewProjectError(
                "View inputs changed before the prepared build started.",
                source=project.manifest,
                hint="Inspect the current source, then build the view again.",
            ) from error
        if current.revision != input_id:
            raise ViewProjectError(
                "View inputs changed before the prepared build started.",
                source=project.manifest,
                hint="Inspect the current source, then build the view again.",
            )
    failures = _inspection_failures(inspection) if inspection is not None else ()
    if failures:
        prepare_artifact_build(project, profile)
        record_build_failure(
            project,
            profile,
            failures,
            started,
            input_id,
        )
    preparation = prepare_artifact_build(project, profile)
    discovered = (
        inspection
        if inspection is not None
        else _inspect_provider(project, profile, provider, started, cancellation)
    )
    if (
        input_id is not None
        and preparation.current is not None
        and preparation.current.project_revision == input_id
        and preparation.current_snapshot is not None
    ):
        commit_state = _capture_commit_state(
            project,
            profile,
            discovered,
            input_id,
            started,
            provider,
        )
        with _stable_artifact_commit(
            project,
            profile,
            discovered,
            input_id,
            commit_state,
            started,
            expected_generation,
            build_started=False,
        ) as confirm_current:
            cached = restore_cached_artifact(
                project,
                profile,
                input_id,
                preparation.current,
                preparation.current_snapshot,
                control,
                confirm_current=confirm_current,
            )
        if cached is not None:
            return cached
    if inspection is not None:
        # A prepared inspection skipped `_inspect_provider`, so check the
        # provider before it builds. A current artifact needs no provider.
        _require_available_provider(project, profile, provider, started)
    try:
        candidate_owner = capture_artifact_candidate(project, discovered)
        with candidate_owner as candidate:
            snapshot = candidate.snapshot.project
            snapshot_inspection = _inspect_snapshot(
                project,
                snapshot,
                profile,
                provider,
                started,
                cancellation,
            )
            provenance = provider.provenance()
            revision = snapshot_revision(
                candidate.snapshot,
                provenance,
            )
            if inspection is not None and (input_id is None or revision != input_id):
                record_build_failure(
                    project,
                    profile,
                    (
                        ProjectDiagnostic(
                            code="project-snapshot-changed",
                            severity="error",
                            message=(
                                "View inputs changed before the build snapshot "
                                "completed."
                            ),
                            hint="Build the view again.",
                        ),
                    ),
                    started,
                    input_id,
                )

            if (
                preparation.current is not None
                and preparation.current.project_revision == revision
                and preparation.current_snapshot is not None
            ):
                commit_state = _capture_commit_state(
                    project,
                    profile,
                    discovered,
                    revision,
                    started,
                    provider,
                )
                with _stable_artifact_commit(
                    project,
                    profile,
                    discovered,
                    revision,
                    commit_state,
                    started,
                    expected_generation,
                    build_started=False,
                ) as confirm_current:
                    cached = restore_cached_artifact(
                        project,
                        profile,
                        revision,
                        preparation.current,
                        preparation.current_snapshot,
                        control,
                        confirm_current=confirm_current,
                    )
                if cached is not None:
                    return cached

            held = _publication_hold_diagnostic(project)
            if held is not None:
                record_build_failure(project, profile, (held,), started, revision)
            if snapshot_inspection.renders and not provider.can_render:
                record_build_failure(
                    project,
                    profile,
                    (renderer_missing(),),
                    started,
                    revision,
                )
            try:
                load_plan(snapshot.root)
            except PlanError as error:
                record_build_failure(
                    project, profile, (error.diagnostic,), started, revision
                )
            try:
                document = read_toml(snapshot.manifest)
                manifest = decode_view_manifest(document, snapshot.manifest)
                declared = (
                    NO_VALUES
                    if manifest.sources
                    else load_values(snapshot.root, document)
                )
                sources = {
                    alias: ArtifactSource(
                        source.capabilities,
                        load_values(
                            snapshot.root,
                            {
                                "values": dict(source.values),
                                "rules": list(source.rules),
                            },
                            notebook=alias,
                        ),
                    )
                    for alias, source in manifest.sources.items()
                }
            except ValuesError as error:
                record_build_failure(
                    project, profile, (error.diagnostic,), started, revision
                )
            try:
                sites, insertions = instrument_sites(
                    snapshot.root,
                    snapshot_inspection.sites,
                )
            except DiagnosticsError as error:
                record_build_failure(
                    project,
                    profile,
                    error.diagnostics,
                    started,
                    revision,
                )
            record_build_started(
                project,
                profile,
                revision,
            )
            command_timeout = DEFAULT_PROVIDER_COMMAND_TIMEOUT
            request = BuildRequest(
                project=snapshot,
                inspection=snapshot_inspection,
                inputs=tuple(candidate.snapshot.input_digests),
                project_revision=revision,
                profile=profile,
                staging_root=candidate.files_root,
                template_root=candidate.template_root,
                work_root=candidate.work_root,
                cache_root=provider_cache_root(snapshot.provider),
                cancellation=cancellation,
                runner=create_provider_runner(
                    snapshot.root,
                    cancellation,
                    command_timeout,
                ),
                command_timeout=command_timeout,
            )
            try:
                report = provider.build(request)
            except Exception as error:
                raise_process_cleanup(error)
                record_build_failure(
                    project,
                    profile,
                    (
                        BUILD_CANCELLED
                        if cancellation.cancelled
                        else ProjectDiagnostic(
                            code="provider-build-failed",
                            severity="error",
                            message=f"View provider build failed: {error}",
                            hint=(
                                "Fix the provider diagnostic and build the view again."
                            ),
                        ),
                    ),
                    started,
                    revision,
                )
            report = replace(
                report,
                diagnostics=authored_diagnostics(report.diagnostics, insertions),
            )
            failures = tuple(
                diagnostic
                for diagnostic in report.diagnostics
                if diagnostic.severity == "error"
            )
            if failures or report.document is None:
                record_build_failure(
                    project,
                    profile,
                    failures
                    or (
                        ProjectDiagnostic(
                            code="artifact-document-missing",
                            severity="error",
                            message="Provider produced no artifact document.",
                        ),
                    ),
                    started,
                    revision,
                )
            unknown = unknown_render_diagnostics(
                candidate.files_root,
                report.document,
                {render.source for render in snapshot_inspection.renders},
            )
            if unknown:
                record_build_failure(project, profile, unknown, started, revision)
            template = (
                TemplateCandidate(
                    candidate.template_root,
                    tuple(render.source for render in snapshot_inspection.renders),
                    provenance.build_fingerprint,
                )
                if snapshot_inspection.renders
                else None
            )
            sites = (
                *sites,
                *render_sites(snapshot_inspection.renders, report.output_sizes),
            )
            prepared = prepare_artifact_publication(
                project,
                profile,
                candidate,
                sites,
                report.document,
                revision,
                started,
                template=template,
                capabilities=manifest.capabilities,
                declared=declared,
                sources=sources,
            )
            report = replace(
                report,
                diagnostics=receipt_diagnostics(
                    (
                        *report.diagnostics,
                        *missing_site_diagnostics(
                            prepared.publication_root / "files",
                            prepared.manifest.sites,
                        ),
                    )
                ),
            )
            commit_state = _capture_commit_state(
                project,
                profile,
                discovered,
                revision,
                started,
                provider,
            )
            with _stable_artifact_commit(
                project,
                profile,
                discovered,
                revision,
                commit_state,
                started,
                expected_generation,
                build_started=True,
            ) as confirm_current:
                held = _publication_hold_diagnostic(project)
                if held is not None:
                    raise ArtifactCommitRejected(held)
                published = publish_artifact_candidate(
                    project,
                    profile,
                    prepared,
                    provenance,
                    report,
                    revision,
                    started,
                    (
                        preparation.current_snapshot
                        if preparation.current is not None
                        and preparation.current.artifact_revision
                        == prepared.manifest.artifact_revision
                        else None
                    ),
                    control,
                    confirm_current=confirm_current,
                )
            return published
    except (ViewProjectError, ProcessCleanupError):
        raise
    except (OSError, ConfigurationError) as error:
        record_build_failure(
            project,
            profile,
            (
                ProjectDiagnostic(
                    code="project-snapshot-failed",
                    severity="error",
                    message=str(error),
                    hint="Restore provider-declared inputs, then build the view again.",
                ),
            ),
            started,
            input_id,
        )


def build_view_project_sync(
    project: CatalogProject,
    *,
    profile: BuildProfile = "development",
    control: ProviderOperationControl | None = None,
    expected_generation: str | None = None,
) -> ArtifactLease:
    """Publish one artifact from a synchronous application owner."""
    operation = control or current_provider_operation() or ProviderOperationControl()
    with provider_cancellation(operation):
        return publish_view(
            project,
            profile,
            expected_generation=expected_generation,
        )


def _build_view_project_result_sync(
    project: CatalogProject,
    *,
    profile: BuildProfile,
    expected_generation: str | None,
) -> ViewBuild:
    with build_view_project_sync(
        project,
        profile=profile,
        expected_generation=expected_generation,
    ) as lease:
        artifact = lease.artifact
        from marimo_studio._artifacts.repository import read_artifact_state

        build = read_artifact_state(project, profile).build
        return ViewBuild(
            view=project.name,
            profile=profile,
            revision=artifact.artifact_revision,
            issues=build.diagnostics,
        )


async def build_view_project(
    project: CatalogProject,
    *,
    profile: BuildProfile = "development",
    expected_generation: str | None = None,
) -> ViewBuild:
    """Build one view and return detached publication metadata."""
    return await run_provider_operation(
        partial(
            _build_view_project_result_sync,
            project,
            profile=profile,
            expected_generation=expected_generation,
        ),
    )


async def build_view(
    notebook: Path,
    view: str,
    *,
    profile: BuildProfile = "development",
    expected_catalog_generation: str | None = None,
    expected_generation: str | None = None,
) -> ViewBuild:
    """Build the browser page for one view."""
    if profile not in {"development", "production"}:
        raise ValueError("profile must be development or production")
    studio = await asyncio.to_thread(load_studio, notebook)
    require_view_generations(
        studio,
        view,
        expected_catalog_generation=expected_catalog_generation,
        expected_generation=expected_generation,
    )
    return await build_view_project(
        studio.view(view),
        profile=profile,
        expected_generation=expected_generation,
    )
