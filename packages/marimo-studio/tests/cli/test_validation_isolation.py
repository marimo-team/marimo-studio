from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

import marimo_studio._views.validation.service as validation_service
import marimo_studio.authoring as studio_authoring
from marimo_studio._cli.main import cli
from marimo_studio._providers.host.registry import provider_registry
from marimo_studio._workspace.config import load_studio
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio.view_providers import BuildRequest


def test_static_validation_rejects_notebook_changes_during_build(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = studio_authoring.open_workspace(notebook_path)
    asyncio.run(workspace.create_view("dashboard"))
    provider = provider_registry().get(
        load_studio(notebook_path).view("dashboard").provider
    )
    build = provider.build

    def change_notebook(request: BuildRequest):
        result = build(request)
        notebook_path.write_text(
            notebook_path.read_text(encoding="utf-8") + "\n# Updated analysis\n",
            encoding="utf-8",
        )
        return result

    monkeypatch.setattr(provider, "build", change_notebook)

    report = asyncio.run(workspace.validate(view="dashboard"))

    assert not report.ok
    assert any(issue.code == "validation-source-changed" for issue in report.issues)


def test_static_validation_rejects_changed_provider_mounts(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = studio_authoring.open_workspace(notebook_path)
    asyncio.run(workspace.create_view("dashboard"))
    project = load_studio(notebook_path).view("dashboard")
    provider = provider_registry().get(project.provider)
    build = provider.build
    inspect = provider.inspect
    changed = False

    def inspect_sites(request: Any):
        inspection = inspect(request)
        return (
            replace(
                inspection,
                sites=tuple(replace(site, targets="*") for site in inspection.sites),
            )
            if changed
            else inspection
        )

    def change_mounts(request: BuildRequest):
        nonlocal changed
        result = build(request)
        changed = True
        return result

    monkeypatch.setattr(provider, "inspect", inspect_sites)
    monkeypatch.setattr(provider, "build", change_mounts)

    report = asyncio.run(workspace.validate(view="dashboard"))

    assert not report.ok
    assert any(issue.code == "validation-source-changed" for issue in report.issues)


def _validation_entry_reports(
    workspace: studio_authoring.Workspace,
    *,
    restore: Callable[[], None] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    notebook = workspace.notebook
    python_report = asyncio.run(workspace.validate(view="dashboard")).to_dict()
    if restore is not None:
        restore()
    cli_result = CliRunner().invoke(
        cli,
        ["validate", "dashboard", "--target", str(notebook), "--json"],
    )
    assert cli_result.exit_code == 1, cli_result.output
    cli_report = json.loads(cli_result.stdout)
    if restore is not None:
        restore()

    return python_report, cli_report


def test_invalid_static_source_matches_python_and_cli_validation(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = studio_authoring.open_workspace(notebook_path)
    asyncio.run(workspace.create_view("dashboard"))
    source = load_studio(notebook_path).view("dashboard").root / "index.html"
    original = source.read_text(encoding="utf-8")
    native_check = validation_service.check_studio

    def invalidate_after_static(
        studio: StudioWorkspace,
        *,
        view_name: str | None = None,
        _published_sites: Any = None,
    ):
        report = native_check(
            studio,
            view_name=view_name,
            _published_sites=_published_sites,
        )
        source.write_text(
            original.replace('id="app-shell"', 'id="broken-shell"'),
            encoding="utf-8",
        )
        return report

    def restore() -> None:
        source.write_text(original, encoding="utf-8")

    monkeypatch.setattr(validation_service, "check_studio", invalidate_after_static)
    python_report, cli_report = _validation_entry_reports(workspace, restore=restore)

    assert python_report == cli_report
    checks = (
        python_report["evidence"]["static"]["checks"],
        cli_report["evidence"]["static"]["checks"],
    )
    source_checks = [
        next(
            check for check in stage if check.get("code") == "validation-source-changed"
        )
        for stage in checks
    ]
    assert source_checks[0] == source_checks[1]
    source_issues = [
        next(
            issue
            for issue in report["issues"]
            if issue["code"] == "validation-source-changed"
        )
        for report in (python_report, cli_report)
    ]
    assert source_issues[0] == source_issues[1]


def test_static_validation_reports_a_failed_rebuild_beside_a_retained_publication(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from marimo_studio.view_providers import BuildResult, ProjectDiagnostic

    async def exercise() -> Any:
        view = await studio_authoring.open_workspace(notebook_path).create_view(
            "dashboard"
        )
        await view.build()
        document = await view.read("index.html")
        await view.write(
            "index.html",
            document.content + "\n<!-- edited -->\n",
            expected_revision=document.revision,
        )
        provider = provider_registry().get(
            load_studio(notebook_path).view("dashboard").provider
        )
        monkeypatch.setattr(
            provider,
            "build",
            lambda _request: BuildResult(
                None,
                (
                    ProjectDiagnostic(
                        "compile-failed",
                        "error",
                        "The compiler rejected the edited source.",
                        "Fix the source, then build again.",
                    ),
                ),
            ),
        )
        return await view.validate()

    report = asyncio.run(exercise())

    assert report.ok is False
    (issue,) = [
        item for item in report.issues if item.code == "validation-page-unavailable"
    ]
    assert "dashboard" in issue.message
    assert "The compiler rejected the edited source." in issue.message
