"""Controls through the gateway in front of a marimo host.

`marimo-studio open` composition serves the widgets kit's notebook, and its
cells run once. Client A drives the controls through the host surface, and
client B follows the notebook stream on the same surface.
"""

from __future__ import annotations

import html
import json
import os
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

import anyio
import httpx
import msgspec
import pytest

from marimo_studio._composition import Assembly
from marimo_studio._gateway.startup import Ran
from marimo_studio._host.keys import is_own
from marimo_studio._protocol import protocol
from marimo_studio._upstream.marimo import MarimoHost
from marimo_studio._upstream.port import Frame
from marimo_studio._workspace.project_manifest import encode_view_manifest

from ..capabilities.test_widgets_live import outputs_by_cell
from ..capabilities.widgets_support import KIT_NOTEBOOK
from ..live_support import WIDGET_MARIMO, widget_ids
from .asgi_support import published, redeem
from .test_live import served, stream_frames

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.marimo_host,
    pytest.mark.xdist_group("marimo-host"),
    pytest.mark.skipif(os.name != "posix", reason="live hosts are verified on POSIX"),
]

DEADLINE = 60.0
WIDGET_MESSAGE = "studio.widget-message"


@dataclass(frozen=True)
class Kit:
    assembly: Assembly
    notebook_id: protocol.NotebookId
    slider: str
    model_id: str
    table: str

    @property
    def base(self) -> str:
        return f"{self.assembly.url}/notebooks/{self.notebook_id}"

    @property
    def bearer(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {published(self.assembly).record.token}"}


@pytest.fixture
async def kit(tmp_path_factory: pytest.TempPathFactory) -> AsyncIterator[Kit]:
    root = tmp_path_factory.mktemp("widgets-gateway")
    notebook = root / "widgets.py"
    notebook.write_text(KIT_NOTEBOOK, encoding="utf-8")
    async with served(notebook, root / "state", WIDGET_MARIMO) as assembly:
        with anyio.fail_after(120):
            assert isinstance(await assembly.opened[None].wait(), Ran)
        async with MarimoHost.from_record(published(assembly).record) as client:
            notebook_id = await client.resolve(notebook)
            assert notebook_id is not None
            outputs = outputs_by_cell(await client.notebook(notebook_id))
        yield Kit(assembly, notebook_id, *widget_ids(outputs))


@pytest.fixture
async def http(kit: Kit) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        trust_env=False, headers=kit.bearer, timeout=DEADLINE
    ) as client:
        yield client


class Observer:
    """Client B's notebook stream, read in order from its `ready`."""

    def __init__(self, frames: AsyncIterator[Frame]) -> None:
        self._frames = frames
        self.seen: list[Frame] = []

    async def until(self, found: Callable[[Frame], bool]) -> Frame:
        with anyio.fail_after(DEADLINE):
            async for frame in self._frames:
                self.seen.append(frame)
                if found(frame):
                    return frame
        raise AssertionError("The stream ended")


@asynccontextmanager
async def observing(http: httpx.AsyncClient, kit: Kit) -> AsyncGenerator[Observer]:
    async with http.stream("GET", f"{kit.base}/events") as response:
        frames = stream_frames(response)
        async for frame in frames:
            if frame.event == "ready":
                break
        yield Observer(frames)


async def send(
    http: httpx.AsyncClient,
    kit: Kit,
    request: Mapping[str, object],
    key: str | None = None,
    *,
    runtime_id: str | None = None,
) -> httpx.Response:
    return await http.post(
        f"{kit.base}/runtime/studio/widgets/send",
        params={"runtime_id": runtime_id} if runtime_id is not None else None,
        json=request,
        headers={"Idempotency-Key": key or uuid4().hex},
    )


def output_of(text: str) -> Callable[[Frame], bool]:
    return lambda frame: frame.event == "output" and text.encode() in frame.data


def run_of(frame: Frame) -> protocol.Run | None:
    return frame.decode(protocol.RunMessage).run if frame.event == "run" else None


def completed(
    run_id: str | None = None, origin: type | None = None
) -> Callable[[Frame], bool]:
    def found(frame: Frame) -> bool:
        run = run_of(frame)
        return (
            run is not None
            and isinstance(run.state, protocol.RunCompleted)
            and (run_id is None or run.id == run_id)
            and (origin is None or isinstance(run.origin, origin))
        )

    return found


def widget_message(frame: Frame) -> protocol.CustomMessage | None:
    if frame.event != "custom":
        return None
    message = frame.decode(protocol.CustomMessage)
    return message if message.custom.type == WIDGET_MESSAGE else None


