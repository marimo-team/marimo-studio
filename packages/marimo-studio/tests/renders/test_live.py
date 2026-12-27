"""Typst and LaTeX views render from a marimo host's results.

`compose_host` opens a notebook with a value, a matplotlib figure, and a
cell that shows a figure, and serves a view that reads all three. The test
follows the view's stream as its page does, fetches the PDF, and reads its
text with `pdftotext`. The producer stamps each run with the clock, so a
rerun shows a new stamp, and a mode file beside the notebook makes the next
run's results ones the template cannot render.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

import anyio
import httpx
import pytest

from marimo_studio._composition import compose_host
from marimo_studio._providers.builtin.latex import provider as latex
from marimo_studio._providers.builtin.typst import provider as typst
from marimo_studio._serving import serving
from marimo_studio._upstream.port import FrameReader, Launch
from marimo_studio._workspace.project_manifest import encode_view_manifest

from ..gateway.asgi_support import page_headers, published, redeem
from ..live_support import KERNEL_MARIMO, environment
from ..provider_test_support import provider_starter_context

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.marimo_host,
    pytest.mark.xdist_group("marimo-host"),
    pytest.mark.skipif(os.name != "posix", reason="live hosts are verified on POSIX"),
    pytest.mark.skipif(
        shutil.which("pdftotext") is None,
        reason="pdftotext from poppler reads the rendered PDF's text",
    ),
]

DEADLINE = 180.0

NOTEBOOK = """# /// script
# requires-python = ">=3.12"
#
# [tool.marimo-studio]
# default = "paper"
# ///

import marimo

app = marimo.App()


@app.cell
def producer():
    import pathlib
    import time

    _mode = pathlib.Path(__file__).with_name("mode.txt")
    report = {
        "stamp": time.time_ns() // 1000,
        "broken": _mode.exists() and _mode.read_text() == "broken",
    }
    return (report,)


@app.cell
def chart():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    figure, _axes = plt.subplots(figsize=(4, 2))
    _axes.plot([1, 2, 3], [3, 1, 2])
    _axes.set_title("Occupancy figure")
    return (figure,)


@app.cell
def sketch():
    import matplotlib.pyplot as _plt

    _sketch, _axes = _plt.subplots(figsize=(2, 1))
    _axes.bar(["a", "b"], [1, 2])
    _sketch
    return


if __name__ == "__main__":
    app.run()
"""

TYPST = """#import "marimo.typ": marimo_cell, marimo_output, marimo_value
= Report
Stamp: #marimo_value("report.stamp", default: 0)
#if marimo_value("report.broken", default: false) { panic("The report is broken") }

#marimo_output("figure", width: 60%)

#marimo_cell("sketch", width: 30%)
"""

LATEX = r"""\documentclass{article}
\usepackage{marimo}
\begin{document}
Stamp: \marimovalue[0]{report.stamp}

\marimographics[width=0.6\linewidth]{figure}

