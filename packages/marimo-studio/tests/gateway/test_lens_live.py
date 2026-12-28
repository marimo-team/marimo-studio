"""The notebook's Lens dock through the gateway in front of marimo
hosts, one whose kernel has marimo-lens and one whose kernel lacks it.

`marimo-studio open` composition serves a folder with one notebook. Its
runtime starts and its cells run once, so marimo mounts the notebook's
automatic Lens where the kernel has marimo-lens. A client reads the dock on
the host surface while another follows the notebook stream there.
"""

from __future__ import annotations

import os
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import anyio
import httpx
import msgspec
import pytest

from marimo_studio._gateway.startup import Ran
from marimo_studio._host.keys import is_own, new_shared_key
from marimo_studio._protocol import protocol
from marimo_studio._upstream.marimo import MarimoHost
from marimo_studio._upstream.port import Frame
from marimo_studio._workspace.project_manifest import encode_view_manifest

from ..live_support import MARIMO
from .asgi_support import published, redeem
from .test_live import served, stream_frames

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.marimo_host,
    pytest.mark.xdist_group("marimo-host"),
    pytest.mark.skipif(os.name != "posix", reason="live hosts are verified on POSIX"),
]

DEADLINE = 120.0
LENS_MARIMO = (*MARIMO[:-1], "--with", "marimo-lens==0.2.4", "marimo")
NOTEBOOK = """import marimo

app = marimo.App()


@app.cell
def summary():
    import marimo as mo

    total = 42
    mo.md(f"Total: **{total}**")
    return


if __name__ == "__main__":
    app.run()
"""


@dataclass(frozen=True)
class Kit:
    base: str
    bearer: dict[str, str]
    runtime: protocol.Runtime
    cells: tuple[protocol.Cell, ...]


@asynccontextmanager
async def started(root: Path, command: tuple[str, ...]) -> AsyncGenerator[Kit]:
    """The notebook served by `command`, its runtime started and its cells
    run once."""
    directory = root / "notebooks"
    directory.mkdir()
    notebook = directory / "summary.py"
    notebook.write_text(NOTEBOOK, encoding="utf-8")
    async with served(directory, root / "state", command) as assembly:
        record = published(assembly).record
        # The client drives the notebook through the gateway as any client
        # does, so its runs reach the streams the gateway relays.
        async with MarimoHost.from_record(record) as client:
            notebook_id = await client.resolve(notebook)
            assert notebook_id is not None
            runtime = (
                await client.start_runtime(
                    notebook_id, protocol.StartRuntimeRequest(), new_shared_key()
                )
            ).runtime
            cells = tuple(
                message.cell
                for message in (await client.notebook(notebook_id)).messages(
                    "cell", protocol.CellMessage
                )
            )
            run = await client.run(
                notebook_id,
                protocol.RunRequest(
                    cells=tuple(protocol.RequestedCell(id=cell.id) for cell in cells)
                ),
                new_shared_key(),
            )
            with anyio.fail_after(DEADLINE):
                await client.follow_run(notebook_id, run.id)
        yield Kit(
            f"{record.url}/notebooks/{notebook_id}",
            {"Authorization": f"Bearer {record.token}"},
            runtime,
            cells,
        )


@pytest.fixture(scope="module")
async def lens_kit(tmp_path_factory: pytest.TempPathFactory) -> AsyncIterator[Kit]:
    async with started(tmp_path_factory.mktemp("lens-gateway"), LENS_MARIMO) as kit:
        yield kit


@pytest.fixture(scope="module")
async def bare_kit(tmp_path_factory: pytest.TempPathFactory) -> AsyncIterator[Kit]:
    async with started(tmp_path_factory.mktemp("lens-bare"), MARIMO) as kit:
        yield kit


@pytest.fixture(params=["with marimo-lens", "without marimo-lens"])
def kit(request: pytest.FixtureRequest) -> Kit:
    name = "lens_kit" if request.param == "with marimo-lens" else "bare_kit"
    return request.getfixturevalue(name)


@asynccontextmanager
async def client(kit: Kit) -> AsyncGenerator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        trust_env=False, headers=kit.bearer, timeout=DEADLINE
    ) as http:
        yield http


