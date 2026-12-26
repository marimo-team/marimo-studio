"""The renders of a page read the notebooks its sources name."""

from __future__ import annotations

import json
import pickle
from collections.abc import AsyncGenerator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

import anyio
import httpx
import pytest

from marimo_studio._delivery.published import PublishedViews
from marimo_studio._gateway.origin import Public
from marimo_studio._gateway.protocol.api import Upstream
from marimo_studio._gateway.serving import Notebooks, ServingGateway
from marimo_studio._host.errors import Conflict, HostError, Unauthorized
from marimo_studio._providers.builtin.typst import provider
from marimo_studio._renders import run, service
from marimo_studio._renders.capture import Captured, RenderSource
from marimo_studio._renders.recorded import RecordedReads, SharedRecordings
from marimo_studio._renders.service import Renders
from marimo_studio._upstream.port import FrameReader
from marimo_studio._upstream.process_per_reader import RuntimePool
from marimo_studio._views.build import publish_view
from marimo_studio._views.renders import RenderBundle
from marimo_studio._workspace.config import load_studio

from ..capabilities.values_support import FakeValueReader
from ..live_support import SMALL
from ..paper_support import paper_workspace
from ..renders.support import DEADLINE, Notebook
from ..upstream.support import FakeHost
from .test_serving import OPEN, ORIGIN, PAGE, browser

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(
        not provider.availability().available,
        reason="marimo-studio[typst] is unavailable",
    ),
]

MAIN = """#import "marimo.typ": marimo_value
Total: #marimo_value("report.total", default: 0)
"""


BOTH = """#import "marimo.typ": marimo_value
#marimo_value("lab:report.total", default: 0) of
#marimo_value("theory:report.total", default: 0)
"""


@dataclass
class Served:
    gateway: ServingGateway
    notebook: Notebook
    opened: list[str | None] = field(default_factory=list)
    refused: HostError | None = None


@asynccontextmanager
async def serving(
    root: Path,
    *,
    main: str = MAIN,
    lab: str = "",
    theory: str | None = None,
    recorded: Mapping[str, RecordedReads] | None = None,
) -> AsyncGenerator[Served]:
    """Serve the paper to readers, each with renders of their own.
    `recorded` holds what the paper's render read from its recorded sources."""
    folder = paper_workspace(root / "course", SMALL, main, lab=lab, theory=theory)
    studio = load_studio(folder / "studio.toml")
    async with AsyncExitStack() as stack:
        leases = {}
        for name, project in studio.views.items():
            leases[name] = await anyio.to_thread.run_sync(
                publish_view, project, "production"
            )
            stack.callback(leases[name].close)
        views = PublishedViews(studio, leases)
        host = await stack.enter_async_context(FakeHost(root))
        notebook = Notebook(host, FakeValueReader())

        @asynccontextmanager
        async def claim(_source: str | None) -> AsyncGenerator[Upstream]:
            yield Upstream(host, await host.operations(), notebook=notebook.id)

        @asynccontextmanager
        async def source(alias: str | None) -> AsyncGenerator[RenderSource]:
            served.opened.append(alias)
            if served.refused is not None:
                raise served.refused
            yield RenderSource(host, notebook.reader, notebook.id)

        reads: dict[str, dict[str | None, RecordedReads]] = {}
        if recorded is not None:
            reads["paper"] = {**recorded}

        @asynccontextmanager
        async def reader(_key: str) -> AsyncGenerator[Notebooks]:
            async with Renders(views, source, recorded=reads) as renders:
                yield Notebooks(claim, renders)

        readers = await stack.enter_async_context(RuntimePool(reader, limit=2, idle=60))
        gateway = ServingGateway(
            views,
            root / "assets",
            readers,
            public=Public.of(ORIGIN, None),
            base="",
            home="paper",
            password=None,
            recordings=SharedRecordings(root / "recordings", reads, {}),
        )
        stack.push_async_callback(gateway.aclose)
        served = Served(gateway, notebook)
        yield served


async def settled_render(
    http: httpx.AsyncClient, query: str = "", *, after: str = ""
) -> dict[str, Any]:
    """The page's render once it is ready or failed, past bundle `after`."""
    reader = FrameReader()
    with anyio.fail_after(DEADLINE * 3):
        async with http.stream(
            "GET", f"/paper/_studio/events{query}", headers=PAGE
        ) as events:
            assert events.status_code == 200
            async for chunk in events.aiter_raw():
                for frame in reader.feed(chunk):
                    if frame.event == "render":
                        render = json.loads(frame.data)["render"]
                        bundle = (render["bundle"] or {}).get("id")
                        if render["state"]["status"] != "rendering" and (
                            not after or bundle != after
                        ):
                            return render
    raise AssertionError("The stream ended before the render settled")


