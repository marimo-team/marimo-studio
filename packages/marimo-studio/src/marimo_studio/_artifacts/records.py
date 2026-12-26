"""Records for build attempts and immutable browser publications."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from marimo_export import Rules, Transform

from marimo_studio._filesystem.files import TreeVersion
from marimo_studio._host.grant import ViewCapability
from marimo_studio._host.references import bind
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
    literal_targets,
    page_sites,
    read_accept,
    read_sites,
    source_sites,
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
    """What a view may do with one notebook: its capabilities, values, and rules,
    and the cells its scripts read."""

    capabilities: tuple[ViewCapability, ...]
    values: Values = NO_VALUES
    cells: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "capabilities": list(self.capabilities),
            "cells": list(self.cells),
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


def source_records(
    sources: Mapping[str | None, ArtifactSource],
) -> dict[str, object]:
    """The records of a view's sources, laid out as ``view.toml`` declares them."""
    record = {} if None not in sources else sources[None].to_dict()
    named = {name: item.to_dict() for name, item in sources.items() if name is not None}
    return {**record, "sources": named} if named else record


def view_values(declared: Values, sites: Iterable[ArtifactSite]) -> Values:
    """The declared values of one notebook and those its page elements read.

    `sites` are the notebook's own, as `source_sites` gives them. An element reads
    in the types `read_accept` gives it. An element that shows a declared value
    reads that value in its types, unless the declaration lists `accept`. An
    element whose selector the page picks at runtime lets the page read any
    selector. An element that names an undeclared value that is not a selector
    adds nothing, and reading it is forbidden.
    """
    hosts: dict[str, tuple[str, tuple[str, ...]]] = {}
    any_selector = False
    for site in page_sites(sites):
        if site.kind == "cell":
            continue
        any_selector = any_selector or isinstance(site.targets, str)
        accept = read_accept(site)
        for target in literal_targets(site):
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
    declared: Iterable[str], sites: Iterable[ArtifactSite]
) -> frozenset[str] | None:
    """The names of the cells a page shows of one notebook: those `view.toml`
    lists and those its elements show. None when an element picks its cell at runtime.
    `sites` are the notebook's own, as `source_sites` gives them."""
    names = set(declared)
    for site in page_sites(sites):
        if site.kind != "cell":
            continue
        if isinstance(site.targets, str):
            return None
        names.update(site.targets)
    return frozenset(names)


@dataclass(frozen=True)
class ViewArtifact:
    """One immutable browser artifact published beneath a view project.

    The artifact manifest captures at build time what the page may do with
    each notebook. ``sources`` holds it by source name, with ``None`` for the
    notebook the view sits beside.
    """

    root: Path
    profile: BuildProfile
    document: PurePosixPath
    files: tuple[ArtifactFile, ...]
    sites: tuple[ArtifactSite, ...]
    sources: Mapping[str | None, ArtifactSource]
    project_revision: str
    artifact_revision: str
    provider: ProviderProvenance
    template: ArtifactTemplate | None = None

    def source_sites(self, source: str | None) -> tuple[ArtifactSite, ...]:
        """The sites that read one notebook, with targets as it names them."""
        return source_sites(self.sites, source, self.sources)

    def source_values(self, source: str | None) -> Values:
        """The values the page reads from one notebook."""
        return view_values(self.sources[source].values, self.source_sites(source))

    def source_cells(self, source: str | None) -> frozenset[str] | None:
        """The cells the page shows of one notebook, or None for any."""
        return view_cells(self.sources[source].cells, self.source_sites(source))

    @property
    def renders(self) -> Mapping[PurePosixPath, tuple[str | None, ...]]:
        """Each render the view declares, by its source file, and the notebooks
        it reads, in the order it reads them."""
        if self.template is None:
            return {}
        return {
            render: tuple(
                dict.fromkeys(
                    bind(target, self.sources).source
                    for site in read_sites(self.sites, render)
                    for target in literal_targets(site)
                )
            )
            for render in self.template.renders
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": 7,
            "root": str(self.root),
            "profile": self.profile,
            "document": self.document.as_posix(),
            "files": [
                {"path": item.path.as_posix(), "sha256": item.sha256, "size": item.size}
                for item in self.files
            ],
            "sites": [item.to_dict() for item in self.sites],
            **source_records(self.sources),
            "project_revision": self.project_revision,
            "artifact_revision": self.artifact_revision,
            "provider": self.provider.to_dict(),
        }


@dataclass(frozen=True)
class ArtifactManifest:
    """Content identity stored once for every immutable artifact revision.

    ``sources`` captures what the page may do with each notebook, as
    ``ViewArtifact`` describes.
    """

    artifact_revision: str
    document: PurePosixPath
    files: tuple[ArtifactFile, ...]
    sites: tuple[ArtifactSite, ...]
    sources: Mapping[str | None, ArtifactSource]
    template: ArtifactTemplate | None = None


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
