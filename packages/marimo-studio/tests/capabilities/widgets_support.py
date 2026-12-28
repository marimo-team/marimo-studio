"""`FakeWidgetChannel` and the contract kit every `WidgetChannel` passes.

Run the kit by subclassing `WidgetChannelContract` and providing two
fixtures: `kit`, a `WidgetKit` whose notebook ran the cells of
`KIT_NOTEBOOK`, and `channel`, the channel under test for that host.

```python
class TestFakeWidgetChannel(WidgetChannelContract):
    @pytest.fixture
    def channel(self) -> FakeWidgetChannel:
        return FakeWidgetChannel()

    @pytest.fixture
    def kit(self, channel: FakeWidgetChannel) -> WidgetKit:
        return channel.kit()
```
"""

from __future__ import annotations

import copy
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import msgspec
import pytest

from marimo_studio._capabilities.widgets.port import Setting, WidgetChannel
from marimo_studio._host import operations
from marimo_studio._host.capability import ByID
from marimo_studio._host.errors import Conflict, NoRuntime, NotFound
from marimo_studio._host.keys import RequestKey, new_key
from marimo_studio._host.receipts import Receipts, fingerprint
from marimo_studio._protocol import protocol

KIT_NOTEBOOK = """import marimo

app = marimo.App()


@app.cell
def setup():
    import anywidget
    import marimo as mo
    import pandas as pd
    import traitlets
    return anywidget, mo, pd, traitlets


@app.cell
def filters(mo):
    threshold = mo.ui.slider(0, 100, value=10, label="threshold")
    threshold
    return (threshold,)


@app.cell
def threshold_out(threshold):
    doubled = threshold.value * 2
    doubled
    return (doubled,)


@app.cell
def counter_def(anywidget, mo, traitlets):
    class Counter(anywidget.AnyWidget):
        _esm = "export default { render({ model, el }) { el.textContent = 'count'; } };"
        count = traitlets.Int(0).tag(sync=True)

    counter = mo.ui.anywidget(Counter())
    counter
    return (counter,)


@app.cell
def counter_out(counter):
    clicks = counter.value["count"]
    clicks
    return (clicks,)


@app.cell
def table_cell(mo, pd):
    table = mo.ui.table(pd.DataFrame({"x": [1, 2, 3], "y": ["a", "b", "c"]}))
    table
    return (table,)


if __name__ == "__main__":
    app.run()
"""
"""A notebook with a slider and its dependent, an anywidget counter and its
dependent, and a table. Its kernel needs anywidget and pandas."""


@dataclass(frozen=True)
class WidgetKit:
    """The kit's notebooks as a channel sees them.

    `notebook_id` ran every cell of `KIT_NOTEBOOK` in a live runtime.
    `idle_id` is a notebook the host serves without a runtime, and
    `unknown_id` one it does not serve. `slider`, `model_id`, and `table` are
    the ids the runtime gave the slider, the counter's model, and the table.
    """

    notebook_id: protocol.NotebookId
    idle_id: protocol.NotebookId
    unknown_id: protocol.NotebookId
    slider: str
    model_id: str
    table: str


def model_body(model_id: str, state: dict[str, Any]) -> dict[str, Any]:
    """A `model-lifecycle` `open` notification, as marimo replays one."""
    return {
        "op": "model-lifecycle",
        "model_id": model_id,
        "message": {
            "method": "open",
            "state": state,
            "buffer_paths": [],
            "buffers": [],
        },
    }


@dataclass
class _Widgets:
    runtime: protocol.Runtime
    values: dict[str, Any] = field(default_factory=dict)
    models: dict[str, dict[str, Any]] = field(default_factory=dict)


