"""Resolve the pages and notebook sources declared in a site's studio.toml."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Literal

import tomlkit
from tomlkit.items import AbstractTable

from marimo_studio._filesystem.files import ConditionalWriteError, FileTree
from marimo_studio._workspace.config import validate_view_name
from marimo_studio._workspace.generation import directory_generation
from marimo_studio._workspace.locations import CatalogLocations
from marimo_studio._workspace.project_manifest import (
    CatalogProject,
    load_view_project,
    validate_source_alias,
)
from marimo_studio._workspace.toml import read_toml
from marimo_studio.errors import ConfigurationError, WorkspaceGenerationConflictError


@dataclass(frozen=True)
class Host:
    """A host the site reaches by `url`. Studio reads the bearer token from
    the environment variable `token_env` or the file `token_file` when it
    connects, so the site holds no credential."""

    url: str
    token_env: str | None = None
    token_file: Path | None = None


@dataclass(frozen=True)
class Source:
    """A notebook the site's pages read. `notebook` is its file in the site,
    and `binding` names a configured host and that host's notebook ID."""

    notebook: Path | None
    observe: bool = False
    delivery: Literal["private", "recorded"] = "private"
    binding: tuple[str, str] | None = None


@dataclass(frozen=True)
class Site:
    config_path: Path
    title: str
    default_view: str
    sources: Mapping[str, Source]
    pages: Mapping[str, str]
    views: Mapping[str, CatalogProject]
    view_generations: Mapping[str, str]
    hosts: Mapping[str, Host]

    def validate_reload(self, current: Site) -> None:
        """Keep the launch bindings, page origins and navigation together."""
        if (
            not self.sources.items() <= current.sources.items()
            or self.hosts != current.hosts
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


_HOST_NAME = re.compile(r"[a-z][a-z0-9-]*")
_VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _host(root: Path, name: str, value: object) -> Host:
    field = f"hosts.{name}"
    if _HOST_NAME.fullmatch(name) is None:
        raise ConfigurationError(
            f"Invalid host name {name!r}. Use lowercase letters, digits, "
            "and dashes, starting with a letter."
        )
    table = _table(value, field, {"url", "token_env", "token_file"})
    url = _text(table.get("url"), f"{field}.url")
    if ("token_env" in table) == ("token_file" in table):
        raise ConfigurationError(f"Set exactly one of {field}.token_env or .token_file")
    if "token_env" in table:
        variable = _text(table["token_env"], f"{field}.token_env")
        if _VARIABLE.fullmatch(variable) is None:
            raise ConfigurationError(
                f"Set {field}.token_env to an environment variable name"
            )
        return Host(url, token_env=variable)
    file = root / Path(_text(table["token_file"], f"{field}.token_file")).expanduser()
    if file.resolve().is_relative_to(root):
        raise ConfigurationError(
            f"Keep {field}.token_file outside the site folder so the token "
            "stays out of the project files"
        )
    return Host(url, token_file=file)


def _source(root: Path, alias: str, value: object, hosts: Mapping[str, Host]) -> Source:
    field = f"sources.{alias}"
    table = _table(
        value, field, {"notebook", "observe", "delivery", "host", "notebook_id"}
    )
    binding = None
    if "host" in table or "notebook_id" in table:
        host = _text(table.get("host"), f"{field}.host")
        if host not in hosts:
            raise ConfigurationError(
                f"{field}.host names unknown host {host!r}. "
                f"Declare [hosts.{host}] in studio.toml."
            )
        notebook_id = table.get("notebook_id")
        if not isinstance(notebook_id, str) or not notebook_id:
            raise ConfigurationError(
                f"Set {field}.notebook_id to the host's notebook ID. "
                "`marimo-studio site targets` lists it."
            )
        binding = (host, notebook_id)
        if "notebook" in table:
            raise ConfigurationError(
                f"Set either {field}.notebook or {field}.host and .notebook_id"
            )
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
        return Source(notebook, observe, "private", binding)
    if delivery != "recorded":
        raise ConfigurationError(f'Set {field}.delivery to "private" or "recorded"')
    return Source(notebook, observe, "recorded", binding)


def _site_config(target: Path) -> tuple[Path, dict[str, object]]:
    config = target / "studio.toml" if target.is_dir() else target
    if config.name != "studio.toml" or not config.is_file():
        raise ConfigurationError(f"Expected a studio.toml site at {target}")
    config = config.parent.resolve() / config.name
    data = _table(
        read_toml(config),
        "studio.toml",
        {"title", "default", "sources", "pages", "hosts"},
    )
    return config, data


def _site_hosts(root: Path, data: Mapping[str, object]) -> dict[str, Host]:
    declared = data.get("hosts", {})
    if not isinstance(declared, dict):
        raise ConfigurationError("Declare each host in a [hosts.NAME] table")
    return {name: _host(root, name, value) for name, value in declared.items()}


def load_site_hosts(target: Path) -> Mapping[str, Host]:
    """The `[hosts.NAME]` tables of a site, read without its pages, so a
    listing of the hosts' notebooks works while a page is incomplete."""
    config, data = _site_config(target)
    return MappingProxyType(_site_hosts(config.parent, data))


def load_site(target: Path) -> Site:
    """Load the named pages in navigation order. Resolve host IDs at launch."""
    config, data = _site_config(target)
    root = config.parent
    title = _text(data.get("title"), "title")
    default = _text(data.get("default"), "default")
    hosts = _site_hosts(root, data)
    inputs = data.get("sources")
    if not isinstance(inputs, dict) or not inputs:
        raise ConfigurationError(
            "Declare a notebook under [sources.NAME] in studio.toml"
        )
    sources = {
        validate_source_alias(alias, config): _source(root, alias, value, hosts)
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
        MappingProxyType(hosts),
    )


def add_source(
    site: Site,
    alias: str,
    notebook: Path | None,
    etag: str,
    binding: tuple[str, str] | None = None,
) -> Site:
    """Save the alias with its file in the site or its configured host's
    notebook, leaving each page's grants under its own manifest."""
    validate_source_alias(alias, site.config_path)
    tree = FileTree(site.root)
    before = tree.read(site.config_path)
    if hashlib.sha256(before.content).hexdigest() != etag:
        raise WorkspaceGenerationConflictError()
    current = load_site(site.config_path)
    site.validate_reload(current)
    if current.sources != site.sources:
        raise ConfigurationError("The source list changed on disk. Reopen the site.")
    if alias in current.sources:
        raise ConfigurationError(f"Source {alias!r} already exists.")
    document = tomlkit.parse(before.content.decode("utf-8"))
    sources = document["sources"]
    if not isinstance(sources, AbstractTable):
        raise ConfigurationError("Declare sources in [sources.NAME] tables.")
    entry: dict[str, str] = {}
    if binding is not None:
        entry["host"], entry["notebook_id"] = binding
    elif notebook is not None and notebook.is_relative_to(site.root):
        entry["notebook"] = notebook.relative_to(site.root).as_posix()
    _source(site.root, alias, entry, current.hosts)
    sources[alias] = entry
    try:
        tree.write(
            site.config_path, tomlkit.dumps(document).encode(), expect=before.version
        )
    except ConditionalWriteError as error:
        raise WorkspaceGenerationConflictError() from error
    return load_site(site.config_path)
