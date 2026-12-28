"""Inspect provider projects and join them with publication state."""

from __future__ import annotations

from collections.abc import Mapping
from functools import partial

from marimo_studio._artifacts.inputs import project_revision
from marimo_studio._artifacts.records import ViewBuildState
from marimo_studio._artifacts.repository import read_artifact_state
from marimo_studio._notebook.inspection import inspect_notebook
from marimo_studio._processes.cancellation import (
    current_provider_cancellation,
    current_provider_operation,
    run_provider_operation,
)
from marimo_studio._processes.provider_runner import create_provider_runner
from marimo_studio._processes.supervisor import raise_process_cleanup
from marimo_studio._providers.host.identity import ProviderProvenance
from marimo_studio._providers.host.registry import provider_registry
from marimo_studio._views.projections.studio import ResolvedStudio
from marimo_studio._views.projections.studio import resolve_studio as _resolve_studio
from marimo_studio._views.provider_cache import provider_cache_root
from marimo_studio._views.records import ViewProjectState
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio._workspace.project_manifest import CatalogProject
from marimo_studio._workspace.tools import notebook_tools
from marimo_studio.errors import MarimoStudioError, ViewProjectError
from marimo_studio.view_providers import (
    BuildProfile,
    InspectionRequest,
    ProjectDiagnostic,
    ProjectInspection,
    ProviderCancellation,
    ProviderRunner,
    ViewProject,
)
from marimo_studio.view_providers._artifact_sites import ArtifactSite, inspection_sites

DEFAULT_INSPECTION_COMMAND_TIMEOUT = 120.0


def inspection_request(
    project: ViewProject,
    *,
    cancellation: ProviderCancellation | None = None,
    runner: ProviderRunner | None = None,
    command_timeout: float = DEFAULT_INSPECTION_COMMAND_TIMEOUT,
) -> InspectionRequest:
    """Construct one supervised provider inspection request."""
    control = cancellation or current_provider_cancellation() or ProviderCancellation()
    operation = current_provider_operation()
    return InspectionRequest(
        # Providers receive the provider-facing record, never Studio's state
        # location.
        project=ViewProject(
            project.name,
            project.root,
            project.manifest,
            project.provider,
            project.options,
        ),
        runner=runner
        or create_provider_runner(
            project.root,
            control,
            command_timeout,
            report=operation.report if operation is not None else None,
        ),
        cancellation=control,
        cache_root=provider_cache_root(project.provider),
        command_timeout=command_timeout,
    )


def project_provenance(project: CatalogProject) -> ProviderProvenance:
    """Return the provenance of the provider that builds ``project``.

    The tool version comes from the project's notebook environment, as in the
    project's builds, so a revision computed anywhere matches the build's.
    """
    with notebook_tools(project.tools):
        return provider_registry().get(project.provider).provenance()


async def inspect_view_project(project: ViewProject) -> ProjectInspection:
    """Inspect provider-owned source through Studio's normalized record."""
    return await run_provider_operation(partial(inspect_view_project_sync, project))


def inspect_view_project_sync(
    project: ViewProject,
    *,
    cancellation: ProviderCancellation | None = None,
    runner: ProviderRunner | None = None,
    command_timeout: float = DEFAULT_INSPECTION_COMMAND_TIMEOUT,
) -> ProjectInspection:
    """Inspect one project from a synchronous worker or process root.

    A catalog project inspects with its own tools, as its builds do.
    """
    notebook = project.tools if isinstance(project, CatalogProject) else None
    with notebook_tools(notebook):
        request = inspection_request(
            project,
            cancellation=cancellation,
            runner=runner,
            command_timeout=command_timeout,
        )
        return provider_registry().get(project.provider).inspect(request)


class ViewInspectionError(ViewProjectError):
    """The errors that inspecting `project` found. The first gives the error
    its code, message, hint, and place, and `each` has one for every error."""

    def __init__(
        self, project: ViewProject, diagnostics: tuple[ProjectDiagnostic, ...]
    ) -> None:
        self._project = project
        self._diagnostics = diagnostics
        first = diagnostics[0]
        place = first.source
        super().__init__(
            first.message,
            source=project.manifest if place is None else project.root / place.path,
            line=None if place is None else place.line,
            column=None if place is None else place.column,
            hint=first.hint or None,
        )
        self.code = first.code

    @property
    def each(self) -> tuple[ViewInspectionError, ...]:
        """One error for each diagnostic."""
        return tuple(
            ViewInspectionError(self._project, (item,)) for item in self._diagnostics
        )


def inspect_view_sites(project: ViewProject) -> tuple[ArtifactSite, ...]:
    """Return validated sites for workspace projection resolution."""
    try:
        inspection = inspect_view_project_sync(project)
    except ViewProjectError:
        raise
    except (OSError, UnicodeError, ValueError) as error:
        raise_process_cleanup(error)
        raise ViewProjectError(str(error), source=project.manifest) from error
    errors = tuple(item for item in inspection.diagnostics if item.severity == "error")
    if errors:
        raise ViewInspectionError(project, errors)
    return inspection_sites(inspection)


def view_project_state(
    project: CatalogProject,
    inspection: ProjectInspection,
    *,
    profile: BuildProfile = "development",
    input_id: str | None = None,
) -> ViewProjectState:
    """Return current source, build attempt, and last-good artifact state."""
    project = provider_registry().validate_project(project)
    artifact_state = read_artifact_state(project, profile)
    artifact = artifact_state.artifact
    build = artifact_state.build
    errors = tuple(item for item in inspection.diagnostics if item.severity == "error")
    try:
        revision = None if errors else input_id
        if revision is None and not errors:
            revision = project_revision(
                project,
                inspection,
                project_provenance(project),
            )
    except (OSError, MarimoStudioError):
        revision = None
    if errors:
        build = ViewBuildState(
            profile=profile,
            phase="stale" if artifact is not None else "failed",
            project_revision=revision,
            artifact_revision=(
                artifact.artifact_revision if artifact is not None else None
            ),
            diagnostics=errors,
            duration_ms=build.duration_ms,
        )
    elif (build.phase == "failed" and build.project_revision is None) or (
        artifact is not None and revision == artifact.project_revision
    ):
        pass
    elif revision != build.project_revision:
        build = ViewBuildState(
            profile=profile,
            phase="stale" if artifact is not None else "unbuilt",
            project_revision=revision,
            artifact_revision=(
                artifact.artifact_revision if artifact is not None else None
            ),
            diagnostics=inspection.diagnostics,
            duration_ms=build.duration_ms,
        )
    publication = (
        artifact_state.state.published if artifact_state.state is not None else None
    )
    return ViewProjectState(revision, build, artifact, publication)


def resolve_studio(
    studio: StudioWorkspace,
    *,
    view_name: str | None = None,
    published_sites: Mapping[str, tuple[ArtifactSite, ...]] | None = None,
) -> ResolvedStudio:
    """Resolve configured projections through view-owned inspection."""
    return _resolve_studio(
        studio,
        inspect_notebook=inspect_notebook,
        inspect_sites=inspect_view_sites,
        view_name=view_name,
        published_sites=published_sites,
    )
