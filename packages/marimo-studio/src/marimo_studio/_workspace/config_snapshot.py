"""Capture the configuration read set for one workspace mutation."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Generic, TypeVar

from marimo_studio._filesystem.files import FileTree, Version
from marimo_studio._workspace.config import (
    catalog_config_writes,
    studio_definition_from_source,
)
from marimo_studio._workspace.models import StudioDefinition, StudioWorkspace
from marimo_studio._workspace.view_owners import view_owner_writes
from marimo_studio.errors import ConfigurationError, WorkspaceGenerationConflictError

_TStudio = TypeVar("_TStudio", bound=StudioDefinition)


@dataclass(frozen=True)
class WorkspaceConfigSnapshot(Generic[_TStudio]):
    """One confirmed Studio configuration source and mutation read set."""

    studio: _TStudio
    source: str
    config_identity: Version

    @property
    def expected_identities(self) -> dict[Path, Version]:
        return {self.studio.config_path: self.config_identity}

    def catalog_writes(
        self: WorkspaceConfigSnapshot[StudioWorkspace],
        views: Sequence[str],
        default_view: str,
    ) -> tuple[dict[Path, str], dict[Path, Version | None]]:
        """Plan the owner and configuration writes for a changed view catalog.

        ``views`` names every view after the change, in order. Run it under the
        workspace catalog lock.
        """
        owners, owner_identities = view_owner_writes(self.studio.view_root, set(views))
        return (
            {
                **owners,
                **catalog_config_writes(
                    self.studio,
                    self.source,
                    views=self._listed_after(views),
                    default_view=default_view,
                ),
            },
            {**self.expected_identities, **owner_identities},
        )

    def _listed_after(
        self: WorkspaceConfigSnapshot[StudioWorkspace], views: Sequence[str]
    ) -> tuple[str, ...]:
        """The configured list once `views` exist. A view without a folder yet
        keeps its place, and a new name takes that of the view it replaces."""
        existing = self.studio.views
        fresh = [name for name in views if name not in existing]
        listed: list[str] = []
        for name in self.studio.order or ():
            if name in views or name not in existing:
                listed.append(name)
            elif fresh:
                listed.append(fresh.pop(0))
        return tuple(dict.fromkeys((*listed, *views)))


def _source_and_identity(tree: FileTree, path: Path) -> tuple[str, Version]:
    snapshot = tree.read(path)
    try:
        return snapshot.content.decode("utf-8"), snapshot.version
    except UnicodeDecodeError as error:
        raise ConfigurationError(f"Workspace file is not UTF-8 text: {path}") from error


def _configuration_semantics(studio: StudioDefinition) -> tuple[object, ...]:
    return (
        studio.config_path,
        studio.config_source,
        studio.sources,
        studio.title,
        studio.order,
        studio.view_root,
        studio.default_view,
        studio.default_host,
        studio.hosts,
    )


def snapshot_workspace_config(
    studio: _TStudio,
    *,
    reload_studio: Callable[[Path], _TStudio],
    require_catalog_generation: bool = False,
) -> WorkspaceConfigSnapshot[_TStudio]:
    """Read configuration identities and confirm them through a fresh load."""
    tree = FileTree(studio.root)
    source, config_identity = _source_and_identity(tree, studio.config_path)
    source_studio = studio_definition_from_source(studio.config_path, source)
    current = reload_studio(studio.config_path)
    _confirmed_source, confirmed_config = _source_and_identity(tree, studio.config_path)
    generation_changed = require_catalog_generation and (
        not isinstance(studio, StudioWorkspace)
        or not isinstance(current, StudioWorkspace)
        or current.catalog_generation != studio.catalog_generation
    )
    if generation_changed:
        raise WorkspaceGenerationConflictError()
    if confirmed_config != config_identity or _configuration_semantics(
        current
    ) != _configuration_semantics(source_studio):
        raise ConfigurationError(
            "Studio configuration changed while its snapshot was captured. "
            "Run the operation again."
        )
    return WorkspaceConfigSnapshot(current, source, config_identity)
