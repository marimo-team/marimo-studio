"""Resolve notebook symbols and provider sites."""

from __future__ import annotations

import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from marimo_export import Rules
from marimo_export.values import ValueSelector

from marimo_studio._host.references import Reference
from marimo_studio._host.values import (
    DeclarationError,
    Values,
    declaration_scopes,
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
from marimo_studio.view_providers._artifact_sites import (
    ArtifactSite,
    literal_targets,
    source_sites,
)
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
    """One view's projections, by the source each reads. `rules` holds the
    representation rules each source's reads follow."""

    view: ViewProject
    sites: tuple[ArtifactSite, ...]
    by_source: Mapping[str | None, tuple[ResolvedProjection, ...]]
    diagnostics: tuple[ProjectionDiagnostic, ...]
    rules: Mapping[str | None, tuple[Rules, ...]]

    @property
    def projections(self) -> tuple[ResolvedProjection, ...]:
        return tuple(item for found in self.by_source.values() for item in found)


@dataclass(frozen=True)
class ResolvedStudio:
    """Views resolved against `notebooks`, the inventory of each source. A
    source without a file here has one once a running host listed it."""

    workspace: StudioWorkspace
    notebooks: Mapping[str | None, NotebookSpec]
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


def _unresolved(
    view: ViewProject,
    site: ArtifactSite,
    error: ProjectionResolutionError,
    target: str,
    elsewhere: tuple[str, ...] = (),
) -> ProjectionDiagnostic:
    """`elsewhere` holds the references to the target in the view's other
    notebooks, which the author may have meant."""
    return ProjectionDiagnostic(
        code=error.code,
        severity="error",
        message=str(error),
        hint=f"Write {' or '.join(elsewhere)} to read it from the notebook that has it."
        if elsewhere
        else _projection_hint(error),
        view=view.name,
        projection=site.kind,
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


def _declarations(view: ViewProject) -> dict[str | None, Values]:
    """The values and rules `view.toml` declares for each source. One it
    declares wrongly has none, which its inspection reports."""
    try:
        document = tomllib.loads(view.manifest.read_text("utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return {None: Values()}
    declared: dict[str | None, Values] = {}
    for source, scope in declaration_scopes(document).items():
        try:
            declared[source] = load_declarations(view.root, scope)
        except DeclarationError:
            declared[source] = Values()
    return declared


def _elsewhere(
    site: ArtifactSite,
    target: str,
    source: str | None,
    graphs: Mapping[str | None, NotebookSymbolGraph],
    declared: Mapping[str | None, Values],
) -> tuple[str, ...]:
    """The references to `target` in the notebooks other than `source` that
    have such a result."""
    found: list[str] = []
    for name, values in declared.items():
        graph = graphs.get(name)
        if name == source or graph is None:
            continue
        if site.kind == "cell":
            known = target in graph.cell_targets
        elif target in values.declared:
            known = True
        else:
            try:
                known = ValueSelector(target).root in graph.variables
            except ValueError:
                known = False
        if known:
            found.append(str(Reference(name, target)))
    return tuple(found)


def _resolve_view(
    view: ViewProject,
    graphs: Mapping[str | None, NotebookSymbolGraph],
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
        if site.kind == "output"
        for target in literal_targets(site)
    }
    if len(bounded_output_targets) > MAX_UNIQUE_OUTPUT_TARGETS:
        site = next(
            site for site in sites if site.kind == "output" and literal_targets(site)
        )
        raise ViewProjectError(
            f"{site.source.path}: a view may contain at most "
            f"{MAX_UNIQUE_OUTPUT_TARGETS} output selectors",
            source=view.root / site.source.path,
            line=site.source.line,
            column=site.source.column,
        )
    diagnostics: list[ProjectionDiagnostic] = []
    valid: list[ArtifactSite] = []
    for site in sorted(
        sites,
        key=lambda item: (
            item.source.path.as_posix(),
            item.source.line,
            item.source.column,
            item.id,
        ),
    ):
        try:
            validate_artifact_site(site)
        except ProjectionResolutionError as error:
            diagnostics.append(_unresolved(view, site, error, ""))
        else:
            valid.append(site)
    declared = _declarations(view)
    by_source: dict[str | None, tuple[ResolvedProjection, ...]] = {}
    for source, graph in graphs.items():
        if source not in declared:
            continue
        read = source_sites(valid, source, declared)
        projections: list[ResolvedProjection] = []
        for site in read:
            for index, target in enumerate(literal_targets(site)):
                try:
                    projections.append(
                        resolve_projection(
                            graph,
                            read,
                            ProjectionRequest(
                                site_id=site.id,
                                instance_id=f"static:{site.id}:{index}",
                                target=target,
                            ),
                            declared[source].declared,
                        )
                    )
                except ProjectionResolutionError as error:
                    # The page names it with its source when it reads several.
                    name = source if len(declared) > 1 else None
                    diagnostics.append(
                        _unresolved(
                            view,
                            site,
                            error,
                            str(Reference(name, target)),
                            _elsewhere(site, target, source, graphs, declared)
                            if error.code.endswith("-not-found")
                            else (),
                        )
                    )
        by_source[source] = tuple(projections)
    return ResolvedView(
        view=view,
        sites=sites,
        by_source=by_source,
        diagnostics=tuple(diagnostics),
        rules={source: values.rules for source, values in declared.items()},
    )


def resolve_studio(
    studio: StudioWorkspace,
    *,
    inspect_notebook: NotebookInspector,
    inspect_sites: ViewSiteInspector | None = None,
    view_name: str | None = None,
    published_sites: Mapping[str, tuple[ArtifactSite, ...]] | None = None,
    running: Mapping[str | None, NotebookSpec] | None = None,
) -> ResolvedStudio:
    """Resolve provider projection sites against the notebooks they read.

    ``running`` holds the inventory of each source without a file, as its host
    lists it. Sites over a source that has neither stay unresolved.
    """
    notebooks = dict(running or {})
    for name, source in studio.sources.items():
        if source.notebook is not None:
            notebooks[name] = inspect_notebook(source.notebook)
    graphs = {
        name: build_notebook_symbol_graph(notebook)
        for name, notebook in notebooks.items()
    }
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
            graphs,
            site_catalogs[name],
        )
        for name, view in selected_views.items()
    }
    return ResolvedStudio(studio, notebooks, resolved_views)
