"""What the root help and `view list` say."""

from __future__ import annotations

import json
from importlib.metadata import version
from pathlib import Path

import click
import pytest
from click import unstyle
from click.testing import CliRunner

from marimo_studio._cli.main import cli
from marimo_studio._views.create import prepare_view
from marimo_studio._views.default_view import set_default_view
from marimo_studio._workspace.config import load_studio_definition


def test_view_list_marks_the_view_readers_see_first(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(notebook_path.parent)
    runner = CliRunner()

    empty = runner.invoke(cli, ["view", "list", "analysis.py"])
    prepare_view(notebook_path, "dashboard")
    prepare_view(notebook_path, "report")
    set_default_view(load_studio_definition(notebook_path), "report")
    listed = runner.invoke(cli, ["view", "list", "analysis.py"])

    assert unstyle(empty.output) == (
        "analysis.py has no views. Add one with "
        "`marimo-studio view create analysis.py dashboard`.\n"
    )
    assert unstyle(listed.output).splitlines() == [
        "dashboard  marimo-studio/vanilla",
        "report     marimo-studio/vanilla  default",
    ]


def test_view_list_json_names_what_the_first_view_needs(notebook_path: Path) -> None:
    result = CliRunner().invoke(cli, ["view", "list", str(notebook_path), "--json"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["launch_requirements"] == [
        f"marimo-studio=={version('marimo-studio')}"
    ]


def _shown(
    group: click.Group, prefix: tuple[str, ...] = ()
) -> list[tuple[tuple[str, ...], click.Command]]:
    found: list[tuple[tuple[str, ...], click.Command]] = []
    for name, command in group.commands.items():
        path = (*prefix, name)
        found.append((path, command))
        if isinstance(command, click.Group):
            found.extend(_shown(command, path))
    return found


COMMANDS = _shown(cli)


@pytest.mark.parametrize(
    ("path", "command"), COMMANDS, ids=[" ".join(path) for path, _ in COMMANDS]
)
def test_help_fits_a_terminal_and_describes_each_option(
    path: tuple[str, ...], command: click.Command
) -> None:
    result = CliRunner().invoke(
        cli, [*path, "--help"], prog_name="marimo-studio", terminal_width=80
    )

    assert result.exit_code == 0, result.output
    lines = unstyle(result.output).splitlines()
    assert all(len(line) <= 80 for line in lines), result.output
    assert command.help
    for parameter in command.params:
        if isinstance(parameter, click.Option) and not parameter.hidden:
            assert parameter.help, parameter.name


def test_help_lists_what_an_author_runs() -> None:
    def listed(*path: str) -> set[str]:
        output = unstyle(CliRunner().invoke(cli, [*path, "--help"]).output)
        _, commands = output.split("Commands:\n")
        return {line.split()[0] for line in commands.splitlines() if line.strip()}

    assert listed() == {"check", "demo", "export", "open", "results", "serve", "view"}
    assert listed("view") == {
        "build",
        "create",
        "default",
        "hold",
        "inspect",
        "list",
        "read",
        "release",
        "remove",
        "rename",
        "starters",
        "write",
    }
