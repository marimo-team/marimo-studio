from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path

import pytest

import marimo_studio._views.validation.service as validation_service
from marimo_studio._views.create import prepare_view
from marimo_studio._views.validation.records import (
    CheckReport,
    CheckResult,
    ValidationReport,
)
from marimo_studio._views.validation.service import validate_studio
from marimo_studio._workspace.config import load_studio
from marimo_studio._workspace.models import StudioWorkspace


def _check_report(
    studio: StudioWorkspace,
    *checks: CheckResult,
) -> CheckReport:
    return CheckReport(studio.path, studio.notebook, None, checks)


def _passing_checks(
    monkeypatch: pytest.MonkeyPatch,
    during: Callable[[StudioWorkspace], None] = lambda _studio: None,
) -> None:
    def check(
        studio: StudioWorkspace, *_args: object, **_kwargs: object
    ) -> CheckReport:
        during(studio)
        return _check_report(studio, CheckResult("static", "pass", "ready"))

    monkeypatch.setattr(validation_service, "check_studio", check)


def test_validation_issues_preserve_projection_repair_context(
    notebook_path: Path,
) -> None:
    source: dict[str, object] = {
        "path": "views/dashboard.tsx",
        "line": 7,
        "column": 3,
    }
    check = CheckResult(
        "projection-summary",
        "fail",
        "Projected summary is unavailable",
        code="missing-variable",
        details={
            "views": ["dashboard"],
            "target": "summary.total",
            "source": source,
            "hint": "Restore the projected summary value.",
        },
    )

    (action,) = ValidationReport.from_checks(
        CheckReport(notebook_path, notebook_path, None, (check,))
    ).issues

    assert action.code == "missing-variable"
    assert action.view == "dashboard"
    assert action.target == "summary.total"
    assert action.source == source
    assert action.advice == "Restore the projected summary value."


def test_static_failures_become_repair_issues(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepare_view(notebook_path)
    studio = load_studio(notebook_path)
    monkeypatch.setattr(
        validation_service,
        "check_studio",
        lambda studio, *_args, **_kwargs: _check_report(
            studio,
            CheckResult(
                "view:dashboard:value:missing",
                "fail",
                "missing is unavailable",
                code="missing-variable",
                details={
                    "view": "dashboard",
                    "target": "missing",
                    "hint": "Restore missing in the notebook.",
                },
            ),
        ),
    )

    report = asyncio.run(validate_studio(studio))

    assert report.ok is False
    assert [issue.to_dict() for issue in report.issues] == [
        {
            "stage": "static",
            "severity": "error",
            "code": "missing-variable",
            "message": "missing is unavailable",
            "advice": "Restore missing in the notebook.",
            "view": "dashboard",
            "target": "missing",
        }
    ]


def test_validation_rejects_evidence_collected_across_source_revisions(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepare_view(notebook_path)

    def edit(studio: StudioWorkspace) -> None:
        template = studio.views["dashboard"].root / "index.html"
        template.write_text(
            template.read_text(encoding="utf-8") + "\n<!-- newer -->\n",
            encoding="utf-8",
        )

    _passing_checks(monkeypatch, edit)

    report = asyncio.run(validate_studio(load_studio(notebook_path)))

    assert not report.ok
    assert "validation-source-changed" in {action.code for action in report.issues}


def test_focused_validation_ignores_an_unrelated_view_edit(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepare_view(notebook_path)
    prepare_view(notebook_path, "executive")

    def edit(studio: StudioWorkspace) -> None:
        template = studio.views["executive"].root / "index.html"
        template.write_text(
            template.read_text(encoding="utf-8") + "\n<!-- edited -->\n",
            encoding="utf-8",
        )

    _passing_checks(monkeypatch, edit)

    report = asyncio.run(
        validate_studio(load_studio(notebook_path), view_name="dashboard")
    )

    assert report.ok
    assert report.issues == ()


def test_selected_view_deletion_becomes_a_source_changed_action(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepare_view(notebook_path)
    _passing_checks(
        monkeypatch,
        lambda studio: (studio.views["dashboard"].root / "index.html").unlink(),
    )

    report = asyncio.run(
        validate_studio(load_studio(notebook_path), view_name="dashboard")
    )

    assert not report.ok
    assert "validation-source-changed" in {issue.code for issue in report.issues}


def test_missing_view_source_becomes_a_static_repair_action(
    notebook_path: Path,
) -> None:
    prepare_view(notebook_path)
    studio = load_studio(notebook_path)
    (studio.views["dashboard"].root / "index.html").unlink()

    report = asyncio.run(validate_studio(studio, view_name="dashboard"))

    assert not report.ok
    assert "entry-document-invalid" in {action.code for action in report.issues}
