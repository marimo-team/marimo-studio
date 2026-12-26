# pyright: strict, reportPrivateImportUsage=true, reportPrivateLocalImportUsage=true

from pathlib import Path

from marimo_studio.authoring import (
    CheckReport,
    ExportResult,
    StaticExportProgress,
    ViewBuild,
    Workspace,
    open_workspace,
)
from marimo_studio.view_providers import BuildProfile


def show_progress(progress: StaticExportProgress) -> None:
    print(progress.view, progress.event.kind)


async def publish_view(
    notebook: Path, output: Path, *, runtime: bool = False
) -> ExportResult:
    workspace: Workspace = open_workspace(notebook)
    view = workspace.view("dashboard")
    report: CheckReport = await view.check(runtime=runtime)
    if not report.ok:
        raise ValueError([issue.message for issue in report.issues])

    profile: BuildProfile = "production"
    build: ViewBuild = await view.build(profile=profile)
    print(build.revision)
    return await view.export(output, progress=show_progress)


async def available_starters(notebook: Path) -> list[str]:
    return [
        starter.id
        for starter in await open_workspace(notebook).starters()
        if starter.availability.available
    ]
