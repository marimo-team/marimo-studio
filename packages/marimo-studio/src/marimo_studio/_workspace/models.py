"""Data contracts for one notebook and its named views."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from marimo_studio._filesystem.paths import PORTABLE_PATH_COMPONENT_MAX_BYTES
from marimo_studio._workspace.locations import CatalogLocations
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
    {"_marimo-studio", "@file", "public", "public-files-sw.js"}
)


class WorkspaceInitializationError(MarimoStudioError):
    """A Studio definition needs its first authored view."""

    code = "workspace-not-initialized"
    status_code = 409
    public_hint = "Open the notebook in edit mode and create its first view."

    def __init__(self, default_view: str | None) -> None:
        super().__init__(
            "Studio is configured and needs its first view"
            + (f" {default_view!r}." if default_view is not None else ".")
        )
        self.default_view = default_view

    def diagnostic_details(self) -> dict[str, object]:
        return {
            "state": "needs-view",
            "default_view": self.default_view,
            "views": [],
        }


@dataclass(frozen=True)
class StudioDefinition:
    root: Path
    config_path: Path
    config_source: Literal["notebook", "pyproject"]
    notebook: Path
    locations: CatalogLocations
    default_view: str | None
    """The configured `default`. None until `view create` writes it with the
    first view, as for a notebook that sets only `host`."""
    default_host: str
    hosts: tuple[str, ...]
    config_generation: str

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
    default_view: str
    views: dict[str, CatalogProject]
    view_generations: dict[str, str]
    catalog_generation: str

    def __post_init__(self) -> None:
        if not self.views:
            raise WorkspaceInitializationError(self.default_view)
        if self.default_view not in self.views:
            raise ConfigurationError(
                f"Default view {self.default_view!r} does not exist in "
                f"{self.view_root}. Choose an existing view with "
                "`marimo-studio view default VIEW`."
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
