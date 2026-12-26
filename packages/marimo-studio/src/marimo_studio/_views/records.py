"""Application records for view creation, inspection, and builds."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Any, Literal

from marimo_studio._artifacts.records import (
    ArtifactPublication,
    ViewArtifact,
    ViewBuildState,
)
from marimo_studio._views.publication_hold import PublicationHold
from marimo_studio._workspace.models import Source, StudioWorkspace
from marimo_studio.view_providers import (
    BuildProfile,
    DocumentAccess,
    ProjectDiagnostic,
    ProviderAvailability,
    SourceDocument,
    StarterSetting,
)

OverviewState = Literal["unconfigured", "needs-view", "ready"]


def _text(path: Path | None) -> str | None:
    return None if path is None else str(path)


class DiagnosticsError(Exception):
    """Diagnostics that stop a build or a render."""

    def __init__(self, diagnostics: tuple[ProjectDiagnostic, ...]) -> None:
        super().__init__(diagnostics[0].message)
        self.diagnostics = diagnostics


@dataclass(frozen=True)
class ViewDocument:
    """One revision-bound authored document."""

    path: PurePosixPath
    language: str
    access: DocumentAccess
    content: str
    revision: str

    def to_dict(self) -> dict[str, object]:
        return {
            "path": self.path.as_posix(),
            "language": self.language,
            "access": self.access,
            "content": self.content,
            "revision": self.revision,
        }


@dataclass(frozen=True)
class ViewSetupResult:
    """Describe one created or repaired view project."""

    workspace: StudioWorkspace | None
    path: Path
    """The file that names the workspace: a notebook, or a studio.toml."""
    notebook: Path | None
    config_path: Path
    name: str
    root: Path
    provider: str
    documents: tuple[Path, ...]
    created: tuple[Path, ...]
    updated: tuple[Path, ...]
    dry_run: bool
    launch_requirements: tuple[str, ...]
    header_changes: tuple[tuple[str, object, object], ...] = ()
    """The notebook's PEP 723 settings the command changes, as (key,
    before, after)."""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": 1,
            "notebook": _text(self.notebook),
            "config": str(self.config_path),
            "view": self.name,
            "root": str(self.root),
            "provider": self.provider,
            "documents": [str(path) for path in self.documents],
            "created": [str(path) for path in self.created],
            "updated": [str(path) for path in self.updated],
            "dry_run": self.dry_run,
            "launch_requirements": list(self.launch_requirements),
            "header_changes": [
                {"key": key, "before": before, "after": after}
                for key, before, after in self.header_changes
            ],
        }


@dataclass(frozen=True)
class ViewOverview:
    """Identify one authored view in a Studio workspace."""

    name: str
    generation: str
    path: Path
    default: bool
    provider: str
    documents: tuple[str, ...]
    artifact_revision: str | None

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "generation": self.generation,
            "path": str(self.path),
            "default": self.default,
            "provider": self.provider,
            "documents": list(self.documents),
            "artifact_revision": self.artifact_revision,
        }


@dataclass(frozen=True)
class StudioOverview:
    """Describe the configuration and views of one workspace."""

    path: Path
    """The file that names the workspace: a notebook, or a studio.toml."""
    notebook: Path | None
    """The default notebook, or None in a workspace without one."""
    state: OverviewState
    generation: str | None
    config_path: Path | None
    config_source: Literal["notebook", "pyproject", "studio"] | None
    title: str | None
    sources: Mapping[str, Source]
    """The notebooks the workspace names beside its default one."""
    view_root: Path
    """Authored view projects, one directory per view."""
    state_root: Path
    """Replaceable view build state, one directory per view."""
    default_view: str | None
    default_host: str | None
    views: tuple[ViewOverview, ...]
    launch_requirements: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        sources = {
            name: {
                "notebook": _text(source.notebook),
                **({} if source.attach is None else {"attach": str(source.attach)}),
                "delivery": source.delivery,
            }
            for name, source in self.sources.items()
        }
        return {
            "schema": 1,
            "notebook": _text(self.notebook),
            "state": self.state,
            "generation": self.generation,
            "config": _text(self.config_path),
            "config_source": self.config_source,
            **({} if self.title is None else {"title": self.title}),
            **({"sources": sources} if sources else {}),
            "view_root": str(self.view_root),
            "state_root": str(self.state_root),
            "default_view": self.default_view,
            "default_host": self.default_host,
            "views": [view.to_dict() for view in self.views],
            "launch_requirements": list(self.launch_requirements),
        }


@dataclass(frozen=True)
class Starter:
    """Describe one installed starting point for a new view.

    ``preview`` is the SHA-256 digest of the starter's preview image, which
    the ``starters/preview`` support route serves. It is ``None`` when the
    starter ships no preview. ``requirement`` comes from the provider and names
    what it needs to build.
    """

    id: str
    title: str
    summary: str
    provider: str
    documents: tuple[PurePosixPath, ...]
    availability: ProviderAvailability
    format: str | None = None
    icon: str | None = None
    preview: str | None = None
    homepage: str | None = None
    requirement: str | None = None
    settings: tuple[StarterSetting, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": 1,
            "id": self.id,
            "title": self.title,
            "summary": self.summary,
            "provider": self.provider,
            "documents": [item.as_posix() for item in self.documents],
            "availability": self.availability.to_dict(),
            "format": self.format,
            "icon": self.icon,
            "preview": self.preview,
            "homepage": self.homepage,
            "requirement": self.requirement,
            "settings": [setting.to_dict() for setting in self.settings],
        }


@dataclass(frozen=True)
class ViewChoices:
    """The title and starter settings a person chose for one new view.

    A ``None`` title comes from the view name, and each setting missing from
    ``settings`` keeps the starter's default.
    """

    title: str | None = None
    settings: Mapping[str, object] = field(default_factory=lambda: MappingProxyType({}))


DEFAULT_VIEW_CHOICES = ViewChoices()


@dataclass(frozen=True)
class StarterPreview:
    """One starter's preview image and the digest its catalog record names."""

    content: bytes = field(repr=False)
    media_type: str
    digest: str


