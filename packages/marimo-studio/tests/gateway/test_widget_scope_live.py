"""What a page reaches of the controls it shows and of those it does not, on a
marimo host, under `open` and under `serve`.

One reader opens two views of a notebook. `panel` shows the cell `held`, which
renders a control of each kind. `other` shows only the cell `word`, and tries
to reach the same controls by the ids `panel` learned.
"""

from __future__ import annotations

import html
import json
import os
import re
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

import anyio
import httpx
import msgspec
import pytest

from marimo_studio._composition import compose_host, compose_readers
from marimo_studio._protocol import protocol
from marimo_studio._serving import serving
from marimo_studio._upstream.port import Frame, Launch
from marimo_studio._workspace.project_manifest import encode_view_manifest

from ..live_support import WIDGET_MARIMO, environment
from .asgi_support import page_headers, redeem
from .test_live import stream_frames

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.marimo_host,
    pytest.mark.xdist_group("marimo-host"),
    pytest.mark.skipif(os.name != "posix", reason="live hosts are verified on POSIX"),
]

DEADLINE = 120.0
NOTEBOOK = """# /// script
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
        note = traitlets.Unicode("SECRET-MODEL").tag(sync=True)
        inner = traitlets.Unicode("").tag(sync=True)

    return Counter, json, mo


@app.cell
def held(Counter, json, mo):
    child = Counter()
    level = mo.ui.slider(0, 10)
    listed = mo.ui.array([mo.ui.slider(0, 10)])
    named = mo.ui.dictionary({"one": mo.ui.slider(0, 10)})
    rows = mo.ui.table([{"word": "SECRET-ROW"}])
    counter = mo.ui.anywidget(Counter(inner=f"anywidget:{child._model_id}"))
    later = mo.lazy(lambda: mo.ui.slider(0, 10))
    ids = {
        "level": level._id,
        "listed": listed[0]._id,
        "named": named["one"]._id,
        "rows": rows._id,
        "later": later._id,
        "counter": counter.widget._model_id,
        "child": child._model_id,
    }
    mo.vstack([
        level, listed, named, rows, counter, later,
        mo.plain_text("IDS" + json.dumps(ids) + "END"),
    ])
    return


@app.cell
def word(mo):
    mo.plain_text("a word")
    return


if __name__ == "__main__":
    app.run()
"""

ECHO = """# /// script
# [tool.marimo-studio]
# default = "panel"
# ///

import marimo

app = marimo.App()


@app.cell
def setup():
    import time

    import marimo as mo
    return mo, time


@app.cell
def defined(mo):
    level = mo.ui.slider(0, 10)
    return (level,)


@app.cell
def held(level, mo, time):
    time.sleep(0.2)
    mo.vstack([level, mo.plain_text(f"AT {level.value} {level._id}")])
    return


@app.cell
def word(mo):
    mo.plain_text("a word")
    return


if __name__ == "__main__":
    app.run()
"""
"""A cell that shows a slider and runs again each time it moves."""


@dataclass
class Page:
    """One view's page: its session, and the notebook its catalog names."""

    http: httpx.AsyncClient
    view: str
    headers: dict[str, str]
    notebook: str = ""

    @property
    def api(self) -> str:
        return f"/{self.view}/api/marimo/v1"

    async def catalog(self) -> None:
        async with self.http.stream(
            "GET", f"{self.api}/events", headers=self.headers
        ) as response:
            async for frame in stream_frames(response):
                if frame.event == "notebook":
                    message = frame.decode(protocol.NotebookMessage)
                    self.notebook = message.notebook.id
                    return

    @asynccontextmanager
    async def stream(self, cursor: str | None = None) -> AsyncGenerator[Stream]:
        headers = {**self.headers, **({"Last-Event-ID": cursor} if cursor else {})}
        path = f"{self.api}/notebooks/{self.notebook}/events"
        async with self.http.stream("GET", path, headers=headers) as response:
            assert response.status_code == 200
            stream = Stream(stream_frames(response))
            await stream.until("ready")
            yield stream

    async def send(self, request: dict[str, Any], key: str = "") -> httpx.Response:
        return await self.http.post(
            f"{self.api}/notebooks/{self.notebook}/runtime/studio/widgets/send",
            json=request,
            headers={**self.headers, "Idempotency-Key": key or uuid4().hex},
        )

    async def state(self) -> protocol.WidgetState:
        read = await self.http.get(
            f"{self.api}/notebooks/{self.notebook}/runtime/studio/widgets",
            headers=self.headers,
        )
        assert read.status_code == 200, read.text
        return msgspec.json.decode(read.content, type=protocol.WidgetState)

    async def run(self, cell: protocol.Cell) -> None:
        response = await self.http.post(
            f"{self.api}/notebooks/{self.notebook}/runtime/runs",
            json={"cells": [{"id": cell.id}]},
            headers={**self.headers, "Idempotency-Key": uuid4().hex},
        )
        assert response.status_code == 202, response.text


