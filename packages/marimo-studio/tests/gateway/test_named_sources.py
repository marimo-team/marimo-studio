"""Exercise named notebook access through a reader's authenticated page."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

import pytest

from marimo_studio._delivery.published import PublishedViews
from marimo_studio._gateway.origin import Public
from marimo_studio._gateway.protocol.api import Upstream
from marimo_studio._gateway.serving import Notebooks, ServingGateway
from marimo_studio._renders.service import Renders
from marimo_studio._upstream.process_per_reader import RuntimePool
from marimo_studio._views.build import publish_view
from marimo_studio._workspace.config import load_studio

from ..upstream.support import FakeHost
from .test_serving import OPEN, ORIGIN, PAGE, browser, notebook_of, opening

pytestmark = pytest.mark.anyio


@asynccontextmanager
async def course(
    root: Path, *, shared_host: bool = False, limit: int = 2
) -> AsyncGenerator[tuple[ServingGateway, list[str]]]:
    (root / "studio.toml").write_text(
        'title = "Comparisons"\ndefault = "compare"\n'
        '[sources.reference]\nnotebook = "reference.py"\n'
        '[sources.lab]\nnotebook = "lab.py"\n'
        '[sources.solutions]\nnotebook = "solutions.py"\n'
    )
    for stem in ("reference", "lab", "solutions"):
        (root / f"{stem}.py").write_text("import marimo\napp = marimo.App()\n")
    project = root / "views" / "compare"
    project.mkdir(parents=True)
    (project / "view.toml").write_text(
        'schema = 2\nprovider = "marimo-studio/vanilla"\n'
        "[sources.reference]\ncapabilities = []\n"
        '[sources.lab]\ncapabilities = ["run", "edit", "execute"]\n'
    )
    (project / "index.html").write_text(
        "<!doctype html><html><head><title>Compare</title></head>"
        '<body><main id="app-shell">'
        '<marimo-cell name="reference:result"></marimo-cell>'
        '<marimo-cell name="lab:result"></marimo-cell></main></body></html>'
    )
    studio = load_studio(root / "studio.toml")
    lease = publish_view(studio.views["compare"], "production")
    published = PublishedViews(studio, {"compare": lease})
    opened: list[str] = []

    @asynccontextmanager
    async def reader(_key: str) -> AsyncGenerator[Notebooks]:
        async with AsyncExitStack() as stack:
            hosts: dict[str, FakeHost] = {}
            attachments: dict[str, Upstream] = {}

            @asynccontextmanager
            async def acquire(name: str | None) -> AsyncGenerator[Upstream]:
                assert name is not None
                opened.append(name)
                if name not in attachments:
                    key = "shared" if shared_host else name
                    if key not in hosts:
                        hosts[key] = await stack.enter_async_context(FakeHost(root))
                    host = hosts[key]
                    notebook = host.add_notebook(f"{name}.py", ["result"])
                    attachments[name] = Upstream(
                        host, await host.operations(), notebook=notebook
                    )
                yield attachments[name]

            @asynccontextmanager
            async def source(alias: str | None) -> AsyncGenerator[None]:
                opened.append(f"render {alias}")
                yield None

            async with Renders(published, source) as renders:
                yield Notebooks(acquire, renders)

    async with AsyncExitStack() as stack:
        stack.callback(lease.close)
        readers = await stack.enter_async_context(
            RuntimePool(reader, limit=limit, idle=60)
        )
        gateway = ServingGateway(
            published,
            root / "assets",
            readers,
            public=Public.of(ORIGIN, None),
            base="",
            home="compare",
            password=None,
        )
        stack.push_async_callback(gateway.aclose)
        yield gateway, opened


async def test_unbound_and_undeclared_sources_do_not_acquire_a_reader(
    tmp_path: Path,
) -> None:
    async with course(tmp_path) as (gateway, opened), browser(gateway) as http:
        api = "/compare/sources/lab/api/marimo/v1/events"
        assert (await http.get(api, headers=PAGE)).status_code == 401
        assert (await http.get("/compare/", headers=OPEN)).status_code == 200
        for path in (
            "/compare/api/marimo/v1/events",
            "/compare/sources/solutions/api/marimo/v1/events",
            "/compare/sources/solutions/@file/chart",
            "/compare/sources/lab/index.html",
            "/compare/sources/%6cab/api/marimo/v1/events",
        ):
            assert (await http.get(path, headers=PAGE)).status_code == 404
        assert opened == []


@pytest.mark.parametrize("shared_host", [True, False])
async def test_each_source_exposes_its_notebook_and_permissions(
    tmp_path: Path, shared_host: bool
) -> None:
    async with (
        course(tmp_path, shared_host=shared_host) as (gateway, opened),
        browser(gateway) as http,
    ):
        assert (await http.get("/compare/", headers=OPEN)).status_code == 200
        lab = await notebook_of(http, "compare/sources/lab")
        assert opened == ["lab"]
        reference = await notebook_of(http, "compare/sources/reference")
        assert lab.name == "lab"
        assert reference.name == "reference"
        assert "runtime.run" in lab.operations
        assert "runtime.run" not in reference.operations
        assert "runtime.execute" not in lab.operations
        assert "notebook.edit" not in lab.operations
        other = f"/compare/sources/reference/api/marimo/v1/notebooks/{lab.id}/events"
        assert (await http.get(other, headers=PAGE)).status_code == 404


async def test_page_navigation_keeps_each_readers_own_notebook(tmp_path: Path) -> None:
    async with (
        course(tmp_path) as (gateway, _),
        browser(gateway) as first,
        browser(gateway) as second,
    ):
        for client in (first, second):
            await client.get("/compare/", headers=OPEN)
        lab = "compare/sources/lab"
        a = await notebook_of(first, lab)
        b = await notebook_of(second, lab)
        assert a.id != b.id
        await first.get("/compare/", headers=OPEN)
        assert (await notebook_of(first, lab)).id == a.id


async def test_live_page_reports_capacity_before_loading_the_notebooks(
    tmp_path: Path,
) -> None:
    async with (
        course(tmp_path, limit=1) as (gateway, opened),
        browser(gateway) as first,
        browser(gateway) as second,
    ):
        await first.get("/compare/", headers=OPEN)
        assert opened == []
        async with first.stream(
            "GET", "/compare/sources/lab/api/marimo/v1/events", headers=PAGE
        ) as stream:
            await opening(stream)
            response = await second.get("/compare/", headers=OPEN)
            assert response.status_code == 503
            assert response.headers["retry-after"] == "60"
            assert opened == ["lab"]
