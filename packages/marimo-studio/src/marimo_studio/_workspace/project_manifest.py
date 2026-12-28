"""Load Studio-owned view project manifests."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import cast

import tomlkit

from marimo_studio._filesystem.files import FileTree
from marimo_studio._host.grant import ViewCapability, parse_view_capabilities
from marimo_studio._host.references import source_name
from marimo_studio._workspace.locations import (
    ARTIFACT_DIRECTORY,
    VIEW_MANIFEST,
    CatalogLocations,
    sources_table,
    studio_command,
)
from marimo_studio._workspace.toml import read_toml
from marimo_studio.errors import ConfigurationError, UnknownConfigurationError
from marimo_studio.view_providers import (
    JsonValue,
    SourceDocument,
    ViewProject,
)
from marimo_studio.view_providers._targets import cell_names
from marimo_studio.view_providers._validation import validate_provider_key

VIEW_MANIFEST_SCHEMA = 2
_MAX_VIEW_TITLE_CHARACTERS = 200
VIEW_MANIFEST_PATH = PurePosixPath(VIEW_MANIFEST)
VIEW_MANIFEST_DOCUMENT = SourceDocument(
    VIEW_MANIFEST_PATH,
    "toml",
    "edit",
    "View configuration",
)


def view_title(view_name: str) -> str:
    """Return the view title Studio makes from a view name."""
    return " ".join(view_name.replace("-", " ").split()).title()


def validate_view_title(value: object) -> str:
    """Return a view title from creation input, or raise ``ConfigurationError``."""
    if not isinstance(value, str) or not value.strip():
        raise ConfigurationError("A view title must be non-empty text.")
    title = value.strip()
    if len(title) > _MAX_VIEW_TITLE_CHARACTERS or not title.isprintable():
        raise ConfigurationError(
            "A view title must be one line of at most "
            f"{_MAX_VIEW_TITLE_CHARACTERS} characters."
        )
    return title


def _string(value: object, field: str, path: Path) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigurationError(f"{field} must be a non-empty string in {path}")
    return value


def _json_value(value: object, field: str, path: Path) -> JsonValue:
    if value is None or type(value) in {bool, int, str}:
        return cast(JsonValue, value)
    if type(value) is float:
        if not math.isfinite(cast(float, value)):
            raise ConfigurationError(f"{field} must contain finite numbers in {path}")
        return cast(JsonValue, value)
    if type(value) is list:
        items = cast(list[object], value)
        return [_json_value(item, field, path) for item in items]
    if type(value) is dict and all(isinstance(key, str) for key in value):
        items = cast(dict[str, object], value)
        return {key: _json_value(item, field, path) for key, item in items.items()}
    raise ConfigurationError(
        f"{field} must contain JSON scalar, array, or table values in {path}"
    )


def decode_view_provider(data: dict[str, object], source: Path) -> str:
    """Return a valid provider identity from a partially invalid manifest."""
    provider = _string(data.get("provider"), "provider", source)
    try:
        validate_provider_key(provider, field="provider")
    except ValueError as error:
        raise ConfigurationError(f"{error} in {source}") from error
    return provider


@dataclass(frozen=True)
class ViewSource:
    """One notebook a view reads from.

    ``capabilities`` bounds what the page may do with this notebook, and
    ``cells`` names the cells of this notebook the page's scripts read. The
    raw ``values`` and ``rules`` declarations load with their files when the
    view builds, independently of every other source.
    """

    capabilities: tuple[ViewCapability, ...]
    values: Mapping[str, JsonValue] = field(
        default_factory=lambda: MappingProxyType({})
    )
    rules: tuple[str, ...] = ()
    cells: tuple[str, ...] = ()


@dataclass(frozen=True)
class ViewManifest:
    """The contents of one ``view.toml``.

    ``sources`` maps ``None`` to the top-level ``capabilities`` and
    declarations, which belong to the notebook the view sits beside, and each
    ``[sources.NAME]`` table to its name.
    """

    provider: str
    options: dict[str, JsonValue]
    sources: Mapping[str | None, ViewSource]
    title: str | None = None


def _capabilities(
    value: object, source: Path, where: str = "capabilities"
) -> tuple[ViewCapability, ...]:
    try:
        return parse_view_capabilities(value)
    except ValueError as error:
        raise ConfigurationError(f"{where}: {error} in {source}") from error


def _cells(value: object, source: Path, where: str = "cells") -> tuple[str, ...]:
    try:
        return cell_names(value)
    except ValueError as error:
        raise ConfigurationError(f"{where}: {error} in {source}") from error


def _rules(value: object, source: Path, where: str = "rules") -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigurationError(f"{where} must be a list of Python files in {source}")
    return tuple(value)


def _values(
    value: object, source: Path, where: str = "values"
) -> Mapping[str, JsonValue]:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise ConfigurationError(f"{where} must be a TOML table in {source}")
    return MappingProxyType(
        {
            cast(str, key): _json_value(item, where, source)
            for key, item in value.items()
        }
    )


def validate_source_alias(alias: object, source: Path) -> str:
    try:
        return source_name(alias)
    except ValueError as error:
        raise ConfigurationError(f"{source}: {error}") from error


def _declared(data: Mapping[str, object], source: Path, prefix: str = "") -> ViewSource:
    return ViewSource(
        capabilities=_capabilities(
            data["capabilities"], source, f"{prefix}capabilities"
        ),
        values=_values(data.get("values", {}), source, f"{prefix}values"),
        rules=_rules(data.get("rules", []), source, f"{prefix}rules"),
        cells=_cells(data.get("cells", []), source, f"{prefix}cells"),
    )


_SOURCE_FIELDS = frozenset({"capabilities", "cells", "values", "rules"})


def _source(value: object, alias: str, source: Path) -> ViewSource:
    where = f"sources.{alias}"
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise ConfigurationError(f"{where} must be a TOML table in {source}")
    unknown = sorted(set(value) - _SOURCE_FIELDS)
    if unknown:
        raise ConfigurationError(
            f"Unsupported {where} field {unknown[0]!r} in {source}"
        )
    if "capabilities" not in value:
        raise ConfigurationError(
            f"{where}.capabilities is required in {source}. List what this "
            "notebook may do, or [] for a read-only source."
        )
    return _declared(value, source, f"{where}.")


def decode_view_manifest(data: dict[str, object], source: Path) -> ViewManifest:
    """Read one manifest, rejecting any field or schema Studio does not write."""
    unknown = sorted(
        set(data)
        - {"schema", "provider", "title", "options", "sources", *_SOURCE_FIELDS}
    )
    if unknown:
        raise UnknownConfigurationError(
            f"Unsupported view manifest field {unknown[0]!r} in {source}"
        )
    schema = data.get("schema")
    if type(schema) is not int or schema != VIEW_MANIFEST_SCHEMA:
        raise UnknownConfigurationError(
            f"schema must be {VIEW_MANIFEST_SCHEMA} in {source}"
        )
    provider = decode_view_provider(data, source)
    raw_options = data.get("options", {})
    if not isinstance(raw_options, dict):
        raise ConfigurationError(f"options must be a TOML table in {source}")
    options = {
        cast(str, key): _json_value(item, "options", source)
        for key, item in raw_options.items()
        if isinstance(key, str)
    }
    title = None
    if "title" in data:
        try:
            title = validate_view_title(data["title"])
        except ConfigurationError as error:
            raise ConfigurationError(f"{error} ({source})") from error
    sources: dict[str | None, ViewSource] = {}
    if "capabilities" in data:
        sources[None] = _declared(data, source)
    elif "sources" not in data:
        raise ConfigurationError(
            f"capabilities is required in {source}. List what the view's page "
            "does with its notebook, or [] for a read-only view."
        )
    elif data.keys() & _SOURCE_FIELDS:
        raise ConfigurationError(
            f"{source} declares cells, values, or rules without capabilities. List "
            "what the page does with the view's notebook in capabilities, or move "
            "them to the [sources.NAME] table of the notebook they read."
        )
    if "sources" in data:
        raw_sources = data["sources"]
        if not isinstance(raw_sources, dict) or not raw_sources:
            raise ConfigurationError(
                f"sources must be a non-empty TOML table in {source}"
            )
        for key, value in sorted(raw_sources.items()):
            alias = validate_source_alias(key, source)
            sources[alias] = _source(value, alias, source)
    return ViewManifest(provider, options, MappingProxyType(sources), title)


def encode_view_manifest(
    provider: str,
    capabilities: tuple[ViewCapability, ...] | None,
    options: dict[str, JsonValue] | None = None,
    *,
    sources: Mapping[str, ViewSource] | None = None,
    title: str | None = None,
) -> str:
    """Serialize one core-owned view manifest.

    ``capabilities`` belong to the notebook the view sits beside, and are
    ``None`` for a page that reads only its named ``sources``.
    """
    validate_provider_key(provider, field="provider")
    if capabilities is None and not sources:
        raise ConfigurationError("Declare capabilities or a [sources.NAME] table.")
    document = tomlkit.document()
    document["schema"] = VIEW_MANIFEST_SCHEMA
    document["provider"] = provider
    if title is not None:
        document["title"] = title
    if capabilities is not None:
        document["capabilities"] = list(capabilities)
    if sources:
        tables: dict[str, object] = {}
        for alias, source in sources.items():
            validate_source_alias(alias, Path("view.toml"))
            table: dict[str, object] = {"capabilities": list(source.capabilities)}
            if source.cells:
                table["cells"] = list(source.cells)
            if source.values:
                table["values"] = dict(source.values)
            if source.rules:
                table["rules"] = list(source.rules)
            tables[alias] = table
        document["sources"] = tables
    if options:
        document["options"] = options
    return tomlkit.dumps(document)


@dataclass(frozen=True)
class CatalogProject(ViewProject):
    """A view project in a Studio catalog, with its generated-state location.

    Providers receive the ``ViewProject`` fields. ``locations`` stays with
    Studio, which keeps build receipts, revisions, and pins in ``artifacts``.
    ``sources`` holds what ``view.toml`` grants each notebook the view reads,
    with ``None`` for the notebook the view sits beside. ``title`` defaults to
    one made from the view's name.
    """

    locations: CatalogLocations
    sources: Mapping[str | None, ViewSource]
    title: str

    @property
    def tools(self) -> Path | None:
        """The notebook whose environment supplies provider tools: the view's
        default notebook, or None for a view without one that has a file."""
        return self.locations.tools(self.sources)

    @property
    def artifacts(self) -> Path:
        """Return the directory that holds this view's generated state."""
        if self.locations.keeps_state_in_views:
            return self.root / ARTIFACT_DIRECTORY
        return self.locations.artifacts(self.name)

    @property
    def artifact_base(self) -> Path:
        """Return the directory that bounds this view's generated-state paths."""
        return self.locations.artifact_base(self.root)


