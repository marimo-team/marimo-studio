"""`RenderLoop` over a `FakeHost` notebook: when it renders, what it cancels,
and what each record shows."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import anyio
import pytest

from marimo_studio._protocol import workspace
from marimo_studio._renders.capture import capture, signature
from marimo_studio._renders.loop import RenderLoop
from marimo_studio._renders.results import Results

from ..capabilities.values_support import FakeValueReader
from ..upstream.support import FakeHost
from .support import DEADLINE, READS, SOURCE, Notebook, Provider, Records, bundle

pytestmark = pytest.mark.anyio


@dataclass
class Harness:
    notebook: Notebook
    results: Results
    provider: Provider
    records: Records
    loop: RenderLoop
    scope: anyio.CancelScope

    async def produce(self, total: object) -> None:
        """Rerun the producer, and wait until the loop's stream shows it.
        The fake reader binds the value at once, as the run's stream will."""
        variable = await self.notebook.produce(total)
        with anyio.fail_after(DEADLINE):
            await self.results.until(
                lambda: self.results.variable("report") == variable
            )


@pytest.fixture
async def harness(tmp_path: Path) -> AsyncIterator[Harness]:
    async with FakeHost(tmp_path) as host:
        notebook = Notebook(host, FakeValueReader())
        results = Results(host, notebook.id)
        provider = Provider()
        records = Records()
        loop = RenderLoop(
            SOURCE,
            results,
            partial(signature, results, READS),
            partial(capture, results, notebook.reader, READS),
            provider,
            records,
        )
        scope = anyio.CancelScope()

        async def run() -> None:
            with scope:
                await loop.run()

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(results.follow)
            tasks.start_soon(run)
            yield Harness(notebook, results, provider, records, loop, scope)
            tasks.cancel_scope.cancel()


def ready(total: object):
    return lambda record: (
        isinstance(record.state, workspace.RenderReady)
        and record.bundle == bundle(total)
    )


async def begin(harness: Harness) -> None:
    """Start the runtime and finish the render it starts, whose target the
    notebook has not computed yet."""
    await harness.notebook.start()
    call = await harness.provider.started()
    call.finished.set()
    await harness.records.until(ready(None))


async def test_a_ready_runtime_renders_absent_targets_at_their_default(
    harness: Harness,
) -> None:
    assert harness.loop.record == workspace.Render(
        source=workspace.RenderSource(SOURCE),
        state=workspace.RenderRendering(),
        bundle=None,
    )

    await harness.notebook.start()
    call = await harness.provider.started()
    call.finished.set()
    record = await harness.records.until(ready(None))

    assert call.inputs.absent == ("report.total",)
    assert record.bundle == bundle(None)


async def test_a_producer_that_runs_again_renders_its_new_value(
    harness: Harness,
) -> None:
    await begin(harness)

    await harness.produce(1)
    call = await harness.provider.started()
    call.finished.set()

    assert call.total == 1
    await harness.records.until(ready(1))


async def test_a_change_during_a_render_cancels_it_and_its_replacement_finishes(
    harness: Harness,
) -> None:
    await begin(harness)
    await harness.produce(1)
    first = await harness.provider.started()

    await harness.produce(2)
    replacement = await harness.provider.started()
    await harness.produce(3)
    await harness.produce(4)
    replacement.finished.set()
    await harness.records.until(ready(2))
    latest = await harness.provider.started()
    latest.finished.set()
    await harness.records.until(ready(4))

    assert first.cancelled
    assert not replacement.cancelled
    assert [call.total for call in harness.provider.calls] == [None, 1, 2, 4]


async def test_a_render_that_starts_again_keeps_the_last_bundle_on_screen(
    harness: Harness,
) -> None:
    await begin(harness)
    await harness.produce(1)
    (await harness.provider.started()).finished.set()
    await harness.records.until(ready(1))

    await harness.produce(2)
    rendering = await harness.records.until(
        lambda record: isinstance(record.state, workspace.RenderRendering)
    )

    assert rendering.bundle == bundle(1)


async def test_a_failed_render_reports_its_diagnostics_and_keeps_the_last_bundle(
    harness: Harness,
) -> None:
    await begin(harness)
    await harness.produce(1)
    (await harness.provider.started()).finished.set()
    await harness.records.until(ready(1))

    await harness.produce("broken")
    (await harness.provider.started()).finished.set()
    failed = await harness.records.until(
        lambda record: isinstance(record.state, workspace.RenderFailed)
    )

    assert isinstance(failed.state, workspace.RenderFailed)
    assert [item.code for item in failed.state.diagnostics] == ["typst-compile-error"]
    assert failed.bundle == bundle(1)


async def test_a_value_without_a_json_form_fails_without_rendering(
    harness: Harness,
) -> None:
    await begin(harness)
    await harness.produce(1 + 2j)

    failed = await harness.records.until(
        lambda record: isinstance(record.state, workspace.RenderFailed)
    )

    assert isinstance(failed.state, workspace.RenderFailed)
    assert [item.code for item in failed.state.diagnostics] == ["render-value-not-json"]
    assert [call.total for call in harness.provider.calls] == [None]


async def test_an_ended_runtime_reports_that_results_are_unavailable(
    harness: Harness,
) -> None:
    await begin(harness)
    await harness.produce(1)
    (await harness.provider.started()).finished.set()
    await harness.records.until(ready(1))

    harness.notebook.host.end_runtime(harness.notebook.id)
    failed = await harness.records.until(
        lambda record: isinstance(record.state, workspace.RenderFailed)
    )

    assert isinstance(failed.state, workspace.RenderFailed)
    assert [item.code for item in failed.state.diagnostics] == [
        "render-results-unavailable"
    ]
    assert failed.bundle == bundle(1)


async def test_stopping_the_loop_cancels_the_render_in_flight(
    harness: Harness,
) -> None:
    await harness.notebook.start()
    call = await harness.provider.started()

    harness.scope.cancel()
    with anyio.fail_after(DEADLINE):
        await call.stopped.wait()

    assert call.cancelled