@dataclass(frozen=True)
class ViewBuild:
    """Describe the browser page produced by one completed build."""

    view: str
    profile: BuildProfile
    revision: str
    issues: tuple[ProjectDiagnostic, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": 1,
            "view": self.view,
            "profile": self.profile,
            "revision": self.revision,
            "issues": [item.to_dict() for item in self.issues],
        }


@dataclass(frozen=True)
class ViewProjectState:
    """Join the current project revision with build and artifact state."""

    project_revision: str | None
    build: ViewBuildState
    artifact: ViewArtifact | None
    publication: ArtifactPublication | None


@dataclass(frozen=True)
class StudioDiagnostic:
    """Describe one actionable issue in an application-facing view result."""

    code: str
    severity: Literal["warning", "error"]
    message: str
    hint: str
    path: str | None = None
    line: int | None = None
    column: int | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "hint": self.hint,
            "source": (
                {
                    "path": self.path,
                    "line": self.line,
                    "column": self.column,
                }
                if self.path is not None
                else None
            ),
        }


ViewFreshness = Literal["current", "stale", "unbuilt", "building", "failed"]


@dataclass(frozen=True)
class ViewInspection:
    """Return source documents and current build state for one view."""

    view: str
    provider: str | None
    documents: tuple[SourceDocument, ...]
    diagnostics: tuple[StudioDiagnostic, ...]
    freshness: ViewFreshness
    build: ViewBuild | None
    root: Path
    generation: str
    catalog_generation: str
    project_revision: str | None
    published_project_revision: str | None
    latest_build: ViewBuildState
    files: tuple[ViewSourceFile, ...]
    files_complete: bool
    publication_hold: PublicationHold | None = None

    def changes_since(self, previous: ViewInspection) -> ViewSourceChanges:
        """Compare complete source inventories belonging to the same view owner."""
        if (self.root, self.view, self.generation) != (
            previous.root,
            previous.view,
            previous.generation,
        ):
            raise ValueError("Source inventories belong to different view owners")
        if not self.files_complete or not previous.files_complete:
            raise ValueError(
                "Inspect both complete source inventories before comparing"
            )
        before = {
            item.path: item.revision
            for item in previous.files
            if item.revision is not None
        }
        after = {
            item.path: item.revision for item in self.files if item.revision is not None
        }
        return ViewSourceChanges(
            added=tuple(sorted(after.keys() - before.keys())),
            modified=tuple(
                sorted(
                    path
                    for path in before.keys() & after.keys()
                    if before[path] != after[path]
                )
            ),
            deleted=tuple(sorted(before.keys() - after.keys())),
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": 1,
            "view": self.view,
            "provider": self.provider,
            "documents": [item.to_dict() for item in self.documents],
            "diagnostics": [item.to_dict() for item in self.diagnostics],
            "freshness": self.freshness,
            "build": self.build.to_dict() if self.build is not None else None,
            "root": str(self.root),
            "view_generation": self.generation,
            "catalog_generation": self.catalog_generation,
            "project_revision": self.project_revision,
            "published_project_revision": self.published_project_revision,
            "latest_build": self.latest_build.to_dict(),
            "files": [item.to_dict() for item in self.files],
            "files_complete": self.files_complete,
            "publication_hold": self.publication_hold.to_dict()
            if self.publication_hold
            else None,
        }


@dataclass(frozen=True)
class ViewSourceFile:
    """Identify observed file bytes, with a null revision for a missing source."""

    path: PurePosixPath
    revision: str | None

    def to_dict(self) -> dict[str, object]:
        return {"path": self.path.as_posix(), "revision": self.revision}


@dataclass(frozen=True)
class ViewSourceChanges:
    """Describe files added, modified, or deleted between source inspections."""

    added: tuple[PurePosixPath, ...]
    modified: tuple[PurePosixPath, ...]
    deleted: tuple[PurePosixPath, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "added": [path.as_posix() for path in self.added],
            "modified": [path.as_posix() for path in self.modified],
            "deleted": [path.as_posix() for path in self.deleted],
        }


@dataclass(frozen=True)
class ViewCatalog:
    """The named views of a workspace after a catalog change."""

    path: Path
    notebook: Path | None
    default_view: str
    views: Mapping[str, str]
    catalog_generation: str

    @classmethod
    def of(cls, studio: StudioWorkspace) -> ViewCatalog:
        """Capture the committed catalog of one loaded workspace."""
        return cls(
            path=studio.path,
            notebook=studio.notebook,
            default_view=studio.default_view,
            views={name: studio.view_generations[name] for name in studio.views},
            catalog_generation=studio.catalog_generation,
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": 1,
            "notebook": _text(self.notebook),
            "default_view": self.default_view,
            "views": [
                {"name": name, "generation": generation}
                for name, generation in self.views.items()
            ],
            "catalog_generation": self.catalog_generation,
        }