class FakeWidgetChannel:
    """A `WidgetChannel` over widget state in memory.

    It keeps receipts as a host must. A model update merges into the model's
    state, as marimo's session view does. `sent` records each request that
    reached a runtime, and `held` gives the control each variable holds.
    """

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._receipts: Receipts[protocol.Runtime] = Receipts(clock=clock)
        self._notebooks: dict[protocol.NotebookId, _Widgets | None] = {}
        self.sent: list[tuple[protocol.NotebookId, ByID, str]] = []
        self.held = {"threshold": "Xref-0"}

    def serve(
        self,
        notebook_id: protocol.NotebookId,
        runtime: protocol.Runtime | None,
        models: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        """Serve the notebook, with widget models by id when it has a runtime."""
        self._notebooks[notebook_id] = (
            None if runtime is None else _Widgets(runtime, models=dict(models or {}))
        )

    def kit(self) -> WidgetKit:
        """Serve the kit's notebooks and return them."""
        notebook_id = protocol.NotebookId("nb-widgets")
        runtime = protocol.Runtime(
            created_at=datetime.now(timezone.utc),
            id=protocol.RuntimeId("rt-widgets"),
            marimo_version=None,
            notebook_id=notebook_id,
            state=protocol.RuntimeReady(),
        )
        self.serve(notebook_id, runtime, {"m-1": model_body("m-1", {"count": 0})})
        self.serve(protocol.NotebookId("nb-idle"), None)
        return WidgetKit(
            notebook_id,
            protocol.NotebookId("nb-idle"),
            protocol.NotebookId("nb-unknown"),
            "Xref-0",
            "m-1",
            "Hstk-0",
        )

    async def resolve(
        self, notebook_id: protocol.NotebookId, controls: Mapping[str, Any]
    ) -> Mapping[str, Setting]:
        """Each variable in `held` as a slider from 0 to 100."""
        self._widgets(notebook_id)
        return {
            name: Setting(self.held[name], value, 0 <= value <= 100)
            for name, value in controls.items()
            if name in self.held
        }

    async def send(
        self,
        notebook_id: protocol.NotebookId,
        request: ByID,
        key: RequestKey,
        *,
        runtime_id: protocol.RuntimeId | None = None,
    ) -> protocol.Runtime:
        async def perform() -> protocol.Runtime:
            widgets = self._widgets(notebook_id)
            if runtime_id is not None and runtime_id != widgets.runtime.id:
                raise Conflict("The notebook runtime changed.")
            self.sent.append((notebook_id, request, key))
            match request:
                case protocol.SetValues(values=values):
                    widgets.values.update(values)
                case protocol.SendModelMessage(
                    model_id=model_id, message=protocol.ModelUpdate(state=state)
                ):
                    model = widgets.models.get(model_id)
                    if model is not None:
                        model["message"]["state"].update(state)
                case _:
                    pass
            return widgets.runtime

        return await self._receipts.once(
            key,
            fingerprint(operations.WIDGET_SEND, notebook_id, (runtime_id, request)),
            perform,
        )

    async def read(self, notebook_id: protocol.NotebookId) -> protocol.WidgetState:
        widgets = self._widgets(notebook_id)
        return protocol.WidgetState(
            models=tuple(copy.deepcopy(list(widgets.models.values()))),
            runtime_id=widgets.runtime.id,
            values=dict(widgets.values),
        )

    def _widgets(self, notebook_id: protocol.NotebookId) -> _Widgets:
        if notebook_id not in self._notebooks:
            raise NotFound(f"No notebook {notebook_id}")
        widgets = self._notebooks[notebook_id]
        if widgets is None:
            raise NoRuntime(f"Notebook {notebook_id} has no runtime")
        return widgets


def _wire(state: protocol.WidgetState) -> dict[str, Any]:
    """The state as a client receives it. A channel may hold bodies as the
    raw bytes the runtime sent."""
    return msgspec.json.decode(msgspec.json.encode(state))


def _model(state: protocol.WidgetState, model_id: str) -> dict[str, Any]:
    (found,) = (body for body in _wire(state)["models"] if body["model_id"] == model_id)
    return found


@pytest.mark.anyio
class WidgetChannelContract:
    """What every `WidgetChannel` does, checked through the port alone."""

    @pytest.fixture
    def kit(self) -> WidgetKit:
        raise NotImplementedError

    @pytest.fixture
    def channel(self) -> WidgetChannel:
        raise NotImplementedError

    async def test_a_send_answers_with_the_runtime_it_reached(
        self, channel: WidgetChannel, kit: WidgetKit
    ) -> None:
        runtime = await channel.send(
            kit.notebook_id, protocol.SetValues(values={kit.slider: 20}), new_key()
        )

        assert runtime.notebook_id == kit.notebook_id
        assert isinstance(runtime.state, protocol.RuntimeReady)

    async def test_a_stale_widget_edit_is_refused_before_submission(
        self, channel: WidgetChannel, kit: WidgetKit
    ) -> None:
        before = await channel.read(kit.notebook_id)
        with pytest.raises(Conflict):
            await channel.send(
                kit.notebook_id,
                protocol.SetValues(values={kit.slider: 91}),
                new_key(),
                runtime_id=protocol.RuntimeId("other-runtime"),
            )
        assert (await channel.read(kit.notebook_id)).values == before.values

    async def test_a_read_belongs_to_the_runtime_a_send_reaches(
        self, channel: WidgetChannel, kit: WidgetKit
    ) -> None:
        runtime = await channel.send(
            kit.notebook_id, protocol.SetValues(values={kit.slider: 21}), new_key()
        )

        assert (await channel.read(kit.notebook_id)).runtime_id == runtime.id

    async def test_a_read_reflects_a_value_just_set(
        self, channel: WidgetChannel, kit: WidgetKit
    ) -> None:
        await channel.send(
            kit.notebook_id, protocol.SetValues(values={kit.slider: 37}), new_key()
        )

        assert _wire(await channel.read(kit.notebook_id))["values"][kit.slider] == 37

    async def test_a_variable_resolves_to_the_control_it_holds(
        self, channel: WidgetChannel, kit: WidgetKit
    ) -> None:
        settings = await channel.resolve(
            kit.notebook_id, {"threshold": 30, "missing": 1}
        )
        value = await channel.resolve(kit.notebook_id, {"doubled": 1})
        refused = await channel.resolve(kit.notebook_id, {"threshold": 101})

        assert settings == {"threshold": Setting(kit.slider, 30, True)}
        assert value == {}
        assert refused == {"threshold": Setting(kit.slider, 101, False)}

    async def test_a_read_lists_each_open_model_once(
        self, channel: WidgetChannel, kit: WidgetKit
    ) -> None:
        state = await channel.read(kit.notebook_id)

        assert _model(state, kit.model_id)["message"]["method"] == "open"

    async def test_a_read_reflects_a_model_update(
        self, channel: WidgetChannel, kit: WidgetKit
    ) -> None:
        update = protocol.SendModelMessage(
            model_id=protocol.ModelId(kit.model_id),
            message=protocol.ModelUpdate(state={"count": 3}, buffer_paths=()),
            buffers=(),
        )
        await channel.send(kit.notebook_id, update, new_key())

        state = await channel.read(kit.notebook_id)
        assert _model(state, kit.model_id)["message"]["state"]["count"] == 3

    async def test_an_invoke_is_accepted(
        self, channel: WidgetChannel, kit: WidgetKit
    ) -> None:
        invoke = protocol.InvokeFunction(
            namespace=kit.table,
            name="search",
            args={"page_size": 10, "page_number": 0, "query": "b"},
        )

        runtime = await channel.send(kit.notebook_id, invoke, new_key())

        assert runtime.notebook_id == kit.notebook_id

    async def test_a_retry_returns_the_first_answer(
        self, channel: WidgetChannel, kit: WidgetKit
    ) -> None:
        key = new_key()
        request = protocol.SetValues(values={kit.slider: 44})

        first = await channel.send(kit.notebook_id, request, key)
        again = await channel.send(kit.notebook_id, request, key)

        assert again == first

    async def test_a_key_reused_for_another_request_conflicts(
        self, channel: WidgetChannel, kit: WidgetKit
    ) -> None:
        key = new_key()
        await channel.send(
            kit.notebook_id, protocol.SetValues(values={kit.slider: 45}), key
        )

        with pytest.raises(Conflict):
            await channel.send(
                kit.notebook_id, protocol.SetValues(values={kit.slider: 46}), key
            )

    async def test_a_refused_send_reserves_no_key(
        self, channel: WidgetChannel, kit: WidgetKit
    ) -> None:
        key = new_key()
        request = protocol.SetValues(values={kit.slider: 47})
        with pytest.raises(NoRuntime):
            await channel.send(kit.idle_id, request, key)

        runtime = await channel.send(kit.notebook_id, request, key)

        assert runtime.notebook_id == kit.notebook_id

    async def test_a_notebook_without_a_runtime_has_no_widgets(
        self, channel: WidgetChannel, kit: WidgetKit
    ) -> None:
        with pytest.raises(NoRuntime):
            await channel.read(kit.idle_id)
        with pytest.raises(NoRuntime):
            await channel.send(kit.idle_id, protocol.SetValues(values={}), new_key())

    async def test_an_unknown_notebook_is_not_found(
        self, channel: WidgetChannel, kit: WidgetKit
    ) -> None:
        with pytest.raises(NotFound):
            await channel.read(kit.unknown_id)
        with pytest.raises(NotFound):
            await channel.send(kit.unknown_id, protocol.SetValues(values={}), new_key())
