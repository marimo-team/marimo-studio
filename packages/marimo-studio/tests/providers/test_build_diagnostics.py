"""A failed provider command reaches the CLI as one readable diagnostic."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import cast

from marimo_studio._artifacts.publication import project_build_error
from marimo_studio._providers.builtin._deno.project import failure
from marimo_studio.view_providers import ProjectDiagnostic, ViewProject


def test_a_failed_command_reports_the_error_without_download_progress() -> None:
    output = (
        "Download https://registry.npmjs.org/react\n"
        "Download https://registry.npmjs.org/react-dom\n"
        "error: SyntaxError: Unterminated regexp literal\n"
        "    at src/App.tsx:43:48\n"
    )

    diagnostic = failure("React provider", "react-check-failed", "type-check", output)

    assert "Download" not in diagnostic.message
    assert "Unterminated regexp literal" in diagnostic.message
    assert "src/App.tsx:43:48" in diagnostic.message


def test_a_build_error_names_the_provider_diagnostic_code(tmp_path: Path) -> None:
    project = cast(
        ViewProject, SimpleNamespace(root=tmp_path, manifest=tmp_path / "view.toml")
    )
    error = project_build_error(
        project,
        (
            ProjectDiagnostic(
                "react-check-failed", "error", "Unterminated regexp literal", "Fix it."
            ),
        ),
    )

    assert error.code == "view-project-error"
    assert error.diagnostic_details()["diagnostic"] == "react-check-failed"
