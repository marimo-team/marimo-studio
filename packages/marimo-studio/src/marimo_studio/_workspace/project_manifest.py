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
from marimo_studio._workspace.locations import (
    ARTIFACT_DIRECTORY,
    VIEW_MANIFEST,
    CatalogLocations,
)
from marimo_studio._workspace.replaced import reject_replaced_manifest
from marimo_studio._workspace.toml import read_toml
from marimo_studio.errors import ConfigurationError, ViewProjectMissingError
from marimo_studio.view_providers import (
    JsonValue,
    SourceDocument,
    ViewProject,
)
from marimo_studio.view_providers._validation import source_alias, validate_provider_key

VIEW_MANIFEST_SCHEMA = 2
VIEW_MANIFEST_PATH = PurePosixPath(VIEW_MANIFEST)
VIEW_MANIFEST_DOCUMENT = SourceDocument(
    VIEW_MANIFEST_PATH,
    "toml",
    "edit",
    "View configuration",
)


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
    """One named notebook a view page reads from.

    ``capabilities`` bounds what the page may do with this notebook. The raw
    ``values`` and ``rules`` declarations load with their files when the view
    builds, independently of every other source.
    """

    capabilities: tuple[ViewCapability, ...]
    values: Mapping[str, JsonValue] = field(
        default_factory=lambda: MappingProxyType({})
    )
    rules: tuple[str, ...] = ()


@dataclass(frozen=True)
class ViewManifest:
    """The contents of one ``view.toml``.

    A manifest names either one implicit notebook with top-level
    ``capabilities`` and declarations, or named notebooks in
    ``[sources.<alias>]`` tables. Implicit manifests expose an empty
    ``sources`` mapping. Named manifests key it by alias.
    """

    provider: str
    options: dict[str, JsonValue]
    capabilities: tuple[ViewCapability, ...]
    sources: Mapping[str, ViewSource] = field(
        default_factory=lambda: MappingProxyType({})
    )


def _capabilities(
    value: object, source: Path, where: str = "capabilities"
) -> tuple[ViewCapability, ...]:
    try:
        return parse_view_capabilities(value)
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
        return source_alias(alias)
    except ValueError as error:
        raise ConfigurationError(f"{source}: {error}") from error


def _source(value: object, alias: str, source: Path) -> ViewSource:
    where = f"sources.{alias}"
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise ConfigurationError(f"{where} must be a TOML table in {source}")
    unknown = sorted(set(value) - {"capabilities", "values", "rules"})
    if unknown:
        raise ConfigurationError(
            f"Unsupported {where} field {unknown[0]!r} in {source}"
        )
    if "capabilities" not in value:
        raise ConfigurationError(
            f"{where}.capabilities is required in {source}. List what this "
            "notebook may do, or [] for a read-only source."
        )
    return ViewSource(
        capabilities=_capabilities(
            value["capabilities"], source, f"{where}.capabilities"
        ),
        values=_values(value.get("values", {}), source, f"{where}.values"),
        rules=_rules(value.get("rules", []), source, f"{where}.rules"),
    )


def decode_view_manifest(data: dict[str, object], source: Path) -> ViewManifest:
    """Read one manifest, rejecting any field or schema Studio does not write."""
    reject_replaced_manifest(data, source)
    unknown = sorted(
        set(data)
        - {
            "schema",
            "provider",
            "capabilities",
            "options",
            "values",
            "rules",
            "sources",
        }
    )
    if unknown:
        raise ConfigurationError(
            f"Unsupported view manifest field {unknown[0]!r} in {source}"
        )
    schema = data.get("schema")
    if type(schema) is not int or schema != VIEW_MANIFEST_SCHEMA:
        raise ConfigurationError(f"schema must be {VIEW_MANIFEST_SCHEMA} in {source}")
    provider = decode_view_provider(data, source)
    raw_options = data.get("options", {})
    if not isinstance(raw_options, dict):
        raise ConfigurationError(f"options must be a TOML table in {source}")
    options = {
        cast(str, key): _json_value(item, "options", source)
        for key, item in raw_options.items()
        if isinstance(key, str)
    }
    if "sources" in data:
        if any(field in data for field in ("capabilities", "values", "rules")):
            raise ConfigurationError(
                f"{source} cannot declare top-level capabilities, values, or rules "
                "together with [sources]. Put each declaration in its source table."
            )
        raw_sources = data["sources"]
        if not isinstance(raw_sources, dict) or not raw_sources:
            raise ConfigurationError(
                f"sources must be a non-empty TOML table in {source}"
            )
        sources = {}
        for key, value in raw_sources.items():
            alias = validate_source_alias(key, source)
            sources[alias] = _source(value, alias, source)
        return ViewManifest(
            provider,
            options,
            (),
            MappingProxyType(dict(sorted(sources.items()))),
        )
    if "capabilities" not in data:
        raise ConfigurationError(
            f"capabilities is required in {source}. List what the view's page "
            "does with its notebook, or [] for a read-only view."
        )
    return ViewManifest(
        provider,
        options,
        _capabilities(data["capabilities"], source),
    )


def encode_view_manifest(
    provider: str,
    capabilities: tuple[ViewCapability, ...],
    options: dict[str, JsonValue] | None = None,
    *,
    sources: Mapping[str, ViewSource] | None = None,
) -> str:
    """Serialize one core-owned view manifest.

    Named ``sources`` replace the implicit top-level ``capabilities``.
    """
    validate_provider_key(provider, field="provider")
    document = tomlkit.document()
    document["schema"] = VIEW_MANIFEST_SCHEMA
    document["provider"] = provider
    if sources is not None:
        if not sources or capabilities:
            raise ConfigurationError(
                "Declare capabilities in each [sources.NAME] table."
            )
        tables: dict[str, object] = {}
        for alias, source in sources.items():
            validate_source_alias(alias, Path("view.toml"))
            table: dict[str, object] = {"capabilities": list(source.capabilities)}
            if source.values:
                table["values"] = dict(source.values)
            if source.rules:
                table["rules"] = list(source.rules)
            tables[alias] = table
        document["sources"] = tables
    else:
        document["capabilities"] = list(capabilities)
    if options:
        document["options"] = options
    return tomlkit.dumps(document)


@dataclass(frozen=True)
class CatalogProject(ViewProject):
    """A view project in a Studio catalog, with its generated-state location.

    Providers receive the ``ViewProject`` fields. ``locations`` stays with
    Studio, which keeps build receipts, revisions, and pins in ``artifacts``.
    ``capabilities`` comes from ``view.toml`` and reaches the published
    artifact's manifest. ``sources`` names the notebooks a named-source
    manifest grants independently, and is empty for an implicit manifest.
    """

    locations: CatalogLocations
    capabilities: tuple[ViewCapability, ...]
    sources: Mapping[str, ViewSource] = field(
        default_factory=lambda: MappingProxyType({})
    )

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
            raise ViewProjectMissingError(root.name, root)
        raise ConfigurationError(f"View project manifest is missing: {manifest}")
    decoded = decode_view_manifest(read_toml(manifest), manifest)
    return CatalogProject(
        name=root.name,
        root=root.absolute(),
        manifest=manifest.absolute(),
        provider=decoded.provider,
        options=decoded.options,
        locations=locations,
        capabilities=decoded.capabilities,
        sources=decoded.sources,
    )
