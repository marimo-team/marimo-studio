"""Resolve notebook symbols and provider sites."""

from __future__ import annotations

import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from marimo_export import Rules

from marimo_studio._host.values import (
    DeclarationError,
    Values,
    load_declarations,
)
from marimo_studio._notebook.ports import NotebookInspector
from marimo_studio._notebook.records import NotebookSpec
from marimo_studio._views.projections.resolution import (
    MAX_UNIQUE_OUTPUT_TARGETS,
    ProjectionRequest,
    ProjectionResolutionError,
    ResolvedProjection,
    resolve_projection,
    validate_artifact_site,
)
from marimo_studio._views.projections.symbol_graph import (
    NotebookSymbolGraph,
    build_notebook_symbol_graph,
)
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio.errors import ConfigurationError, ViewNotFoundError, ViewProjectError
from marimo_studio.view_providers._artifact_sites import ArtifactSite
from marimo_studio.view_providers._records import (
    ProjectionKind,
    ViewProject,
)

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib


class ViewSiteInspector(Protocol):
    """Return validated projection sites for one provider project."""

    def __call__(self, project: ViewProject) -> tuple[ArtifactSite, ...]: ...


ProjectionSeverity = Literal["warning", "error"]


@dataclass(frozen=True)
class ProjectionDiagnostic:
    """Describe one view projection that needs author attention."""

    code: str
    severity: ProjectionSeverity
    message: str
    hint: str
    view: str
    projection: ProjectionKind
    target: str
    source: Path
    line: int
    column: int
    site_id: str | None = None

    def details(self) -> dict[str, object]:
        details: dict[str, object] = {
            "view": self.view,
            "projection": self.projection,
            "target": self.target,
            "source": {
                "path": str(self.source),
                "line": self.line,
                "column": self.column,
            },
            "hint": self.hint,
        }
        if self.site_id is not None:
            details["siteId"] = self.site_id
        return details

    def to_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            **self.details(),
        }


@dataclass(frozen=True)
class ResolvedView:
    view: ViewProject
    sites: tuple[ArtifactSite, ...]
    projections: tuple[ResolvedProjection, ...]
    diagnostics: tuple[ProjectionDiagnostic, ...]
    rules: tuple[Rules, ...] = ()


@dataclass(frozen=True)
class ResolvedStudio:
    workspace: StudioWorkspace
    notebook: NotebookSpec
    symbols: NotebookSymbolGraph
    views: dict[str, ResolvedView]

    def view(self, name: str | None = None) -> ResolvedView:
        selected = name or self.workspace.default_view
        try:
            return self.views[selected]
        except KeyError as error:
            raise ViewNotFoundError(
                selected,
                available=tuple(self.views),
            ) from error

    @property
    def diagnostics(self) -> tuple[ProjectionDiagnostic, ...]:
        return tuple(
            diagnostic
            for view in self.views.values()
            for diagnostic in view.diagnostics
        )


def _diagnostic(
    view: ViewProject,
    site: ArtifactSite,
    *,
    code: str,
    message: str,
    hint: str,
    projection: ProjectionKind,
    target: str,
) -> ProjectionDiagnostic:
    return ProjectionDiagnostic(
        code=code,
        severity="error",
        message=message,
        hint=hint,
        view=view.name,
        projection=projection,
        target=target,
        source=view.root / site.source.path,
        line=site.source.line,
        column=site.source.column,
        site_id=site.id,
    )


def _projection_hint(error: ProjectionResolutionError) -> str:
    if error.code.endswith("-not-found"):
        return "Name the notebook cell or define the variable, then update the view."
    if error.code.endswith("-ambiguous"):
        return "Give the projection target one notebook producer."
    if error.code == "projection-target-invalid":
        return (
            "Use a notebook variable followed by supported attribute or item selectors."
        )
    if error.code == "projection-target-not-allowed":
        return (
            "Use a target declared by this source site, or add "
            'data-marimo-allow="*" to a host whose target changes at runtime.'
        )
    return "Fix the provider projection site, then build the view again."


def _declarations(view: ViewProject) -> Values:
    """The values and rules `view.toml` declares, or none when it declares
    them wrongly, which its inspection reports."""
    try:
        document = tomllib.loads(view.manifest.read_text("utf-8"))
        return load_declarations(view.root, document)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, DeclarationError):
        return Values()


