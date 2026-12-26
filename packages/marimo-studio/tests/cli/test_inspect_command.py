from __future__ import annotations

import json
import sys
from collections.abc import Collection, Mapping
from pathlib import Path

import pytest
from click import unstyle
from click.testing import CliRunner, Result

from marimo_studio._cli.main import cli, main
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._notebook.inspection import inspect_notebook
from marimo_studio._notebook.records import (
    CellRun,
    NotebookRun,
    RuntimeVariable,
    ValueRequest,
)
from marimo_studio._upstream.port import Launch


class Runner:
    """A `LiveNotebookRunner` whose host holds the saved notebook's first
    cell, which bound `x`, and a second cell with other source. It records
    the marimo command and `marimo edit` arguments it was made for. With
    `touch`, it saves the notebook again while it runs."""

    def __init__(self, *, touch: bool = False) -> None:
        self.touch = touch
        self.commands: list[tuple[str, ...]] = []
        self.arguments: list[tuple[str, ...]] = []
        self.references: list[Mapping[str | None, NotebookRef]] = []

    def create(
        self,
        launch: Launch,
        _workspace: Path,
        *,
        attach: Mapping[str | None, NotebookRef],
    ) -> Runner:
        self.commands.append(tuple(launch.command))
        self.arguments.append(tuple(launch.arguments))
        self.references.append(attach)
        return self

    async def __call__(
        self,
        path: Path,
        *,
        source: str | None = None,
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


def test_inspection_returns_only_cells_that_may_display_output(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _inspect(
        notebook_path, Runner(), monkeypatch, "--may-display-output", "--json"
    )

    assert result.exit_code == 0, result.output
    (cell,) = json.loads(result.stdout)["cells"]
    assert cell["index"] == 1
    assert cell["may_display_output"] is True


def test_runtime_inspection_prints_each_cell_s_execution_and_variables(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _inspect(notebook_path, Runner(), monkeypatch, "--runtime")

    output = unstyle(result.stdout)
    assert result.exit_code == 0, result.output
    assert "runtime: succeeded\n" in output
    assert "x: int = 2" in output
    assert "runtime: the running notebook holds no cell with this source" in output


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


@pytest.mark.parametrize("flags", [["--runtime"], []], ids=["runtime", "static"])
def test_attach_names_the_running_notebook_a_runtime_check_reads(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch, flags: list[str]
) -> None:
    runner = Runner()

    result = _inspect(notebook_path, runner, monkeypatch, *flags, "--attach", "nb-1")

    if flags:
        assert runner.references == [{None: NotebookRef("nb-1")}]
    else:
        assert result.exit_code == 2
        assert "--attach needs --runtime" in result.output
