from __future__ import annotations

import json
import sys
from collections.abc import Collection, Sequence
from pathlib import Path

import pytest
from click import unstyle
from click.testing import CliRunner, Result

from marimo_studio._cli.main import cli, main
from marimo_studio._notebook.inspection import inspect_notebook
from marimo_studio._notebook.records import (
    CellRun,
    NotebookRun,
    RuntimeVariable,
    ValueRequest,
)


class Runner:
    """A `LiveNotebookRunner` whose host holds the saved notebook's first
    cell, which bound `x`, and a second cell with other source. It records
    the marimo command and `marimo edit` arguments it was made for. With
    `touch`, it saves the notebook again while it runs."""

    def __init__(self, *, touch: bool = False) -> None:
        self.touch = touch
        self.commands: list[tuple[str, ...]] = []
        self.arguments: list[tuple[str, ...]] = []
        self.targets: list[tuple[str, str] | None] = []

    def create(
        self,
        command: Sequence[str],
        *,
        arguments: Sequence[str] = (),
        target: tuple[str, str] | None = None,
    ) -> Runner:
        self.commands.append(tuple(command))
        self.arguments.append(tuple(arguments))
        self.targets.append(target)
        return self

    async def __call__(
        self,
        path: Path,
        *,
        values: Collection[ValueRequest] = (),
        timeout: float = 60.0,
    ) -> NotebookRun:
        first = inspect_notebook(path).cells[0]
        if self.touch:
            path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        variable = RuntimeVariable("x", "int", "2")
        return NotebookRun(
            {first.ref: CellRun("completed", "succeeded", (), None, (variable,))}, {}
        )


def _inspect(
    notebook_path: Path,
    runner: Runner,
    monkeypatch: pytest.MonkeyPatch,
    *options: str,
) -> Result:
    monkeypatch.setattr(
        "marimo_studio._cli.commands.notebook.create_notebook_runner", runner.create
    )
    return CliRunner().invoke(
        cli, ["notebook", "inspect", "--target", str(notebook_path), *options]
    )


def test_runtime_inspection_adds_each_cell_s_latest_execution(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = Runner()

    result = _inspect(
        notebook_path,
        runner,
        monkeypatch,
        "--runtime",
        "--marimo",
        "uv run marimo",
        "--json",
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    first, second = payload["cells"]
    assert first["runtime"] == {
        "status": "completed",
        "outcome": "succeeded",
        "output": None,
        "errors": [],
        "variables": [{"name": "x", "type": "int", "preview": "2"}],
    }
    assert second["runtime"] is None
    assert "runtime" not in payload
    assert runner.commands == [("uv", "run", "marimo")]


def test_runtime_inspection_passes_the_arguments_after_dashes_to_marimo_edit(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = Runner()

    result = _inspect(
        notebook_path, runner, monkeypatch, "--runtime", "--", "--sandbox"
    )

    assert result.exit_code == 0, result.output
    assert runner.arguments == [("--sandbox",)]


def test_static_inspection_runs_no_notebook(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = Runner()

    result = _inspect(notebook_path, runner, monkeypatch, "--json")

    assert result.exit_code == 0, result.output
    assert all("runtime" not in cell for cell in json.loads(result.stdout)["cells"])
    assert runner.commands == []


def test_runtime_inspection_prints_each_cell_s_execution_and_variables(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _inspect(notebook_path, Runner(), monkeypatch, "--runtime")

    output = unstyle(result.stdout)
    assert result.exit_code == 0, result.output
    assert "runtime: succeeded\n" in output
    assert "x: int = 2" in output
    assert "runtime: the running notebook holds no cell with this source" in output


def test_runtime_inspection_attaches_the_notebook_attach_names(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = Runner()

    result = _inspect(
        notebook_path, runner, monkeypatch, "--runtime", "--attach", "host-a", "nb-1"
    )

    assert result.exit_code == 0, result.output
    assert runner.targets == [("host-a", "nb-1")]


def test_a_notebook_saved_during_the_run_fails_the_inspection(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    runner = Runner(touch=True)
    monkeypatch.setattr(
        "marimo_studio._cli.commands.notebook.create_notebook_runner", runner.create
    )
    arguments = ["notebook", "inspect", "--target", str(notebook_path), "--runtime"]
    monkeypatch.setattr(sys, "argv", ["marimo-studio", *arguments, "--json"])

    with pytest.raises(SystemExit) as raised:
        main()

    output = capsys.readouterr()
    event = json.loads(output.err)
    assert (raised.value.code, output.out) == (3, "")
    assert event["code"] == "configuration-error"
    assert "Notebook changed during inspection" in event["message"]
