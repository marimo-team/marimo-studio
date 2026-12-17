"""Studio composed for a notebook of the marimo host it runs in."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

import anyio
import httpx
import pytest
from anyio.lowlevel import checkpoint

from marimo_studio._composition import Attached, compose_attached
from marimo_studio._host.keys import RequestKey
from marimo_studio._protocol import protocol
from marimo_studio._serving import serving

from ..live_support import SMALL
from ..upstream.support import FakeHost
from .support import redeem

pytestmark = pytest.mark.anyio


async def settled() -> None:
    """Return once Studio's tasks each wait on the host or a socket."""
    await checkpoint()
    await anyio.wait_all_tasks_blocked()


async def open_panel(attached: Attached) -> None:
    """Open the shell as the dock's panel does: redeem a fresh launch link."""
    link = attached.launch("127.0.0.1")
    parts = urlsplit(link)
    async with httpx.AsyncClient(base_url=f"{parts.scheme}://{parts.netloc}") as http:
        await redeem(http, link)
    await settled()


async def runs_of(
    fake: FakeHost, notebook_id: protocol.NotebookId
) -> list[protocol.Run]:
    snapshot = await fake.notebook(notebook_id)
    return [message.run for message in snapshot.messages("run", protocol.RunMessage)]


async def test_opening_the_panel_leaves_starting_the_runtime_to_marimos_editor(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(SMALL, encoding="utf-8")
    reports: list[str] = []
    async with FakeHost(tmp_path) as fake:
        notebook_id = fake.add_notebook("analysis.py", ("load", "chart"))
        async with compose_attached(
            notebook, fake, serve=serving, framed_by=2718, report=reports.append
        ) as attached:
            await open_panel(attached)
            snapshot = await fake.notebook(notebook_id)

    assert snapshot.messages("runtime", protocol.RuntimeMessage) == ()
    assert snapshot.messages("run", protocol.RunMessage) == ()
    assert reports == []


async def test_opening_the_panel_runs_the_cells_the_editor_has_not_run_once(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(SMALL, encoding="utf-8")
    reports: list[str] = []
    async with FakeHost(tmp_path) as fake:
        notebook_id = fake.add_notebook("analysis.py", ("load", "chart"))
        async with compose_attached(
            notebook, fake, serve=serving, framed_by=2718, report=reports.append
        ) as attached:
            await fake.start_runtime(
                notebook_id, protocol.StartRuntimeRequest(), RequestKey("editor")
            )
            await settled()
            before = await runs_of(fake, notebook_id)
            await open_panel(attached)
            await open_panel(attached)
            runs = await runs_of(fake, notebook_id)

    assert before == []
    assert len(runs) == 1
    assert isinstance(runs[0].origin, protocol.RunCellsOrigin)
    assert runs[0].origin.cell_ids == ("cell-load", "cell-chart")
    assert isinstance(runs[0].state, protocol.RunCompleted)
    assert reports == []
