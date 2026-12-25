"""Resolve CLI targets to notebook and Studio workspace objects."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from marimo_studio._workspace.config import configured_notebook, load_studio
from marimo_studio._workspace.metadata import read_notebook_metadata
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio.errors import ConfigurationError


@dataclass(frozen=True)
class NotebookTarget:
    """Notebook location used before a Studio configuration is loaded."""

    root: Path
    notebook: Path


def load_studio_target(target: str | Path | None) -> StudioWorkspace:
    """Load the Studio configuration selected by a CLI target."""
    return load_studio(target or ".")


def resolve_notebook(target: str | Path | None) -> Path:
    """Resolve a notebook path, project path, or implicit current configuration.

    The configuration's settings stay unchecked, since the target can declare
    the Studio that reads them.
    """
    path = Path(target or ".").expanduser()
    if target is None or path.is_dir() or path.suffix == ".toml":
        notebook = configured_notebook(path)
        if not notebook.is_file():
            raise ConfigurationError(f"Configured notebook does not exist: {notebook}")
        return notebook
    notebook = path.resolve()
    if not notebook.exists():
        raise ConfigurationError(f"Target does not exist: {notebook}")
    return notebook


def resolve_tools_notebook(target: str | Path) -> Path:
    """Resolve a notebook whose pixi metadata supplies provider tools.

    Raises ``ConfigurationError`` for invalid metadata, which would otherwise
    read as a notebook that declares no tools.
    """
    notebook = resolve_notebook(target)
    if not notebook.is_file():
        raise ConfigurationError(f"Notebook does not exist: {notebook}")
    read_notebook_metadata(notebook)
    return notebook


def resolve_environment_target(
    target: str | Path | None,
    notebook: Path,
) -> NotebookTarget:
    """Return the project root and notebook used for uv composition."""
    if not notebook.exists():
        raise ConfigurationError(f"Target does not exist: {notebook}")
    if not notebook.is_file() or notebook.suffix != ".py":
        raise ConfigurationError(f"Expected a Python marimo notebook: {notebook}")
    path = Path(target).expanduser().resolve() if target is not None else notebook
    if path.is_dir():
        root = path
    elif path.suffix == ".toml":
        root = path.parent
    else:
        root = next(
            (
                parent
                for parent in notebook.parents
                if (parent / "pyproject.toml").is_file()
            ),
            notebook.parent,
        )
    return NotebookTarget(root=root, notebook=notebook)
