from __future__ import annotations

import json
from collections.abc import Callable, Collection, Mapping
from pathlib import Path

import pytest
from click import unstyle
from click.testing import CliRunner, Result

from marimo_studio._cli.main import cli
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._notebook.inspection import inspect_notebook
from marimo_studio._notebook.records import (
    CellRun,
    NotebookRun,
    ValueAnswer,
    ValueFailure,
    ValueRequest,
)
from marimo_studio._upstream.port import Launch
from marimo_studio._views.create import prepare_view

from ..helpers import replace_app_shell
from .commands_test_support import (
    _run_cli,
)


@pytest.mark.native_process
def test_check_emits_structured_diagnostics(
    notebook_path: Path,
    browser_assets: Path,
) -> None:
    prepare_view(notebook_path)

    result = _run_cli(
        browser_assets,
        "check",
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
    reads `failures` names, and records how it was to start marimo. A marimo has
    the notebook of each source in `running` open."""

    def __init__(
        self,
        failures: Mapping[str, ValueFailure] | None = None,
        running: Collection[str | None] = (),
    ) -> None:
        self.failures = dict(failures or {})
        self.running = running
        self.launches: list[Launch] = []
        self.references: list[Mapping[str | None, NotebookRef]] = []

    def create(
        self,
        launch: Launch,
        _workspace: Path,
        *,
        attach: Mapping[str | None, NotebookRef],
        as_it_runs: Callable[[str | None], None],
    ) -> Runner:
        self.launches.append(launch)
        self.references.append(attach)
        for source in self.running:
            as_it_runs(source)
        return self

    async def __call__(
        self,
        path: Path,
        *,
        source: str | None = None,
        values: Collection[ValueRequest] = (),
        timeout: float = 60.0,
    ) -> NotebookRun:
        cells = {
            cell.ref: CellRun("completed", "succeeded", (), "text/html")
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


def _check(
    notebook_path: Path,
    runner: Runner,
    monkeypatch: pytest.MonkeyPatch,
    *options: str,
) -> Result:
    monkeypatch.setattr(
        "marimo_studio._cli.commands.check.create_notebook_runner", runner.create
    )
    return CliRunner().invoke(cli, ["check", str(notebook_path), *options])


def test_runtime_check_reports_runtime_evidence_as_json(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project_doubled(notebook_path)
    runner = Runner()

    result = _check(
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
    assert (payload["ok"], payload["issues"]) == (True, [])
    assert payload["evidence"]["runtime"]["checks"] == [
        {
            "name": "runtime-value:doubled",
            "status": "pass",
            "message": "Value resolved as application/json",
        }
    ]
    assert [launch.command for launch in runner.launches] == [("uv", "run", "marimo")]


def test_runtime_check_passes_the_arguments_after_dashes_to_the_notebook(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project_doubled(notebook_path)
    runner = Runner()

    result = _check(
        notebook_path,
        runner,
        monkeypatch,
        "--runtime",
        "--sandbox",
        "--",
        "--region",
        "north",
    )

    assert result.exit_code == 0, result.output
    (launch,) = runner.launches
    assert launch == Launch(("marimo",), ("--sandbox",), ("--region", "north"))


def test_runtime_check_says_which_options_an_open_notebook_ignores(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project_doubled(notebook_path)
    options = ("--runtime", "--sandbox", "--", "--region", "north")

    ignored = _check(notebook_path, Runner(running=[None]), monkeypatch, *options)
    used = _check(notebook_path, Runner(), monkeypatch, *options)
    none = _check(notebook_path, Runner(running=[None]), monkeypatch, "--runtime")

    assert ignored.exit_code == 0, ignored.output
    assert ignored.stderr.startswith(
        "Studio ignored --sandbox and the arguments after --, because this notebook "
        "is already open in marimo."
    )
    assert (used.stderr, none.stderr) == ("", "")


@pytest.mark.parametrize("options", [("--sandbox",), ("--", "--region", "north")])
def test_options_of_a_run_need_a_runtime_check(
    notebook_path: Path, options: tuple[str, ...]
) -> None:
    result = CliRunner().invoke(cli, ["check", str(notebook_path), *options])

    assert result.exit_code == 2
    assert "needs --runtime." in result.output


def test_failed_runtime_check_exits_1_with_a_runtime_issue(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project_doubled(notebook_path)
    runner = Runner(
        {"doubled": ValueFailure("missing", "The running notebook binds no 'doubled'")}
    )

    result = _check(notebook_path, runner, monkeypatch, "--runtime", "--json")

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


def test_only_strict_fails_on_a_warning(notebook_path: Path) -> None:
    prepare_view(notebook_path)
    source = notebook_path.read_text(encoding="utf-8")
    listed = source.replace(
        '# default = "dashboard"\n',
        '# default = "dashboard"\n# views = ["dashboard", "later"]\n',
    )
    assert listed != source
    notebook_path.write_text(listed, encoding="utf-8")

    lenient, strict = (
        CliRunner().invoke(cli, ["check", str(notebook_path), *options])
        for options in ([], ["--strict"])
    )

    assert (lenient.exit_code, strict.exit_code) == (0, 1)
    assert strict.stdout == lenient.stdout
    assert "warning[listed-view-missing]: " in unstyle(strict.stdout)


@pytest.mark.parametrize(
    ("field", "manifest"),
    [
        ("preserve_session = true", "schema = 2"),
        ('runtime = "wasm"', "schema = 2"),
        ('default = "dashboard"', "schema = 1"),
    ],
    ids=["field", "value", "schema"],
)
def test_a_project_of_an_earlier_studio_is_sent_to_the_upgrade_guide(
    tmp_path: Path, browser_assets: Path, field: str, manifest: str
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        f"# /// script\n# [tool.marimo-studio]\n# {field}\n# ///\n"
        "import marimo\n\napp = marimo.App()\n",
        encoding="utf-8",
    )
    view = tmp_path / "studio" / "analysis" / "dashboard"
    view.mkdir(parents=True)
    (view / "view.toml").write_text(
        f'{manifest}\nprovider = "marimo-studio/vanilla"\n', encoding="utf-8"
    )

    result = _run_cli(browser_assets, "check", str(notebook))

    assert result.returncode == 3
    assert "/marimo-studio/reference/upgrade" in result.stderr


def test_check_prints_each_issue_as_marimo_check_does(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(notebook_path.parent)
    _project_doubled(notebook_path)
    page = Path("studio/analysis/dashboard/index.html")
    clean = CliRunner().invoke(cli, ["check", "analysis.py"])
    page.write_text(page.read_text().replace('mo-value="doubled"', 'mo-value="doble"'))
    broken = CliRunner().invoke(cli, ["check", "analysis.py"])

    assert (clean.exit_code, clean.stdout) == (0, "Found no issues.\n")
    assert broken.exit_code == 1
    first, place, *rest = unstyle(broken.stdout).splitlines()
    assert first == (
        "error[projection-value-variable-not-found]: "
        "The notebook has no variable 'doble': write 'doubled'."
    )
    line = next(
        number
        for number, text in enumerate(page.read_text().splitlines(), 1)
        if "doble" in text
    )
    assert place.startswith(f" --> {page}:{line}:")
    assert rest == ["", "Found 1 issue."]


def test_static_check_runs_no_notebook(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project_doubled(notebook_path)
    runner = Runner()

    result = _check(notebook_path, runner, monkeypatch, "--json")

    payload = json.loads(result.stdout)
    assert list(payload["evidence"]) == ["static"]
    assert runner.launches == []


def test_static_check_accepts_a_marimo_command_missing_from_path(
    notebook_path: Path,
) -> None:
    _project_doubled(notebook_path)

    result = CliRunner().invoke(
        cli,
        ["check", str(notebook_path), "--marimo", "no-such-marimo"],
    )

    assert result.exit_code == 0, result.output


def test_runtime_check_reports_a_marimo_command_missing_from_path(
    notebook_path: Path,
) -> None:
    _project_doubled(notebook_path)

    result = CliRunner().invoke(
        cli,
        [
            "check",
            str(notebook_path),
            "--runtime",
            "--marimo",
            "no-such-marimo",
            "--json",
        ],
    )

    payload = json.loads(result.stdout)
    assert result.exit_code == 1
    assert "'no-such-marimo' is not on PATH" in json.dumps(payload)


def test_runtime_check_refuses_a_timeout_above_the_limit(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project_doubled(notebook_path)

    result = _check(
        notebook_path,
        Runner(),
        monkeypatch,
        "--runtime",
        "--runtime-timeout",
        "301",
    )

    assert result.exit_code == 2
    assert "--runtime-timeout" in result.stderr


@pytest.mark.parametrize("flags", [["--runtime"], []], ids=["runtime", "static"])
def test_attach_names_the_running_notebook_a_runtime_check_reads(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch, flags: list[str]
) -> None:
    _project_doubled(notebook_path)
    runner = Runner()

    result = _check(notebook_path, runner, monkeypatch, *flags, "--attach", "nb-1")

    if flags:
        assert runner.references == [{None: NotebookRef("nb-1")}]
    else:
        assert result.exit_code == 2
        assert "--attach needs --runtime." in result.output
