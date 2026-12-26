"""Running a notebook's cells starts its runtime unless one is live, then runs
every cell once."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import anyio
import pytest

from marimo_studio._gateway.startup import Failed, OpenRun, Ran
from marimo_studio._host.keys import RequestKey, is_own, new_key
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import RuntimeStart

from ..upstream.support import FakeHost, until_ready

pytestmark = pytest.mark.anyio


@pytest.fixture
async def fake(tmp_path: Path) -> AsyncIterator[FakeHost]:
    async with FakeHost(tmp_path) as host:
        yield host


async def runs_of(fake: FakeHost, notebook_id: protocol.NotebookId) -> list[str]:
    snapshot = await fake.notebook(notebook_id)
    return [
        message.run.id
        for message in snapshot.messages("run", protocol.RunMessage)
        if isinstance(message.run.state, protocol.RunCompleted)
    ]


async def test_a_notebook_without_a_runtime_runs_every_cell_once(
    fake: FakeHost,
) -> None:
    notebook_id = fake.add_notebook("report.py", ("load", "chart"))

    outcome = await OpenRun(fake, notebook_id).run()

    assert isinstance(outcome, Ran)
    assert outcome.run is not None
    assert isinstance(outcome.run.origin, protocol.RunCellsOrigin)
    assert outcome.run.origin.cell_ids == ("cell-load", "cell-chart")
    assert await runs_of(fake, notebook_id) == [outcome.run.id]


async def test_the_run_is_ordinary_client_work_every_stream_shows(
    fake: FakeHost,
) -> None:
    notebook_id = fake.add_notebook("report.py", ("load",))

    async with fake.events(notebook_id, kinds=("run",)) as frames:
        await until_ready(frames)
        outcome = await OpenRun(fake, notebook_id).run()
        seen = [(await anext(frames)).decode(protocol.RunMessage) for _ in range(3)]

    assert isinstance(outcome, Ran)
    assert outcome.run is not None
    assert [message.run.id for message in seen] == [outcome.run.id] * 3
    assert not any(is_own(str(message.request_id)) for message in seen)


async def test_the_cells_run_in_a_live_runtime(fake: FakeHost) -> None:
    notebook_id = fake.add_notebook("report.py", ("load",))
    runtime = (
        await fake.start_runtime(notebook_id, protocol.StartRuntimeRequest(), new_key())
    ).runtime

    outcome = await OpenRun(fake, notebook_id).run()

    assert isinstance(outcome, Ran)
    assert outcome.run is not None
    assert outcome.run.runtime_id == runtime.id
    assert await runs_of(fake, notebook_id) == [outcome.run.id]


async def test_a_runtime_that_does_not_start_is_a_failed_outcome(
    fake: FakeHost,
) -> None:
    notebook_id = fake.add_notebook("report.py", ("load",))
    fake.reject(
        "runtime.start",
        protocol.DecisionRequiredProblem(detail="Choose an environment", decisions=()),
    )

    opened = OpenRun(fake, notebook_id)
    outcome = await opened.run()

    assert outcome == Failed("Choose an environment")
    assert await opened.wait() == outcome
    assert await runs_of(fake, notebook_id) == []


async def test_a_run_marimo_asks_about_says_where_to_answer(fake: FakeHost) -> None:
    notebook_id = fake.add_notebook("report.py", ("load",))
    fake.reject(
        "runtime.start",
        protocol.DecisionRequiredProblem(
            decisions=(
                protocol.Decision(
                    id="environment",
                    prompt="Which environment should run this notebook?",
                    options=(protocol.DecisionOption(id="project", label="Project"),),
                ),
            )
        ),
    )

    outcome = await OpenRun(fake, notebook_id).run()

    assert outcome == Failed(
        "marimo asks: Which environment should run this notebook? "
        "Run the notebook in marimo's editor to answer."
    )
    assert await runs_of(fake, notebook_id) == []


async def test_the_cells_run_once_a_slow_runtime_is_ready(fake: FakeHost) -> None:
    notebook_id = fake.add_notebook("report.py", ("load",))
    fake.start_slowly(notebook_id)
    opened = OpenRun(fake, notebook_id)

    async with (
        fake.events(notebook_id, kinds=("runtime",)) as frames,
        anyio.create_task_group() as tasks,
    ):
        await until_ready(frames)
        tasks.start_soon(opened.run)
        starting = (await anext(frames)).decode(protocol.RuntimeMessage).runtime
        assert isinstance(starting.state, protocol.RuntimeStarting)
        assert await runs_of(fake, notebook_id) == []
        fake.finish_start(notebook_id)

    outcome = await opened.wait()
    assert isinstance(outcome, Ran)
    assert outcome.run is not None
    assert await runs_of(fake, notebook_id) == [outcome.run.id]


async def test_a_runtime_that_ends_while_starting_is_a_failed_outcome(
    fake: FakeHost,
) -> None:
    notebook_id = fake.add_notebook("report.py", ("load",))
    fake.start_slowly(notebook_id)
    opened = OpenRun(fake, notebook_id)

    async with (
        fake.events(notebook_id, kinds=("runtime",)) as frames,
        anyio.create_task_group() as tasks,
    ):
        await until_ready(frames)
        tasks.start_soon(opened.run)
        await anext(frames)
        fake.end_runtime(notebook_id)

    assert await opened.wait() == Failed("the runtime ended before it was ready")
    assert await runs_of(fake, notebook_id) == []


READER = RequestKey("reader")


class ReaderStartsFirst(FakeHost):
    """A host where a reader's `runtime.start` lands just before Studio's."""

    async def start_runtime(
        self,
        notebook_id: protocol.NotebookId,
        request: protocol.StartRuntimeRequest,
        key: RequestKey,
    ) -> RuntimeStart:
        if key != READER:
            await super().start_runtime(notebook_id, request, READER)
        return await super().start_runtime(notebook_id, request, key)


@pytest.mark.parametrize("slowly", [False, True])
async def test_the_cells_run_once_a_runtime_another_client_started_is_ready(
    tmp_path: Path, slowly: bool
) -> None:
    async with ReaderStartsFirst(tmp_path) as fake:
        notebook_id = fake.add_notebook("report.py", ("load",))
        if slowly:
            fake.start_slowly(notebook_id)
        opened = OpenRun(fake, notebook_id)

        async with (
            fake.events(notebook_id, kinds=("runtime",)) as frames,
            anyio.create_task_group() as tasks,
        ):
            await until_ready(frames)
            tasks.start_soon(opened.run)
            started = (await anext(frames)).decode(protocol.RuntimeMessage)
            assert started.request_id == READER
            if slowly:
                fake.finish_start(notebook_id)

        outcome = await opened.wait()
        snapshot = await fake.notebook(notebook_id)

    (runtime,) = snapshot.messages("runtime", protocol.RuntimeMessage)
    assert isinstance(outcome, Ran)
    assert outcome.run is not None
    assert outcome.run.runtime_id == runtime.runtime.id
    assert len(snapshot.messages("run", protocol.RunMessage)) == 1


async def test_an_opening_cancelled_before_it_ends_settles_as_failed(
    tmp_path: Path,
) -> None:
    async with FakeHost(tmp_path) as fake:
        notebook_id = fake.add_notebook("report.py", ("load",))
        fake.start_slowly(notebook_id)
        opened = OpenRun(fake, notebook_id)

        async with fake.events(notebook_id, kinds=("runtime",)) as frames:
            await until_ready(frames)
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(opened.run)
                await frames.__anext__()
                tasks.cancel_scope.cancel()

        with anyio.fail_after(1):
            assert await opened.wait() == Failed(
                "Studio stopped before the notebook opened"
            )
