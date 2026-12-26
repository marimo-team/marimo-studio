from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Collection, Mapping, MutableMapping
from pathlib import Path
from typing import Any, cast

import pytest
from marimo_export import ReadSpec

from marimo_studio._notebook.inspection import inspect_cells, inspect_notebook
from marimo_studio._notebook.records import (
    CellRef,
    CellRun,
    NotebookRun,
    ValueAnswer,
    ValueFailure,
    ValueRequest,
)
from marimo_studio._processes.supervisor import ProcessCleanupError
from marimo_studio._providers.host.registry import provider_registry
from marimo_studio._views.create import prepare_view
from marimo_studio._views.project_inspection import resolve_studio
from marimo_studio._views.validation.records import CheckResult
from marimo_studio._views.validation.runtime import run_runtime_checks
from marimo_studio._views.validation.service import prepare_validation
from marimo_studio._views.validation.static import check_studio
from marimo_studio._workspace.config import load_studio
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio.errors import ConfigurationError

from ..helpers import update_notebook_config
from .workspace_test_support import (
    _shell,
)

PAGE_VALUE = ("application/vnd.apache.arrow.stream", "application/json")


def completed(output: str | None = "text/html") -> CellRun:
    return CellRun("completed", "succeeded", (), output)


def failed(message: str) -> CellRun:
    return CellRun("completed", "failed", (message,), None)


class Runner:
    """A `LiveNotebookRunner` that answers with fixed results and records the
    reads it was asked for."""

    def __init__(
        self,
        cells: Mapping[CellRef, CellRun] | None = None,
        values: Mapping[ValueRequest, ValueAnswer | ValueFailure] | None = None,
        unsandboxed: bool = False,
    ) -> None:
        self.unsandboxed = unsandboxed
        self.cells = dict(cells or {})
        self.values = dict(values or {})
        self.requested: tuple[ValueRequest, ...] = ()

    async def __call__(
        self,
        path: Path | None,
        *,
        source: str | None = None,
        values: Collection[ValueRequest] = (),
        timeout: float = 60.0,
    ) -> NotebookRun:
        self.requested = tuple(values)
        return NotebookRun(
            self.cells,
            {
                request: self.values.get(request, ValueAnswer("application/json"))
                for request in values
            },
            unsandboxed=self.unsandboxed,
        )


def _check_runtime(
    studio: StudioWorkspace,
    runner: Runner,
    *,
    view_name: str | None = None,
) -> tuple[CheckResult, ...]:
    return asyncio.run(
        run_runtime_checks(
            studio,
            inspect_notebook=inspect_notebook,
            view_name=view_name,
            run_notebook=runner,
            timeout=60,
        )
    )


def _failures(results: tuple[CheckResult, ...]) -> dict[str, CheckResult]:
    return {result.name: result for result in results if result.status == "fail"}


