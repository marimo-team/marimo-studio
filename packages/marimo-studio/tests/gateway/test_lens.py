"""The notebook's Lens dock through the gateway.

The gateway runs in front of a `FakeHost` with the widgets capability and
the Lens capability, as `marimo-studio open` composes them. One view grants
`controls`, another grants nothing. The Lens capability reads through
`FakeLens`, or through `ClientLens`, whose host client reaches the fake's API
over HTTP, so a test scripts the scratch execution the read runs. `serve`
and exports compose their gateways in front of `FakeHost`s that stand in for
the marimo hosts they start.
"""

from __future__ import annotations

import sys
from collections.abc import AsyncGenerator, AsyncIterator, Iterator
from contextlib import ExitStack, asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import httpx
import msgspec
import pytest
from marimo_export.host import HostClient

from marimo_studio import _composition
from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._capabilities.lens.client import PROGRAM, ClientLens
from marimo_studio._capabilities.lens.port import LensReader
from marimo_studio._capabilities.lens.routes import routes as lens_routes
from marimo_studio._capabilities.widgets.routes import routes as widget_routes
from marimo_studio._delivery.asgi_client import client_for
from marimo_studio._gateway.app import Gateway, ViewSite
from marimo_studio._gateway.protocol.grants import serves
from marimo_studio._host.capability import Capability
from marimo_studio._host.grant import Grant
from marimo_studio._host.keys import new_key
from marimo_studio._protocol import protocol
from marimo_studio._views.build import build_view_project_sync
from marimo_studio._workspace.config import load_studio

from ..capabilities.test_lens import cannot_import_marimo_lens, raised
from ..capabilities.widgets_support import FakeWidgetChannel, model_body
from ..cli.test_serve import notebook_with_controls
from ..upstream.support import (
    STABLE_OPERATIONS,
    Credentials,
    FakeHost,
    until_ready,
)
from ..workspace_api.fakes import StaticViews
from .asgi_support import composed_gateway, redeem
from .marimo_markup import widget
from .test_widgets import frames, problem_of, publish

pytestmark = pytest.mark.anyio

PORT = 49281
UPSTREAM_PORT = 49282
ORIGIN = f"http://127.0.0.1:{PORT}"
TOKEN = "lens-gateway-token"
BEARER = {"Authorization": f"Bearer {TOKEN}"}
PAGE = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
API = "/api/marimo/v1"
LENS = "studio.lens.read"
DOCK = protocol.Media(mimetype="text/html", data=widget("__scratch__-0", "m-lens"))
"""The dock as a scratch run shows it. marimo gives the first control of every
scratch run the id `__scratch__-0`."""


class FakeLens:
    """A `LensReader` whose runtime holds the dock `media`, `DOCK` at first."""

    def __init__(self, runtime: protocol.RuntimeId) -> None:
        self.runtime = runtime
        self.media: protocol.Media | None = DOCK
        self.reads: list[protocol.NotebookId] = []

    async def read(self, notebook_id: protocol.NotebookId) -> protocol.LensDock:
        self.reads.append(notebook_id)
        return protocol.LensDock(
            installed=True, media=self.media, runtime_id=self.runtime
        )


class Setup:
    def __init__(
        self, fake: FakeHost, lens: FakeLens, notebook_id: protocol.NotebookId
    ) -> None:
        self.fake = fake
        self.lens = lens
        self.channel = FakeWidgetChannel()
        self.notebook_id = notebook_id

    def path(self, view: str | None = None) -> str:
        base = API if view is None else f"/{view}{API}"
        return f"{base}/notebooks/{self.notebook_id}/studio/lens"


@pytest.fixture
async def setup(tmp_path: Path) -> AsyncIterator[Setup]:
    async with FakeHost(tmp_path, credentials=Credentials.EDITOR) as fake:
        notebook_id = fake.add_notebook("lens.py", ("summary",))
        runtime = (
            await fake.start_runtime(
                notebook_id, protocol.StartRuntimeRequest(), new_key()
            )
        ).runtime
        yield Setup(fake, FakeLens(runtime.id), notebook_id)


@pytest.fixture
def views(tmp_path: Path) -> Iterator[dict[str, ArtifactLease]]:
    published = {
        "controls": publish(tmp_path, "controls", ("controls",)),
        "plain": publish(tmp_path, "plain", ("values", "run")),
    }
    with ExitStack() as stack:
        for view in published.values():
            stack.callback(view.close)
        yield published