class Stream:
    def __init__(self, frames: AsyncIterator[Frame]) -> None:
        self._frames = frames
        self.seen: list[Frame] = []

    @property
    def cursor(self) -> str:
        return next(frame.id for frame in reversed(self.seen) if frame.id is not None)

    @property
    def text(self) -> str:
        return b"".join(frame.data for frame in self.seen).decode()

    @property
    def widget_messages(self) -> set[str]:
        """The kinds of widget message the page heard."""
        return {
            msgspec.json.decode(frame.data)["custom"]["data"]["message"]["op"]
            for frame in self.seen
            if frame.event == "custom"
        }

    async def until(self, event: str, text: str = "") -> Frame:
        with anyio.fail_after(DEADLINE):
            async for frame in self._frames:
                self.seen.append(frame)
                if frame.event == event and text in frame.data.decode():
                    return frame
        raise AssertionError("The stream ended")

    def cell(self, name: str) -> protocol.Cell:
        cells = [
            frame.decode(protocol.CellMessage).cell
            for frame in self.seen
            if frame.event == "cell"
        ]
        return next(cell for cell in cells if cell.name == name)


def project(root: Path, source: str) -> Path:
    notebook = root / "scope.py"
    notebook.write_text(source, encoding="utf-8")
    for view, cell in (("panel", "held"), ("other", "word")):
        folder = root / "studio" / "scope" / view
        folder.mkdir(parents=True)
        (folder / "view.toml").write_text(
            encode_view_manifest(
                "marimo-studio/vanilla", ("run", "controls", "values")
            ),
            encoding="utf-8",
        )
        (folder / "index.html").write_text(
            "<!doctype html><html><head><title>Scope</title></head><body>"
            f'<main id="app-shell"><marimo-cell name="{cell}"></marimo-cell></main>'
            "</body></html>",
            encoding="utf-8",
        )
    return notebook


@asynccontextmanager
async def opened(
    root: Path, served: str, source: str = NOTEBOOK
) -> AsyncGenerator[tuple[Page, Page]]:
    """The two pages of one reader, served by `open` or `serve`."""
    notebook = project(root, source)
    launch = Launch(WIDGET_MARIMO, environment=environment(root / "state"))
    async with AsyncExitStack() as stack:

        def client(origin: str) -> httpx.AsyncClient:
            return httpx.AsyncClient(base_url=origin, trust_env=False, timeout=DEADLINE)

        pages: list[Page] = []
        if served == "open":
            assembly = await stack.enter_async_context(
                compose_host(notebook, launch, serve=serving)
            )
            for name in ("panel", "other"):
                (link,) = [link for link in assembly.views if link.view == name]
                http = await stack.enter_async_context(client(link.origin))
                assert (await redeem(http, link.url)).status_code == 204
                pages.append(Page(http, name, page_headers(link.origin)))
        else:
            readers = await stack.enter_async_context(
                compose_readers(
                    notebook,
                    launch,
                    host="127.0.0.1",
                    port=0,
                    origin=None,
                    base="",
                    password=None,
                    limit=1,
                    idle=60,
                    copy_limit=1_000_000,
                )
            )
            serve = serving(readers.listener.app, readers.listener.sock)
            await stack.enter_async_context(serve)
            origin = readers.url.rstrip("/")
            http = await stack.enter_async_context(client(origin))
            for name in ("panel", "other"):
                page = await http.get(f"/{name}/", headers={"Sec-Fetch-Site": "none"})
                assert page.status_code == 200
                pages.append(Page(http, name, page_headers(origin)))
        for page in pages:
            await page.catalog()
        panel, other = pages
        assert panel.notebook == other.notebook
        yield panel, other


def ids_in(output: Frame) -> dict[str, str]:
    data = output.decode(protocol.OutputMessage).output.media
    assert data is not None
    text = html.unescape(data.data)
    return json.loads(text[text.index("IDS{") + 3 : text.index("}END") + 1])


def move(control: str) -> dict[str, Any]:
    return {"kind": "set_values", "values": {control: 5}}


def hides(response: httpx.Response) -> bool:
    """Whether the gateway refused a request to a control the view does not show."""
    problem = msgspec.json.decode(response.content, type=protocol.Problem)
    return isinstance(problem, protocol.ForbiddenProblem) and str(
        problem.detail
    ).startswith("This view does not show the ")


