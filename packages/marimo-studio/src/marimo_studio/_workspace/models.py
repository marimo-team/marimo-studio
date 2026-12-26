"""A Studio workspace: the notebooks it reads and its named views."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from marimo_studio._filesystem.paths import PORTABLE_PATH_COMPONENT_MAX_BYTES
from marimo_studio._host.notebooks import HostAddress, NotebookRef
from marimo_studio._workspace.locations import CatalogLocations, studio_command
from marimo_studio._workspace.project_manifest import CatalogProject
from marimo_studio.errors import (
    ConfigurationError,
    MarimoStudioError,
    ViewNotFoundError,
)

DEFAULT_VIEW_NAME = "dashboard"
PYPROJECT_NAME = "pyproject.toml"
VIEW_PATTERN = re.compile(r"^[a-z][a-z0-9-]*$")
# `.publication.json` is the longest suffix of the per-view control files in
# `.locks`, so every control file name of an accepted view fits one component.
VIEW_NAME_MAX_BYTES = PORTABLE_PATH_COMPONENT_MAX_BYTES - len(".publication.json")
RESERVED_VIEW_NAMES = frozenset(
    {
        "_marimo-studio",
        "api",
        "assets",
        "auth",
        "favicon.ico",
        "health",
        "healthz",
        "lsp",
        "mcp",
        "og",
        "public",
        "sse",
        "studio",
        "terminal",
        "ws",
    }
)
RESERVED_VIEW_ASSET_NAMES = frozenset(
    {"_marimo-studio", "_studio", "@file", "public", "public-files-sw.js"}
)


class WorkspaceInitializationError(MarimoStudioError):
    """A Studio definition needs its first authored view."""

    code = "workspace-not-initialized"
    status_code = 409

    def __init__(self, path: Path, default_view: str | None) -> None:
        super().__init__(
            "Studio is configured and needs its first view"
            + (f" {default_view!r}." if default_view is not None else ".")
        )
        self.default_view = default_view
        create = studio_command(
            "view", "create", path, default_view or DEFAULT_VIEW_NAME
        )
        self.public_hint = f"Create it with `{create}`."

    def diagnostic_details(self) -> dict[str, object]:
        return {
            "state": "needs-view",
            "default_view": self.default_view,
            "views": [],
        }


@dataclass(frozen=True)
class Source:
    """One notebook a workspace reads.

    `notebook` is its file, and `attach` names it on a host the configuration
    gives an address. One without either runs where `--attach` says. Under
    `serve`, `private` delivery gives each reader a copy, and with `recorded`
    delivery readers share one recording.
    """

    notebook: Path | None
    delivery: Literal["private", "recorded"] = "private"
    attach: NotebookRef | None = None

    @property
    def reference(self) -> Path | NotebookRef | None:
        """What finds the notebook, unless `--attach` names another."""
        return self.attach or self.notebook


@dataclass(frozen=True)
class StudioDefinition:
    """The configuration of a workspace, before its views load.

    `sources` is keyed by name, with the default notebook under None. A
    notebook that holds or names its own configuration is the default of its
    workspace. `hosts` holds the hosts it names by address. `order` holds the
    views the configuration lists, or None when it lists none.
    """

    config_path: Path
    config_source: Literal["notebook", "pyproject", "studio"]
    sources: Mapping[str | None, Source]
    locations: CatalogLocations
    title: str | None
    order: tuple[str, ...] | None
    default_view: str | None
    """The configured `default`. None until `view create` writes it with the
    first view, as for a notebook that sets only `host`."""
    default_host: str
    hosts: Mapping[str, HostAddress]
    config_generation: str

    @property
    def path(self) -> Path:
        """The file that names the workspace: the notebook its configuration
        sits in or names, or its studio.toml."""
        return self.locations.path

    @property
    def notebook(self) -> Path | None:
        """The default notebook, which a name without a source means."""
        default = self.sources.get(None)
        return None if default is None else default.notebook

    @property
    def root(self) -> Path:
        return self.config_path.parent

    @property
    def notebooks(self) -> tuple[Path, ...]:
        """The notebook files the sources read, each once."""
        files = (source.notebook for source in self.sources.values())
        return tuple(dict.fromkeys(file for file in files if file is not None))

    def runs_in_browser(self, source: str | None) -> bool:
        """Whether pages run `source` in a worker of their own. A source
        without a file has nothing to run there."""
        return (
            self.default_host == "browser" and self.sources[source].notebook is not None
        )

    @property
    def uses_notebook_config(self) -> bool:
        return self.config_source == "notebook"

    @property
    def view_root(self) -> Path:
        return self.locations.view_root

    @property
    def state_root(self) -> Path:
        return self.locations.state_root


@dataclass(frozen=True)
class StudioWorkspace(StudioDefinition):
    """A workspace with its views, in the order pages list them."""

    default_view: str
    views: dict[str, CatalogProject]
    view_generations: dict[str, str]
    catalog_generation: str

    @property
    def planned(self) -> tuple[str, ...]:
        """The views the configuration lists that have no folder yet."""
        return tuple(name for name in self.order or () if name not in self.views)

    def __post_init__(self) -> None:
        if not self.views:
            raise WorkspaceInitializationError(self.path, self.default_view)
        if self.default_view not in self.views:
            choose = studio_command("view", "default", self.path, min(self.views))
            raise ConfigurationError(
                f"Default view {self.default_view!r} does not exist in "
                f"{self.view_root}. Choose an existing view, as in `{choose}`."
            )
        if self.view_generations.keys() != self.views.keys():
            raise ConfigurationError("View generations must match the view catalog")

    def view(self, name: str | None = None) -> CatalogProject:
        selected = self.default_view if name is None else name
        try:
            return self.views[selected]
        except KeyError as error:
            raise ViewNotFoundError(
                selected,
                available=tuple(self.views),
            ) from error
