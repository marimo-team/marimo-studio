"""Records for build attempts and immutable browser publications."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Any, Literal

from marimo_export import Rules, Transform

from marimo_studio._filesystem.files import TreeVersion
from marimo_studio._host.grant import ViewCapability
from marimo_studio._host.values import (
    NO_VALUES,
    Declared,
    Values,
    host_name,
    in_types,
    selector_read,
)
from marimo_studio._providers.host.identity import ProviderProvenance
from marimo_studio.view_providers import (
    BuildProfile,
    ProjectDiagnostic,
)
from marimo_studio.view_providers._artifact_sites import (
    ArtifactSite,
    page_sites,
    read_accept,
)

ViewBuildPhase = Literal["unbuilt", "building", "failed", "published", "stale"]


@dataclass(frozen=True)
class ViewBuildState:
    """Describe the latest build attempt and retained published artifact."""

    profile: BuildProfile
    phase: ViewBuildPhase
    project_revision: str | None
    artifact_revision: str | None
    diagnostics: tuple[ProjectDiagnostic, ...]
    duration_ms: int | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": 1,
            "profile": self.profile,
            "phase": self.phase,
            "project_revision": self.project_revision,
            "artifact_revision": self.artifact_revision,
            "diagnostics": [item.to_dict() for item in self.diagnostics],
            "duration_ms": self.duration_ms,
        }


@dataclass(frozen=True)
class ArtifactFile:
    """Describe one validated public browser file."""

    path: PurePosixPath
    sha256: str
    size: int


@dataclass(frozen=True)
class ArtifactTemplate:
    """Describe the private build output a provider renders with values.

    Template files stay beside the public files of a revision. Studio never
    serves or exports them. ``renderer`` fingerprints the provider build that
    produced and renders them. ``renders`` lists the source of each render, and
    the sites of a render's reads carry its source.
    """

    files: tuple[ArtifactFile, ...]
    renderer: str
    renders: tuple[PurePosixPath, ...]


@dataclass(frozen=True)
class ArtifactSource:
    """Capabilities, values, and rules captured for one notebook source."""

    capabilities: tuple[ViewCapability, ...]
    values: Values = NO_VALUES

    def to_dict(self) -> dict[str, object]:
        return {
            "capabilities": list(self.capabilities),
            "values": {
                name: {
                    "variable": entry.read.variable,
                    "pointer": entry.read.pointer,
                    "transform": (
                        None
                        if entry.read.transform is None
                        else _source_record(entry.read.transform)
                    ),
                    "accept": (list(entry.read.accept) if entry.fixed_accept else None),
                }
                for name, entry in sorted(self.values.declared.items())
            },
            "rules": [_source_record(rules) for rules in self.values.rules],
        }


def _source_record(source: Transform | Rules) -> dict[str, object]:
    record: dict[str, object] = {
        "language": source.language,
        "source": source.source,
        "filename": source.filename,
    }
    if isinstance(source, Transform):
        record["call"] = source.call
    return record


def view_values(
    declared: Values, sites: Iterable[ArtifactSite], *, notebook: str | None = None
) -> Values:
    """The declared values and page hosts for one notebook source.

    A host reads in the types `read_accept` gives it. A host that shows a
    declared value reads that value in its types, unless the declaration
    lists `accept`. A host whose selector the page picks at runtime lets the
    page read any selector. A host that names an undeclared value that is not
    a selector adds nothing, and reading it is forbidden.
    """
    hosts: dict[str, tuple[str, tuple[str, ...]]] = {}
    any_selector = False
    for site in page_sites(sites):
        if site.notebook != notebook or site.kind == "cell":
            continue
        if site.targets is None:
            any_selector = True
            continue
        accept = read_accept(site)
        for target in site.targets:
            hosts[host_name(target, accept)] = (target, accept)
    values = dict(declared.declared)
    for name, (target, accept) in hosts.items():
        explicit = declared.declared.get(target)
        if explicit is not None:
            values[name] = in_types(explicit, accept)
            continue
        try:
            values[name] = Declared(selector_read(target, accept))
        except ValueError:
            continue
    return Values(values, declared.rules, any_selector=any_selector)


def view_cells(
    sites: Iterable[ArtifactSite], *, notebook: str | None = None
) -> frozenset[str] | None:
    """The names of the cells one notebook source's page hosts show, or None
    when a host picks its cell at runtime."""
    names: set[str] = set()
    for site in page_sites(sites):
        if site.notebook != notebook or site.kind != "cell":
            continue
        if site.targets is None:
            return None
        names.update(site.targets)
    return frozenset(names)


@dataclass(frozen=True)
class ViewArtifact:
    """One immutable browser artifact published beneath a view project.

    The artifact manifest captures the page's grant at build time. For an
    implicit notebook, ``capabilities`` and ``values`` describe its grant.
    Named notebooks carry their own declarations in ``sources``.
    """

    root: Path
    profile: BuildProfile
    document: PurePosixPath
    files: tuple[ArtifactFile, ...]
    sites: tuple[ArtifactSite, ...]
    capabilities: tuple[ViewCapability, ...]
    project_revision: str
    artifact_revision: str
    provider: ProviderProvenance
    template: ArtifactTemplate | None = None
    declared: Values = NO_VALUES
    sources: Mapping[str, ArtifactSource] = field(
        default_factory=lambda: MappingProxyType({})
    )

    @property
    def values(self) -> Values:
        return view_values(self.declared, self.sites)

    @property
    def cells(self) -> frozenset[str] | None:
        return view_cells(self.sites)

    def source_values(self, alias: str) -> Values:
        """The values a named source's page reads, in that source alone."""
        return view_values(self.sources[alias].values, self.sites, notebook=alias)

    def source_cells(self, alias: str) -> frozenset[str] | None:
        """The cells a named source's page shows, in that source alone."""
        return view_cells(self.sites, notebook=alias)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": 6,
            "root": str(self.root),
            "profile": self.profile,
            "document": self.document.as_posix(),
            "files": [
                {"path": item.path.as_posix(), "sha256": item.sha256, "size": item.size}
                for item in self.files
            ],
            "sites": [item.to_dict() for item in self.sites],
            "capabilities": list(self.capabilities),
            "sources": {
                alias: source.to_dict() for alias, source in self.sources.items()
            },
            "project_revision": self.project_revision,
            "artifact_revision": self.artifact_revision,
            "provider": self.provider.to_dict(),
        }