def requests(ids: dict[str, str]) -> dict[str, dict[str, Any]]:
    """A request to each control and model `ids` names."""

    def update(model: str, **state: object) -> dict[str, Any]:
        message = {"kind": "update", "state": state, "buffer_paths": []}
        return {"kind": "model", "model_id": model, "message": message, "buffers": []}

    search = {"page_size": 10, "page_number": 0}
    return {
        "a control": move(ids["level"]),
        "a control in an array": move(ids["listed"]),
        "a control in a dictionary": move(ids["named"]),
        "a widget": update(ids["counter"], count=3),
        "a widget inside a widget": update(ids["child"], count=4),
        "a table's function": {
            "kind": "invoke",
            "namespace": ids["rows"],
            "name": "search",
            "args": search,
        },
        "mo.lazy": {
            "kind": "invoke",
            "namespace": ids["later"],
            "name": "load",
            "args": {},
        },
    }


@pytest.mark.parametrize("served", ["open", "serve"])
async def test_a_page_reaches_every_widget_it_shows_and_no_other(
    tmp_path: Path, served: str
) -> None:
    async with (
        opened(tmp_path, served) as (panel, other),
        panel.stream() as shown,
        other.stream() as hidden,
    ):
        # Both streams start before or while the cells run once.
        found = next(
            (frame for frame in shown.seen if b"}END" in frame.data), None
        ) or await shown.until("output", "}END")
        ids = ids_in(found)
        if "a word" not in hidden.text:
            await hidden.until("output", "a word")
        before = shown.cursor

        for name, request in requests(ids).items():
            assert hides(await other.send(request)), name
        # A page reads the widget state when it opens, which names inner widgets.
        await panel.state()
        for name, request in requests(ids).items():
            sent = await panel.send(request)
            assert sent.status_code == 202, (name, sent.text)

        # The page gets the row it searched for and the slider mo.lazy loads.
        await shown.until("custom", "SECRET-ROW")
        loaded = await shown.until("custom", '"html"')
        (inner,) = re.findall(r"object-id=.*?([\w-]+)", loaded.data.decode())
        assert (await panel.send(move(inner))).status_code == 202
        assert hides(await other.send(move(inner)))

        state = await panel.state()
        for control in ("level", "listed", "named"):
            assert state.values[ids[control]] == 5
        models: dict[str, Any] = {model["model_id"]: model for model in state.models}
        assert {ids["counter"], ids["child"]} <= set(models)
        assert models[ids["child"]]["message"]["state"]["count"] == 4
        assert await other.state() == protocol.WidgetState(
            runtime_id=state.runtime_id, values={}, models=()
        )

        # A run of the cell both pages follow marks the end of what they heard.
        await panel.run(shown.cell("word"))
        await hidden.until("output", "a word")
        async with other.stream(before) as again, panel.stream(before) as resumed:
            for heard in (hidden, again):
                assert "SECRET" not in heard.text
                assert heard.widget_messages <= {"remove-ui-elements"}
            assert "SECRET-ROW" in resumed.text

        # The cell runs again: marimo gives its controls the same ids.
        await panel.run(shown.cell("held"))
        renewed = ids_in(await shown.until("output", "}END"))
        assert renewed["level"] == ids["level"]
        assert renewed["counter"] != ids["counter"]
        await panel.state()
        for name, request in requests(renewed).items():
            assert hides(await other.send(request)), name
            if name != "mo.lazy":
                assert (await panel.send(request)).status_code == 202, name
        # What mo.lazy loaded belongs to the run that is gone.
        assert hides(await panel.send(move(inner)))
        assert set(ids[name] for name in ("counter", "child")).isdisjoint(
            model["model_id"] for model in (await panel.state()).models
        )
        assert (await other.state()).models == ()


async def test_a_control_moves_while_the_cell_that_shows_it_runs_again(
    tmp_path: Path,
) -> None:
    async with (
        opened(tmp_path, "open", ECHO) as (panel, other),
        panel.stream() as shown,
    ):
        first = next((f for f in shown.seen if b"AT 0" in f.data), None)
        first = first or await shown.until("output", "AT 0")
        found = re.search(r"AT 0 ([\w-]+)", first.data.decode())
        assert found is not None
        level = found[1]

        for value in range(1, 11):
            moved = {"kind": "set_values", "values": {level: value}}
            assert (await panel.send(moved)).status_code == 202, value
            assert level in (await panel.state()).values, value
            assert hides(await other.send(moved)), value
        await shown.until("output", "AT 10")
