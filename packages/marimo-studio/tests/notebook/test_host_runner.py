"""`HostNotebookRunner` over `FakeHost` and `FakeValueReader`."""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import NoReturn

import anyio
import pytest
from marimo_export import ReadSpec, Rules
from marimo_export.recording import MediaValue

from marimo_studio._capabilities.values.port import ReadInfo, ValueReader
from marimo_studio._host.errors import Conflict, Rejected
from marimo_studio._notebook.cell_refs import cell_refs
from marimo_studio._notebook.host_runner import HostNotebookRunner
from marimo_studio._notebook.records import (
    CellRun,
    RuntimeVariable,
    ValueAnswer,
    ValueFailure,
    ValueRequest,
)
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import UpstreamHost
from marimo_studio.errors import (
    ConfigurationError,
    ProtocolError,
    RuntimeTimeoutError,
)

from ..capabilities.values_support import FakeValueReader
from ..upstream.support import FakeHost

pytestmark = pytest.mark.anyio

JSON = ("application/json",)
CODE = {
    "metrics": 'metrics = {"total": 42}',
    "point": "point = 1 + 2j",
    "chart": "chart = 'drawn'",
}


class Connections:
    """A `Connect` that serves one host and records each connection's end."""

    def __init__(self, host: FakeHost) -> None:
        self.host = host
        self.opened = 0
        self.closed = 0

    @asynccontextmanager
    async def __call__(
        self, path: Path
    ) -> AsyncGenerator[tuple[UpstreamHost, protocol.NotebookId | None]]:
        self.opened += 1
        try:
            yield self.host, await self.host.resolve(path)
        finally:
            self.closed += 1


@pytest.fixture
async def host(tmp_path: Path) -> AsyncIterator[FakeHost]:
    async with FakeHost(tmp_path) as host:
        yield host


@pytest.fixture
def notebook(tmp_path: Path) -> Path:
    return tmp_path / "report.py"


@pytest.fixture
def fake() -> FakeValueReader:
    return FakeValueReader()


def serve(
    host: FakeHost,
    fake: FakeValueReader,
    *,
    failing: frozenset[str] = frozenset(),
) -> protocol.NotebookId:
    """Serve `report.py` with the cells of `CODE`. A run defines each cell's
    variables in `fake`, except for the cells in `failing`, which raise."""
    notebook_id = host.add_notebook("report.py", tuple(CODE), code=CODE)
    for name, code in CODE.items():
        if name in failing:
            error = protocol.Error(
                kind="exception",
                message="bad input",
                name="ValueError",
                range=None,
                related=(),
                severity="error",
                source="marimo",
                traceback=None,
            )
            host.script_cell(
                notebook_id, name, outcome=protocol.ExecutionFailedOutcome(error=error)
            )
            continue
        kit = fake.run([(code, (name,))], notebook_id=notebook_id)
        host.script_cell(
            notebook_id,
            name,
            media=protocol.Media(data=f"<pre>{name}</pre>", mimetype="text/html"),
            variables=(kit.variables[name],),
        )
    return notebook_id


def runner(connections: Connections, reader: ValueReader) -> HostNotebookRunner:
    return HostNotebookRunner(connections, lambda _upstream, _offered: reader)


def ref(name: str):
    return cell_refs(CODE.values())[tuple(CODE).index(name)]


async def test_a_notebook_without_a_runtime_runs_every_cell_once(
    host: FakeHost, fake: FakeValueReader, notebook: Path
) -> None:
    notebook_id = serve(host, fake)

    run = await runner(Connections(host), fake)(notebook)

    runs = (await host.notebook(notebook_id)).messages("run", protocol.RunMessage)
    assert [message.run.origin for message in runs] == [
        protocol.RunCellsOrigin(
            cell_ids=tuple(protocol.CellId(f"cell-{name}") for name in CODE)
        )
    ]
    assert run.cells[ref("metrics")] == CellRun(
        status="completed",
        outcome="succeeded",
        errors=(),
        output="text/html",
        variables=(RuntimeVariable("metrics", None, None),),
    )