class ViewProjectMissingError(ConfigurationError):
    """A view the catalog names has no project folder on disk."""

    code = "view-project-missing"
    status_code = 404

    def __init__(self, name: str, root: Path, workspace: Path) -> None:
        super().__init__(f"View {name!r} has no project folder. {root} was removed.")
        self.name = name
        self.root = root
        create = studio_command("view", "create", workspace, name)
        self.public_hint = (
            f"Run `{create}` to start the view again, or choose another default view."
        )

    def diagnostic_details(self) -> dict[str, object]:
        return {"view": self.name, "path": str(self.root)}


def load_view_project(root: Path, *, locations: CatalogLocations) -> CatalogProject:
    """Load one required ``view.toml`` from a named view directory."""
    manifest = root / VIEW_MANIFEST
    try:
        present = FileTree(root.parent).is_file(manifest)
    except ConfigurationError:
        raise
    except OSError as error:
        raise ConfigurationError(
            f"View project manifest is unavailable: {manifest}"
        ) from error
    if not present:
        if not root.exists():
            raise ViewProjectMissingError(root.name, root, locations.path)
        raise ConfigurationError(f"View project manifest is missing: {manifest}")
    decoded = decode_view_manifest(read_toml(manifest), manifest)
    _require_known_sources(decoded, locations, manifest)
    return CatalogProject(
        name=root.name,
        root=root.absolute(),
        manifest=manifest.absolute(),
        provider=decoded.provider,
        options=decoded.options,
        locations=locations,
        sources=decoded.sources,
        title=decoded.title or view_title(root.name),
    )


def _require_known_sources(
    manifest: ViewManifest, locations: CatalogLocations, path: Path
) -> None:
    for name in manifest.sources:
        if name in locations.notebooks:
            continue
        if name is None:
            raise ConfigurationError(
                f"{path} grants capabilities at the top level, and its workspace "
                "has no default notebook. Put them under [sources.NAME], or set "
                f"notebook in {locations.configuration or locations.path}."
            )
        raise ConfigurationError(
            f"{path} grants [sources.{name}], which its workspace does not "
            f"declare. Add [{sources_table(locations.path)}.{name}] to "
            f"{locations.configuration or locations.path}."
        )
