"""`validate --level runtime` and `notebook inspect --runtime` on marimo hosts
started from the pinned checkout."""

from __future__ import annotations

import json
import os
import shlex
import signal
import subprocess
import sysconfig
from collections.abc import AsyncGenerator, Iterable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import pytest

from marimo_studio._cli.environment import SANDBOX_ENV
from marimo_studio._host.keys import new_shared_key
from marimo_studio._protocol import protocol
from marimo_studio._upstream.connection import start_upstream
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

    def __init__(self, root: Path, views: Iterable[str] = VIEWS) -> None:
        self.notebook = root / "report.py"
        self.notebook.write_text(NOTEBOOK, encoding="utf-8")
        for name in views:
            shell = VIEWS[name]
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
            env=self.environment,
            check=False,
            timeout=DEADLINE,
        )
        events = [json.loads(line) for line in completed.stderr.splitlines()]
        return completed.returncode, json.loads(completed.stdout or "{}"), events

    @property
    def environment(self) -> dict[str, str]:
        return {
            **environment(self.state),
            "TMPDIR": str(self.temporary),
            SANDBOX_ENV: "1",
        }

    @asynccontextmanager
    async def opened(self) -> AsyncGenerator[dict[str, Any]]:
        """Run `marimo-studio open` on the notebook and yield its result
        once it serves. Leaving the context interrupts it."""
        arguments = [STUDIO, "open", str(self.notebook), "--marimo", shlex.join(MARIMO)]
        async with await anyio.open_process(
            [*arguments, "--json"], env=self.environment
        ) as process:
            try:
                assert process.stdout is not None
                output = b""
                async for chunk in process.stdout:
                    output += chunk
                    try:
                        served = json.loads(output)
                    except json.JSONDecodeError:
                        continue
                    yield served
                    break
                else:
                    raise AssertionError(f"open exited before it served: {output!r}")
            finally:
                process.send_signal(signal.SIGINT)
                await process.wait()

    def released(self) -> bool:
        """Whether nothing a command started remains: no process, no host
        record, and no access token file."""
        return (
            processes_of(self.state) == []
            and records_in(self.state) == []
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
            command=MARIMO,
            environment=environment(host.state),
            copy=False,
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


def _checked(host: Host) -> tuple[int, dict[str, Any], int, dict[str, Any]]:
    validated, report, _ = host.run("validate", "good", "--level", "runtime")
    inspected, result, _ = host.run("notebook", "inspect", "--runtime")
    return validated, report, inspected, result


def _ran_summary(result: dict[str, Any]) -> bool:
    runs = {cell["name"]: cell["runtime"] for cell in result["cells"]}
    return runs["summary"]["outcome"] == "succeeded"


@pytest.mark.anyio
async def test_runtime_commands_run_beside_studio_s_own_open(tmp_path: Path) -> None:
    host = Host(tmp_path, views=("good",))

    with anyio.fail_after(DEADLINE):
        async with host.opened():
            validated, report, inspected, result = await anyio.to_thread.run_sync(
                _checked, host
            )

    assert (validated, report["ok"], inspected) == (0, True, 0)
    assert _ran_summary(result)
    assert host.released()


@pytest.mark.anyio
async def test_runtime_commands_run_beside_open_attached_to_marimo_edit(
    tmp_path: Path,
) -> None:
    host = Host(tmp_path, views=("good",))

    with anyio.fail_after(DEADLINE):
        async with (
            start_upstream(
                host.notebook,
                command=MARIMO,
                environment=environment(host.state),
                copy=False,
            ),
            host.opened() as served,
        ):
            validated, report, inspected, result = await anyio.to_thread.run_sync(
                _checked, host
            )

    assert served["notebook"] is None
    assert (validated, report["ok"], inspected) == (0, True, 0)
    assert _ran_summary(result)
    assert host.released()


@pytest.mark.anyio
async def test_a_second_open_attaches_to_the_host_the_first_started(
    tmp_path: Path,
) -> None:
    host = Host(tmp_path, views=("good",))

    with anyio.fail_after(DEADLINE):
        async with host.opened() as first, host.opened() as second:
            pass

    assert first["notebook"] is not None
    assert (second["notebook"], second["controls"]) == (None, False)
    assert second["controls_reason"]["code"] == "attached-host"
    assert host.released()
