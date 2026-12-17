"""Records for build attempts and immutable browser publications."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Literal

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


def view_values(declared: Values, sites: Iterable[ArtifactSite]) -> Values:
    """The values a page reads: those `view.toml` declares, and one for each
    target and accept list of the page's value and output hosts, under the
    name `host_name` gives it, with the view's rules.

    A host reads in the types `read_accept` gives it. A host that shows a
    declared value reads that value in its types, unless the declaration
    lists `accept`. A host whose selector the page picks at runtime lets the
    page read any selector. A host that names an undeclared value that is not
    a selector adds nothing, and reading it is forbidden.
    """
    hosts: dict[str, tuple[str, tuple[str, ...]]] = {}
    any_selector = False
    for site in page_sites(sites):
        if site.kind == "cell":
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


@dataclass(frozen=True)
class ViewArtifact:
    """One immutable browser artifact published beneath a view project.

    ``capabilities`` and ``values`` say what the page may do with its
    notebook. They come from the artifact's manifest: ``declared`` holds the
    values and rules ``view.toml`` declared when the view was built.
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

    @property
    def values(self) -> Values:
        return view_values(self.declared, self.sites)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": 5,
            "root": str(self.root),
            "profile": self.profile,
            "document": self.document.as_posix(),
            "files": [
                {"path": item.path.as_posix(), "sha256": item.sha256, "size": item.size}
                for item in self.files
            ],
            "sites": [item.to_dict() for item in self.sites],
            "capabilities": list(self.capabilities),
            "project_revision": self.project_revision,
            "artifact_revision": self.artifact_revision,
            "provider": self.provider.to_dict(),
        }


@dataclass(frozen=True)
class ArtifactManifest:
    """Content identity stored once for every immutable artifact revision.

    ``capabilities`` holds the words of the view's ``view.toml`` when it was
    built, and ``declared`` its values and rules. ``values`` adds the values
    the page's hosts show, derived from ``sites``. Together they bound what a
    browser showing this revision may do with the notebook.
    """

    artifact_revision: str
    document: PurePosixPath
    files: tuple[ArtifactFile, ...]
    sites: tuple[ArtifactSite, ...]
    capabilities: tuple[ViewCapability, ...]
    template: ArtifactTemplate | None = None
    declared: Values = NO_VALUES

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
