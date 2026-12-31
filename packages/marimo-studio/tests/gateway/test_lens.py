"""The notebook's Lens through the gateway.

A page docks the Lens it finds among the notebook's widget models. The
gateway runs in front of a `FakeHost` with the widgets capability, as
`marimo-studio open` composes it, and no cell a view shows holds the Lens.
`serve` composes its gateway in front of `FakeHost`s that stand in for the
marimo hosts it starts.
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

from marimo_studio import _attach, _composition
from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._delivery.published import grant_for
from marimo_studio._host.keys import new_key
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import Frame, Launch
from marimo_studio._views.build import publish_view
from marimo_studio._workspace.config import load_studio

from ..asgi_client import client_for
from ..capabilities.widgets_support import FakeWidgetChannel, model_body
from ..cli.test_serve import notebook_with_controls
from ..upstream.support import STABLE_OPERATIONS, Credentials, FakeHost, until_ready
from .test_widgets import (
    API,
    MARKER,
    PAGE,
    Setup,
    browser,
    frames,
    gateway_for,
    model_update,
    problem_of,
    publish,
    up_to,
)

pytestmark = pytest.mark.anyio

LENS_03 = {
    "_display": {"schema": "marimo-lens.display/1", "lens": "lens-1"},
    "layout": "IPY_MODEL_m-layout",
}
LENS_02 = {"_lens_id": "lens-1", "layout": "IPY_MODEL_m-layout"}
MODELS = {
    "m-layout": model_body("m-layout", {}),
    "m-lens": model_body("m-lens", LENS_03),
    "m-other": model_body("m-other", {"_display": {"schema": "another/1"}}),
}


@pytest.fixture
async def setup(tmp_path: Path) -> AsyncIterator[Setup]:
    async with FakeHost(tmp_path, credentials=Credentials.EDITOR) as fake:
        notebook_id = fake.add_notebook("lens.py", ("summary",))
        runtime = (
            await fake.start_runtime(
                notebook_id, protocol.StartRuntimeRequest(), new_key()
            )
        ).runtime
        channel = FakeWidgetChannel()
        channel.serve(notebook_id, runtime, MODELS)
        yield Setup(fake, channel, notebook_id)


@pytest.fixture
def views(tmp_path: Path) -> Iterator[dict[str, ArtifactLease]]:
    with ExitStack() as stack:
        published = {
            "controls": publish(tmp_path, "controls", ("controls",), shows=""),
            "plain": publish(tmp_path, "plain", ("values", "run"), shows=""),
        }
        for view in published.values():
            stack.callback(view.close)
        yield published


def heard(received: list[Frame]) -> list[Any]:
    """The widget messages among `received`."""
    messages = [
        frame.decode(protocol.CustomMessage).custom.data
        for frame in received
        if frame.event == "custom"
    ]
    return [message["message"] for message in messages if isinstance(message, dict)]


def tell(fake: FakeHost, notebook_id: protocol.NotebookId, *bodies: object) -> Frame:
    """Send `bodies` as marimo's notifications, and return a record that every
    page receives after them."""
    for body in bodies:
        fake.publish(notebook_id, "marimo", msgspec.json.encode({"marimo": body}))
    return fake.publish(notebook_id, "document", MARKER)


async def read(http: httpx.AsyncClient, setup: Setup, view: str) -> list[object]:
    """The ids of the models `view` reads."""
    response = await http.get(setup.path(view), headers=PAGE)
    state = msgspec.json.decode(response.content, type=protocol.WidgetState)
    return [model["model_id"] for model in state.models if isinstance(model, dict)]


async def poke(
    http: httpx.AsyncClient, setup: Setup, view: str, model: str
) -> httpx.Response:
    """Write to `model` from the page of `view`."""
    return await http.post(
        setup.path(view, send=True),
        json=model_update(model, count=1),
        headers={**PAGE, "Idempotency-Key": new_key()},
    )


@pytest.mark.parametrize("lens", [LENS_03, LENS_02], ids=["0.3", "0.2"])
async def test_a_view_with_controls_drives_the_lens_and_no_other_hidden_widget(
    setup: Setup,
    views: dict[str, ArtifactLease],
    tmp_path: Path,
    lens: dict[str, Any],
) -> None:
    runtime = setup.fake._notebook(setup.notebook_id).runtime
    setup.channel.serve(
        setup.notebook_id, runtime, {**MODELS, "m-lens": model_body("m-lens", lens)}
    )
    async with browser(gateway_for(setup, views, tmp_path)) as http:
        models = await read(http, setup, "controls")
        accepted = await poke(http, setup, "controls", "m-lens")
        refused = await poke(http, setup, "controls", "m-other")

    assert models == ["m-layout", "m-lens"]
    assert accepted.status_code == 202, accepted.text
    assert isinstance(problem_of(refused), protocol.ForbiddenProblem)


async def test_a_view_without_controls_reads_no_lens(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    async with browser(gateway_for(setup, views, tmp_path), "plain") as http:
        assert await read(http, setup, "plain") == []


async def test_every_page_of_a_view_hears_a_lens_open_change_and_close(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    def message(model: str, **body: object) -> dict[str, object]:
        return {"op": "model-lifecycle", "model_id": model, "message": body}

    update = message(
        "m-lens", method="update", state={"count": 1}, buffer_paths=[], buffers=[]
    )
    opened, closed = MODELS["m-lens"], message("m-lens", method="close")
    gateway = gateway_for(setup, views, tmp_path)

    def path(view: str) -> str:
        return f"/{view}{API}/notebooks/{setup.notebook_id}/events"

    with anyio.fail_after(5):
        async with (
            browser(gateway) as http,
            browser(gateway, "plain") as other,
            http.stream("GET", path("controls"), headers=PAGE) as first,
            http.stream("GET", path("controls"), headers=PAGE) as second,
            other.stream("GET", path("plain"), headers=PAGE) as theirs,
        ):
            streams = [frames(stream) for stream in (first, second, theirs)]
            for stream in streams:
                await until_ready(stream)
            last = tell(
                setup.fake,
                setup.notebook_id,
                update,
                MODELS["m-other"],
                opened,
                update,
                closed,
            )
            received = []
            for stream in streams:
                received.append(heard([frame async for frame in up_to(stream, last)]))

    assert received == [[opened, update, closed], [opened, update, closed], []]


def test_a_page_docks_the_lens_of_its_own_notebook_alone(tmp_path: Path) -> None:
    (tmp_path / "studio.toml").write_text(
        'title = "Sales"\ndefault = "overview"\nnotebook = "own.py"\n'
        '[sources.sales]\nnotebook = "sales.py"\n',
        encoding="utf-8",
    )
    for name in ("own.py", "sales.py"):
        (tmp_path / name).write_text(
            "import marimo\napp = marimo.App()\n", encoding="utf-8"
        )
    project = tmp_path / "views" / "overview"
    project.mkdir(parents=True)
    (project / "view.toml").write_text(
        'schema = 2\nprovider = "marimo-studio/vanilla"\ncapabilities = ["controls"]\n'
        '[sources.sales]\ncapabilities = ["controls"]\n',
        encoding="utf-8",
    )
    (project / "index.html").write_text(
        "<!doctype html><html><head><title>Overview</title></head>"
        '<body><main id="app-shell"></main></body></html>',
        encoding="utf-8",
    )
    with ExitStack() as stack:
        lease = publish_view(
            load_studio(tmp_path / "studio.toml").view("overview"), "production"
        )
        stack.callback(lease.close)

        assert grant_for(lease.artifact).lens
        assert not grant_for(lease.artifact, "sales").lens


async def test_a_reader_of_serve_hears_no_lens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notebook = notebook_with_controls(tmp_path)
    hosts: list[tuple[FakeHost, protocol.NotebookId]] = []

    @asynccontextmanager
    async def start_upstream(
        copy: Path, _launch: Launch, **_options: object
    ) -> AsyncGenerator[tuple[FakeHost, tuple[protocol.NotebookId, ...]]]:
        async with FakeHost(
            copy.parent, operations=STABLE_OPERATIONS, credentials=Credentials.EDITOR
        ) as fake:
            notebook_id = fake.add_notebook(copy.name, ("threshold",))
            hosts.append((fake, notebook_id))
            yield fake, (notebook_id,)

    async with (
        HostClient(
            "http://127.0.0.1:9/api/marimo/v1",
            "serve-token",
            name="marimo",
            access_token="editor",
        ) as client,
    ):
        monkeypatch.setattr(_attach, "start_upstream", start_upstream)
        monkeypatch.setattr(_attach, "_client", lambda _upstream: client)
        async with (
            _composition.compose_readers(
                notebook,
                Launch((sys.executable,)),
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
            page = {"Origin": origin, "Sec-Fetch-Site": "same-origin"}
            opened = await http.get("/controls/", headers={"Sec-Fetch-Site": "none"})
            assert opened.status_code == 200, opened.text
            async with http.stream(
                "GET", f"/controls{API}/events", headers=page
            ) as catalog:
                await until_ready(frames(catalog))
            ((fake, notebook_id),) = hosts
            async with http.stream(
                "GET", f"/controls{API}/notebooks/{notebook_id}/events", headers=page
            ) as stream:
                events = frames(stream)
                await until_ready(events)
                last = tell(fake, notebook_id, MODELS["m-lens"])
                with anyio.fail_after(5):
                    received = [frame async for frame in up_to(events, last)]

    assert heard(received) == []