def gateway_for(
    setup: Setup,
    views: dict[str, ArtifactLease],
    tmp_path: Path,
    reader: LensReader | None = None,
) -> Gateway:
    capabilities = [
        Capability(widget_routes(setup.channel)),
        Capability(lens_routes(reader or setup.lens)),
    ]
    assets = tmp_path / "assets"
    assets.mkdir(exist_ok=True)
    return Gateway(
        setup.fake,
        offered=setup.fake.project.operations,
        capabilities=capabilities,
        grant=Grant(
            serves(op for capability in capabilities for op in capability.operations)
        ),
        token=TOKEN,
        port=PORT,
        site=ViewSite(setup.notebook_id, StaticViews(views), assets),
    )


@asynccontextmanager
async def browser(gateway: Gateway, view: str) -> AsyncGenerator[httpx.AsyncClient]:
    origin = gateway.view(view, PORT)
    async with client_for(origin, port=PORT) as (http, _):
        opened = await redeem(http, origin.launch_link())
        assert opened.status_code == 204
        yield http


async def notebook_operations(http: httpx.AsyncClient, view: str) -> set[str]:
    async with http.stream(
        "GET", f"/{view}{API}/events", headers=PAGE, params={"kinds": "notebook"}
    ) as stream:
        (record,) = await until_ready(frames(stream))
    return set(msgspec.json.decode(record.data)["notebook"]["operations"])


