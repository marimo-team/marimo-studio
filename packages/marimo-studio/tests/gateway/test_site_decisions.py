"""A site's `--decide` answers start a source's runtime once, and its pages
stay on the notebook the host opens for them."""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path

import anyio
import httpx
import pytest

from marimo_studio import _composition
from marimo_studio._protocol import protocol
from marimo_studio._serving import serving
from marimo_studio._upstream.discovery import HostCatalog, Probe
from marimo_studio._upstream.port import Target, UpstreamHost
from marimo_studio._upstream.process_per_reader import RuntimePool

from ..upstream.support import FakeHost, ManualClock
from .test_site_live import source_notebook

pytestmark = pytest.mark.anyio

DECISIONS = {"lab": {"editor": "temporary"}}
STARTED = [protocol.StartRuntimeRequest(decisions={"editor": "temporary"})]


@pytest.fixture
async def fake(tmp_path: Path) -> AsyncIterator[FakeHost]:
    async with FakeHost(tmp_path) as host:
        yield host


def site_with(tmp_path: Path, source: str) -> Path:
    root = tmp_path / "site"
    page = root / "views" / "results"
    page.mkdir(parents=True)
    (page / "view.toml").write_text(
        'schema = 2\nprovider = "marimo-studio/vanilla"\n'
        "[sources.lab]\ncapabilities = []\n"
    )
    (page / "index.html").write_text(
        "<!doctype html><html><head><title>Results</title></head>"
        '<body><main id="app-shell">'
        '<marimo-cell name="load" source="lab"></marimo-cell>'
        "</main></body></html>"
    )
    (root / "report.py").write_text("import marimo\napp = marimo.App()\n")
    (root / "studio.toml").write_text(
        'title = "Lab"\ndefault = "results"\n'
        f"[sources.lab]\n{source}\n"
        '[pages.results]\ntitle = "Results"\n'
        '[hosts.hub]\nurl = "http://127.0.0.1:1/api"\ntoken_env = "HUB_TOKEN"\n'
    )
    return root


@asynccontextmanager
async def page_of(
    opened: _composition.SiteAssembly,
) -> AsyncGenerator[httpx.AsyncClient]:
    origin = opened.views[0].origin
    async with httpx.AsyncClient(
        base_url=origin,
        trust_env=False,
        headers={"Origin": origin, "Sec-Fetch-Site": "same-origin"},
    ) as http:
        await _composition._open_session(http, opened.url)
        yield http


async def test_a_source_returns_to_its_private_copy_after_its_attachment_idles_out(
    fake: FakeHost, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notebook_id = fake.add_notebook("report.py", ("load",))
    copy_id = fake.add_notebook("report (temporary).py", ("load",))
    fake.start_as(notebook_id, copy_id)
    clock = ManualClock()
    released = anyio.Event()

    async def probe(*_args: object) -> Probe:
        target = Target("hub", notebook_id, "report", None)
        # The probe closes its connection once the site has its target.
        connection = FakeHost(tmp_path)
        return Probe([HostCatalog("hub", "Hub", "http://hub", connection, (target,))])

    @asynccontextmanager
    async def attach(
        *, notebook_id: str, **_options: object
    ) -> AsyncGenerator[tuple[UpstreamHost, protocol.NotebookId]]:
        yield fake, protocol.NotebookId(notebook_id)
        released.set()

    monkeypatch.setattr(_composition, "probe", probe)
    monkeypatch.setattr(_composition, "attach", attach)
    monkeypatch.setattr(_composition, "RuntimePool", partial(RuntimePool, clock=clock))
    async with (
        _composition.compose_site(
            site_with(tmp_path, f'host = "hub"\nnotebook_id = "{notebook_id}"'),
            command=("marimo",),
            serve=serving,
            environment={"HUB_TOKEN": "token"},
            decisions=DECISIONS,
        ) as opened,
        page_of(opened) as http,
    ):
        assert (await source_notebook(http, "lab")).id == copy_id
        # The attachment idles once the server has ended the page's stream.
        with anyio.fail_after(10):
            while not released.is_set():
                clock.advance(601)
                await anyio.sleep(0.01)
        assert (await source_notebook(http, "lab")).id == copy_id

    assert fake.start_requests == STARTED


async def test_a_host_studio_starts_for_a_source_receives_its_answers(
    fake: FakeHost, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notebook_id = fake.add_notebook("report.py", ("load",))
    copy_id = fake.add_notebook("report (temporary).py", ("load",))
    fake.start_as(notebook_id, copy_id)

    async def probe(*_args: object) -> Probe:
        return Probe(())

    @asynccontextmanager
    async def start_upstream(
        *_args: object, **_options: object
    ) -> AsyncGenerator[tuple[UpstreamHost, tuple[protocol.NotebookId, ...]]]:
        yield fake, (notebook_id,)

    monkeypatch.setattr(_composition, "probe", probe)
    monkeypatch.setattr(_composition, "start_upstream", start_upstream)
    async with (
        _composition.compose_site(
            site_with(tmp_path, 'notebook = "report.py"'),
            command=("marimo",),
            serve=serving,
            environment={"HUB_TOKEN": "token"},
            decisions=DECISIONS,
        ) as opened,
        page_of(opened) as http,
    ):
        assert (await source_notebook(http, "lab")).id == copy_id

    assert fake.start_requests == STARTED
