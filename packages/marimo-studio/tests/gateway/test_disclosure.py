"""What a page's session obtains of a notebook, through each way Studio
serves a view.

Every test serves the notebook of `disclosure_support`, whose cell `hidden`
holds markers in its code, output, console, and variable preview, whose
cell `broken` fails with marked text, and which runs marked scratch code
and receives a marked agent message. The page shows the cell `shown`. A
reader captures the catalog stream, the notebook stream, and the notebook
stream resumed from a cursor before the run, the way a page reconnects.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager, nullcontext
from pathlib import Path

import anyio
import httpx
import msgspec
import pytest

from marimo_studio._capabilities.widgets.routes import routes as widget_routes
from marimo_studio._delivery.published import PublishedViews
from marimo_studio._gateway.app import Gateway, ViewSite
from marimo_studio._gateway.origin import Public
from marimo_studio._gateway.protocol.api import Upstream
from marimo_studio._gateway.protocol.grants import serves
from marimo_studio._gateway.serving import Notebooks, ServingGateway
from marimo_studio._host.capability import Capability, Receive, Scope, Send
from marimo_studio._host.grant import Grant, ViewCapability
from marimo_studio._host.keys import new_key
from marimo_studio._protocol import protocol
from marimo_studio._renders.service import Renders
from marimo_studio._upstream.process_per_reader import RuntimePool
from marimo_studio._views.build import publish_view
from marimo_studio._workspace.config import load_studio
from marimo_studio._workspace.project_manifest import encode_view_manifest

from ..asgi_client import App, StreamingASGI, client_for
from ..capabilities.widgets_support import FakeWidgetChannel
from ..helpers import load_standalone_project
from ..upstream.support import FakeHost
from ..workspace_api.fakes import StaticViews
from .asgi_support import redeem
from .disclosure_support import (
    CODE,
    HIDDEN_CONTROL,
    RESULTS,
    SHOWN,
    SHOWN_CONTROL,
    SHOWN_WIDGET,
    SOURCE,
    Capture,
    add_secrets,
    capture,
    run_secrets,
    widget_state,
)

pytestmark = pytest.mark.anyio

PORT = 49311
LOOPBACK = f"http://127.0.0.1:{PORT}"
PUBLIC = "https://notebooks.example.com"
SHOWS = '<marimo-cell name="shown"></marimo-cell><span mo-value="total"></span>'
DOCUMENT = (
    "<!doctype html><html><head><title>Secrets</title></head>"
    f'<body><main id="app-shell">{SHOWS}</main></body></html>'
)


def withholds(captured: Capture, root: Path, *, code: bool) -> None:
    """The page received the shown cell's results and nothing the grant
    leaves out: no marked result, cell source only with `code`, and no path."""
    text = captured.text
    assert SHOWN in text
    assert "SHOWN-CONSOLE" in text
    assert [marker for marker in RESULTS if marker in text] == []
    assert [marker for marker in SOURCE if marker in text] == (
        list(SOURCE) if code else []
    )
    assert str(root) not in text
    assert [record["path"] for record in captured.records("notebook")] == [None] * len(
        captured.records("notebook")
    )
    assert captured.records("variable") and all(
        record["preview"] is None for record in captured.records("variable")
    )


def publish(root: Path, name: str, capabilities: tuple[ViewCapability, ...]):
    project = root / "views" / name
    project.mkdir(parents=True)
    (project / "view.toml").write_text(
        encode_view_manifest("marimo-studio/vanilla", capabilities), encoding="utf-8"
    )
    (project / "index.html").write_text(DOCUMENT, encoding="utf-8")
    return publish_view(load_standalone_project(project), "development")


@asynccontextmanager
async def secrets(
    root: Path, path: str = "secrets.py"
) -> AsyncGenerator[tuple[FakeHost, str, str]]:
    """A host serving the marked notebook after its run, with its id and a
    cursor from before the run."""
    async with FakeHost(root) as fake:
        notebook = add_secrets(fake, path)
        cursor = (await fake.notebook(notebook)).cursor
        await run_secrets(fake, notebook)
        yield fake, notebook, cursor


@asynccontextmanager
async def public_browser(app: App) -> AsyncGenerator[httpx.AsyncClient]:
    async with anyio.create_task_group() as tasks:
        transport = StreamingASGI(app, tasks, client=("10.0.0.9", 50000))
        async with httpx.AsyncClient(transport=transport, base_url=PUBLIC) as http:
            yield http
        tasks.cancel_scope.cancel()


PAGE = {"Origin": LOOPBACK, "Sec-Fetch-Site": "same-origin"}
READER_PAGE = {"Origin": PUBLIC, "Sec-Fetch-Site": "same-origin"}
OPEN = {"Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "navigate"}


@pytest.mark.parametrize(
    ("capabilities", "code"),
    [
        (("values",), False),
        (("values", "controls", "run"), False),
        (("values", "code"), True),
    ],
    ids=["values", "controls and run", "code"],
)
async def test_an_open_view_link_receives_what_its_grant_shows(
    tmp_path: Path, capabilities: tuple[ViewCapability, ...], code: bool
) -> None:
    with publish(tmp_path, "board", capabilities) as lease:
        async with secrets(tmp_path) as (fake, notebook, cursor):
            channel = FakeWidgetChannel()
            runtime = fake._notebook(notebook).runtime
            assert runtime is not None
            channel.serve(protocol.NotebookId(notebook), *widget_state(runtime))
            await channel.send(
                protocol.NotebookId(notebook),
                protocol.SetValues(values={SHOWN_CONTROL: 3, HIDDEN_CONTROL: 4}),
                new_key(),
            )
            widgets = Capability(widget_routes(channel))
            gateway = Gateway(
                fake,
                offered=fake.project.operations,
                capabilities=[widgets],
                grant=Grant(serves(widgets.operations)),
                token="token",
                port=PORT,
                site=ViewSite(notebook, StaticViews({"board": lease}), tmp_path),
            )
            origin = gateway.view("board", PORT)
            async with client_for(origin, port=PORT) as (http, _):
                assert (await redeem(http, origin.launch_link())).status_code == 204
                captured = await capture(
                    http, "/board/api/marimo/v1", notebook, cursor, PAGE
                )

    withholds(captured, tmp_path, code=code)
    assert SHOWN_WIDGET in captured.text
    assert msgspec.json.decode(captured.widgets)["values"] == {SHOWN_CONTROL: 3}


async def test_a_view_on_the_editor_s_origin_receives_what_its_grant_shows(
    tmp_path: Path,
) -> None:
    with publish(tmp_path, "board", ("values",)) as lease:
        async with secrets(tmp_path) as (fake, notebook, cursor):
            gateway = Gateway(
                fake,
                offered=fake.project.operations,
                grant=Grant(serves(())),
                site=ViewSite(notebook, StaticViews({"board": lease}), tmp_path),
            )
            mounted = gateway.mounted(headers={})

            async def editor(scope: Scope, receive: Receive, send: Send) -> None:
                below = scope["path"].removeprefix("/_studio/")
                await mounted.answer(scope, receive, send, below)

            link = await mounted.view_link("board", "")
            assert link is not None
            base = link.replace("../../", "/_studio/")
            async with client_for(editor, port=PORT) as (http, _):
                captured = await capture(
                    http, f"{base}api/marimo/v1", notebook, cursor, {}
                )

    withholds(captured, tmp_path, code=False)


@pytest.mark.parametrize(
    ("capabilities", "received"),
    [
        (("run",), None),
        (("run", "code"), CODE["hidden"]),
        (("run", "execute"), CODE["hidden"]),
    ],
    ids=["run", "run and code", "run and execute"],
)
async def test_a_stale_run_answers_with_the_source_the_grant_shows(
    tmp_path: Path, capabilities: tuple[ViewCapability, ...], received: str | None
) -> None:
    with publish(tmp_path, "board", capabilities) as lease:
        async with secrets(tmp_path) as (fake, notebook, _cursor):
            state = await fake.notebook(protocol.NotebookId(notebook))
            cells = {
                message.cell.id: message.cell
                for message in state.messages("cell", protocol.CellMessage)
            }
            (document,) = state.messages("document", protocol.DocumentMessage)
            hidden = cells[protocol.CellId("cell-hidden")]
            fake.reply(
                "POST",
                f"/notebooks/{notebook}/runtime/runs",
                412,
                msgspec.json.encode(
                    protocol.PreconditionFailedProblem(
                        cell=hidden, document=document.document, index=0
                    )
                ),
                {"content-type": "application/problem+json"},
            )
            gateway = Gateway(
                fake,
                offered=fake.project.operations,
                grant=Grant(serves(())),
                token="token",
                port=PORT,
                site=ViewSite(notebook, StaticViews({"board": lease}), tmp_path),
            )
            origin = gateway.view("board", PORT)
            async with client_for(origin, port=PORT) as (http, _):
                await redeem(http, origin.launch_link())
                response = await http.post(
                    f"/board/api/marimo/v1/notebooks/{notebook}/runtime/runs",
                    headers={**PAGE, "Idempotency-Key": "stale"},
                    json={"cells": [{"id": hidden.id, "etag": "stale"}]},
                )

    assert response.status_code == 412
    assert response.headers["content-type"] == "application/problem+json"
    problem = msgspec.json.decode(
        response.content, type=protocol.PreconditionFailedProblem
    )
    assert problem.cell == msgspec.structs.replace(hidden, code=received)


async def test_a_view_that_may_edit_or_execute_receives_the_notebook_whole(
    tmp_path: Path,
) -> None:
    with publish(tmp_path, "lab", ("edit", "execute")) as lease:
        async with secrets(tmp_path) as (fake, notebook, cursor):
            gateway = Gateway(
                fake,
                offered=fake.project.operations,
                grant=Grant(serves(())),
                token="token",
                port=PORT,
                site=ViewSite(notebook, StaticViews({"lab": lease}), tmp_path),
            )
            origin = gateway.view("lab", PORT)
            async with client_for(origin, port=PORT) as (http, _):
                await redeem(http, origin.launch_link())
                captured = await capture(
                    http, "/lab/api/marimo/v1", notebook, cursor, PAGE
                )

    # This gateway composes no widgets capability, so it relays no widget
    # message.
    assert [
        marker
        for marker in (*SOURCE, *RESULTS)
        if marker not in captured.text and marker != "HIDDEN-WIDGET"
    ] == []


async def test_a_reader_of_serve_receives_what_a_reader_s_grant_shows(
    tmp_path: Path,
) -> None:
    hosts: list[tuple[str, str]] = []
    started = anyio.Event()

    @asynccontextmanager
    async def connected(_key: str) -> AsyncGenerator[Notebooks]:
        async with secrets(tmp_path) as (fake, notebook, cursor):
            hosts.append((notebook, cursor))
            started.set()
            upstream = Upstream(fake, await fake.operations(), notebook=notebook)
            async with Renders(views, lambda _source: nullcontext(None)) as renders:
                yield Notebooks(lambda _source: nullcontext(upstream), renders)

    # Serve withholds edit and execute, so their holder reads as a reader.
    with publish(tmp_path, "board", ("values", "run", "edit", "execute")) as lease:
        views = StaticViews({"board": lease})
        async with RuntimePool(connected, limit=1, idle=60) as readers:
            gateway = ServingGateway(
                views,
                tmp_path,
                readers,
                public=Public.of(PUBLIC, None),
                base="",
                home="board",
                password=None,
            )
            try:
                async with public_browser(gateway) as http:
                    assert (await http.get("/board/", headers=OPEN)).status_code == 200
                    with anyio.fail_after(5):
                        await started.wait()
                    notebook, cursor = hosts[0]
                    captured = await capture(
                        http, "/board/api/marimo/v1", notebook, cursor, READER_PAGE
                    )
            finally:
                await gateway.aclose()

    withholds(captured, tmp_path, code=False)


async def test_a_page_receives_what_its_grant_for_a_named_notebook_shows(
    tmp_path: Path,
) -> None:
    (tmp_path / "studio.toml").write_text(
        'title = "Sales"\ndefault = "overview"\n'
        '[sources.sales]\nnotebook = "secrets.py"\n'
    )
    (tmp_path / "secrets.py").write_text("import marimo\napp = marimo.App()\n")
    project = tmp_path / "views" / "overview"
    project.mkdir(parents=True)
    (project / "view.toml").write_text(
        'schema = 2\nprovider = "marimo-studio/vanilla"\n'
        '[sources.sales]\ncapabilities = ["values"]\n'
    )
    (project / "index.html").write_text(
        "<!doctype html><html><head><title>Overview</title></head>"
        '<body><main id="app-shell">'
        '<marimo-cell name="sales:shown"></marimo-cell>'
        "</main></body></html>"
    )
    studio = load_studio(tmp_path / "studio.toml")
    hosts: list[tuple[str, str]] = []

    async with AsyncExitStack() as stack:
        lease = publish_view(studio.view("overview"), "production")
        stack.callback(lease.close)
        views = PublishedViews(studio, {"overview": lease})

        @asynccontextmanager
        async def reader(_key: str) -> AsyncGenerator[Notebooks]:
            async with secrets(tmp_path) as (fake, notebook, cursor):
                hosts.append((notebook, cursor))
                upstream = Upstream(fake, await fake.operations(), notebook=notebook)
                async with Renders(views, lambda _source: nullcontext(None)) as renders:
                    yield Notebooks(lambda _source: nullcontext(upstream), renders)

        readers = await stack.enter_async_context(RuntimePool(reader, limit=1, idle=60))
        gateway = ServingGateway(
            views,
            tmp_path / "assets",
            readers,
            public=Public.of(PUBLIC, None),
            base="",
            home="overview",
            password=None,
        )
        stack.push_async_callback(gateway.aclose)
        async with public_browser(gateway) as http:
            assert (await http.get("/overview/", headers=OPEN)).status_code == 200
            api = "/overview/sources/sales/api/marimo/v1"
            # The source's host starts on the page's first request to it.
            async with http.stream("GET", f"{api}/events", headers=READER_PAGE):
                pass
            notebook, cursor = hosts[0]
            captured = await capture(http, api, notebook, cursor, READER_PAGE)

    withholds(captured, tmp_path, code=False)