\marimocell[width=0.3\linewidth]{sketch}
\end{document}
"""


@dataclass(frozen=True)
class Page:
    """A view page's session on its view's origin, and a client of the host
    surface."""

    http: httpx.AsyncClient
    host: httpx.AsyncClient
    view: str
    token: str
    notebook: Path

    @property
    def headers(self) -> dict[str, str]:
        return page_headers(str(self.http.base_url))

    async def pdf_text(self, render: dict[str, Any]) -> str:
        bundle = render["bundle"]
        assert isinstance(bundle, dict)
        (file,) = (item for item in bundle["files"] if item["path"] == bundle["main"])
        response = await self.http.get(
            f"/{self.view}/{file['url']}", headers=self.headers
        )
        assert response.status_code == 200
        return await anyio.to_thread.run_sync(_text, response.content)

    async def run(self, cell: str) -> None:
        """Run `cell` as a client other than the page."""
        bearer = {"Authorization": f"Bearer {self.token}"}
        catalog = await _until_ready(self.host, "/api/marimo/v1/events", bearer)
        (notebook,) = [item["notebook"]["id"] for item in catalog if "notebook" in item]
        stream = await _until_ready(
            self.host, f"/api/marimo/v1/notebooks/{notebook}/events", bearer
        )
        (cell_id,) = [
            item["cell"]["id"]
            for item in stream
            if "cell" in item and item["cell"]["name"] == cell
        ]
        response = await self.host.post(
            f"/api/marimo/v1/notebooks/{notebook}/runtime/runs",
            json={"cells": [{"id": cell_id}]},
            headers={**bearer, "Idempotency-Key": str(uuid4())},
        )
        assert response.status_code == 202, response.text


def _text(pdf: bytes) -> str:
    return subprocess.run(
        ["pdftotext", "-", "-"], input=pdf, capture_output=True, check=True
    ).stdout.decode()


async def _until_ready(
    http: httpx.AsyncClient, path: str, headers: dict[str, str]
) -> list[dict[str, Any]]:
    data: list[dict[str, Any]] = []
    reader = FrameReader()
    async with http.stream("GET", path, headers=headers) as response:
        assert response.status_code == 200
        async for chunk in response.aiter_raw():
            for frame in reader.feed(chunk):
                if frame.event == "ready":
                    return data
                data.append(json.loads(frame.data))
    raise AssertionError(f"{path} ended before ready")


class Renders:
    """The `render` records of a view's stream, as its page receives them."""

    def __init__(self, response: httpx.Response) -> None:
        self._chunks = response.aiter_raw()
        self._reader = FrameReader()
        self._pending: list[dict[str, Any]] = []

    async def until(
        self, status: str, producers: dict[str, str] | None = None
    ) -> dict[str, Any]:
        """The next render in `status`. With `producers`, the next one whose
        bundle reads each target from the cell `producers` names for it.

        A view can render before every producer cell has run, so its first
        ready bundle may read fewer values than the finished notebook binds.
        """
        with anyio.fail_after(DEADLINE):
            while True:
                while self._pending:
                    render = self._pending.pop(0)
                    state = render["state"]
                    assert isinstance(state, dict)
                    if state["status"] == status and (
                        producers is None or producers_of(render) == producers
                    ):
                        return render
                chunk = await self._chunks.__anext__()
                self._pending += [
                    json.loads(frame.data)["render"]
                    for frame in self._reader.feed(chunk)
                    if frame.event == "render"
                ]


def producers_of(render: dict[str, Any]) -> dict[str, str] | None:
    """Each target the render's bundle reads, with the cell that produced it."""
    bundle = render.get("bundle")
    if not isinstance(bundle, dict):
        return None
    return {read["target"]: read["cell_name"] for read in bundle["reads"]}