def test_validation_preserves_mount_inspection_cleanup_failure(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepare_view(notebook_path)

    def fail(*_args: object, **_kwargs: object) -> object:
        raise ProcessCleanupError("site inspection process survived")

    provider = provider_registry().get(
        load_studio(notebook_path).view("dashboard").provider
    )
    monkeypatch.setattr(provider, "inspect", fail)

    with pytest.raises(ProcessCleanupError, match="site inspection process survived"):
        asyncio.run(
            prepare_validation(
                load_studio(notebook_path),
                view_name="dashboard",
            )
        )


def test_runtime_check_scopes_values_to_the_selected_view(
    notebook_path: Path,
) -> None:
    prepare_view(notebook_path)
    result = inspect_notebook(notebook_path).cells[1].ref
    prepare_view(notebook_path, "executive")
    studio = load_studio(notebook_path)
    _shell(
        studio,
        "dashboard",
        '<marimo-cell name="result"></marimo-cell>'
        '<span mo-value="doubled.missing"></span>',
    )
    _shell(studio, "executive", '<span mo-value="x"></span>')
    request = ValueRequest(ReadSpec("doubled", "/missing", accept=PAGE_VALUE))
    runner = Runner(
        cells={result: completed(output=None)},
        values={request: ValueFailure("not-found", "Missing key")},
    )

    results = _check_runtime(load_studio(notebook_path), runner, view_name="dashboard")
    resolved = resolve_studio(load_studio(notebook_path), view_name="dashboard")
    current = resolved.notebooks[None].named_cells()["result"]
    value_projection = next(
        projection
        for projection in resolved.view("dashboard").projections
        if projection.request.target == "doubled.missing"
    )

    assert runner.requested == (request,)
    failures = _failures(results)
    assert set(failures) == {"runtime-cell:result", "runtime-value:doubled.missing"}
    assert failures["runtime-cell:result"].code == "projected-cell-empty"
    cell_details = failures["runtime-cell:result"].details
    assert cell_details is not None
    assert cell_details["projection"] == "cell"
    assert cell_details["target"] == "result"
    assert cell_details["view"] == "dashboard"
    assert cell_details["source"] == {
        "path": str(notebook_path),
        "line": current.source.start_line,
        "column": 1,
    }
    assert '<marimo-output value="doubled">' in cell_details["hint"]
    value = failures["runtime-value:doubled.missing"]
    assert value.code == "value-path-unavailable"
    assert value.message == "Missing key"
    value_details = value.details
    assert value_details is not None
    assert value_details["target"] == "doubled.missing"
    assert value_details["projection"] == "value"
    assert value_details["view"] == "dashboard"
    assert value_details["source"] == {
        "path": str(
            load_studio(notebook_path).views["dashboard"].root
            / value_projection.source.path
        ),
        "line": value_projection.source.line,
        "column": value_projection.source.column,
    }
    assert value_details["producer"] == str(value_projection.producer)
    assert value_details["dependency_closure"] == [
        str(ref) for ref in value_projection.dependency_closure
    ]
    assert value_details["siteId"] == value_projection.request.site_id
    assert value_details["hint"]


def test_runtime_check_reads_a_native_output_as_marimo_renders_it(
    notebook_path: Path,
) -> None:
    prepare_view(notebook_path)
    studio = load_studio(notebook_path)
    _shell(studio, "dashboard", '<marimo-output value="doubled"></marimo-output>')
    request = ValueRequest(ReadSpec("doubled", accept=("*/*",)))
    runner = Runner(values={request: ValueAnswer("text/html")})

    results = _check_runtime(load_studio(notebook_path), runner, view_name="dashboard")

    assert runner.requested == (request,)
    (output,) = (
        result for result in results if result.name == "runtime-output:doubled"
    )
    assert (output.status, output.message) == ("pass", "Output rendered as text/html")


def test_runtime_check_reports_an_output_without_a_rendering(
    notebook_path: Path,
) -> None:
    prepare_view(notebook_path)
    studio = load_studio(notebook_path)
    _shell(studio, "dashboard", '<marimo-output value="doubled"></marimo-output>')
    runner = Runner(
        values={
            ValueRequest(ReadSpec("doubled", accept=("*/*",))): ValueFailure(
                "unavailable", "The rich representation failed"
            )
        }
    )

    results = _check_runtime(load_studio(notebook_path), runner, view_name="dashboard")
    failure = _failures(results)["runtime-output:doubled"]

    assert failure.code == "output-format-error"
    assert failure.message == "The rich representation failed"
    assert failure.details is not None
    assert failure.details["projection"] == "output"
    assert failure.details["target"] == "doubled"
    assert failure.details["view"] == "dashboard"


def test_runtime_check_reads_a_target_two_views_project_once(
    notebook_path: Path,
) -> None:
    prepare_view(notebook_path)
    prepare_view(notebook_path, "executive")
    studio = load_studio(notebook_path)
    for view in ("dashboard", "executive"):
        _shell(studio, view, '<marimo-output value="doubled"></marimo-output>')
    runner = Runner()

    results = _check_runtime(load_studio(notebook_path), runner)

    assert runner.requested == (ValueRequest(ReadSpec("doubled", accept=("*/*",))),)
    assert all(result.status == "pass" for result in results)


def test_runtime_check_names_an_explicitly_and_a_transitively_disabled_cell(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "disabled.py"
    notebook.write_text(
        """\
import marimo

__generated_with = "0.0.0"
app = marimo.App()


@app.cell(disabled=True)
def disabled_cell():
    blocked = 1
    blocked
    return (blocked,)


@app.cell
def dependent_cell(blocked):
    result = blocked + 1
    result
    return (result,)


if __name__ == "__main__":
    app.run()
""",
        encoding="utf-8",
    )
    prepare_view(notebook)
    studio = load_studio(notebook)
    _shell(
        studio,
        "dashboard",
        '<marimo-cell name="disabled_cell"></marimo-cell>'
        '<marimo-cell name="dependent_cell"></marimo-cell>',
    )
    cells = {cell.name: cell for cell in inspect_notebook(notebook).cells}
    runner = Runner(
        cells={
            cells["disabled_cell"].ref: CellRun(None, None, (), None),
            cells["dependent_cell"].ref: CellRun(None, None, (), None),
        }
    )

    failures = _failures(_check_runtime(load_studio(notebook), runner))

    disabled = failures["runtime-cell:disabled_cell"]
    dependent = failures["runtime-cell:dependent_cell"]
    assert disabled.code == "cell-disabled"
    assert dependent.code == "cell-disabled"
    assert "upstream" not in disabled.message
    assert "upstream" in dependent.message
    assert disabled.details is not None and disabled.details["hint"]
    assert dependent.details is not None and dependent.details["hint"]


def _broken_notebook(tmp_path: Path) -> Path:
    notebook = tmp_path / "broken.py"
    notebook.write_text(
        """\
import marimo

__generated_with = "0.0.0"
app = marimo.App()


@app.cell
def broken():
    total = int("x")
    total
    return (total,)


if __name__ == "__main__":
    app.run()
""",
        encoding="utf-8",
    )
    return notebook


CHAIN = """\
import marimo

app = marimo.App()


@app.cell
def other():
    other = 1
    return (other,)


@app.cell
def chart(model):
    model
    return


@app.cell
def model(cvxpy):
    model = cvxpy.Problem()
    return (model,)


@app.cell
def load():
    import cvxpy

    return (cvxpy,)


if __name__ == "__main__":
    app.run()
"""


def test_runtime_check_reports_the_cell_exception_the_run_raised(
    tmp_path: Path,
) -> None:
    notebook = _broken_notebook(tmp_path)
    prepare_view(notebook)
    _shell(
        load_studio(notebook), "dashboard", '<marimo-cell name="broken"></marimo-cell>'
    )
    (broken,) = inspect_notebook(notebook).cells
    runner = Runner(cells={broken.ref: failed("ValueError: bad input")})

    failure = _failures(_check_runtime(load_studio(notebook), runner))[
        "runtime-cell:broken"
    ]

    assert failure.code == "cell-execution-error"
    line = inspect_notebook(notebook).cells[0].source.start_line
    assert failure.message == (
        f"Cell 'broken' at line {line} of {notebook.name} raised ValueError: bad input."
    )


def test_runtime_check_reports_a_value_whose_producer_failed(
    tmp_path: Path,
) -> None:
    notebook = _broken_notebook(tmp_path)
    prepare_view(notebook)
    _shell(
        load_studio(notebook),
        "dashboard",
        '<span mo-value="total"></span><marimo-output value="total"></marimo-output>',
    )
    (broken,) = inspect_notebook(notebook).cells
    runner = Runner(cells={broken.ref: failed("ValueError: bad input")})

    failures = _failures(_check_runtime(load_studio(notebook), runner))

    assert list(failures) == ["runtime-cell:broken"]
    failure = failures["runtime-cell:broken"]
    assert failure.code == "cell-execution-error"
    assert failure.message.endswith(
        " raised ValueError: bad input. The page needs it for total."
    )
    assert failure.details is not None
    assert failure.details["target"] == "broken"


@pytest.mark.parametrize(
    ("unsandboxed", "header", "hint"),
    [
        (True, ["cvxpy"], "Check again with --sandbox"),
        (False, ["cvxpy"], "Fix the cell"),
        (True, [], "Fix the cell"),
    ],
    ids=["bare", "sandboxed", "no-packages"],
)
def test_runtime_check_names_the_cell_that_failed_first(
    tmp_path: Path, unsandboxed: bool, header: list[str], hint: str
) -> None:
    notebook = tmp_path / "chain.py"
    notebook.write_text(CHAIN, encoding="utf-8")
    prepare_view(notebook)
    source = notebook.read_text(encoding="utf-8")
    listed = re.sub(
        r"dependencies = .*", f"dependencies = {json.dumps(header)}", source
    )
    assert listed != source
    notebook.write_text(listed, encoding="utf-8")
    _shell(
        load_studio(notebook),
        "dashboard",
        '<marimo-cell name="chart"></marimo-cell><b mo-value="model"></b>'
        '<b mo-value="other"></b>',
    )
    cells = {cell.name: cell for cell in inspect_notebook(notebook).cells}
    error = "ModuleNotFoundError: No module named 'cvxpy'"
    skipped = CellRun("completed", "skipped", (f"An ancestor raised ({error})",), None)
    runner = Runner(
        cells={
            cells["other"].ref: completed(),
            cells["load"].ref: failed(error),
            cells["model"].ref: skipped,
            cells["chart"].ref: skipped,
        },
        unsandboxed=unsandboxed,
    )

    failures = _failures(_check_runtime(load_studio(notebook), runner))

    assert list(failures) == ["runtime-cell:load"]
    failure = failures["runtime-cell:load"]
    assert failure.code == "cell-execution-error"
    assert failure.message == (
        f"Cell 'load' at line {cells['load'].source.start_line} of chain.py raised "
        f"{error}. The page needs it for chart, model."
    )
    assert failure.details is not None
    assert failure.details["hint"].startswith(hint)


def test_runtime_check_reports_a_variable_the_running_notebook_lacks(
    notebook_path: Path,
) -> None:
    prepare_view(notebook_path)
    _shell(load_studio(notebook_path), "dashboard", '<span mo-value="doubled"></span>')
    runner = Runner(
        values={
            ValueRequest(ReadSpec("doubled", accept=PAGE_VALUE)): ValueFailure(
                "missing", "The running notebook binds no variable 'doubled'"
            )
        }
    )

    failure = _failures(_check_runtime(load_studio(notebook_path), runner))[
        "runtime-value:doubled"
    ]

    assert failure.code == "missing-variable"
    assert failure.details is not None and "Restore" in failure.details["hint"]


def test_runtime_check_reports_a_cell_the_running_notebook_does_not_hold(
    notebook_path: Path,
) -> None:
    prepare_view(notebook_path)
    _shell(
        load_studio(notebook_path),
        "dashboard",
        '<marimo-cell name="result"></marimo-cell>',
    )

    failure = _failures(_check_runtime(load_studio(notebook_path), Runner()))[
        "runtime-cell:result"
    ]

    assert failure.code == "cell-runtime-incomplete"
    assert (
        failure.details is not None and "Save the notebook" in failure.details["hint"]
    )


def test_runtime_check_ignores_plain_document_routes(
    notebook_path: Path,
) -> None:
    prepare_view(notebook_path)
    studio = load_studio(notebook_path)
    _shell(
        studio,
        "dashboard",
        '<a href="./_marimo-studio/views/dashboard/cells/result">Load result</a>',
    )
    runner = Runner()

    results = _check_runtime(load_studio(notebook_path), runner, view_name="dashboard")

    assert runner.requested == ()
    assert [result.name for result in results] == ["runtime"]
    assert results[0].status == "pass"


def test_selected_view_check_isolated_from_other_templates(
    notebook_path: Path,
) -> None:
    prepare_view(notebook_path)
    prepare_view(notebook_path, "executive")
    studio = load_studio(notebook_path)
    _shell(studio, "dashboard", '<span mo-value="missing"></span>')

    selected = check_studio(load_studio(notebook_path), view_name="executive")
    all_views = check_studio(load_studio(notebook_path))

    assert all(result.status == "pass" for result in selected.checks)
    assert any(result.status == "fail" for result in all_views.checks)


def test_runtime_check_passes_a_value_the_run_reads(notebook_path: Path) -> None:
    prepare_view(notebook_path)
    studio = load_studio(notebook_path)
    _shell(studio, "dashboard", '<span mo-value="doubled"></span>')
    (_, producer) = inspect_notebook(notebook_path).cells

    results = _check_runtime(
        load_studio(notebook_path),
        Runner(cells={producer.ref: completed()}),
        view_name="dashboard",
    )

    value = next(result for result in results if result.name == "runtime-value:doubled")
    assert (value.status, value.message) == (
        "pass",
        "Value resolved as application/json",
    )


class Omitting(Runner):
    """A runner that answers no read it was asked for."""

    async def __call__(
        self,
        path: Path | None,
        *,
        source: str | None = None,
        values: Collection[ValueRequest] = (),
        timeout: float = 60.0,
    ) -> NotebookRun:
        return NotebookRun(self.cells, {})


class Crashing(Runner):
    async def __call__(
        self,
        path: Path | None,
        *,
        source: str | None = None,
        values: Collection[ValueRequest] = (),
        timeout: float = 60.0,
    ) -> NotebookRun:
        raise RuntimeError("the runner broke")


def test_runtime_check_reports_a_read_the_run_omitted(notebook_path: Path) -> None:
    prepare_view(notebook_path)
    _shell(
        load_studio(notebook_path),
        "dashboard",
        '<span mo-value="doubled"></span><marimo-output value="x"></marimo-output>',
    )

    failures = _failures(_check_runtime(load_studio(notebook_path), Omitting()))

    assert failures["runtime-value:doubled"].code == "missing-value-response"
    assert failures["runtime-output:x"].code == "missing-output-response"


def test_runtime_check_reports_a_runner_failure(notebook_path: Path) -> None:
    prepare_view(notebook_path)
    _shell(load_studio(notebook_path), "dashboard", '<span mo-value="doubled"></span>')

    (failure,) = _check_runtime(load_studio(notebook_path), Crashing())

    assert (failure.code, failure.message) == (
        "runtime-check-failed",
        "Notebook runtime check failed: the runner broke",
    )


class Notebooks:
    """A `LiveNotebookRunner` over notebooks by source. `lab` runs elsewhere,
    and lists the cell `shown`."""

    def __init__(self, *failing: str | None) -> None:
        self.failing = failing
        self.asked: list[tuple[str | None, tuple[str, ...]]] = []

    async def __call__(
        self,
        path: Path | None,
        *,
        source: str | None = None,
        values: Collection[ValueRequest] = (),
        timeout: float = 60.0,
    ) -> NotebookRun:
        self.asked.append((source, tuple(item.read.variable for item in values)))
        if source in self.failing:
            raise ConfigurationError(f"{source} is not running.")
        listed = (("shown", "rate = 7\nrate", {}),) if path is None else ()
        spec = (
            inspect_cells(Path("lab"), listed)
            if path is None
            else inspect_notebook(path)
        )
        cells = {
            cell.ref: CellRun("completed", "succeeded", (), "text/html")
            for cell in spec.cells
        }
        answers = {item: ValueAnswer("application/json") for item in values}
        return NotebookRun(cells, answers, listed)


def over_two_notebooks(notebook_path: Path) -> StudioWorkspace:
    """The dashboard, reading a second notebook that runs elsewhere."""
    prepare_view(notebook_path)

    def declare(config: MutableMapping[str, object]) -> None:
        config["sources"] = {"lab": {}}

    update_notebook_config(notebook_path, declare)
    view = load_studio(notebook_path).view("dashboard")
    view.manifest.write_text(
        view.manifest.read_text() + "\n[sources.lab]\ncapabilities = []\n"
    )
    return load_studio(notebook_path)


def test_each_notebook_is_checked_and_named_in_one_report(notebook_path: Path) -> None:
    runner = Notebooks()

    results = _check_runtime(over_two_notebooks(notebook_path), cast("Any", runner))

    assert {result.status for result in results} == {"pass"}
    # A notebook without a file is read once for its cells, then for its values.
    assert [source for source, _values in runner.asked] == ["lab", None, "lab"]


def test_a_notebook_that_cannot_be_read_leaves_the_others_checked(
    notebook_path: Path,
) -> None:
    results = _check_runtime(
        over_two_notebooks(notebook_path), cast("Any", Notebooks("lab"))
    )

    failed = [result for result in results if result.status == "fail"]
    assert [(result.notebook, result.message) for result in failed] == [
        ("lab", "lab is not running.")
    ]
    assert any(
        result.notebook is None and result.name.startswith("runtime-")
        for result in results
    )
