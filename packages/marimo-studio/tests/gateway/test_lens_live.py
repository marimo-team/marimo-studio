"""The notebook's Lens on a page, from marimo hosts whose kernels have
marimo-lens, a widget that announces itself as Lens 0.3 does, or neither.

The page shows no cell, so the widget models it reads are those of the Lens
alone.
"""

from __future__ import annotations

import os
from pathlib import Path

import anyio
import httpx
import msgspec
import pytest

from marimo_studio._gateway.startup import Ran
from marimo_studio._host.lens import is_lens
from marimo_studio._protocol import protocol
from marimo_studio._upstream.marimo import MarimoHost
from marimo_studio._workspace.project_manifest import encode_view_manifest

from ..live_support import MARIMO
from .asgi_support import published, redeem
from .test_live import served

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.marimo_host,
    pytest.mark.xdist_group("marimo-host"),
    pytest.mark.skipif(os.name != "posix", reason="live hosts are verified on POSIX"),
]

DEADLINE = 120.0
NOTEBOOK = """# /// script
# [tool.marimo-studio]
# default = "page"
# ///

import marimo

app = marimo.App()


@app.cell
def summary():
    import marimo as mo

    total = 42
    mo.md(f"Total: **{total}**")
    return

%s
if __name__ == "__main__":
    app.run()
"""
WIDGETS = """
@app.cell
def widgets():
    import anywidget
    import traitlets

    class Widget(anywidget.AnyWidget):
        _esm = "export default {}"
        _display = traitlets.Dict().tag(sync=True)

    lens = Widget(_display={"schema": "marimo-lens.display/1", "lens": "lens-1"})
    other = Widget()
    return

"""


def with_packages(*packages: str) -> tuple[str, ...]:
    options = (option for package in packages for option in ("--with", package))
    return (*MARIMO[:-1], *options, MARIMO[-1])


async def widget_state(
    root: Path, command: tuple[str, ...], cells: str = ""
) -> protocol.WidgetState:
    """The widgets a page with `controls` reads once the notebook's cells ran."""
    notebook = root / "summary.py"
    notebook.write_text(NOTEBOOK % cells, encoding="utf-8")
    project = root / "studio" / "summary" / "page"
    project.mkdir(parents=True)
    (project / "view.toml").write_text(
        encode_view_manifest("marimo-studio/vanilla", ("controls",)), encoding="utf-8"
    )
    (project / "index.html").write_text(
        "<!doctype html><html><head><title>Page</title></head>"
        '<body><main id="app-shell"></main></body></html>',
        encoding="utf-8",
    )
    async with served(notebook, root / "state", command) as assembly:
        with anyio.fail_after(DEADLINE):
            assert isinstance(await assembly.opened[None].wait(), Ran)
        async with MarimoHost.from_record(published(assembly).record) as host:
            notebook_id = await host.resolve(notebook)
        (link,) = assembly.views
        async with httpx.AsyncClient(
            base_url=link.origin, trust_env=False, timeout=DEADLINE
        ) as page:
            assert (await redeem(page, link.url)).status_code == 204
            read = await page.get(
                f"/page/api/marimo/v1/notebooks/{notebook_id}/runtime/studio/widgets"
            )
    assert read.status_code == 200, read.text
    return msgspec.json.decode(read.content, type=protocol.WidgetState)


def announced(state: protocol.WidgetState) -> list[bool]:
    """Whether each model of `state` announces a Lens."""
    messages = [model["message"] for model in state.models if isinstance(model, dict)]
    return [
        is_lens(message["state"]) for message in messages if isinstance(message, dict)
    ]


async def test_a_page_reads_the_automatic_lens_and_its_layout(tmp_path: Path) -> None:
    state = await widget_state(tmp_path, with_packages("marimo-lens==0.2.6"))

    # The Lens names its layout, a model of its own.
    assert sorted(announced(state)) == [False, True]


async def test_a_page_reads_a_widget_with_a_lens_display_and_no_other(
    tmp_path: Path,
) -> None:
    state = await widget_state(tmp_path, with_packages("anywidget"), WIDGETS)

    assert announced(state).count(True) == 1
    assert len(state.models) <= 2


async def test_a_notebook_without_a_lens_answers_no_models(tmp_path: Path) -> None:
    state = await widget_state(tmp_path, MARIMO)

    assert state.models == ()
