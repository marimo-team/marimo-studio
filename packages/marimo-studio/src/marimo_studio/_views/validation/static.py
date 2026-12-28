"""Compose static workspace validation with notebook and view inspection."""

from __future__ import annotations

from collections.abc import Mapping

import marimo_studio._delivery.pages.assets as _assets
from marimo_studio._views.project_inspection import ViewInspectionError, resolve_studio
from marimo_studio._views.validation.check_results import (
    error_result,
    projection_results,
    selected_views,
    source_location,
)
from marimo_studio._views.validation.records import CheckResult, StaticReport
from marimo_studio._workspace.locations import studio_command
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio.errors import MarimoStudioError
from marimo_studio.view_providers._artifact_sites import ArtifactSite


def check_studio(
    studio: StudioWorkspace,
    *,
    view_name: str | None = None,
    _published_sites: Mapping[str, tuple[ArtifactSite, ...]] | None = None,
) -> StaticReport:
    """Validate the notebooks, view projects, and projections."""
    try:
        resolved = resolve_studio(
            studio,
            view_name=view_name,
            published_sites=_published_sites,
        )
        selected = selected_views(resolved, view_name)
    except MarimoStudioError as error:
        return StaticReport(
            studio.path,
            studio.notebook,
            view_name,
            tuple(
                error_result("configuration", item, studio)
                for item in (
                    error.each if isinstance(error, ViewInspectionError) else (error,)
                )
            ),
        )
    results = [
        CheckResult(
            "notebook",
            "pass",
            f"Parsed {len(notebook.cells)} cells from {notebook.path}",
            notebook=name,
        )
        for name, notebook in resolved.notebooks.items()
    ]
    results += [
        CheckResult(
            "notebook",
            "pass",
            f"{name} names no file, so `check --runtime` checks what it shows",
            notebook=name,
        )
        for name in studio.sources
        if name not in resolved.notebooks
    ]
    results += [
        CheckResult(
            f"view:{name}",
            "warn",
            f"{studio.config_path} lists view {name!r}, and "
            f"{studio.view_root / name} holds no view.toml",
            code="listed-view-missing",
            details={
                "source": source_location(studio.config_path),
                "hint": f"Run `{studio_command('view', 'create', studio.path, name)}`, "
                "or remove it from views.",
            },
        )
        for name in (studio.planned if view_name is None else ())
    ]
    for name in selected:
        view = resolved.views[name]
        if view.diagnostics:
            results.extend(projection_results(resolved, (name,)))
            continue
        counts = {
            kind: sum(site.kind == kind for site in view.sites)
            for kind in ("cell", "output", "value")
        }
        results.append(
            CheckResult(
                f"view:{name}",
                "pass",
                (
                    f"Validated {counts['cell']} cell, {counts['output']} output, "
                    f"and {counts['value']} value projection sites"
                ),
            )
        )
    assets = _assets.browser_assets_path()
    missing = [name for name in _assets.BROWSER_ASSETS if not (assets / name).is_file()]
    results.append(
        CheckResult(
            "runtime-assets",
            "fail" if missing else "pass",
            (
                "Missing browser assets: " + ", ".join(missing)
                if missing
                else "The Studio shell, dock, page runtime, and output renderer "
                "are available"
            ),
        )
    )
    return StaticReport(studio.path, studio.notebook, view_name, tuple(results))
