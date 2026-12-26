"""Give a notebook a name in a workspace's configuration."""

from __future__ import annotations

from collections.abc import MutableMapping
from pathlib import Path
from typing import Any

import tomlkit

from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._workspace.config import load_studio, updated_studio_config_source
from marimo_studio._workspace.config_snapshot import snapshot_workspace_config
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio._workspace.mutation_lock import (
    RequireSaved,
    notebook_write_lock,
    workspace_catalog_lock,
)
from marimo_studio._workspace.project_manifest import validate_source_alias
from marimo_studio._workspace.transactions import workspace_transaction
from marimo_studio.errors import ConfigurationError, WorkspaceGenerationConflictError


def add_notebook(
    workspace: Path,
    name: str,
    notebook: Path | NotebookRef | None,
    *,
    expected_catalog_generation: str,
    require_saved: RequireSaved | None = None,
) -> StudioWorkspace:
    """Declare `[sources.NAME]` and return the updated workspace. Each view
    grants itself the notebook in its own `view.toml`.

    The configuration names the file of a `notebook` below its folder, and one
    on a host it gives an address. Any other is one that `--attach` names each
    time the workspace opens.
    """
    studio = load_studio(workspace)
    if studio.catalog_generation != expected_catalog_generation:
        raise WorkspaceGenerationConflictError()
    validate_source_alias(name, studio.config_path)
    if name in studio.sources:
        raise ConfigurationError(f"The workspace has a notebook named {name!r}.")
    root = studio.root.resolve()
    entry = tomlkit.table()
    if isinstance(notebook, NotebookRef):
        entry["attach"] = str(notebook)
    elif notebook is not None and notebook.resolve().is_relative_to(root):
        entry["notebook"] = notebook.resolve().relative_to(root).as_posix()

    def declare(config: MutableMapping[str, Any]) -> None:
        if "sources" not in config:
            config["sources"] = tomlkit.table(is_super_table=True)
        config["sources"][name] = entry

    with workspace_catalog_lock(studio.view_root):
        snapshot = snapshot_workspace_config(
            studio, reload_studio=load_studio, require_catalog_generation=True
        )
        path = snapshot.studio.config_path
        writes = {
            path: updated_studio_config_source(
                snapshot.studio, snapshot.source, declare
            )
        }
        with (
            notebook_write_lock(path, writes, require_saved),
            workspace_transaction(
                "Notebook addition",
                snapshot.studio.root,
                writes,
                expected=snapshot.expected_identities,
            ),
        ):
            return load_studio(path)
