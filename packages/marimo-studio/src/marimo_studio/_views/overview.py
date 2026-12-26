"""Inspect Studio workspace state before authoring a view."""

from __future__ import annotations

from pathlib import Path

from marimo_studio._artifacts.repository import read_artifact_state
from marimo_studio._providers.host.requirements import (
    resolve_launch_requirements,
)
from marimo_studio._views.project_inspection import inspect_view_project_sync
from marimo_studio._views.records import StudioOverview, ViewOverview
from marimo_studio._workspace.config import (
    discover_studio_definition,
    materialize_studio_workspace,
    workspace_path,
)
from marimo_studio._workspace.locations import CatalogLocations
from marimo_studio._workspace.models import (
    StudioWorkspace,
    WorkspaceInitializationError,
)


def overview(target: str | Path) -> StudioOverview:
    """Return the configuration, sources, and views of a workspace."""
    path = workspace_path(target)
    definition = discover_studio_definition(path)
    if definition is None:
        catalog = CatalogLocations.default(path)
        return StudioOverview(
            path=path,
            notebook=path,
            state="unconfigured",
            generation=None,
            config_path=None,
            config_source=None,
            title=None,
            sources={},
            view_root=catalog.view_root,
            state_root=catalog.state_root,
            default_view=None,
            default_host=None,
            hosts=(),
            views=(),
            launch_requirements=resolve_launch_requirements(()),
        )
    try:
        studio = materialize_studio_workspace(definition)
    except WorkspaceInitializationError:
        views, generation = (), definition.config_generation
    else:
        views, generation = _views(studio), studio.catalog_generation
    return StudioOverview(
        path=definition.path,
        notebook=definition.notebook,
        state="ready" if views else "needs-view",
        generation=generation,
        config_path=definition.config_path,
        config_source=definition.config_source,
        title=definition.title,
        sources={
            name: source
            for name, source in definition.sources.items()
            if name is not None
        },
        view_root=definition.view_root,
        state_root=definition.state_root,
        default_view=definition.default_view,
        default_host=definition.default_host,
        hosts=definition.hosts,
        views=views,
        launch_requirements=resolve_launch_requirements(
            view.provider for view in views
        ),
    )


def _views(studio: StudioWorkspace) -> tuple[ViewOverview, ...]:
    records = []
    for name, view in studio.views.items():
        inspection = inspect_view_project_sync(view)
        artifact = read_artifact_state(view, "development").artifact
        records.append(
            ViewOverview(
                name=name,
                generation=studio.view_generations[name],
                path=view.root,
                default=name == studio.default_view,
                provider=view.provider,
                documents=tuple(item.path.as_posix() for item in inspection.documents),
                artifact_revision=(
                    artifact.artifact_revision if artifact is not None else None
                ),
            )
        )
    return tuple(records)