@dataclass(frozen=True)
class ArtifactManifest:
    """Content identity stored once for every immutable artifact revision.

    ``capabilities`` and ``declared`` capture the implicit notebook's grant.
    Its ``values`` also include reads derived from its page hosts in ``sites``.
    Each named notebook has its own capabilities and declarations in ``sources``.
    """

    artifact_revision: str
    document: PurePosixPath
    files: tuple[ArtifactFile, ...]
    sites: tuple[ArtifactSite, ...]
    capabilities: tuple[ViewCapability, ...]
    template: ArtifactTemplate | None = None
    declared: Values = NO_VALUES
    sources: Mapping[str, ArtifactSource] = field(
        default_factory=lambda: MappingProxyType({})
    )

    @property
    def values(self) -> Values:
        return view_values(self.declared, self.sites)


@dataclass(frozen=True)
class ArtifactRevision:
    """One verified immutable file tree beneath a view project."""

    root: Path
    manifest: ArtifactManifest

    def file(self, path: PurePosixPath) -> ArtifactFile | None:
        return next((item for item in self.manifest.files if item.path == path), None)


@dataclass(frozen=True)
class ArtifactRevisionSnapshot:
    """One content-verified revision and its cheap filesystem identity."""

    revision: ArtifactRevision
    identity: TreeVersion


@dataclass(frozen=True)
class ArtifactPublication:
    """Profile-specific provenance for one published content revision."""

    project_revision: str
    artifact_revision: str
    provider: ProviderProvenance
    diagnostics: tuple[ProjectDiagnostic, ...]
    duration_ms: int


@dataclass(frozen=True)
class ArtifactProfileState:
    """One profile's current publication and latest build receipt."""

    profile: BuildProfile
    published: ArtifactPublication | None
    build: ViewBuildState


@dataclass(frozen=True)
class ArtifactStateSnapshot:
    """One atomically read profile receipt and verified published artifact."""

    state: ArtifactProfileState | None
    artifact: ViewArtifact | None
    build: ViewBuildState