async def test_a_live_runtime_keeps_its_results(
    host: FakeHost, fake: FakeValueReader, notebook: Path
) -> None:
    notebook_id = serve(host, fake)
    await runner(Connections(host), fake)(notebook)

    run = await runner(Connections(host), fake)(notebook)

    runs = (await host.notebook(notebook_id)).messages("run", protocol.RunMessage)
    assert len(runs) == 1
    assert run.cells[ref("chart")].outcome == "succeeded"


async def test_a_value_reads_in_its_first_accepted_media_type(
    host: FakeHost, fake: FakeValueReader, notebook: Path
) -> None:
    serve(host, fake)
    request = ValueRequest(
        ReadSpec("metrics", "/total", accept=("image/png", "application/json"))
    )

    run = await runner(Connections(host), fake)(notebook, values=[request])

    assert run.values == {request: ValueAnswer("application/json")}


async def test_a_failed_producer_reports_its_error_and_binds_nothing(
    host: FakeHost, fake: FakeValueReader, notebook: Path
) -> None:
    serve(host, fake, failing=frozenset({"metrics"}))
    request = ValueRequest(ReadSpec("metrics", accept=JSON))

    run = await runner(Connections(host), fake)(notebook, values=[request])

    failed = run.cells[ref("metrics")]
    assert (failed.outcome, failed.errors) == ("failed", ("ValueError: bad input",))
    assert run.values[request] == ValueFailure(
        "missing", "The running notebook binds no variable 'metrics'"
    )


async def test_a_variable_the_notebook_does_not_bind_is_missing(
    host: FakeHost, fake: FakeValueReader, notebook: Path
) -> None:
    serve(host, fake)
    request = ValueRequest(ReadSpec("revenue", accept=JSON))

    run = await runner(Connections(host), fake)(notebook, values=[request])

    failure = run.values[request]
    assert isinstance(failure, ValueFailure) and failure.reason == "missing"


async def test_a_value_without_a_declared_media_type_is_unavailable(
    host: FakeHost, fake: FakeValueReader, notebook: Path
) -> None:
    serve(host, fake)
    request = ValueRequest(ReadSpec("point", accept=JSON))

    run = await runner(Connections(host), fake)(notebook, values=[request])

    failure = run.values[request]
    assert isinstance(failure, ValueFailure) and failure.reason == "unavailable"


async def test_a_pointer_that_selects_nothing_is_not_found(
    host: FakeHost, fake: FakeValueReader, notebook: Path
) -> None:
    serve(host, fake)
    request = ValueRequest(ReadSpec("metrics", "/rows", accept=JSON))

    run = await runner(Connections(host), fake)(notebook, values=[request])

    failure = run.values[request]
    assert isinstance(failure, ValueFailure) and failure.reason == "not-found"


async def test_a_completed_run_closes_its_connection(
    host: FakeHost, fake: FakeValueReader, notebook: Path
) -> None:
    serve(host, fake)
    connections = Connections(host)

    await runner(connections, fake)(notebook)

    assert (connections.opened, connections.closed) == (1, 1)


async def test_a_host_that_does_not_serve_the_notebook_closes_its_connection(
    host: FakeHost, fake: FakeValueReader, tmp_path: Path
) -> None:
    serve(host, fake)
    connections = Connections(host)

    with pytest.raises(ConfigurationError, match="does not serve"):
        await runner(connections, fake)(tmp_path / "other.py")

    assert connections.closed == 1


class Refusing:
    async def read(
        self,
        notebook_id: protocol.NotebookId,
        spec: ReadSpec,
        *,
        rules: Sequence[Rules] = (),
        revision: protocol.Revision | None = None,
    ) -> tuple[ReadInfo, MediaValue]:
        raise Conflict("The value changed during every attempt to read it")


