from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
from importlib.metadata import version
from pathlib import Path

import pytest
from click import unstyle
from click.testing import CliRunner

from marimo_studio._cli.main import cli
from marimo_studio._views.create import prepare_view
from marimo_studio.errors import ConfigurationError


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
    assert "host server" in output
    assert "hosts server" in output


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
        "hold",
        "inspect",
        "read",
        "release",
        "remove",
        "rename",
        "write",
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


def test_status_names_how_to_repair_a_missing_default_view(
    notebook_path: Path,
) -> None:
    root = prepare_view(notebook_path, "dash").root
    prepare_view(notebook_path, "other")
    shutil.rmtree(root)

    result = CliRunner().invoke(cli, ["status", "--target", str(notebook_path)])

    assert isinstance(result.exception, ConfigurationError)
    assert "Default view 'dash' does not exist" in str(result.exception)
    assert "marimo-studio view default VIEW" in result.exception.public_hint
