"""How a command names its notebook, and passes arguments on to it."""

from __future__ import annotations

from pathlib import Path

import click
import pytest
from click.testing import CliRunner

from marimo_studio._cli.options import MarimoCommand, names


def _read(
    *arguments: str, required: tuple[str, ...] = (), optional: str | None = None
) -> dict[str, object] | str:
    """The names and arguments a command reads, or how it refuses them."""
    seen: dict[str, object] = {}

    @click.command(cls=MarimoCommand)
    @names(*required, optional=optional)
    def command(**values: object) -> None:
        seen.update(values)

    result = CliRunner().invoke(command, arguments)
    return seen if result.exit_code == 0 else result.output.splitlines()[-1]


@pytest.fixture(autouse=True)
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "course").mkdir()
    (tmp_path / "course" / "studio.toml").touch()
    (tmp_path / "report").mkdir()
    return tmp_path


NOTEBOOK = Path("analysis.py")


@pytest.mark.parametrize(
    ("arguments", "notebook", "view"),
    [
        ((), None, None),
        (("analysis.py",), NOTEBOOK, None),
        (("analysis.py", "report"), NOTEBOOK, "report"),
        # A view may have the name of a folder that holds no studio.toml.
        (("report",), None, "report"),
        (("course",), Path("course"), None),
        (("course", "compare"), Path("course"), "compare"),
        ((".",), Path("."), None),
        (("work/analysis.py",), Path("work/analysis.py"), None),
    ],
)
def test_a_notebook_comes_before_the_view_and_may_be_left_out(
    arguments: tuple[str, ...], notebook: Path | None, view: str | None
) -> None:
    assert _read(*arguments, optional="VIEW") == {
        "notebook": notebook,
        "view": view,
        "args": (),
    }


@pytest.mark.parametrize(
    ("arguments", "notebook"),
    [
        (("dashboard", "index.html"), None),
        (("analysis.py", "dashboard", "index.html"), NOTEBOOK),
        # Three names leave no doubt which one is the notebook.
        (("analysis", "dashboard", "index.html"), Path("analysis")),
    ],
)
def test_the_names_after_the_notebook_keep_their_order(
    arguments: tuple[str, ...], notebook: Path | None
) -> None:
    assert _read(*arguments, required=("VIEW", "PATH")) == {
        "notebook": notebook,
        "view": "dashboard",
        "path": "index.html",
        "args": (),
    }


@pytest.mark.parametrize(
    ("arguments", "refusal"),
    [
        ((), "Error: Missing argument 'VIEW'."),
        (("analysis.py",), "Error: Missing argument 'VIEW'."),
        (("analysis.py", ""), "Error: VIEW must not be empty."),
        (
            ("analysis.py", "report", "extra"),
            "Error: Got unexpected extra argument (extra)",
        ),
    ],
)
def test_a_command_names_what_is_missing(
    arguments: tuple[str, ...], refusal: str
) -> None:
    assert _read(*arguments, required=("VIEW",)) == refusal


def test_the_arguments_after_dashes_reach_the_notebook_alone() -> None:
    assert _read("analysis.py", "--", "report", "--", "-x", optional="VIEW") == {
        "notebook": NOTEBOOK,
        "view": None,
        "args": ("report", "--", "-x"),
    }
