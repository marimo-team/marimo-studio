"""Validate selected views against source that stays unchanged during the run.

Validation captures the selected views' source revisions, inspects their
notebook sites, runs static checks, and at the runtime level checks the
projections against one notebook run on a marimo host. Source identity is
checked again after each stage, so a concurrent edit becomes an explicit
stale-source result instead of mixing evidence from two revisions. CLI and
authoring API workflows share these check results.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial
from typing import Literal

from marimo_studio._notebook.inspection import inspect_notebook
from marimo_studio._notebook.ports import RUNTIME_TIMEOUT, LiveNotebookRunner
from marimo_studio._processes.cancellation import run_provider_operation
from marimo_studio._processes.supervisor import raise_process_cleanup
from marimo_studio._views.revisions import (
    PreparedViewProject,
    SourceRevisionSnapshot,
    capture_presentations,
    capture_source_snapshot,
)
from marimo_studio._views.validation.records import (
    CheckReport,
    CheckResult,
    ValidationReport,
)
from marimo_studio._views.validation.runtime import run_runtime_checks
from marimo_studio._views.validation.static import check_studio
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio.errors import MarimoStudioError, ViewNotFoundError
from marimo_studio.view_providers._artifact_sites import ArtifactSite, inspection_sites


@dataclass(frozen=True)
class ValidationPreparation:
    """One revision-coherent static stage shared by every validation adapter."""

    views: tuple[str, ...]
    view_name: str | None
    source_revisions: dict[str, str]
    static: CheckReport
    sites: Mapping[str, tuple[ArtifactSite, ...]] | None


def _views(studio: StudioWorkspace, view_name: str | None) -> tuple[str, ...]:
    if view_name is None:
        return tuple(studio.views)
    if view_name not in studio.views:
        raise ViewNotFoundError(view_name, available=tuple(studio.views))
    return (view_name,)


def _presentation_build_failures(
    studio: StudioWorkspace,
    views: tuple[str, ...],
    expected_generations: Mapping[str, str] | None = None,
    *,
    prepared: Mapping[str, PreparedViewProject] | None = None,
) -> tuple[dict[str, MarimoStudioError], dict[str, str]]:
    """Each selected view's build failure, and each view built because its
    published build was stale, with the revision it published."""
    with capture_presentations(
        studio,
        views,
        prepared=prepared,
        expected_generations=expected_generations,
    ) as snapshot:
        return dict(snapshot.build_failures), dict(snapshot.built)


def _page_unavailable(studio: StudioWorkspace, message: str) -> CheckResult:
    return CheckResult(
        "validation-page-revision",
        "fail",
        message,
        code="validation-page-unavailable",
        details={
            "source": {"path": str(studio.notebook)},
            "hint": (
                "Fix the view build diagnostics, publish it, then rerun validation."
            ),
        },
    )


def _try_source_revisions(
    studio: StudioWorkspace,
    views: tuple[str, ...],
) -> tuple[dict[str, str] | None, Exception | None]:
    snapshot, error = _try_source_snapshot(studio, views)
    return (snapshot.revisions if snapshot is not None else None), error


def _try_source_snapshot(
    studio: StudioWorkspace,
    views: tuple[str, ...],
) -> tuple[SourceRevisionSnapshot | None, Exception | None]:
    try:
        return capture_source_snapshot(studio, views), None
    except (KeyError, OSError, MarimoStudioError) as error:
        raise_process_cleanup(error)
        return None, error


def source_revision_check(
    studio: StudioWorkspace,
    message: str,
    *,
    code: Literal["validation-source-changed", "validation-source-unavailable"],
) -> CheckResult:
    """Return the canonical source-coherence failure for every adapter."""
    hint = (
        "Restore the missing source, save it, then rerun validation."
        if code == "validation-source-unavailable"
        else "Wait for the current edits to save, then rerun validation."
    )
    return CheckResult(
        "validation-source-revision",
        "fail",
        message,
        code=code,
        details={
            "source": {"path": str(studio.notebook)},
            "hint": hint,
        },
    )


def _prepare_validation(
    studio: StudioWorkspace,
    view_name: str | None,
    expected_generations: Mapping[str, str] | None = None,
) -> ValidationPreparation:
    selected = _views(studio, view_name)
    snapshot, before_error = _try_source_snapshot(studio, selected)
    before = snapshot.revisions if snapshot is not None else None
    sites = (
        {
            view: inspection_sites(project.inspection)
            for view, project in snapshot.projects.items()
        }
        if snapshot is not None
        and not any(
            diagnostic.severity == "error"
            for project in snapshot.projects.values()
            for diagnostic in project.inspection.diagnostics
        )
        else None
    )
    static = check_studio(
        studio,
        view_name=view_name,
        _published_sites=sites,
    )
    try:
        build_failures, built = _presentation_build_failures(
            studio,
            selected,
            expected_generations,
            prepared=snapshot.projects if snapshot is not None else None,
        )
    except (KeyError, OSError, MarimoStudioError) as error:
        raise_process_cleanup(error)
        if static.ok:
            static = static.extend(
                (
                    _page_unavailable(
                        studio,
                        f"Studio presentations could not be captured: {error}",
                    ),
                )
            )
    else:
        static = static.extend(
            tuple(
                CheckResult(
                    f"view-build:{name}",
                    "pass",
                    f"Built and published view {name!r} as development revision "
                    f"{revision}, since its sources changed after its last build",
                )
                for name, revision in built.items()
            )
        )
        static = static.extend(
            tuple(
                _page_unavailable(
                    studio,
                    f"View {name!r} failed to build, so only its last successful "
                    f"publication is available: {error}",
                )
                for name, error in build_failures.items()
            )
        )
    after, after_error = _try_source_revisions(studio, selected)
    source_error = before_error or after_error
    source_stable = source_error is None and before is not None and before == after
    if source_error is not None:
        static = static.extend(
            (
                source_revision_check(
                    studio,
                    f"Studio sources could not be captured: {source_error}",
                    code="validation-source-unavailable",
                ),
            )
        )
    elif not source_stable:
        static = static.extend(
            (
                source_revision_check(
                    studio,
                    "Studio sources changed during static validation.",
                    code="validation-source-changed",
                ),
            )
        )
    source_revisions = after or before or {view: "unavailable" for view in selected}
    return ValidationPreparation(
        views=selected,
        view_name=view_name,
        source_revisions=source_revisions,
        static=static,
        sites=sites,
    )


async def prepare_validation(
    studio: StudioWorkspace,
    *,
    view_name: str | None,
    expected_generations: Mapping[str, str] | None = None,
) -> ValidationPreparation:
    """Capture source identity and run the canonical static stage."""
    return await run_provider_operation(
        partial(
            _prepare_validation,
            studio,
            view_name,
            expected_generations=expected_generations,
        )
    )


async def _runtime_checks(
    studio: StudioWorkspace,
    preparation: ValidationPreparation,
    *,
    run_notebook: LiveNotebookRunner,
    timeout: float,
) -> tuple[CheckResult, ...]:
    """Check the projections against one notebook run, then confirm that the
    sources still have the revisions the static stage accepted."""
    checks = await run_runtime_checks(
        studio,
        inspect_notebook=inspect_notebook,
        view_name=preparation.view_name,
        run_notebook=run_notebook,
        timeout=timeout,
        published_sites=preparation.sites,
    )
    current, error = await run_provider_operation(
        partial(_try_source_revisions, studio, preparation.views)
    )
    if error is not None:
        return (
            *checks,
            source_revision_check(
                studio,
                f"Studio sources could not be captured after the notebook run: {error}",
                code="validation-source-unavailable",
            ),
        )
    if current != preparation.source_revisions:
        return (
            *checks,
            source_revision_check(
                studio,
                "Studio sources changed while the notebook ran.",
                code="validation-source-changed",
            ),
        )
    return checks


async def validate_studio(
    studio: StudioWorkspace,
    *,
    view_name: str | None = None,
    expected_generations: Mapping[str, str] | None = None,
    run_notebook: LiveNotebookRunner | None = None,
    runtime_timeout: float = RUNTIME_TIMEOUT,
) -> ValidationReport:
    """Run revision-coherent static validation. Given `run_notebook`,
    validate at the runtime level: once the static stage passes, check the
    projections against a notebook run within `runtime_timeout` seconds."""
    preparation = await prepare_validation(
        studio,
        view_name=view_name,
        expected_generations=expected_generations,
    )
    if run_notebook is None:
        return ValidationReport.from_checks(preparation.static)
    runtime = (
        await _runtime_checks(
            studio,
            preparation,
            run_notebook=run_notebook,
            timeout=runtime_timeout,
        )
        if preparation.static.ok
        else ()
    )
    return ValidationReport.from_checks(
        preparation.static, level="runtime", runtime=runtime
    )
