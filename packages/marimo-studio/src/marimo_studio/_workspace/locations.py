"""Place a workspace's authored view catalog and its generated view state.

Authored view projects live in the catalog, ``studio/<notebook-stem>/`` beside
a notebook or ``views/`` beside ``studio.toml``, unless ``view_root`` selects
another folder. Each view keeps its replaceable build state in
``<state_root>/<view>/.artifacts/``::

    analysis.py
    studio/analysis/dashboard/view.toml
    __marimo__/studio/analysis/dashboard/.artifacts/

The state root is one folder in a state directory. Studio takes the state
directory from the first setting that is present:

1. ``MARIMO_STUDIO_STATE_DIR``, which a host sets for every workspace.
2. ``state_dir`` in the workspace's configuration.

Either directory holds one folder per workspace, named by a hash of the
resolved path of the file that names it, so workspaces and checkouts never
share state. Without either setting, the state root is ``studio/<stem>/`` in
marimo's output directory beside that file.

Studio tags the folder it owns, ``__marimo__/studio/`` or the workspace's
folder in a state directory, with a ``CACHEDIR.TAG``. Backups that honor the
tag skip the build state, and the next build after a restore recreates it.
"""

from __future__ import annotations

import hashlib
import os
import shlex
import subprocess
import sys
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path

from marimo_studio._filesystem.paths import (
    PORTABLE_PATH_COMPONENT_MAX_BYTES,
    validate_portable_path_component,
)
from marimo_studio.errors import ConfigurationError

MARIMO_DIRECTORY = "__marimo__"
STUDIO_DIRECTORY = "studio"
STUDIO_NAME = "studio.toml"
ARTIFACT_DIRECTORY = ".artifacts"
VIEW_MANIFEST = "view.toml"
STATE_DIR_ENV = "MARIMO_STUDIO_STATE_DIR"
_NOTEBOOK_STEM_MAX_BYTES = PORTABLE_PATH_COMPONENT_MAX_BYTES - len(".py")


def studio_command(*arguments: str | Path) -> str:
    """The `marimo-studio` command a message tells a person to run. A path is
    relative when it is below the folder they are in."""
    here = Path.cwd()
    words = ["marimo-studio"]
    for argument in arguments:
        if isinstance(argument, Path) and argument.is_relative_to(here):
            argument = argument.relative_to(here)
        words.append(str(argument))
    return subprocess.list2cmdline(words) if os.name == "nt" else shlex.join(words)


def _stem(notebook: Path) -> str:
    try:
        validate_portable_path_component(
            notebook.stem,
            field="Notebook filename stem",
            max_bytes=_NOTEBOOK_STEM_MAX_BYTES,
        )
    except ValueError as error:
        raise ConfigurationError(
            f"{notebook.name!r} cannot name a Studio view folder. {error}. "
            "Rename the notebook, then retry."
        ) from error
    return notebook.stem


def sources_table(path: Path) -> str:
    """The table that declares named sources in the configuration of the
    workspace `path` names, as a person writes it."""
    return "sources" if path.name == STUDIO_NAME else "tool.marimo-studio.sources"


def default_view_root(notebook: Path) -> Path:
    """Return the catalog Studio uses when configuration sets no ``view_root``:
    ``studio/<stem>/`` beside the notebook."""
    path = notebook.expanduser().resolve()
    return path.parent / STUDIO_DIRECTORY / _stem(path)


def notebook_output_directory(notebook: Path) -> Path:
    """Return the ``__marimo__`` directory where marimo writes notebook output.

    The directory sits beside the notebook. When ``sys.pycache_prefix`` is
    set, for example through ``PYTHONPYCACHEPREFIX``, marimo mirrors the
    notebook's directory under that prefix, as Python does for
    ``__pycache__``. Studio follows that rule with resolved paths: it mirrors
    the resolved notebook folder under the prefix and resolves links in the
    result, including one at ``__marimo__``, so build tools that require
    resolved cache paths accept the state. A relative prefix resolves against
    the working directory, as it does for marimo.
    """
    directory = notebook.expanduser().resolve().parent
    prefix = sys.pycache_prefix
    if prefix is None:
        return Path(os.path.realpath(directory / MARIMO_DIRECTORY))
    mirrored = Path(prefix, *directory.parts[1:], MARIMO_DIRECTORY)
    return Path(os.path.realpath(mirrored))