async def test_a_view_with_controls_reads_the_lens_dock(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    async with browser(gateway_for(setup, views, tmp_path), "controls") as http:
        response = await http.get(setup.path("controls"), headers=PAGE)

    assert response.status_code == 200, response.text
    assert msgspec.json.decode(
        response.content, type=protocol.LensDock
    ) == protocol.LensDock(installed=True, media=DOCK, runtime_id=setup.lens.runtime)


@pytest.mark.parametrize(
    ("view", "listed"), [("controls", True), ("plain", False)], ids=str
)
async def test_a_view_learns_the_lens_dock_from_its_notebook_record(
    setup: Setup,
    views: dict[str, ArtifactLease],
    tmp_path: Path,
    view: str,
    listed: bool,
) -> None:
    async with browser(gateway_for(setup, views, tmp_path), view) as http:
        operations = await notebook_operations(http, view)

    assert (LENS in operations) is listed


async def test_a_page_follows_the_lens_it_mounts_and_no_other_scratch_widget(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    runtime = setup.fake._notebook(setup.notebook_id).runtime
    assert runtime is not None
    setup.channel.serve(
        setup.notebook_id,
        runtime,
        {name: model_body(name, {"count": 0}) for name in ("m-lens", "m-scratch")},
    )
    await setup.channel.send(
        setup.notebook_id, protocol.SetValues(values={"__scratch__-0": 1}), new_key()
    )
    notebook = f"{API}/notebooks/{setup.notebook_id}"

    async def read_state(http: httpx.AsyncClient, view: str) -> protocol.WidgetState:
        read = await http.get(f"/{view}{notebook}/runtime/studio/widgets", headers=PAGE)
        return msgspec.json.decode(read.content, type=protocol.WidgetState)

    def models(state: protocol.WidgetState) -> list[Any]:
        return [model["model_id"] for model in state.models]

    gateway = gateway_for(setup, views, tmp_path)
    async with (
        browser(gateway, "controls") as page,
        page.stream("GET", f"/controls{notebook}/events", headers=PAGE) as stream,
    ):
        events = frames(stream)
        await until_ready(events)
        before = await read_state(page, "controls")
        await page.get(setup.path("controls"), headers=PAGE)
        mounted = await read_state(page, "controls")
        for name in ("m-scratch", "m-lens"):
            setup.fake.publish(
                setup.notebook_id,
                "marimo",
                msgspec.json.encode({"marimo": model_body(name, {"count": 1})}),
            )
        with anyio.fail_after(3):
            message = (await anext(events)).decode(protocol.CustomMessage)

        async with browser(gateway, "plain") as other:
            without_controls = await read_state(other, "plain")

        setup.lens.media = None
        await page.get(setup.path("controls"), headers=PAGE)
        closed = await read_state(page, "controls")

    assert models(before) == []
    assert models(mounted) == ["m-lens"]
    assert mounted.values == {}
    assert message.custom.data == {"message": model_body("m-lens", {"count": 1})}
    assert models(without_controls) == []
    assert models(closed) == []


async def test_a_view_without_controls_may_not_read_the_lens_dock(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    async with browser(gateway_for(setup, views, tmp_path), "plain") as http:
        response = await http.get(setup.path("plain"), headers=PAGE)

    assert isinstance(problem_of(response), protocol.ForbiddenProblem)
    assert setup.lens.reads == []


@asynccontextmanager
async def client_lens(fake: FakeHost) -> AsyncGenerator[ClientLens]:
    """A `ClientLens` whose host client reaches `fake` over HTTP, through a
    gateway that relays the fake's API."""
    upstream = Gateway(
        fake,
        offered=fake.project.operations,
        capabilities=(),
        grant=Grant(serves(())),
        token=TOKEN,
        port=UPSTREAM_PORT,
    )
    async with (
        client_for(upstream, port=UPSTREAM_PORT) as (_, transport),
        HostClient(
            f"http://127.0.0.1:{UPSTREAM_PORT}{API}",
            TOKEN,
            transport=transport,
            name="marimo",
        ) as client,
    ):
        yield ClientLens(client)
    await upstream.aclose()


async def read_through_client(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> httpx.Response:
    """The answer to a view's read whose Lens capability runs the scratch
    execution the fake host scripts."""
    async with (
        client_lens(setup.fake) as reader,
        browser(gateway_for(setup, views, tmp_path, reader), "controls") as http,
    ):
        return await http.get(setup.path("controls"), headers=PAGE)


def failed(name: str) -> protocol.ExecutionFailedOutcome:
    """The outcome of a scratch execution whose code raised an exception of
    class `name`, as marimo reports it."""
    return protocol.ExecutionFailedOutcome(
        error=protocol.Error(
            kind="exception",
            message=f"{name} raised",
            name=name,
            range=None,
            related=(),
            severity="error",
            source="marimo",
            traceback=None,
        )
    )


@pytest.mark.parametrize("media", [DOCK, None], ids=["a Lens", "no Lens"])
async def test_a_runtime_with_marimo_lens_answers_its_lens_or_none(
    setup: Setup,
    views: dict[str, ArtifactLease],
    tmp_path: Path,
    media: protocol.Media | None,
) -> None:
    setup.fake.script_scratch(setup.notebook_id, media=media)

    response = await read_through_client(setup, views, tmp_path)

    assert response.status_code == 200, response.text
    assert msgspec.json.decode(
        response.content, type=protocol.LensDock
    ) == protocol.LensDock(installed=True, media=media, runtime_id=setup.lens.runtime)


@pytest.mark.parametrize("broken", [False, True], ids=["missing", "broken"])
async def test_a_runtime_that_cannot_import_marimo_lens_answers_not_installed(
    setup: Setup,
    views: dict[str, ArtifactLease],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    broken: bool,
) -> None:
    cannot_import_marimo_lens(monkeypatch, broken=broken)
    error = raised(PROGRAM)
    setup.fake.script_scratch(setup.notebook_id, outcome=failed(type(error).__name__))

    response = await read_through_client(setup, views, tmp_path)

    assert response.status_code == 200, response.text
    assert msgspec.json.decode(
        response.content, type=protocol.LensDock
    ) == protocol.LensDock(installed=False, media=None, runtime_id=setup.lens.runtime)


async def test_a_lens_program_that_fails_otherwise_answers_internal(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    setup.fake.script_scratch(setup.notebook_id, outcome=failed("AttributeError"))

    response = await read_through_client(setup, views, tmp_path)

    assert isinstance(problem_of(response), protocol.InternalProblem)


async def test_a_notebook_without_a_runtime_answers_not_found(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    setup.fake.reject(
        "runtime.execute",
        protocol.NoRuntimeProblem(
            detail=f"Notebook {setup.notebook_id} has no runtime"
        ),
    )

    response = await read_through_client(setup, views, tmp_path)

    assert isinstance(problem_of(response), protocol.NotFoundProblem)


@pytest.mark.parametrize(
    ("credentials", "offered"),
    [(Credentials.EDITOR, True), (Credentials.BEARER, False)],
    ids=["open", "open on a host without widgets"],
)
async def test_open_composes_the_lens_dock_beside_its_widgets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    credentials: Credentials,
    offered: bool,
) -> None:
    async with FakeHost(
        tmp_path, operations=STABLE_OPERATIONS, credentials=credentials
    ) as fake:
        notebook_id = fake.add_notebook("lens.py", ("summary",))
        async with (
            composed_gateway(
                fake, monkeypatch, token=TOKEN, port=PORT, lens=True
            ) as gateway,
            client_for(gateway, port=PORT) as (http, _),
            http.stream(
                "GET", f"{API}/events", headers=BEARER, params={"kinds": "notebook"}
            ) as stream,
        ):
            (record,) = await until_ready(frames(stream))
            read = await http.get(
                f"{API}/notebooks/{notebook_id}/studio/lens", headers=BEARER
            )

    operations = msgspec.json.decode(record.data)["notebook"]["operations"]
    assert (LENS in operations) is offered
    if not offered:
        assert isinstance(problem_of(read), protocol.UnsupportedOperationProblem)


@asynccontextmanager
async def studio_starts_fakes(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[None]:
    """Each marimo host Studio starts is a `FakeHost` with editor
    credentials, and its capabilities bind the production adapters, as for
    the marimo hosts `serve` and exports start."""

    @asynccontextmanager
    async def start_upstream(
        notebook: Path, **_options: object
    ) -> AsyncGenerator[tuple[FakeHost, tuple[protocol.NotebookId, ...]]]:
        async with FakeHost(
            notebook.parent,
            operations=STABLE_OPERATIONS,
            credentials=Credentials.EDITOR,
        ) as fake:
            yield fake, (fake.add_notebook(notebook.name, ("threshold",)),)

    async with HostClient(
        "http://127.0.0.1:9/api/marimo/v1", TOKEN, name="marimo", access_token="editor"
    ) as client:
        monkeypatch.setattr(_composition, "start_upstream", start_upstream)
        monkeypatch.setattr(_composition, "_client", lambda _upstream: client)
        yield


async def lens_of(
    http: httpx.AsyncClient, page: dict[str, str]
) -> tuple[set[str], httpx.Response]:
    """The notebook record's operations and the answer to a Lens read, as
    the `controls` view's page reaches them."""
    async with http.stream(
        "GET", f"/controls{API}/events", headers=page, params={"kinds": "notebook"}
    ) as stream:
        (record,) = await until_ready(frames(stream))
    notebook = msgspec.json.decode(record.data)["notebook"]
    read = await http.get(
        f"/controls{API}/notebooks/{notebook['id']}/studio/lens", headers=page
    )
    return set(notebook["operations"]), read


async def test_serve_neither_offers_nor_grants_the_lens_dock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notebook = notebook_with_controls(tmp_path)
    async with (
        studio_starts_fakes(monkeypatch),
        _composition.compose_readers(
            notebook,
            command=(sys.executable,),
            host="127.0.0.1",
            port=0,
            origin=None,
            base="",
            password=None,
            limit=1,
            idle=60,
            copy_limit=10_000_000,
        ) as assembly,
        client_for(
            assembly.listener.app, port=assembly.listener.sock.getsockname()[1]
        ) as (http, _),
    ):
        origin = str(http.base_url).rstrip("/")
        opened = await http.get("/controls/", headers={"Sec-Fetch-Site": "none"})
        assert opened.status_code == 200, opened.text
        operations, read = await lens_of(
            http, {"Origin": origin, "Sec-Fetch-Site": "same-origin"}
        )

    assert "studio.widget.send" in operations
    assert LENS not in operations
    assert isinstance(problem_of(read), protocol.UnsupportedOperationProblem)


async def test_an_export_neither_offers_nor_grants_the_lens_dock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notebook = notebook_with_controls(tmp_path)
    studio = load_studio(notebook)
    lease = build_view_project_sync(studio.view("controls"), profile="production")
    try:
        async with (
            studio_starts_fakes(monkeypatch),
            _composition._open_snapshot(
                notebook,
                studio,
                "controls",
                lease,
                frozenset({"threshold"}),
                1_000_000,
                command=(sys.executable,),
            ) as snapshot,
        ):
            origin = str(snapshot.http.base_url).rstrip("/")
            operations, read = await lens_of(
                snapshot.http, {"Origin": origin, "Sec-Fetch-Site": "same-origin"}
            )
    finally:
        lease.close()

    assert "studio.widget.send" in operations
    assert LENS not in operations
    assert isinstance(problem_of(read), protocol.UnsupportedOperationProblem)
