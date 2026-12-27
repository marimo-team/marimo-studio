from __future__ import annotations

import json
import os
import shlex
import subprocess
from importlib.metadata import version
from pathlib import Path

import pytest
from click import unstyle
from click.testing import CliRunner

from marimo_studio._cli.main import cli
from marimo_studio._views.create import prepare_view


def test_status_reports_the_exact_requirement_for_first_view_creation(
    notebook_path: Path,
) -> None:
    runner = CliRunner()
    human = runner.invoke(cli, ["status", "--target", str(notebook_path)])
    machine = runner.invoke(
        cli,
        ["status", "--target", str(notebook_path), "--json"],
    )
    requirement = f"marimo-studio=={version('marimo-studio')}"
    arguments = [
        "uvx",
        "--from",
        requirement,
        "marimo-studio",
        "view",
        "create",
        "dashboard",
        "--target",
        str(notebook_path),
    ]
    expected = (
        subprocess.list2cmdline(arguments) if os.name == "nt" else shlex.join(arguments)
    )

    assert human.exit_code == 0, human.output
    assert expected in unstyle(human.stderr)
    assert machine.exit_code == 0, machine.output
    assert json.loads(machine.stdout)["launch_requirements"] == [requirement]


def test_status_human_output_includes_configuration_and_hosts(
    notebook_path: Path,
) -> None:
    prepare_view(notebook_path)

    result = CliRunner().invoke(cli, ["status", "--target", str(notebook_path)])

    output = unstyle(result.output)
    assert result.exit_code == 0, result.output
    assert f"config notebook {notebook_path}" in output
    assert f"views {notebook_path.parent / 'studio' / 'analysis'}" in output
    state = notebook_path.parent / "__marimo__" / "studio" / "analysis"
    assert f"build state {state}" in output
    assert [line.strip() for line in output.splitlines() if "host" in line] == [
        "host server"
    ]


def test_status_names_the_default_of_several_hosts(notebook_path: Path) -> None:
    prepare_view(notebook_path)
    source = notebook_path.read_text(encoding="utf-8")
    notebook_path.write_text(
        source.replace(
            "# [tool.marimo-studio]\n",
            "# [tool.marimo-studio]\n"
            '# host = "browser"\n# hosts = ["server", "browser"]\n',
        ),
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["status", "--target", str(notebook_path)])

    assert result.exit_code == 0, result.output
    assert "hosts server, browser (default)" in unstyle(result.output)


def test_root_help_fits_an_80_column_terminal() -> None:
    result = CliRunner().invoke(
        cli,
        ["--help"],
        prog_name="marimo-studio",
        terminal_width=80,
    )

    output = unstyle(result.output)
    assert result.exit_code == 0, result.output
    assert all(len(line) <= 80 for line in output.splitlines()), output
    assert "doctor    Check frontend integrations and starting points.\n" in output


def test_view_help_lists_authoring_commands() -> None:
    result = CliRunner().invoke(cli, ["view", "--help"])

    assert result.exit_code == 0, result.output
    _, commands = unstyle(result.output).split("Commands:\n")
    listed = {line.split()[0] for line in commands.splitlines() if line.strip()}
    assert listed == {
        "build",
        "create",
        "default",
        "export",
        "inspect",
        "remove",
        "rename",
    }


@pytest.mark.parametrize(
    "arguments",
    (
        ["status", "--help"],
        ["view", "create", "--help"],
        ["view", "inspect", "--help"],
        ["view", "read", "--help"],
        ["view", "write", "--help"],
        ["view", "build", "--help"],
        ["validate", "--help"],
    ),
)
def test_provider_command_help_explains_saved_environment_bootstrap(
    arguments: list[str],
) -> None:
    result = CliRunner().invoke(cli, arguments, prog_name="marimo-studio")

    assert result.exit_code == 0, result.output
    output = unstyle(result.output)
    assert "target's saved views and Python metadata" in output
    assert "filesystem, environment, and network authority" in output