async def test_a_page_shows_the_render_of_its_sources_notebook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools: list[Path] = []
    notebook_tools = run.notebook_tools

    def used(notebook: Path):
        tools.append(notebook)
        return notebook_tools(notebook)

    monkeypatch.setattr(run, "notebook_tools", used)
    async with serving(tmp_path) as served, browser(served.gateway) as http:
        await served.notebook.start()
        await served.notebook.produce(42)
        assert (await http.get("/paper/", headers=OPEN)).status_code == 200

        render = await settled_render(http)

        bundle = render["bundle"]
        assert isinstance(bundle, dict), render
        (file,) = bundle["files"]
        assert [read["cell_name"] for read in bundle["reads"]] == ["producer"]
        pdf = await http.get(f"/paper/{file['url']}", headers=PAGE)
        assert pdf.content.startswith(b"%PDF-")
        assert served.opened == ["lab"]
        assert tools == [tmp_path / "course" / "lab.py"]


async def test_a_page_without_renders_opens_no_notebook_for_its_stream(
    tmp_path: Path,
) -> None:
    async with serving(tmp_path) as served, browser(served.gateway) as http:
        assert (await http.get("/plain/", headers=OPEN)).status_code == 200
        async with http.stream(
            "GET", "/plain/_studio/events", headers=PAGE
        ) as response:
            assert response.status_code == 200
        missing = await http.get("/plain/_studio/renders/a/main.pdf", headers=PAGE)

    assert missing.status_code == 404
    assert served.opened == []


async def test_the_render_of_a_recorded_source_never_runs_for_a_reader(
    tmp_path: Path,
) -> None:
    recorded = {"lab": reads_of_states(tmp_path, {"default": 1})}
    async with (
        serving(tmp_path, lab='delivery = "recorded"\n', recorded=recorded) as served,
        browser(served.gateway) as http,
    ):
        assert (await http.get("/paper/", headers=OPEN)).status_code == 200
        missing = await http.get("/paper/_studio/renders/a/main.pdf", headers=PAGE)

    assert missing.status_code == 404
    assert served.opened == []


def reads_of_states(root: Path, totals: Mapping[str, int]) -> RecordedReads:
    """What the paper's render read from a source in each state of `totals`."""
    states = {}
    for state, total in totals.items():
        path = root / f"captured-{state}"
        captured = Captured(
            {"report.total": total}, {}, {}, {("value", "report.total"): None}
        )
        path.write_bytes(pickle.dumps(captured))
        states[state] = {PurePosixPath("main.typ"): path}
    return RecordedReads(next(iter(totals)), states)


async def test_a_render_follows_a_recorded_state_and_a_private_notebook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rendered: list[dict[str, object]] = []
    render_files = run.render_files

    def observed(*args: Any) -> RenderBundle:
        rendered.append(dict(args[4]))
        return render_files(*args)

    monkeypatch.setattr(service, "render_files", observed)
    async with (
        serving(
            tmp_path,
            main=BOTH,
            theory='delivery = "recorded"\n',
            recorded={"theory": reads_of_states(tmp_path, {"default": 10, "high": 20})},
        ) as served,
        browser(served.gateway) as http,
    ):
        await served.notebook.start()
        await served.notebook.produce(1)
        assert (await http.get("/paper/", headers=OPEN)).status_code == 200

        first = await settled_render(http)
        second = await settled_render(http, "?state=theory:high")
        await served.notebook.produce(2)
        third = await settled_render(
            http, "?state=theory:high", after=second["bundle"]["id"]
        )
        unknown = await http.get(
            "/paper/_studio/events?state=theory:none", headers=PAGE
        )

    keys = ("lab:report.total", "theory:report.total")
    assert [tuple(values[key] for key in keys) for values in rendered] == [
        (1, 10),
        (1, 20),
        (2, 20),
    ]
    assert len({item["bundle"]["id"] for item in (first, second, third)}) == 3
    assert set(served.opened) == {"lab"}
    assert unknown.status_code == 404


@pytest.mark.parametrize("refusal", [Conflict, Unauthorized])
async def test_a_source_that_cannot_open_fails_the_render_with_the_reason(
    tmp_path: Path, refusal: type[HostError]
) -> None:
    async with serving(tmp_path) as served, browser(served.gateway) as http:
        served.refused = refusal("Source 'lab' is unavailable.")
        assert (await http.get("/paper/", headers=OPEN)).status_code == 200

        render = await settled_render(http)

    state = render["state"]
    assert isinstance(state, dict)
    (diagnostic,) = state["diagnostics"]
    assert diagnostic["code"] == "render-results-unavailable"
    assert "Source 'lab' is unavailable." in diagnostic["message"]