async def test_a_failed_read_closes_its_connection(
    host: FakeHost, fake: FakeValueReader, notebook: Path
) -> None:
    serve(host, fake)
    connections = Connections(host)

    with pytest.raises(ProtocolError, match="changed during every attempt"):
        await runner(connections, Refusing())(
            notebook, values=[ValueRequest(ReadSpec("metrics", accept=JSON))]
        )

    assert connections.closed == 1


class Stalled:
    """A reader whose reads never finish. `started` is set by the first."""

    def __init__(self) -> None:
        self.started = anyio.Event()

    async def read(
        self,
        notebook_id: protocol.NotebookId,
        spec: ReadSpec,
        *,
        rules: Sequence[Rules] = (),
        revision: protocol.Revision | None = None,
    ) -> tuple[ReadInfo, MediaValue]:
        self.started.set()
        await anyio.sleep_forever()
        raise AssertionError


async def test_a_run_past_its_deadline_times_out_and_closes_its_connection(
    host: FakeHost, fake: FakeValueReader, notebook: Path
) -> None:
    serve(host, fake)
    connections = Connections(host)

    with pytest.raises(RuntimeTimeoutError):
        await runner(connections, Stalled())(
            notebook,
            values=[ValueRequest(ReadSpec("metrics", accept=JSON))],
            timeout=0.01,
        )

    assert connections.closed == 1


async def test_a_cancelled_run_closes_its_connection(
    host: FakeHost, fake: FakeValueReader, notebook: Path
) -> None:
    serve(host, fake)
    connections = Connections(host)
    stalled = Stalled()

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(
            lambda: runner(connections, stalled)(
                notebook, values=[ValueRequest(ReadSpec("metrics", accept=JSON))]
            )
        )
        await stalled.started.wait()
        tasks.cancel_scope.cancel()

    assert connections.closed == 1


async def _starting(host: FakeHost, notebook_id: protocol.NotebookId) -> None:
    while True:
        runtimes = (await host.notebook(notebook_id)).messages(
            "runtime", protocol.RuntimeMessage
        )
        if runtimes and isinstance(
            runtimes[-1].runtime.state, protocol.RuntimeStarting
        ):
            return
        await anyio.sleep(0.01)


async def test_a_runtime_that_starts_slowly_runs_the_cells_once_it_is_ready(
    host: FakeHost, fake: FakeValueReader, notebook: Path
) -> None:
    notebook_id = serve(host, fake)
    host.start_slowly(notebook_id)
    results = []

    async def check() -> None:
        results.append(await runner(Connections(host), fake)(notebook))

    with anyio.fail_after(5):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(check)
            await _starting(host, notebook_id)
            host.finish_start(notebook_id)

    (run,) = results
    assert run.cells[ref("metrics")].outcome == "succeeded"


async def test_a_runtime_that_ends_while_starting_reports_why(
    host: FakeHost, fake: FakeValueReader, notebook: Path
) -> None:
    notebook_id = serve(host, fake)
    host.start_slowly(notebook_id)

    failures: list[ProtocolError] = []

    async def check() -> None:
        try:
            await runner(Connections(host), fake)(notebook)
        except ProtocolError as error:
            failures.append(error)

    with anyio.fail_after(5):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(check)
            await _starting(host, notebook_id)
            host.end_runtime(notebook_id)

    (failure,) = failures
    assert "runtime did not start" in str(failure)
    assert "ended before it was ready" in str(failure)


async def test_a_refused_call_carries_the_host_s_problem(
    host: FakeHost, fake: FakeValueReader, notebook: Path
) -> None:
    serve(host, fake)

    class Refusing(FakeHost):
        async def start_runtime(self, *_args: object, **_kwargs: object) -> NoReturn:
            raise Rejected(
                protocol.ConflictProblem(detail="the notebook is read-only here.")
            )

    async with Refusing(notebook.parent) as refusing:
        refusing.add_notebook("report.py", tuple(CODE), code=CODE)
        with pytest.raises(ProtocolError) as raised:
            await runner(Connections(refusing), fake)(notebook)

    message = str(raised.value)
    assert "409 Conflict" in message
    assert "urn:marimo:problem:conflict" in message
    assert "the notebook is read-only here." in message
