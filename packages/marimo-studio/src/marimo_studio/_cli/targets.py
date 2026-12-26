"""Resolve what a command names to the workspace or notebook it works on."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import click

from marimo_studio._views.creation_plan import new_view_tools
from marimo_studio._workspace.config import (
    load_studio_definition,
    workspace_path,
)
from marimo_studio._workspace.metadata import read_notebook_metadata
from marimo_studio.errors import ConfigurationError


@dataclass(frozen=True)
class NotebookTarget:
    """Where a command's environment comes from: a project root, and the
    notebook or `studio.toml` it works on."""

    root: Path
    notebook: Path


def resolve_workspace(target: str | Path | None) -> Path:
    """The file that names the workspace of a command: a notebook, or the
    configuration found at a folder, a configuration file, or here.

    Raises `click.BadParameter` for a path that names neither, which exits with
    status 2 as Click's own path arguments do.
    """
    path = Path(target or ".").expanduser()
    if target is None or path.is_dir() or path.suffix == ".toml":
        found = load_studio_definition(path).path
        if not found.is_file():
            raise ConfigurationError(f"Configured notebook does not exist: {found}")
        return found
    if not path.exists():
        raise _bad_notebook(f"{path} does not exist.")
    if path.suffix != ".py":
        raise _bad_notebook(
            f"{path} is not a Python notebook. Convert it with `marimo convert`."
        )
    return path.resolve()


def _bad_notebook(message: str) -> click.BadParameter:
    return click.BadParameter(message, param_hint="NOTEBOOK")


def resolve_tools_notebook(target: str | Path) -> Path | None:
    """The notebook whose pixi metadata supplies the tools a new view uses, or
    None for a workspace whose new views read several.

    Raises ``ConfigurationError`` for invalid metadata, which would otherwise
    read as a notebook that declares no tools.
    """
    path = workspace_path(resolve_workspace(target))
    notebook = new_view_tools(path)
    if notebook is not None:
        read_notebook_metadata(notebook)
    return notebook


def resolve_environment_target(target: str | Path | None, path: Path) -> NotebookTarget:
    """Return the project root and workspace file used for uv composition."""
    workspace_path(path)
    given = Path(target).expanduser().resolve() if target is not None else path
    if given.is_dir():
        root = given
    elif given.suffix == ".toml":
        root = given.parent
    else:
        root = next(
            (
                parent
                for parent in path.parents
                if (parent / "pyproject.toml").is_file()
            ),
            path.parent,
        )
    return NotebookTarget(root=root, notebook=path)
