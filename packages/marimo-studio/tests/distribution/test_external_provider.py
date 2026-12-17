"""Check a separately packaged provider against the installed Studio SDK."""

from __future__ import annotations

import subprocess
import sys
from importlib.metadata import distribution
from pathlib import Path, PurePosixPath

import marimo_studio
from marimo_studio.view_providers.testing import check_provider

_DISTRIBUTION = "marimo-studio-e2e-provider"
_NOTEBOOK = """import marimo

app = marimo.App()


@app.cell
def _():
    metric = 42
    title = "ready"
    title
    return metric, title


if __name__ == "__main__":
    app.run()
"""


def test_external_report_builds_its_page(tmp_path: Path) -> None:
    notebook = tmp_path / "external.py"
    notebook.write_text(_NOTEBOOK, encoding="utf-8")
    [report] = check_provider(f"{_DISTRIBUTION}/report", notebook=notebook)
    page = report.published[PurePosixPath("index.html")].decode()
    assert 'data-external-build="ready"' in page


def test_external_web_publishes_its_scripts() -> None:
    [web] = check_provider(f"{_DISTRIBUTION}/web")
    assert web.published.get(PurePosixPath("src/scripts/app.js"))


def test_external_provider_type_checks_against_the_installed_sdk() -> None:
    installed = distribution(_DISTRIBUTION)
    root = Path(str(installed.locate_file(""))).resolve()
    sources = sorted(
        str(Path(str(installed.locate_file(item))).resolve())
        for item in installed.files or ()
        if item.parts[:1] == ("fixture_provider",) and item.suffix == ".py"
    )
    assert sources
    completed = subprocess.run(
        [
            "ty",
            "check",
            "--python",
            sys.executable,
            "--extra-search-path",
            str(Path(marimo_studio.__file__).resolve().parents[1]),
            "--extra-search-path",
            str(root),
            *sources,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
