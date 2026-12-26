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


async def test_opening_the_panel_leaves_starting_the_runtime_to_marimos_editor(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(SMALL, encoding="utf-8")
    async with FakeHost(tmp_path) as fake:
        notebook_id = fake.add_notebook("analysis.py", ("load", "chart"))
        async with compose_attached(
            notebook, fake, serve=serving, framed_by=2718
        ) as attached:
            await open_panel(attached)
            snapshot = await fake.notebook(notebook_id)

    assert snapshot.messages("runtime", protocol.RuntimeMessage) == ()
    assert snapshot.messages("run", protocol.RunMessage) == ()


async def test_opening_the_panel_leaves_cells_that_have_not_run_to_the_author(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(SMALL, encoding="utf-8")
    async with FakeHost(tmp_path) as fake:
        notebook_id = fake.add_notebook("analysis.py", ("load", "chart"))
        async with compose_attached(
            notebook, fake, serve=serving, framed_by=2718
        ) as attached:
            await fake.start_runtime(
                notebook_id, protocol.StartRuntimeRequest(), RequestKey("editor")
            )
            await open_panel(attached)
            snapshot = await fake.notebook(notebook_id)

    assert snapshot.messages("run", protocol.RunMessage) == ()
