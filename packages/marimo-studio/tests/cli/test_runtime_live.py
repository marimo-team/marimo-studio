"""`validate --level runtime` and `notebook inspect --runtime` on marimo hosts."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sysconfig
from pathlib import Path
from typing import Any

import anyio
import pytest

from marimo_studio._cli.environment import SANDBOX_ENV
from marimo_studio._host.keys import new_shared_key
from marimo_studio._protocol import protocol
from marimo_studio._upstream.connection import start_upstream
from marimo_studio._upstream.port import Launch
from marimo_studio._views.create import prepare_view
from marimo_studio._workspace.config import load_studio

from ..helpers import replace_app_shell
from ..live_support import (
    MARIMO,
    environment,
    processes_of,
    records_in,
)

pytestmark = [
    pytest.mark.skipif(os.name != "posix", reason="hosts are verified on POSIX"),
    pytest.mark.marimo_host,
    pytest.mark.xdist_group("marimo-host"),
]
STUDIO = str(Path(sysconfig.get_path("scripts")) / "marimo-studio")
DEADLINE = 180.0
NOTEBOOK = """import marimo

app = marimo.App()


@app.cell
def summary():
    metrics = {"total": 42, "rows": [1, 2, 3]}
    metrics
    return (metrics,)


@app.cell
def broken():
    failed = int("x")
    failed
    return (failed,)


@app.cell
def sometimes():
    if False:
        ghost = 1
    return (ghost,)


if __name__ == "__main__":
    app.run()
