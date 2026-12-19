from __future__ import annotations

import json
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path

import pytest
from click.testing import CliRunner, Result

from marimo_studio._cli.main import cli
from marimo_studio._notebook.inspection import inspect_notebook
from marimo_studio._notebook.records import (
    CellRun,
    NotebookRun,
    ValueAnswer,
    ValueFailure,
    ValueRequest,
)
from marimo_studio._views.create import prepare_view
from marimo_studio.errors import ProtocolError

from ..helpers import replace_app_shell
from .commands_test_support import (
    _run_cli,
)


@pytest.mark.native_process
def test_validate_emits_structured_diagnostics(
    notebook_path: Path,
    browser_assets: Path,
) -> None:
    prepare_view(notebook_path)

    result = _run_cli(
        browser_assets,
        "validate",
        "--target",
        str(notebook_path),
        "--json",
    )

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    events = [json.loads(line) for line in result.stderr.splitlines()]
    assert all(
        event["code"] == "heartbeat" and event["severity"] == "info" for event in events
    )
    assert all(
        check["status"] == "pass" for check in payload["evidence"]["static"]["checks"]
    )


class Runner:
    """A `LiveNotebookRunner` that reads every value as JSON, or fails the
    reads `failures` names, and records the marimo command and `marimo edit`
    arguments it was made for."""

    def __init__(self, failures: Mapping[str, ValueFailure] | None = None) -> None:
        self.failures = dict(failures or {})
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
        cells = {
            cell.ref: CellRun("completed", "succeeded", (), "text/html", ())
            for cell in inspect_notebook(path).cells
        }
        return NotebookRun(
            cells,
            {
                request: self.failures.get(
                    request.read.variable, ValueAnswer("application/json")
                )
                for request in values
            },
        )


def _project_doubled(notebook_path: Path) -> None:
    template = prepare_view(notebook_path).root / "index.html"
    template.write_text(
        replace_app_shell(
            template.read_text(encoding="utf-8"), '<span mo-value="doubled"></span>'
        ),
        encoding="utf-8",
    )


def _validate(
    notebook_path: Path,
    runner: Runner,
    monkeypatch: pytest.MonkeyPatch,
    *options: str,
) -> Result:
    monkeypatch.setattr(
        "marimo_studio._cli.commands.validate.create_notebook_runner", runner.create
    )
    return CliRunner().invoke(
        cli, ["validate", "--target", str(notebook_path), *options]
    )


def test_runtime_validation_reports_runtime_evidence_as_json(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project_doubled(notebook_path)
    runner = Runner()

    result = _validate(
        notebook_path,
        runner,
        monkeypatch,
        "--level",
        "runtime",
        "--marimo",
        "uv run marimo",
        "--json",
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert (payload["level"], payload["ok"], payload["issues"]) == ("runtime", True, [])
    assert payload["evidence"]["runtime"]["checks"] == [
        {
            "name": "runtime-value:doubled",
            "status": "pass",
            "message": "Value resolved as application/json",
        }
    ]
    assert runner.commands == [("uv", "run", "marimo")]


def test_runtime_validation_passes_the_arguments_after_dashes_to_marimo_edit(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project_doubled(notebook_path)
    runner = Runner()

    result = _validate(
        notebook_path, runner, monkeypatch, "--level", "runtime", "--", "--sandbox"
    )

    assert result.exit_code == 0, result.output
    assert runner.arguments == [("--sandbox",)]


def test_runtime_validation_attaches_the_notebook_attach_names(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project_doubled(notebook_path)
    runner = Runner()

    result = _validate(
        notebook_path,
        runner,
        monkeypatch,
        "--level",
        "runtime",
        "--attach",
        "host-a",
        "nb-1",
    )

    assert result.exit_code == 0, result.output
    assert runner.targets == [("host-a", "nb-1")]


def test_failed_runtime_validation_exits_1_with_a_runtime_issue(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project_doubled(notebook_path)
    runner = Runner(
        {"doubled": ValueFailure("missing", "The running notebook binds no 'doubled'")}
    )

    result = _validate(
        notebook_path, runner, monkeypatch, "--level", "runtime", "--json"
    )

    assert result.exit_code == 1
    (issue,) = json.loads(result.stdout)["issues"]
    assert (issue["stage"], issue["code"], issue["target"]) == (
        "runtime",
        "missing-variable",
        "doubled",
    )
    events = [json.loads(line) for line in result.stderr.splitlines()]
    error = next(event for event in events if event["severity"] == "error")
    assert error["details"] == issue


def test_runtime_validation_prints_its_level_and_runtime_checks(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project_doubled(notebook_path)

    result = _validate(notebook_path, Runner(), monkeypatch, "--level", "runtime")

    assert result.exit_code == 0, result.output
    assert "level runtime" in result.stdout
    assert "runtime-value:doubled: Value resolved as application/json" in result.stdout


def test_static_validation_runs_no_notebook(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project_doubled(notebook_path)
    runner = Runner()

    result = _validate(notebook_path, runner, monkeypatch, "--json")

    payload = json.loads(result.stdout)
    assert (payload["level"], "runtime" in payload["evidence"]) == ("static", False)
    assert runner.commands == []


def test_static_validation_accepts_a_marimo_command_missing_from_path(
    notebook_path: Path,
) -> None:
    _project_doubled(notebook_path)

    result = CliRunner().invoke(
        cli,
        ["validate", "--target", str(notebook_path), "--marimo", "no-such-marimo"],
    )

    assert result.exit_code == 0, result.output


def test_runtime_validation_reports_a_marimo_command_missing_from_path(
    notebook_path: Path,
) -> None:
    _project_doubled(notebook_path)

    result = CliRunner().invoke(
        cli,
        [
            "validate",
            "--target",
            str(notebook_path),
            "--level",
            "runtime",
            "--marimo",
            "no-such-marimo",
            "--json",
        ],
    )

    payload = json.loads(result.stdout)
    (issue,) = payload["issues"]
    assert result.exit_code == 1
    assert "'no-such-marimo' is not on PATH" in issue["message"]
    assert "--marimo" in issue["advice"]
    assert "projected" not in issue["advice"]


def test_runtime_validation_advises_on_the_host_a_run_could_not_reach(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project_doubled(notebook_path)

    class Unreachable(Runner):
        async def __call__(self, path: Path, **_options: object) -> NotebookRun:
            raise ProtocolError("The marimo host failed: 500 Internal error")

    result = _validate(
        notebook_path, Unreachable(), monkeypatch, "--level", "runtime", "--json"
    )

    (issue,) = json.loads(result.stdout)["issues"]
    assert (result.exit_code, issue["code"]) == (1, "protocol-error")
    assert "marimo host" in issue["advice"]
    assert "projected" not in issue["advice"]


def test_runtime_validation_refuses_a_timeout_above_the_limit(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project_doubled(notebook_path)

    result = _validate(
        notebook_path,
        Runner(),
        monkeypatch,
        "--level",
        "runtime",
        "--runtime-timeout",
        "301",
    )

    assert result.exit_code == 2
    assert "--runtime-timeout" in result.stderr


def test_validation_reports_the_build_it_published_for_a_stale_view(
    notebook_path: Path,
) -> None:
    _project_doubled(notebook_path)

    def builds() -> list[str]:
        result = CliRunner().invoke(
            cli, ["validate", "--target", str(notebook_path), "--json"]
        )
        assert result.exit_code == 0, result.output
        checks = json.loads(result.stdout)["evidence"]["static"]["checks"]
        return [
            check["name"] for check in checks if check["name"].startswith("view-build:")
        ]

    assert builds() == ["view-build:dashboard"]
    assert builds() == []
