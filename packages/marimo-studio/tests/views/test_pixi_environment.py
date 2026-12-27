"""Protect the pixi command that installs a notebook's script environment."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from marimo_studio._workspace.pixi_environment import PixiScriptEnvironments
from marimo_studio.errors import DependencyError


def test_install_runs_pixi_for_the_resolved_notebook_outside_other_environments(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: f"/opt/bin/{name}")
    monkeypatch.setenv("CONDA_PREFIX", "/outer/conda")
    monkeypatch.setenv("VIRTUAL_ENV", "/outer/venv")
    monkeypatch.chdir(tmp_path)

    install = PixiScriptEnvironments().install(Path("analysis.py"))

    assert install.command == (
        "/opt/bin/pixi",
        "install",
        "--script",
        str((tmp_path / "analysis.py").resolve()),
    )
    assert "CONDA_PREFIX" not in install.environment
    assert "VIRTUAL_ENV" not in install.environment
    assert install.environment["PATH"] == os.environ["PATH"]


def test_install_without_pixi_names_the_installation_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shutil, "which", lambda _name: None)

    with pytest.raises(DependencyError, match=r"pixi\.prefix\.dev"):
        PixiScriptEnvironments().install(Path("analysis.py"))


@pytest.mark.skipif(os.name == "nt", reason="conda prefixes use bin on POSIX")
def test_the_install_report_names_the_environment_executables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: f"/opt/bin/{name}")
    install = PixiScriptEnvironments().install(Path("analysis.py"))
    report = (
        "\x1b[32m✔\x1b[0m The script environment has been installed at "
        "'/cache/envs/analysis-1a2b'.\n"
    )

    assert install.executable_directories(report) == ("/cache/envs/analysis-1a2b/bin",)


def test_a_report_without_the_environment_location_is_a_dependency_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: f"/opt/bin/{name}")
    install = PixiScriptEnvironments().install(Path("analysis.py"))

    with pytest.raises(DependencyError, match="without reporting its location"):
        install.executable_directories("Solved.\n")