def workspace(root: Path, provider: str, view: str, source: str, text: str) -> Path:
    notebook = root / "report.py"
    notebook.write_text(NOTEBOOK, encoding="utf-8")
    project = root / "studio" / "report" / view
    project.mkdir(parents=True)
    plugin = typst if provider == "typst" else latex
    starter = plugin.starters()[0]
    (root / "context").mkdir()
    plan = plugin.create(
        starter,
        provider_starter_context(root / "context", view_name=view, starter=starter),
    )
    for relative, content in plan.files.items():
        path = project.joinpath(*relative.parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    (project / "view.toml").write_text(
        encode_view_manifest(f"marimo-studio/{provider}", ("values",)),
        encoding="utf-8",
    )
    (project / source).write_text(text, encoding="utf-8")
    return notebook


@asynccontextmanager
async def opened(
    root: Path, notebook: Path, view: str
) -> AsyncGenerator[tuple[Page, Renders]]:
    """Serve `notebook` and follow view `view`'s stream as its page does."""
    async with compose_host(
        notebook,
        Launch(KERNEL_MARIMO, environment=environment(root / "state")),
        serve=serving,
    ) as assembly:
        (link,) = (link for link in assembly.views if link.view == view)
        async with (
            # The page's stream waits on renders, which `Renders.until` bounds.
            httpx.AsyncClient(
                base_url=link.origin, trust_env=False, timeout=None
            ) as http,
            httpx.AsyncClient(
                base_url=assembly.origin, trust_env=False, timeout=60
            ) as host,
        ):
            assert (await redeem(http, link.url)).status_code == 204
            page = Page(http, host, view, published(assembly).record.token, notebook)
            async with http.stream(
                "GET", f"/{view}/_studio/events", headers=page.headers
            ) as response:
                assert response.status_code == 200
                yield page, Renders(response)


def stamp(text: str) -> int:
    found = re.search(r"Stamp: (\d+)", text)
    assert found is not None, text
    return int(found[1])


@pytest.mark.skipif(
    not typst.availability().available, reason="marimo-studio[typst] is unavailable"
)
async def test_a_typst_view_renders_again_with_each_run_and_keeps_its_last_pdf(
    tmp_path: Path,
) -> None:
    notebook = workspace(tmp_path, "typst", "paper", "main.typ", TYPST)
    async with opened(tmp_path, notebook, "paper") as (page, renders):
        first = await renders.until(
            "ready",
            {
                "report.stamp": "producer",
                "report.broken": "producer",
                "figure": "chart",
                "sketch": "sketch",
            },
        )
        first_text = await page.pdf_text(first)
        assert first["bundle"]["absent"] == []
        assert "Occupancy figure" in first_text

        await page.run("producer")
        await renders.until("rendering")
        second = await renders.until("ready")
        second_text = await page.pdf_text(second)
        assert stamp(second_text) > stamp(first_text)

        (tmp_path / "mode.txt").write_text("broken", encoding="utf-8")
        await page.run("producer")
        failed = await renders.until("failed")
        state = failed["state"]
        assert isinstance(state, dict)
        assert "The report is broken" in state["diagnostics"][0]["message"]
        assert failed["bundle"] == second["bundle"]
        assert stamp(await page.pdf_text(failed)) == stamp(second_text)


@pytest.mark.skipif(
    shutil.which("tectonic") is None,
    reason="tectonic is not on PATH; the pixi profile provides it",
)
async def test_a_latex_view_renders_the_notebook_s_value_figure_and_cell(
    tmp_path: Path,
) -> None:
    notebook = workspace(tmp_path, "latex", "paper", "main.tex", LATEX)
    async with opened(tmp_path, notebook, "paper") as (page, renders):
        first = await renders.until("ready")
        first_text = await page.pdf_text(first)
        await page.run("producer")
        second = await renders.until("ready")

        assert stamp(await page.pdf_text(second)) > stamp(first_text)


ORDERS_CELL = """

@app.cell
def sales():
    orders = [{"region": "north"}, {"region": "south"}, {"region": "north"}]
    return (orders,)


if __name__ == "__main__":"""

ORDERS_TYPST = """#import "marimo.typ": marimo_value
= Orders
North: #marimo_value("order-counts", default: (north: 0)).north
"""


@pytest.mark.skipif(
    not typst.availability().available, reason="marimo-studio[typst] is unavailable"
)
async def test_a_typst_view_renders_a_declared_value_through_its_transform(
    tmp_path: Path,
) -> None:
    notebook = workspace(tmp_path, "typst", "paper", "main.typ", ORDERS_TYPST)
    notebook.write_text(
        NOTEBOOK.replace('\n\nif __name__ == "__main__":', ORDERS_CELL),
        encoding="utf-8",
    )
    project = tmp_path / "studio" / "report" / "paper"
    (project / "view.toml").write_text(
        encode_view_manifest("marimo-studio/typst", ("values",))
        + '\n[values.order-counts]\nvariable = "orders"\n'
        'transform = "transforms.py:count_by_region"\n',
        encoding="utf-8",
    )
    (project / "transforms.py").write_text(
        "def count_by_region(orders):\n"
        "    counts = {}\n"
        "    for order in orders:\n"
        '        counts[order["region"]] = counts.get(order["region"], 0) + 1\n'
        "    return counts\n",
        encoding="utf-8",
    )
    async with opened(tmp_path, notebook, "paper") as (page, renders):
        ready = await renders.until("ready", {"order-counts": "sales"})
        text = await page.pdf_text(ready)

    assert "North: 2" in text
