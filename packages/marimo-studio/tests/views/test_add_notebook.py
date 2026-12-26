"""Adding a notebook names it in the file that configures the workspace."""

from __future__ import annotations

from pathlib import Path

import pytest

from marimo_studio._views.add_notebook import add_notebook
from marimo_studio._views.create import create_view
from marimo_studio._workspace.config import load_studio
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio.errors import ConfigurationError, WorkspaceGenerationConflictError

NOTEBOOK = "import marimo\n\napp = marimo.App()\n"


@pytest.fixture(params=["script header", "pyproject.toml", "studio.toml"])
def studio(tmp_path: Path, request: pytest.FixtureRequest) -> StudioWorkspace:
    """A workspace with one view, configured in each of the places."""
    root = tmp_path / "project"
    root.mkdir()
    notebook = root / "analysis.py"
    notebook.write_text(NOTEBOOK)
    config = notebook
    if request.param == "pyproject.toml":
        config = root / "pyproject.toml"
        config.write_text(
            '[tool.marimo-studio]\nnotebook = "analysis.py"\ndefault = "dashboard"\n'
        )
    elif request.param == "studio.toml":
        config = root / "studio.toml"
        config.write_text(
            'title = "Course"\n# Kept.\nnotebook = "analysis.py"\n'
            'default = "dashboard"\n'
        )
    create_view(config, "dashboard")
    return load_studio(config)


def added(studio: StudioWorkspace, name: str, notebook: Path | None) -> StudioWorkspace:
    return add_notebook(
        studio.config_path,
        name,
        notebook,
        expected_catalog_generation=studio.catalog_generation,
    )


def test_a_notebook_in_the_folder_is_added_with_its_file(
    studio: StudioWorkspace,
) -> None:
    other = studio.root / "nested" / "simulation.py"
    other.parent.mkdir()
    other.write_text(NOTEBOOK)

    current = added(studio, "simulation", other)

    assert current.sources["simulation"].notebook == other
    assert current.sources[None] == studio.sources[None]
    # Each view asks for the notebook in its own view.toml.
    assert current.view("dashboard").sources == studio.view("dashboard").sources
    if studio.config_source == "studio":
        assert "# Kept." in current.config_path.read_text()


def test_a_notebook_elsewhere_is_added_by_name_alone(studio: StudioWorkspace) -> None:
    other = studio.root.parent / "other.py"
    other.write_text(NOTEBOOK)

    first = added(studio, "other", other)
    second = added(first, "remote", None)

    assert second.sources["other"].notebook is None
    assert second.sources["remote"].notebook is None
    assert str(other) not in second.config_path.read_text()


def test_a_name_is_added_once_to_the_workspace_the_author_saw(
    studio: StudioWorkspace,
) -> None:
    current = added(studio, "lab", None)
    before = current.config_path.read_text()

    with pytest.raises(ConfigurationError, match="has a notebook named 'lab'"):
        added(current, "lab", None)
    with pytest.raises(ConfigurationError, match="Lab"):
        added(current, "Lab", None)
    with pytest.raises(WorkspaceGenerationConflictError):
        added(studio, "extra", None)

    assert current.config_path.read_text() == before