def _resolve_view(
    view: ViewProject,
    graph: NotebookSymbolGraph,
    sites: tuple[ArtifactSite, ...],
) -> ResolvedView:
    site_ids = [site.id for site in sites]
    if len(site_ids) != len(set(site_ids)):
        raise ViewProjectError(
            f"{view.manifest}: provider projection site IDs must be unique",
            source=view.manifest,
        )
    bounded_output_targets = {
        target
        for site in sites
        if site.kind == "output" and site.targets is not None
        for target in site.targets
    }
    if len(bounded_output_targets) > MAX_UNIQUE_OUTPUT_TARGETS:
        site = next(site for site in sites if site.kind == "output" and site.targets)
        raise ViewProjectError(
            f"{site.source.path}: a view may contain at most "
            f"{MAX_UNIQUE_OUTPUT_TARGETS} output selectors",
            source=view.root / site.source.path,
            line=site.source.line,
            column=site.source.column,
        )
    diagnostics: list[ProjectionDiagnostic] = []
    projections: list[ResolvedProjection] = []
    declared = _declarations(view)
    ordered_sites = sorted(
        sites,
        key=lambda item: (
            item.source.path.as_posix(),
            item.source.line,
            item.source.column,
            item.id,
        ),
    )
    for site in ordered_sites:
        try:
            validate_artifact_site(site)
        except ProjectionResolutionError as error:
            diagnostics.append(
                _diagnostic(
                    view,
                    site,
                    code=error.code,
                    message=str(error),
                    hint=_projection_hint(error),
                    projection=site.kind,
                    target="",
                )
            )
            continue
        if site.targets is None:
            continue
        for index, target in enumerate(site.targets):
            try:
                projections.append(
                    resolve_projection(
                        graph,
                        sites,
                        ProjectionRequest(
                            site_id=site.id,
                            instance_id=f"static:{site.id}:{index}",
                            target=target,
                        ),
                        declared.declared,
                    )
                )
            except ProjectionResolutionError as error:
                diagnostics.append(
                    _diagnostic(
                        view,
                        site,
                        code=error.code,
                        message=str(error),
                        hint=_projection_hint(error),
                        projection=site.kind,
                        target=target,
                    )
                )
    return ResolvedView(
        view=view,
        sites=sites,
        projections=tuple(projections),
        diagnostics=tuple(diagnostics),
        rules=declared.rules,
    )


def resolve_studio(
    studio: StudioWorkspace,
    *,
    inspect_notebook: NotebookInspector,
    inspect_sites: ViewSiteInspector | None = None,
    include_code: bool = False,
    notebook_source: str | None = None,
    view_name: str | None = None,
    published_sites: Mapping[str, tuple[ArtifactSite, ...]] | None = None,
) -> ResolvedStudio:
    """Resolve provider projection sites against one notebook graph.

    Pass ``notebook_source`` to resolve the source a caller already captured,
    so the graph matches the revision that caller reports.
    """
    notebook = inspect_notebook(
        studio.notebook,
        include_code=include_code,
        source=notebook_source,
    )
    symbols = build_notebook_symbol_graph(notebook)
    if view_name is not None and view_name not in studio.views:
        raise ViewNotFoundError(view_name, available=tuple(studio.views))
    selected_views = (
        {view_name: studio.views[view_name]} if view_name is not None else studio.views
    )
    if published_sites is None:
        if inspect_sites is None:
            raise RuntimeError("View site inspection is required")
        site_catalogs: Mapping[str, tuple[ArtifactSite, ...]] = {
            name: inspect_sites(view) for name, view in selected_views.items()
        }
    else:
        missing = set(selected_views).difference(published_sites)
        if missing:
            raise ConfigurationError(
                f"Projection sites are missing for view {sorted(missing)[0]!r}"
            )
        site_catalogs = published_sites
    resolved_views = {
        name: _resolve_view(
            view,
            symbols,
            site_catalogs[name],
        )
        for name, view in selected_views.items()
    }
    return ResolvedStudio(studio, notebook, symbols, resolved_views)