def doubled(value: int) -> str:
    return f"<pre class='text-xs'>{value * 2}</pre>"


async def run_cells(
    http: httpx.AsyncClient, kit: Kit, names: tuple[str, ...] = ()
) -> protocol.Run:
    async with MarimoHost.from_record(published(kit.assembly).record) as client:
        cells = (await client.notebook(kit.notebook_id)).messages(
            "cell", protocol.CellMessage
        )
    response = await http.post(
        f"{kit.base}/runtime/runs",
        json={
            "cells": [
                {"id": message.cell.id}
                for message in cells
                if not names or message.cell.name in names
            ]
        },
        headers={"Idempotency-Key": uuid4().hex},
    )
    assert response.status_code == 202, response.text
    return msgspec.json.decode(response.content, type=protocol.Run)


# Controls


async def test_a_slider_change_reruns_its_dependent_for_every_client(
    kit: Kit, http: httpx.AsyncClient
) -> None:
    async with observing(http, kit) as observer:
        response = await send(
            http, kit, {"kind": "set_values", "values": {kit.slider: 55}}
        )
        await observer.until(output_of(doubled(55)))
        run = await observer.until(completed(origin=protocol.RunRuntimeOrigin))

    assert response.status_code == 202, response.text
    runtime = msgspec.json.decode(response.content, type=protocol.Runtime)
    assert run.decode(protocol.RunMessage).run.runtime_id == runtime.id


async def test_a_model_update_reruns_its_dependent(
    kit: Kit, http: httpx.AsyncClient
) -> None:
    update = {
        "kind": "model",
        "model_id": kit.model_id,
        "message": {"kind": "update", "state": {"count": 3}, "buffer_paths": []},
        "buffers": [],
    }
    async with observing(http, kit) as observer:
        response = await send(http, kit, update)
        await observer.until(output_of("<pre class='text-xs'>3</pre>"))

    assert response.status_code == 202, response.text


async def test_a_function_result_arrives_as_a_widget_message_with_the_key(
    kit: Kit, http: httpx.AsyncClient
) -> None:
    key = uuid4().hex
    invoke = {
        "kind": "invoke",
        "namespace": kit.table,
        "name": "search",
        "args": {"page_size": 10, "page_number": 0, "query": "b"},
    }
    async with observing(http, kit) as observer:
        response = await send(http, kit, invoke, key)
        frame = await observer.until(lambda frame: widget_message(frame) is not None)

    assert response.status_code == 202, response.text
    message = widget_message(frame)
    assert message is not None and message.request_id == key
    result = msgspec.convert(message.custom.data, dict[str, Any])["message"]
    assert (result["op"], result["function_call_id"]) == ("function-call-result", key)
    assert result["status"]["code"] == "ok"


async def test_a_kernel_side_model_change_arrives_as_a_widget_message(
    kit: Kit, http: httpx.AsyncClient
) -> None:
    def counter_lifecycle(frame: Frame) -> bool:
        message = widget_message(frame)
        if message is None:
            return False
        change = msgspec.convert(message.custom.data, dict[str, Any])["message"]
        return change["op"] == "model-lifecycle" and change["model_id"] == kit.model_id

    async with observing(http, kit) as observer:
        executed = await http.post(
            f"{kit.base}/runtime/execute",
            json={"code": "counter.widget.count = 9\nNone"},
            headers={"Idempotency-Key": uuid4().hex},
        )
        frame = await observer.until(counter_lifecycle)

    assert executed.status_code == 202, executed.text
    message = widget_message(frame)
    assert message is not None and message.request_id is msgspec.UNSET
    change = msgspec.convert(message.custom.data, dict[str, Any])["message"]
    assert change["message"]["method"] == "update"
    assert change["message"]["state"] == {"count": 9}


async def test_a_read_reflects_a_value_just_set_and_lists_the_open_model(
    kit: Kit, http: httpx.AsyncClient
) -> None:
    await send(http, kit, {"kind": "set_values", "values": {kit.slider: 31}})

    response = await http.get(f"{kit.base}/runtime/studio/widgets")

    assert response.status_code == 200, response.text
    state = msgspec.json.decode(response.content)
    assert state["values"][kit.slider] == 31
    assert kit.model_id in [model["model_id"] for model in state["models"]]