async def test_a_read_answers_the_lens_widget_of_the_runtime(lens_kit: Kit) -> None:
    async with client(lens_kit) as http:
        response = await http.get(f"{lens_kit.base}/studio/lens")

    assert response.status_code == 200, response.text
    dock = msgspec.json.decode(response.content, type=protocol.LensDock)
    assert dock.runtime_id == lens_kit.runtime.id
    assert dock.installed
    assert dock.media is not None
    assert dock.media.mimetype == "text/html"
    assert "<marimo-anywidget" in dock.media.data


async def test_a_page_reads_the_state_of_the_lens_it_mounts(tmp_path: Path) -> None:
    # The page shows no cell, and the automatic Lens belongs to `summary`.
    notebook = tmp_path / "summary.py"
    notebook.write_text(
        '# /// script\n# [tool.marimo-studio]\n# default = "page"\n# ///\n\n'
        + NOTEBOOK,
        encoding="utf-8",
    )
    project = tmp_path / "studio" / "summary" / "page"
    project.mkdir(parents=True)
    (project / "view.toml").write_text(
        encode_view_manifest("marimo-studio/vanilla", ("controls",)), encoding="utf-8"
    )
    (project / "index.html").write_text(
        "<!doctype html><html><head><title>Page</title></head>"
        '<body><main id="app-shell"></main></body></html>',
        encoding="utf-8",
    )
    async with served(notebook, tmp_path / "state", LENS_MARIMO) as assembly:
        with anyio.fail_after(DEADLINE):
            assert isinstance(await assembly.opened[None].wait(), Ran)
        async with MarimoHost.from_record(published(assembly).record) as host:
            notebook_id = await host.resolve(notebook)
        (link,) = assembly.views
        async with httpx.AsyncClient(
            base_url=link.origin, trust_env=False, timeout=DEADLINE
        ) as page:
            assert (await redeem(page, link.url)).status_code == 204
            api = f"/page/api/marimo/v1/notebooks/{notebook_id}"
            lens = await page.get(f"{api}/studio/lens")
            read = await page.get(f"{api}/runtime/studio/widgets")

    assert lens.status_code == 200, lens.text
    assert read.status_code == 200, read.text
    dock = msgspec.json.decode(lens.content, type=protocol.LensDock)
    state = msgspec.json.decode(read.content, type=protocol.WidgetState)
    assert dock.media is not None
    # The Lens names its layout, a model of its own.
    models = [str(model["model_id"]) for model in state.models]
    assert len([model for model in models if model in dock.media.data]) == 1
    assert len(models) == 2


async def test_a_runtime_without_marimo_lens_answers_that_it_cannot_import_it(
    bare_kit: Kit,
) -> None:
    async with client(bare_kit) as http:
        response = await http.get(f"{bare_kit.base}/studio/lens")

    assert response.status_code == 200, response.text
    assert msgspec.json.decode(
        response.content, type=protocol.LensDock
    ) == protocol.LensDock(installed=False, media=None, runtime_id=bare_kit.runtime.id)


async def test_a_lens_read_reaches_no_other_client(kit: Kit) -> None:
    seen: list[Frame] = []
    async with (
        client(kit) as http,
        http.stream("GET", f"{kit.base}/events") as observed,
    ):
        observer = stream_frames(observed)
        async for frame in observer:
            if frame.event == "ready":
                break
        read = await http.get(f"{kit.base}/studio/lens")
        # Runs execute in order, so every event the read caused arrives
        # before this run of the client's own completes.
        barrier = await http.post(
            f"{kit.base}/runtime/runs",
            json={"cells": [{"id": cell.id} for cell in kit.cells]},
            headers={"Idempotency-Key": uuid4().hex},
        )
        assert barrier.status_code == 202, barrier.text
        run_id = msgspec.json.decode(barrier.content, type=protocol.Run).id
        with anyio.fail_after(DEADLINE):
            async for frame in observer:
                seen.append(frame)
                if frame.event == "run":
                    run = frame.decode(protocol.RunMessage).run
                    if run.id == run_id and isinstance(
                        run.state, protocol.RunCompleted
                    ):
                        break

    assert read.status_code == 200, read.text
    runs = {
        frame.decode(protocol.RunMessage).run.id
        for frame in seen
        if frame.event == "run"
    }
    assert runs == {run_id}
    for frame in seen:
        if frame.event in {"run", "execution", "output", "console"}:
            assert not is_own(msgspec.json.decode(frame.data).get("request_id") or "")
    scratch = [
        frame
        for frame in seen
        if frame.event == "execution"
        and frame.decode(protocol.ExecutionMessage).execution.cell_id is None
    ]
    assert scratch == []
