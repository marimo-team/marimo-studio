"""Identify the source a validation reads, and publish the views it checks.

Capture hashes the workspace's configuration and saved notebooks, then pairs
each selected view with its inspection and an explicit revision. Consumers
compare those revisions when later evidence must still belong to the source
they observed.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from marimo_studio._artifacts.inputs import project_revision_snapshot
from marimo_studio._artifacts.retention import lease_published_artifact
from marimo_studio._filesystem.files import FileTree
from marimo_studio._filesystem.settle import while_unchanged
from marimo_studio._processes.supervisor import raise_process_cleanup
from marimo_studio._views.build import publish_view
from marimo_studio._views.project_inspection import (
    inspect_view_project_sync,
    project_provenance,
)
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio.errors import (
    ConfigurationError,
    MarimoStudioError,
    ViewGenerationConflictError,
    ViewNotFoundError,
)
from marimo_studio.view_providers import BuildProfile, ProjectInspection


def _configuration_identity(studio: StudioWorkspace) -> tuple[object, ...]:
    return (
        str(studio.config_path),
        studio.config_source,
        tuple(
            (name, str(source.reference), source.delivery)
            for name, source in studio.sources.items()
        ),
        str(studio.view_root),
        studio.default_view,
        studio.default_host,
        tuple(studio.hosts.items()),
        tuple(
            (
                name,
                str(project.root),
                project.provider,
            )
            for name, project in studio.views.items()
        ),
    )


def _selected_views(
    studio: StudioWorkspace,
    view_names: tuple[str, ...] | None,
) -> tuple[str, ...]:
    selected = (
        tuple(studio.views) if view_names is None else tuple(dict.fromkeys(view_names))
    )
    unknown = set(selected).difference(studio.views)
    if unknown:
        raise ViewNotFoundError(sorted(unknown)[0], available=tuple(studio.views))
    return selected


def _source_files(studio: StudioWorkspace) -> tuple[Path, ...]:
    return tuple(dict.fromkeys((studio.config_path, *studio.notebooks)))


def _source_identity(studio: StudioWorkspace) -> tuple[object, ...]:
    """The saved configuration and notebooks of a workspace."""

    def read() -> tuple[object, ...]:
        return (
            _configuration_identity(studio),
            tuple(
                (
                    str(path),
                    hashlib.sha256(
                        FileTree(path.parent).read(path).content
                    ).hexdigest(),
                )
                for path in _source_files(studio)
            ),
        )

    return while_unchanged(studio.path, read)


@dataclass(frozen=True)
class SourceRevisionSnapshot:
    """Pair source revisions with the provider inspections that they identify."""

    revisions: dict[str, str]
    projects: dict[str, PreparedViewProject]


def capture_source_snapshot(
    studio: StudioWorkspace,
    view_names: tuple[str, ...] | None = None,
) -> SourceRevisionSnapshot:
    """Capture selected source identities and their inspected project contracts."""
    selected = _selected_views(studio, view_names)
    source_paths = _source_files(studio)
    before = tuple(_source_file_state(path) for path in source_paths)
    base_identity = _source_identity(studio)
    after = tuple(_source_file_state(path) for path in source_paths)
    if before != after:
        raise ConfigurationError(
            "Studio sources changed while validation revisions were captured"
        )
    revisions: dict[str, str] = {}
    projects: dict[str, PreparedViewProject] = {}
    for name in selected:
        project = studio.views[name]
        inspection = inspect_view_project_sync(project)
        project_snapshot = project_revision_snapshot(
            project,
            inspection,
            project_provenance(project),
        )
        identity = (
            name,
            base_identity,
            after,
            project_snapshot.revision,
            project_snapshot.state.files,
            inspection.to_dict(),
        )
        revisions[name] = hashlib.sha256(repr(identity).encode()).hexdigest()
        projects[name] = PreparedViewProject(inspection, project_snapshot.revision)
    if tuple(_source_file_state(path) for path in source_paths) != after:
        raise ConfigurationError(
            "Studio sources changed while validation revisions were captured"
        )
    return SourceRevisionSnapshot(revisions, projects)


def _source_file_state(path: os.PathLike[str]) -> tuple[int, int, int, int, int, int]:
    state = os.stat(path)
    return (
        state.st_dev,
        state.st_ino,
        state.st_mode,
        state.st_size,
        state.st_mtime_ns,
        state.st_ctime_ns,
    )


@dataclass(frozen=True)
class PreparedViewProject:
    """One watcher-generation inspection and its complete input identity."""

    inspection: ProjectInspection
    input_id: str


def publication_failures(
    studio: StudioWorkspace,
    view_names: tuple[str, ...],
    *,
    profile: BuildProfile = "development",
    prepared: Mapping[str, PreparedViewProject] | None = None,
    expected_generations: Mapping[str, str] | None = None,
) -> dict[str, MarimoStudioError]:
    """Publish the selected views, and return the error of each whose build
    failed and left its last publication in place."""
    failures: dict[str, MarimoStudioError] = {}
    for name in _selected_views(studio, view_names):
        project = studio.views[name]
        snapshot = prepared.get(name) if prepared is not None else None
        generation = (expected_generations or {}).get(name)
        try:
            publish_view(
                project,
                profile,
                inspection=None if snapshot is None else snapshot.inspection,
                input_id=None if snapshot is None else snapshot.input_id,
                expected_generation=generation,
            ).close()
        except ViewGenerationConflictError:
            raise
        except MarimoStudioError as error:
            raise_process_cleanup(error)
            retained = lease_published_artifact(project, profile)
            if retained is None:
                raise
            retained.close()
            failures[name] = error
    return failures