def _host_state_directory() -> Path | None:
    value = os.environ.get(STATE_DIR_ENV, "")
    if not value:
        return None
    if not Path(value).is_absolute():
        raise ConfigurationError(
            f"{STATE_DIR_ENV} must be an absolute path, received {value!r}"
        )
    return Path(value)


@dataclass(frozen=True)
class CatalogLocations:
    """Where one workspace's view projects and their generated state live, and
    the notebooks those views may read."""

    path: Path
    """The resolved file that names the workspace."""
    notebooks: Mapping[str | None, Path | None]
    """The notebook file of each source, by its name."""
    view_root: Path
    """Authored view projects, one directory per view."""
    state_root: Path
    """Replaceable view build state, one directory per view."""
    state_base: Path
    """The directory below which generated-state paths must not cross links."""
    configuration: Path | None = None
    """The file that names the notebooks, when it is not `path`."""

    @classmethod
    def default(cls, notebook: Path) -> CatalogLocations:
        """Return the locations for a notebook whose configuration sets no root."""
        return cls.resolve(notebook, default_view_root(notebook))

    @classmethod
    def resolve(
        cls,
        path: Path,
        view_root: Path,
        state_dir: Path | None = None,
        *,
        notebooks: Mapping[str | None, Path | None] | None = None,
        configuration: Path | None = None,
    ) -> CatalogLocations:
        """Return the locations for a catalog, choosing its state root.

        ``path`` names the workspace, and is its notebook unless ``notebooks``
        names several. ``state_dir`` is the configured state directory, if
        any. The host setting replaces it, and marimo's output directory
        supplies the default. ``configuration`` is the file that names the
        notebooks.
        """
        path = path.expanduser().resolve()
        sources = dict(notebooks or {None: path})
        directory = _host_state_directory() or state_dir
        if directory is not None:
            base = Path(os.path.realpath(directory))
            digest = hashlib.sha256(os.fsencode(path)).hexdigest()[:32]
            return cls(path, sources, view_root, base / digest, base, configuration)
        base = notebook_output_directory(path)
        state = base / STUDIO_DIRECTORY / _stem(path)
        return cls(path, sources, view_root, state, base, configuration)

    @classmethod
    def inside_views(cls, notebook: Path, view_root: Path) -> CatalogLocations:
        """Return locations that keep each view's state inside its project."""
        return cls(
            notebook,
            {None: notebook},
            view_root,
            view_root,
            view_root,
        )

    def tools(self, sources: Collection[str | None]) -> Path | None:
        """The notebook whose environment supplies the tools for work on
        `sources`: the default notebook when they hold it, or the only one."""
        if None in sources:
            return self.notebooks[None]
        return self.notebooks[next(iter(sources))] if len(sources) == 1 else None

    @property
    def keeps_state_in_views(self) -> bool:
        return self.state_root == self.view_root

    @property
    def cache_directory(self) -> Path | None:
        """Return the outermost generated-state folder that Studio owns.

        It is ``studio/`` in marimo's output directory, or the notebook's
        folder in a state directory. State kept inside views has none.
        """
        if self.keeps_state_in_views:
            return None
        relative = self.state_root.relative_to(self.state_base)
        return self.state_base / relative.parts[0]

    def artifacts(self, view: str) -> Path:
        """Return the generated-state directory for one named view."""
        return self.state_root / view / ARTIFACT_DIRECTORY

    def artifact_base(self, project: Path) -> Path:
        """Return the directory that bounds a view project's generated state.

        State inside the project stays bounded by the project directory, so a
        removed project cannot be recreated through its state.
        """
        return project if self.keeps_state_in_views else self.state_base