async def test_a_retry_changes_nothing_and_another_request_conflicts(
    kit: Kit, http: httpx.AsyncClient
) -> None:
    key = uuid4().hex
    request = {"kind": "set_values", "values": {kit.slider: 61}}
    async with observing(http, kit) as observer:
        first = await send(http, kit, request, key)
        await observer.until(completed(origin=protocol.RunRuntimeOrigin))
        again = await send(http, kit, request, key)
        # Runs execute in order, so a rerun the retry caused would complete
        # before this one.
        barrier = await run_cells(http, kit, ("table_cell",))
        observer.seen.clear()
        await observer.until(completed(barrier.id))
        conflict = await send(
            http, kit, {"kind": "set_values", "values": {kit.slider: 62}}, key
        )

    assert (first.status_code, again.status_code) == (202, 202)
    assert again.content == first.content
    origins = {
        type(run.origin)
        for frame in observer.seen
        if (run := run_of(frame)) is not None
    }
    assert origins == {protocol.RunCellsOrigin}
    assert conflict.status_code == 409


async def test_a_restart_refuses_the_old_runtime_and_accepts_the_new_one(
    kit: Kit, http: httpx.AsyncClient
) -> None:
    async with observing(http, kit) as observer:
        first = await send(
            http, kit, {"kind": "set_values", "values": {kit.slider: 12}}
        )
        previous = msgspec.json.decode(first.content, type=protocol.Runtime)
        restart = await http.post(
            f"{kit.base}/runtime/restart",
            headers={"Idempotency-Key": uuid4().hex},
        )
        assert restart.status_code == 202, restart.text
        replaced = msgspec.json.decode(restart.content, type=protocol.Runtime)
        await observer.until(
            lambda frame: (
                frame.event == "runtime"
                and (runtime := frame.decode(protocol.RuntimeMessage).runtime).id
                == replaced.id
                and isinstance(runtime.state, protocol.RuntimeReady)
            )
        )
        rerun = await run_cells(http, kit)
        await observer.until(completed(rerun.id))
        async with MarimoHost.from_record(published(kit.assembly).record) as client:
            outputs = outputs_by_cell(await client.notebook(kit.notebook_id))
        slider, _model_id, _table = widget_ids(outputs)
        stale = await send(
            http,
            kit,
            {"kind": "set_values", "values": {slider: 91}},
            runtime_id=previous.id,
        )
        assert stale.status_code == 409, stale.text
        response = await send(
            http,
            kit,
            {"kind": "set_values", "values": {slider: 70}},
            runtime_id=replaced.id,
        )
        await observer.until(output_of(doubled(70)))

    assert response.status_code == 202, response.text
    assert (
        msgspec.json.decode(response.content, type=protocol.Runtime).id == replaced.id
    )


# What other clients see


async def test_emulation_reaches_another_client_only_as_the_run_it_causes(
    kit: Kit, http: httpx.AsyncClient
) -> None:
    async with observing(http, kit) as observer:
        value = await http.get(
            f"{kit.base}/studio/values/doubled",
            params={"accept": "application/json"},
        )
        response = await send(
            http, kit, {"kind": "set_values", "values": {kit.slider: 42}}
        )
        caused = await observer.until(completed(origin=protocol.RunRuntimeOrigin))

    assert (value.status_code, response.status_code) == (200, 202)
    run_id = caused.decode(protocol.RunMessage).run.id
    events = {frame.event.split(".")[0] for frame in observer.seen}
    assert "marimo" not in events
    assert "attachment" not in events
    runs = {run.id for frame in observer.seen if (run := run_of(frame)) is not None}
    assert runs == {run_id}
    for frame in observer.seen:
        if frame.event in {"execution", "output", "console"}:
            assert not is_own(msgspec.json.decode(frame.data).get("request_id") or "")
    executions = {
        frame.decode(protocol.ExecutionMessage).execution.run_id
        for frame in observer.seen
        if frame.event == "execution"
    }
    assert executions == {run_id}


async def test_a_widget_read_reaches_no_other_client(
    kit: Kit, http: httpx.AsyncClient
) -> None:
    async with observing(http, kit) as observer:
        read = await http.get(f"{kit.base}/runtime/studio/widgets")
        # Runs execute in order, and this cell holds no control, so every
        # event the read caused arrives before this run completes.
        barrier = await run_cells(http, kit, ("threshold_out",))
        await observer.until(completed(barrier.id))

    assert read.status_code == 200, read.text
    runs = {run.id for frame in observer.seen if (run := run_of(frame)) is not None}
    assert runs == {barrier.id}
    rerun = {
        frame.decode(protocol.ExecutionMessage).execution.cell_id
        for frame in observer.seen
        if frame.event == "execution"
    }
    # A cell that reruns clears its controls, which every client must hear.
    cleared = [{"op": "remove-ui-elements", "cell_id": cell} for cell in rerun]
    messages = [
        msgspec.convert(message.custom.data, dict[str, Any])["message"]
        for frame in observer.seen
        if (message := widget_message(frame)) is not None
    ]
    assert [message for message in messages if message not in cleared] == []


