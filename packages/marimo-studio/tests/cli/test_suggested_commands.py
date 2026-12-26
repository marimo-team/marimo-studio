"""The commands Studio's messages suggest work as printed."""

from __future__ import annotations

import re
import shlex
import shutil
from pathlib import Path

import pytest
from click.testing import CliRunner

from marimo_studio._cli.main import cli
from marimo_studio._views.create import prepare_view
from marimo_studio._workspace.config import load_studio
from marimo_studio.errors import MarimoStudioError

pytestmark = pytest.mark.usefixtures("elsewhere")


@pytest.fixture
def notebook(notebook_path: Path) -> Path:
    """A notebook whose path a shell has to quote."""
    folder = notebook_path.parent / "my analysis"
    folder.mkdir()
    return Path(shutil.move(notebook_path, folder))


@pytest.fixture
def elsewhere(tmp_path_factory: pytest.TempPathFactory, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path_factory.mktemp("elsewhere"))


def _suggested(text: str) -> list[str]:
    (command,) = re.findall(r"`(marimo-studio [^`]+)`", text)
    return shlex.split(command)[1:]


def _refused(*arguments: str) -> str:
    error = CliRunner().invoke(cli, arguments).exception
    assert isinstance(error, MarimoStudioError)
    return f"{error} {error.public_hint}"


def _runs(command: list[str]) -> None:
    result = CliRunner().invoke(cli, command)
    assert result.exit_code == 0, result.output


def _set(notebook: Path, old: str, new: str) -> None:
    source = notebook.read_text(encoding="utf-8")
    assert old in source
    notebook.write_text(source.replace(old, new), encoding="utf-8")


def test_a_notebook_without_views_is_given_one(notebook: Path) -> None:
    command = _suggested(_refused("check", str(notebook)))

    assert command == ["view", "create", str(notebook), "dashboard"]
    _runs(command)
    assert set(load_studio(notebook).views) == {"dashboard"}


@pytest.mark.parametrize("kept", [True, False], ids=["folder", "no-folder"])
def test_a_workspace_that_lost_its_only_view_is_given_it_back(
    notebook: Path, kept: bool
) -> None:
    root = prepare_view(notebook, "report").root
    shutil.rmtree(root if kept else root.parent)

    command = _suggested(_refused("check", str(notebook)))

    assert command == ["view", "create", str(notebook), "report"]
    _runs(command)
    assert set(load_studio(notebook).views) == {"report"}


def test_a_default_that_is_missing_is_replaced(notebook: Path) -> None:
    prepare_view(notebook, "report")
    _set(notebook, 'default = "report"', 'default = "summary"')

    command = _suggested(_refused("check", str(notebook)))

    _runs(command)
    assert load_studio(notebook).default_view == "report"


def test_a_listed_view_without_a_folder_is_created(notebook: Path) -> None:
    prepare_view(notebook)
    _set(
        notebook,
        '# default = "dashboard"\n',
        '# default = "dashboard"\n# views = ["dashboard", "later"]\n',
    )

    result = CliRunner().invoke(cli, ["check", str(notebook)])

    _runs(_suggested(result.output))
    assert set(load_studio(notebook).views) == {"dashboard", "later"}


def test_a_folder_below_is_named_as_a_person_types_it(
    notebook: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(notebook.parent)

    command = _suggested(_refused("check", notebook.name))

    assert command == ["view", "create", notebook.name, "dashboard"]
