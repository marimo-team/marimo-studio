"""`RenderLoop`: keep one render's files current with the results it reads.

```text
          results differ from the last render
 waiting ─────────────────────────────────────▶ rendering ──settled──▶ reading
    ▲                                              ▲                     │
    │ ready, or failed                             │ a run in between    │
    │                                              └─────────────────────┤
    └──────────── provider render ◀────────────────────────────────────── ┘
                        │ first change: cancel, and render the
                        ▼ replacement without cancelling it
```

The loop waits until the results the render reads differ from those it last
rendered, publishes `rendering`, and waits for the notebook to settle. It
then reads every target between two runs and renders them. The first change
to those results during a render cancels it, and the next render, its
replacement, runs to the end however the results change meanwhile, so
results that change faster than renders finish still show. A render that
succeeds publishes `ready` with its bundle. One that fails publishes
`failed` with its diagnostics and keeps the last bundle. A runtime that
ends publishes `failed` until another starts. Cancelling `run` stops the
loop and the render in flight.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Hashable, Sequence

import anyio

from marimo_studio._protocol import workspace
from marimo_studio._renders.capture import Inputs, Unsettled
from marimo_studio._renders.results import Results
from marimo_studio._views.records import DiagnosticsError
from marimo_studio._workspace_api.records import diagnostic_record
from marimo_studio.view_providers import ProjectDiagnostic

Render = Callable[[Inputs], Awaitable[workspace.RenderBundle]]
"""Render the inputs into a bundle. Raises `DiagnosticsError` when the
render fails."""

_NOTHING = object()


def unavailable(source: str) -> ProjectDiagnostic:
    """The diagnostic of a render whose notebook has no runtime."""
    return ProjectDiagnostic(
        "render-results-unavailable",
        "error",
        f"The notebook's runtime ended, so Studio has no results to render "
        f"{source} with.",
        "Start the notebook again, for example with marimo-studio open.",
    )


class RenderLoop:
    """Render `source` whenever `signature` of `results` changes.

    `capture` reads the render's inputs, `render` turns them into a bundle,
    and `publish` receives each new record. `bundle` is the bundle an
    earlier loop of the same render showed, which the first record keeps.
    """

    def __init__(
        self,
        source: str,
        results: Results,
        signature: Callable[[], Hashable],
        capture: Callable[[], Awaitable[Inputs]],
        render: Render,
        publish: Callable[[workspace.Render], None],
        *,
        bundle: workspace.RenderBundle | None = None,
    ) -> None:
        self._source = source
        self._results = results
        self._signature = signature
        self._capture = capture
        self._render = render
        self._publish = publish
        self.record = workspace.Render(
            source=workspace.RenderSource(source),
            state=workspace.RenderRendering(),
            bundle=bundle,
        )
        self._rendered: object = _NOTHING
        self._waiting = False
        self._changed = anyio.Event()

    async def idle(self) -> None:
        """Return once the loop waits for the results to change, having
        rendered them as they now are: `record` is then the render of the
        current results."""
        while not (self._waiting and self._signature() == self._rendered):
            await self._changed.wait()

    def _wait(self, waiting: bool) -> None:
        self._waiting = waiting
        changed, self._changed = self._changed, anyio.Event()
        changed.set()

    async def run(self) -> None:
        replacing = False
        while True:
            rendered = self._rendered
            signature = await self._settle(rendered)
            epoch = self._results.epoch
            try:
                inputs = await self._capture()
            except Unsettled:
                if self._results.epoch == epoch:
                    await self._moved(epoch)
                continue
            except DiagnosticsError as error:
                self._fail(error.diagnostics)
                self._rendered = signature
                continue
            outcome = await self._render_once(
                inputs, signature, cancellable=not replacing
            )
            if outcome is None:
                replacing = True
                continue
            replacing = False
            self._rendered = signature
            if isinstance(outcome, workspace.RenderBundle):
                self._show(workspace.RenderReady(), outcome)
            else:
                self._fail(outcome)

    async def _moved(self, epoch: int) -> None:
        """Wait for the notebook to change after a capture that found it
        unsettled without a run in between, such as a value that kept
        changing."""
        await self._results.until(lambda: self._results.epoch != epoch)

    async def _settle(self, rendered: object) -> Hashable:
        """Wait until the results differ from `rendered` and the notebook has
        settled, and return what the results then are."""
        results = self._results
        while True:
            self._wait(True)
            try:
                await results.until(
                    lambda: results.ended or self._signature() != rendered
                )
            finally:
                self._wait(False)
            if results.ended:
                self._fail((unavailable(self._source),))
                await results.until(lambda: not results.ended)
                continue
            if not isinstance(self.record.state, workspace.RenderRendering):
                self._show(workspace.RenderRendering(), self.record.bundle)
            await results.until(lambda: results.settled or results.ended)
            if not results.ended:
                return self._signature()

    async def _render_once(
        self, inputs: Inputs, signature: Hashable, *, cancellable: bool
    ) -> workspace.RenderBundle | Sequence[ProjectDiagnostic] | None:
        """The bundle or the diagnostics of one render, or None when a change
        to the results cancelled it."""
        outcome: workspace.RenderBundle | Sequence[ProjectDiagnostic] | None = None
        async with anyio.create_task_group() as tasks:

            async def render() -> None:
                nonlocal outcome
                try:
                    outcome = await self._render(inputs)
                except DiagnosticsError as error:
                    outcome = error.diagnostics
                tasks.cancel_scope.cancel()

            async def watch() -> None:
                await self._results.until(lambda: self._signature() != signature)
                tasks.cancel_scope.cancel()

            tasks.start_soon(render)
            if cancellable:
                tasks.start_soon(watch)
        return outcome

    def _fail(self, diagnostics: Sequence[ProjectDiagnostic]) -> None:
        self._show(
            workspace.RenderFailed(
                diagnostics=tuple(diagnostic_record(item) for item in diagnostics)
            ),
            self.record.bundle,
        )

    def _show(
        self, state: workspace.RenderState, bundle: workspace.RenderBundle | None
    ) -> None:
        record = workspace.Render(
            source=workspace.RenderSource(self._source), state=state, bundle=bundle
        )
        if record != self.record:
            self.record = record
            self._publish(record)
