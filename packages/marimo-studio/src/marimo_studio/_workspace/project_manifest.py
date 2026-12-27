"""Load Studio-owned view project manifests."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import cast

import tomlkit

from marimo_studio._filesystem.files import FileTree
from marimo_studio._host.grant import ViewCapability, parse_view_capabilities
from marimo_studio._workspace.locations import (
    ARTIFACT_DIRECTORY,
    VIEW_MANIFEST,
    CatalogLocations,
)
from marimo_studio._workspace.toml import read_toml
from marimo_studio.errors import ConfigurationError
from marimo_studio.view_providers import (
    JsonValue,
    SourceDocument,
    ViewProject,
)
from marimo_studio.view_providers._validation import validate_provider_key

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
class ViewManifest:
    """The contents of one ``view.toml``.

    ``capabilities`` lists what the view's page may do with its notebook, and
    an empty list makes a read-only view. The ``values`` and ``rules`` the
    manifest declares load with their files when the view builds.
    """

    provider: str
    options: dict[str, JsonValue]
    capabilities: tuple[ViewCapability, ...]


def decode_view_manifest(data: dict[str, object], source: Path) -> ViewManifest:
    """Read one manifest, rejecting any field or schema Studio does not write."""
    unknown = sorted(
        set(data) - {"schema", "provider", "capabilities", "options", "values", "rules"}
    )
    if unknown:
        raise ConfigurationError(
            f"Unsupported view manifest field {unknown[0]!r} in {source}"
        )
    schema = data.get("schema")
    if type(schema) is not int or schema != VIEW_MANIFEST_SCHEMA:
        raise ConfigurationError(f"schema must be {VIEW_MANIFEST_SCHEMA} in {source}")
    provider = decode_view_provider(data, source)
    if "capabilities" not in data:
        raise ConfigurationError(
            f"capabilities is required in {source}. List what the view's page "
            "does with its notebook, or [] for a read-only view."
        )
    try:
        capabilities = parse_view_capabilities(data["capabilities"])
    except ValueError as error:
        raise ConfigurationError(f"{error} in {source}") from error
    raw_options = data.get("options", {})
    if not isinstance(raw_options, dict):
        raise ConfigurationError(f"options must be a TOML table in {source}")
    options = {
        cast(str, key): _json_value(item, "options", source)
        for key, item in raw_options.items()
        if isinstance(key, str)
    }
    return ViewManifest(provider, options, capabilities)


def encode_view_manifest(
    provider: str,
    capabilities: tuple[ViewCapability, ...],
    options: dict[str, JsonValue] | None = None,
) -> str:
    """Serialize one core-owned view manifest."""
    validate_provider_key(provider, field="provider")
    document = tomlkit.document()
    document["schema"] = VIEW_MANIFEST_SCHEMA
    document["provider"] = provider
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
    artifact's manifest.
    """

    locations: CatalogLocations
    capabilities: tuple[ViewCapability, ...]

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
    )
