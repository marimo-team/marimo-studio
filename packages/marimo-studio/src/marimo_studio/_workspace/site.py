"""Resolve the pages and notebook sources declared in a site's studio.toml."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Literal

from marimo_studio._filesystem.files import FileTree
from marimo_studio._workspace.config import validate_view_name
from marimo_studio._workspace.generation import directory_generation
from marimo_studio._workspace.locations import CatalogLocations
from marimo_studio._workspace.project_manifest import (
    CatalogProject,
    load_view_project,
    validate_source_alias,
)
from marimo_studio._workspace.toml import read_toml
from marimo_studio.errors import ConfigurationError


@dataclass(frozen=True)
class Source:
    notebook: Path | None
    observe: bool = False
    delivery: Literal["private", "recorded"] = "private"


@dataclass(frozen=True)
class Site:
    config_path: Path
    title: str
    default_view: str
    sources: Mapping[str, Source]
    pages: Mapping[str, str]
    views: Mapping[str, CatalogProject]
    view_generations: Mapping[str, str]

    def validate_reload(self, current: Site) -> None:
        """Keep the launch bindings, page origins and navigation together."""
        if (
            self.sources != current.sources
            or self.title != current.title
            or self.default_view != current.default_view
            or tuple(self.pages.items()) != tuple(current.pages.items())
        ):
            raise ConfigurationError(
                "Reopen the site to change its sources or navigation."
            )

    @property
    def root(self) -> Path:
        return self.config_path.parent

    @property
    def view_root(self) -> Path:
        return self.root / "views"


def _table(value: object, field: str, keys: set[str]) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ConfigurationError(f"Expected a table for {field} in studio.toml")
    for key in value:
        if key not in keys:
            raise ConfigurationError(f"Unknown field {key!r} in {field}")
    return value


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigurationError(f"Set {field} to a nonempty string in studio.toml")
    return value.strip()


def _source(root: Path, alias: str, value: object) -> Source:
    field = f"sources.{alias}"
    table = _table(value, field, {"notebook", "observe", "delivery"})
    notebook = None
    if "notebook" in table:
        relative = Path(_text(table["notebook"], f"{field}.notebook"))
        if relative.is_absolute() or ".." in relative.parts:
            raise ConfigurationError(f"{field}.notebook must be inside the site")
        notebook = root / relative
        if not FileTree(root).is_file(notebook):
            raise ConfigurationError(f"Missing notebook for {field}: {notebook}")
    observe = table.get("observe", False)
    if not isinstance(observe, bool):
        raise ConfigurationError(f"Set {field}.observe to true or false")
    delivery = table.get("delivery", "private")
    if delivery == "private":
        return Source(notebook, observe, "private")
    if delivery != "recorded":
        raise ConfigurationError(f'Set {field}.delivery to "private" or "recorded"')
    return Source(notebook, observe, "recorded")


def load_site(target: Path) -> Site:
    """Load the named pages in navigation order. Resolve host IDs at launch."""
    config = target / "studio.toml" if target.is_dir() else target
    if config.name != "studio.toml" or not config.is_file():
        raise ConfigurationError(f"Expected a studio.toml site at {target}")
    root = config.parent.resolve()
    config = root / config.name
    data = _table(
        read_toml(config), "studio.toml", {"title", "default", "sources", "pages"}
    )
    title = _text(data.get("title"), "title")
    default = _text(data.get("default"), "default")
    inputs = data.get("sources")
    if not isinstance(inputs, dict) or not inputs:
        raise ConfigurationError(
            "Declare a notebook under [sources.NAME] in studio.toml"
        )
    sources = {
        validate_source_alias(alias, config): _source(root, alias, value)
        for alias, value in inputs.items()
    }
    listed = data.get("pages")
    if not isinstance(listed, dict) or default not in listed:
        raise ConfigurationError(f"Declare the default page under [pages.{default}]")
    locations = CatalogLocations.resolve(config, root / "views")
    tree = FileTree(root)
    pages: dict[str, str] = {}
    views: dict[str, CatalogProject] = {}
    for name, settings in listed.items():
        validate_view_name(name)
        fields = _table(settings, f"pages.{name}", {"title"})
        pages[name] = _text(fields.get("title"), f"pages.{name}.title")
        directory = locations.view_root / name
        if not tree.is_directory(directory):
            raise ConfigurationError(f"Missing project for page {name!r}: {directory}")
        view = load_view_project(directory, locations=locations)
        if not view.sources:
            raise ConfigurationError(f"Declare [sources.NAME] in {view.manifest}")
        for alias in view.sources:
            if alias not in sources:
                raise ConfigurationError(
                    f"{view.manifest} uses unknown source {alias!r}. "
                    f"Declare [sources.{alias}] in studio.toml."
                )
        views[name] = view
    return Site(
        config,
        title,
        default,
        MappingProxyType(sources),
        MappingProxyType(pages),
        MappingProxyType(views),
        MappingProxyType(
            {name: directory_generation(view.root) for name, view in views.items()}
        ),
    )