"""
VIEWS = {
    "good": (
        '<marimo-cell name="summary"></marimo-cell>'
        '<strong mo-value="metrics.total"></strong>'
        '<marimo-output value="metrics"></marimo-output>'
    ),
    "absent": (
        '<marimo-cell name="missing"></marimo-cell><strong mo-value="absent"></strong>'
    ),
    "failing": (
        '<marimo-cell name="broken"></marimo-cell><strong mo-value="ghost"></strong>'
    ),
}


class Host:
    """A notebook with one view per entry of `VIEWS`, and the state and
    temporary directories every command it runs uses."""

    def __init__(self, root: Path) -> None:
        self.notebook = root / "report.py"
        self.notebook.write_text(NOTEBOOK, encoding="utf-8")
        for name, shell in VIEWS.items():
            prepare_view(self.notebook, name)
            template = load_studio(self.notebook).views[name].root / "index.html"
            template.write_text(
                replace_app_shell(template.read_text(encoding="utf-8"), shell),
                encoding="utf-8",
            )
        self.state = root / "state"
        self.temporary = root / "tmp"
        self.temporary.mkdir()

    def run(self, *arguments: str) -> tuple[int, dict[str, Any], list[dict[str, Any]]]:
        """Run a Studio command with `--json` and return its exit status,
        result, and diagnostic events."""
        completed = subprocess.run(
            [
                STUDIO,
                *arguments,
                "--target",
                str(self.notebook),
                "--marimo",
                shlex.join(MARIMO),
                "--json",
            ],
            capture_output=True,
            text=True,
            env={
                **environment(self.state),
                "TMPDIR": str(self.temporary),
                SANDBOX_ENV: "1",
            },
            check=False,
            timeout=DEADLINE,
        )
        events = [json.loads(line) for line in completed.stderr.splitlines()]
        return completed.returncode, json.loads(completed.stdout or "{}"), events

    def released(self) -> bool:
        """Whether nothing a command started remains: no process, no host
        record, and no access token file."""
        return (
            processes_of(self.state) == []
            and records_in(self.state) == []
            and not any(self.temporary.glob("marimo-studio-state-*"))
            and not any(self.temporary.rglob("access-token"))
        )


@pytest.fixture(scope="module")
def host(tmp_path_factory: pytest.TempPathFactory) -> Host:
    return Host(tmp_path_factory.mktemp("runtime"))


def _codes(report: dict[str, Any]) -> set[tuple[str, str]]:
    return {(issue["code"], issue.get("target", "")) for issue in report["issues"]}


def test_a_view_whose_projections_resolve_passes(host: Host) -> None:
    code, report, _ = host.run("validate", "good", "--level", "runtime")

    assert (code, report["level"], report["ok"]) == (0, "runtime", True)
    checks = {check["name"]: check for check in report["evidence"]["runtime"]["checks"]}
    assert checks["runtime-cell:summary"]["message"] == (
        "Cell completed with application/json"
    )
    assert checks["runtime-value:metrics.total"]["status"] == "pass"
    assert checks["runtime-output:metrics"]["status"] == "pass"
    assert host.released()


def test_a_view_of_names_the_notebook_lacks_fails_before_the_run(host: Host) -> None:
    code, report, events = host.run("validate", "absent", "--level", "runtime")

    assert (code, report["ok"]) == (1, False)
    assert _codes(report) == {
        ("projection-cell-not-found", "missing"),
        ("projection-value-variable-not-found", "absent"),
    }
    assert report["evidence"]["runtime"]["checks"] == []
    assert {event["code"] for event in events if event["severity"] == "error"} == {
        "projection-cell-not-found",
        "projection-value-variable-not-found",
    }
    assert host.released()


def test_a_failing_cell_and_an_unbound_variable_fail_the_run(host: Host) -> None:
    code, report, _ = host.run("validate", "failing", "--level", "runtime")

    assert (code, report["ok"]) == (1, False)
    assert _codes(report) == {
        ("cell-execution-error", "broken"),
        ("missing-variable", "ghost"),
    }
    (failed,) = (
        issue for issue in report["issues"] if issue["code"] == "cell-execution-error"
    )
    assert failed["stage"] == "runtime"
    assert failed["message"].startswith("ValueError: invalid literal for int()")
    assert host.released()


def test_runtime_inspection_reports_each_cell_s_execution(host: Host) -> None:
    code, result, _ = host.run("notebook", "inspect", "--runtime")

    assert code == 0
    runs = {cell["name"]: cell["runtime"] for cell in result["cells"]}
    summary = runs["summary"]
    assert (summary["status"], summary["outcome"], summary["output"]) == (
        "completed",
        "succeeded",
        "application/json",
    )
    (metrics,) = summary["variables"]
    assert (set(metrics), metrics["name"], metrics["type"]) == (
        {"name", "type", "preview"},
        "metrics",
        "dict",
    )
    assert runs["broken"]["outcome"] == "failed"
    assert runs["broken"]["errors"][0].startswith("ValueError: invalid literal")
    assert (runs["sometimes"]["outcome"], runs["sometimes"]["variables"]) == (
        "succeeded",
        [],
    )
    assert host.released()


@pytest.mark.anyio
async def test_validation_reads_the_results_of_a_notebook_open_in_marimo(
    host: Host,
) -> None:
    async with (
        start_upstream(
            host.notebook,
            Launch(MARIMO, environment=environment(host.state)),
        ) as (upstream, _ids),
    ):
        notebook_id = await upstream.resolve(host.notebook)
        assert notebook_id is not None
        cells = (await upstream.notebook(notebook_id)).messages(
            "cell", protocol.CellMessage
        )
        await upstream.start_runtime(
            notebook_id, protocol.StartRuntimeRequest(), new_shared_key()
        )
        opened = await upstream.run(
            notebook_id,
            protocol.RunRequest(
                cells=tuple(protocol.RequestedCell(id=item.cell.id) for item in cells)
            ),
            new_shared_key(),
        )
        await upstream.follow_run(notebook_id, opened.id)

        code, report, _ = await anyio.to_thread.run_sync(
            host.run, "validate", "good", "--level", "runtime"
        )
        runs = (await upstream.notebook(notebook_id)).messages(
            "run", protocol.RunMessage
        )

    assert (code, report["ok"]) == (0, True)
    assert [
        message.run.id
        for message in runs
        if isinstance(message.run.origin, protocol.RunCellsOrigin)
    ] == [opened.id]
    assert host.released()


@pytest.mark.anyio
async def test_validation_leaves_a_running_notebook_without_results_alone(
    host: Host,
) -> None:
    async with (
        start_upstream(
            host.notebook, Launch(MARIMO, environment=environment(host.state))
        ) as (upstream, (notebook_id,)),
    ):
        code, report, _ = await anyio.to_thread.run_sync(
            host.run, "validate", "good", "--level", "runtime"
        )
        snapshot = await upstream.notebook(notebook_id)

    assert (code, report["ok"]) == (0, True)
    assert snapshot.messages("runtime", protocol.RuntimeMessage) == ()
    assert snapshot.messages("run", protocol.RunMessage) == ()
    assert host.released()


@pytest.mark.anyio
async def test_runtime_checks_of_one_notebook_run_beside_each_other(
    host: Host,
) -> None:
    codes: list[int] = []

    async def inspect() -> None:
        code, _, _ = await anyio.to_thread.run_sync(
            host.run, "notebook", "inspect", "--runtime"
        )
        codes.append(code)

    async with anyio.create_task_group() as checks:
        for _ in range(3):
            checks.start_soon(inspect)
            await anyio.sleep(0.5)

    assert codes == [0, 0, 0]
    assert host.released()