# What a page reads

COMPOSITES = """# /// script
# [tool.marimo-studio]
# default = "panel"
# ///

import marimo

app = marimo.App()


@app.cell
def setup():
    import json

    import anywidget
    import marimo as mo
    import traitlets

    class Counter(anywidget.AnyWidget):
        _esm = "export default { render() {} };"
        count = traitlets.Int(0).tag(sync=True)

        def __deepcopy__(self, memo):
            return Counter(count=self.count)

    def slider():
        return mo.ui.slider(0, 10)

    def counter():
        return mo.ui.anywidget(Counter())

    return counter, json, mo, slider


@app.cell
def panel(counter, mo, slider):
    array = mo.ui.array([slider(), mo.ui.array([counter()])])
    label, called, stat, tabbed, cell = (slider() for _ in range(5))
    listed = counter()
    shown = [
        array,
        mo.ui.checkbox(label=f"{label}"),
        mo.callout(called),
        mo.stat(1, slot=stat),
        mo.ui.tabs({"One": tabbed}),
        mo.ui.table([{"control": cell}]),
        [listed],
        mo.plain_text("<marimo-ui-element object-id='hidden'>"),
    ]
    sliders = [array[0], label, called, stat, tabbed, cell]
    counters = [array[1][0], listed]
    mo.vstack(shown)
    return counters, sliders


@app.cell
def hidden(counter, mo, slider):
    unseen = slider()
    mo.vstack([unseen, counter()])
    return (unseen,)


@app.cell
def ids(counters, json, mo, sliders, unseen):
    mo.plain_text(
        json.dumps(
            {
                "sliders": [slider._id for slider in sliders],
                "models": [counter.widget._model_id for counter in counters],
                "unseen": unseen._id,
            }
        )
    )
    return


if __name__ == "__main__":
    app.run()
"""


async def test_a_page_reads_every_control_marimo_nests_in_its_outputs(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "composites.py"
    notebook.write_text(COMPOSITES, encoding="utf-8")
    project = tmp_path / "studio" / "composites" / "panel"
    project.mkdir(parents=True)
    (project / "view.toml").write_text(
        encode_view_manifest("marimo-studio/vanilla", ()), encoding="utf-8"
    )
    (project / "index.html").write_text(
        "<!doctype html><html><head><title>Panel</title></head><body>"
        '<main id="app-shell"><marimo-cell name="panel"></marimo-cell></main>'
        "</body></html>",
        encoding="utf-8",
    )
    async with served(notebook, tmp_path / "state", WIDGET_MARIMO) as assembly:
        with anyio.fail_after(120):
            assert isinstance(await assembly.opened[None].wait(), Ran)
        async with MarimoHost.from_record(published(assembly).record) as client:
            notebook_id = await client.resolve(notebook)
            assert notebook_id is not None
            outputs = outputs_by_cell(await client.notebook(notebook_id))
        text = html.unescape(outputs["ids"])
        ids = json.loads(text[text.index("{") : text.rindex("}") + 1])
        path = f"notebooks/{notebook_id}/runtime/studio/widgets"
        (link,) = assembly.views
        async with (
            httpx.AsyncClient(trust_env=False, timeout=DEADLINE) as host,
            httpx.AsyncClient(
                base_url=link.origin, trust_env=False, timeout=DEADLINE
            ) as page,
        ):
            sent = await host.post(
                f"{assembly.url}/{path}/send",
                json={
                    "kind": "set_values",
                    "values": {name: 5 for name in [*ids["sliders"], ids["unseen"]]},
                },
                headers={
                    "Authorization": f"Bearer {published(assembly).record.token}",
                    "Idempotency-Key": uuid4().hex,
                },
            )
            assert (await redeem(page, link.url)).status_code == 204
            read = await page.get(f"/panel/api/marimo/v1/{path}")

    assert sent.status_code == 202, sent.text
    assert read.status_code == 200, read.text
    state = msgspec.json.decode(read.content, type=protocol.WidgetState)
    assert state.values == dict.fromkeys(ids["sliders"], 5)
    models: dict[str, Any] = {model["model_id"]: model for model in state.models}
    # Each counter names its layout, a model of its own.
    layouts = {models[name]["message"]["state"]["layout"] for name in ids["models"]}
    assert set(models) == {
        *ids["models"],
        *(layout.removeprefix("IPY_MODEL_") for layout in layouts),
    }
