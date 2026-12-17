# pyright: strict, reportPrivateImportUsage=true, reportPrivateLocalImportUsage=true

from pathlib import Path

from marimo_studio.authoring import (
    ExportResult,
    ProviderReport,
    StaticExportProgress,
    ValidationLevel,
    ValidationReport,
    ViewBuild,
    Workspace,
    doctor,
    open_workspace,
)
from marimo_studio.view_providers import BuildProfile


def show_progress(progress: StaticExportProgress) -> None:
    print(progress.view, progress.event.kind)


async def publish_view(
    notebook: Path, output: Path, *, level: ValidationLevel = "static"
) -> ExportResult:
    workspace: Workspace = open_workspace(notebook)
    view = workspace.view("dashboard")
    validation: ValidationReport = await view.validate(level=level)
    if not validation.ok:
        raise ValueError([issue.message for issue in validation.issues])

    profile: BuildProfile = "production"
    build: ViewBuild = await view.build(profile=profile)
    print(build.revision)
    return await view.export(output, progress=show_progress)


async def available_providers() -> list[str]:
    report: ProviderReport = await doctor()
    return [
        provider.provider_key
        for provider in report.providers
        if provider.loaded and provider.provider_key is not None
    ]
