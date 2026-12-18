"""Opening a notebook gives it results unless its runtime is already live,
and inside marimo's editor runs the cells that have not run in the editor's
runtime."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime, timezone
from pathlib import Path

import anyio
import msgspec
import pytest

from marimo_studio._gateway.startup import Failed, Kept, OpenRun, Ran, Undecided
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


async def test_a_live_runtime_is_left_alone(fake: FakeHost) -> None:
    notebook_id = fake.add_notebook("report.py", ("load",))
    runtime = (
        await fake.start_runtime(notebook_id, protocol.StartRuntimeRequest(), new_key())
    ).runtime

    outcome = await OpenRun(fake, notebook_id).run()

    assert isinstance(outcome, Kept)
    assert outcome.runtime.id == runtime.id
    assert await runs_of(fake, notebook_id) == []


QUESTION = protocol.DecisionRequiredProblem(
    detail="Someone else edits this notebook",
    decisions=(
        protocol.Decision(
            id="editor",
            prompt="Where should the runtime run?",
            options=(
                protocol.DecisionOption(id="takeover", label="Take over"),
                protocol.DecisionOption(id="temporary", label="Private copy"),
            ),
        ),
    ),
)


async def test_an_unanswered_question_leaves_the_runtime_unstarted(
    fake: FakeHost,
) -> None:
    notebook_id = fake.add_notebook("report.py", ("load",))
    fake.reject("runtime.start", QUESTION)

    opened = OpenRun(fake, notebook_id)
    outcome = await opened.run()

    assert outcome == Undecided(QUESTION)
    assert await opened.wait() == outcome
    assert opened.located.is_set()
    assert fake.start_requests == [protocol.StartRuntimeRequest()]
    assert await runs_of(fake, notebook_id) == []


async def test_the_owner_s_answers_go_with_the_start(fake: FakeHost) -> None:
    notebook_id = fake.add_notebook("report.py", ("load",))

    outcome = await OpenRun(fake, notebook_id, decisions={"editor": "takeover"}).run()

    assert isinstance(outcome, Ran)
    assert fake.start_requests == [
        protocol.StartRuntimeRequest(decisions={"editor": "takeover"})
    ]


async def test_a_runtime_of_another_notebook_is_adopted_and_run(
    fake: FakeHost,
) -> None:
    notebook_id = fake.add_notebook("report.py", ("load",))
    copy_id = fake.add_notebook("report (temporary).py", ("load",))
    fake.start_as(notebook_id, copy_id)

    opened = OpenRun(fake, notebook_id, decisions={"editor": "temporary"})
    outcome = await opened.run()

    assert opened.notebook_id == copy_id
    assert isinstance(outcome, Ran)
    assert outcome.run is not None
    assert await runs_of(fake, copy_id) == [outcome.run.id]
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
    """A host where a reader's `runtime.start` lands between the snapshot
    that showed the notebook without a runtime and the start that follows
    it."""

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
async def test_a_runtime_another_client_started_after_the_snapshot_is_left_alone(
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
            assert isinstance(outcome, Kept)
            assert outcome.runtime.id == started.runtime.id

        assert await runs_of(fake, notebook_id) == []


# Inside marimo's editor, the editor's page starts the runtime and an author
# runs cells with request keys of their own.
EDITOR = RequestKey("editor")


async def ready_in_editor(
    fake: FakeHost, cells: tuple[str, ...]
) -> protocol.NotebookId:
    """A notebook whose editor has connected and whose cells all complete."""
    notebook_id = fake.add_notebook("report.py", cells)
    for cell in cells:
        fake.script_cell(notebook_id, cell)
    await fake.start_runtime(notebook_id, protocol.StartRuntimeRequest(), EDITOR)
    return notebook_id


async def author_runs(
    fake: FakeHost, notebook_id: protocol.NotebookId, *cells: str
) -> protocol.Run:
    return await fake.run(
        notebook_id,
        protocol.RunRequest(
            cells=tuple(
                protocol.RequestedCell(id=protocol.CellId(f"cell-{cell}"))
                for cell in cells
            )
        ),
        RequestKey(f"author-{'-'.join(cells)}"),
    )


async def test_in_the_editor_the_step_waits_for_the_editors_runtime(
    fake: FakeHost,
) -> None:
    notebook_id = fake.add_notebook("report.py", ("load", "chart"))
    opened = OpenRun(fake, notebook_id, in_editor=True)

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(opened.run)
        await anyio.wait_all_tasks_blocked()
        waiting = await fake.notebook(notebook_id)
        assert waiting.messages("runtime", protocol.RuntimeMessage) == ()
        await fake.start_runtime(notebook_id, protocol.StartRuntimeRequest(), EDITOR)

    outcome = await opened.wait()
    assert isinstance(outcome, Ran)
    assert outcome.run is not None
    assert isinstance(outcome.run.origin, protocol.RunCellsOrigin)
    assert outcome.run.origin.cell_ids == ("cell-load", "cell-chart")
    assert await runs_of(fake, notebook_id) == [outcome.run.id]


async def test_in_the_editor_cells_that_ran_keep_their_results(
    fake: FakeHost,
) -> None:
    notebook_id = await ready_in_editor(fake, ("load", "chart"))
    authored = await author_runs(fake, notebook_id, "load")

    outcome = await OpenRun(fake, notebook_id, in_editor=True).run()

    assert isinstance(outcome, Ran)
    assert outcome.run is not None
    assert isinstance(outcome.run.origin, protocol.RunCellsOrigin)
    assert outcome.run.origin.cell_ids == ("cell-chart",)
    assert await runs_of(fake, notebook_id) == [authored.id, outcome.run.id]


async def test_in_the_editor_a_notebook_whose_cells_ran_is_left_alone(
    fake: FakeHost,
) -> None:
    notebook_id = await ready_in_editor(fake, ("load", "chart"))
    authored = await author_runs(fake, notebook_id, "load", "chart")

    outcome = await OpenRun(fake, notebook_id, in_editor=True).run()

    assert isinstance(outcome, Kept)
    assert outcome.runtime.id == authored.runtime_id
    assert await runs_of(fake, notebook_id) == [authored.id]


async def test_in_the_editor_cells_run_again_in_a_restarted_runtime(
    fake: FakeHost,
) -> None:
    notebook_id = await ready_in_editor(fake, ("load",))
    authored = await author_runs(fake, notebook_id, "load")
    fake.restart_runtime(notebook_id)

    outcome = await OpenRun(fake, notebook_id, in_editor=True).run()

    assert isinstance(outcome, Ran)
    assert outcome.run is not None
    assert outcome.run.runtime_id != authored.runtime_id
    assert await runs_of(fake, notebook_id) == [authored.id, outcome.run.id]


async def test_in_the_editor_the_step_waits_for_a_run_in_progress(
    fake: FakeHost,
) -> None:
    notebook_id = fake.add_notebook("report.py", ("load",))
    fake.script_cell(notebook_id, "load")
    fake.start_slowly(notebook_id)
    opened = OpenRun(fake, notebook_id, in_editor=True)

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(opened.run)
        await anyio.wait_all_tasks_blocked()
        # The editor's runtime starts with a run already queued, as marimo's
        # `runtime.auto_instantiate` queues one.
        runtime = (
            await fake.start_runtime(
                notebook_id, protocol.StartRuntimeRequest(), EDITOR
            )
        ).runtime
        queued = protocol.Run(
            created_at=datetime.now(timezone.utc),
            id=protocol.RunId("run-editor"),
            notebook_id=notebook_id,
            origin=protocol.RunRuntimeOrigin(),
            runtime_id=runtime.id,
            state=protocol.RunQueued(),
        )
        fake.publish(notebook_id, "run", msgspec.json.encode({"run": queued}))
        fake.finish_start(notebook_id)
        await anyio.wait_all_tasks_blocked()
        assert await runs_of(fake, notebook_id) == []
        assert opened.outcome is None
        completed = protocol.RunCompleted(
            completed_at=datetime.now(timezone.utc),
            outcome=protocol.SucceededOutcome(),
            started_at=datetime.now(timezone.utc),
        )
        fake.publish(
            notebook_id,
            "run",
            msgspec.json.encode(
                {"run": msgspec.structs.replace(queued, state=completed)}
            ),
        )

    assert isinstance(await opened.wait(), Ran)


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
