"""An export reads the attached host as the view's page sees it: the same
frames, and widget state and values as far as the view's grant reaches."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Awaitable, Mapping, Sequence
from functools import partial
from pathlib import Path
from typing import Any

import anyio
import pytest
from marimo_export import ReadSpec, Rules
from marimo_export.host import (
    HostClient,
    HostError,
    HostEvent,
    MediaHandle,
    ValueRead,
    WidgetState,
)
from marimo_export.host.experimental import (
    AdapterContext,
    ClosedDriver,
    HostDrivers,
    MarimoWidgetDriver,
)

from marimo_studio._delivery import view_host
from marimo_studio._delivery.published import recorded_grant
from marimo_studio._delivery.view_host import Decide, ViewHost, view_drivers
from marimo_studio._gateway.app import Gateway, ViewSite
from marimo_studio._gateway.protocol.api import Upstream
from marimo_studio._gateway.protocol.grants import serves
from marimo_studio._host import operations
from marimo_studio._host.grant import Grant, ViewCapability
from marimo_studio._host.keys import RequestKey
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import Frame

from ..asgi_client import client_for
from ..gateway.asgi_support import page_headers, redeem
from ..gateway.disclosure_support import (
    RESULTS,
    SHOWN,
    SOURCE,
    add_secrets,
    run_secrets,
)
from ..upstream.support import FakeHost
from ..workspace_api.fakes import StaticViews
from .test_recording import DOCUMENT, publish

pytestmark = pytest.mark.anyio

PORT = 49233


def whole(_notebook: str | None) -> Awaitable[Decide]:
    """The rule of a client that receives every frame."""

    async def decide(frame: Frame) -> Frame | None:
        return frame

    async def rule() -> Decide:
        return decide

    return rule()


async def ran(host: FakeHost) -> protocol.NotebookId:
    """Serve a notebook whose cell an author ran."""
    notebook = host.add_notebook("report.py", ("summary",))
    host.script_cell(
        notebook, "summary", media=protocol.Media(data="42", mimetype="text/plain")
    )
    await host.start_runtime(
        notebook, protocol.StartRuntimeRequest(), RequestKey("author-start")
    )
    await host.run(
        notebook,
        protocol.RunRequest(
            cells=(protocol.RequestedCell(id=protocol.CellId("cell-summary")),)
        ),
        RequestKey("author-run"),
    )
    return notebook


async def snapshots(client: HostClient, notebook: str) -> list[HostEvent]:
    return [
        *await client.snapshot(),
        *await client.snapshot(notebook),
    ]


async def test_an_export_reads_the_frames_a_page_receives(tmp_path: Path) -> None:
    async with FakeHost(tmp_path) as host:
        notebook = add_secrets(host)
        await run_secrets(host, notebook)
        page = DOCUMENT.replace(
            "</main>", '<marimo-cell name="shown"></marimo-cell></main>'
        )
        with publish(tmp_path, "report", ("values", "run"), page) as lease:
            gateway = Gateway(
                host,
                offered=host.project.operations,
                grant=Grant(serves(())),
                token="view-host-token",
                port=PORT,
                site=ViewSite(notebook, StaticViews({"report": lease}), tmp_path),
            )
            origin = gateway.view("report", PORT)
            async with client_for(origin, port=PORT) as (http, _):
                assert (await redeem(http, origin.launch_link())).status_code == 204

                class Page(HostClient):
                    """The page's own client, with its session."""

                    def forward(self, method, path, *, headers=None, **request):
                        return http.stream(
                            method,
                            f"/report/api/marimo/v1/{path}",
                            headers={
                                **dict(headers or {}),
                                **page_headers(origin.origin.url),
                            },
                            params=request["params"],
                        )

                async with Page("http://127.0.0.1/api/marimo/v1", "session") as page:
                    received = await snapshots(page, notebook)
            await gateway.aclose()

            surface = Upstream(
                host, frozenset(host.project.operations), notebook=notebook
            ).surface("view:report", recorded_grant(lease.artifact))
            async with ViewHost(host, partial(surface.rule, host)) as recorded:
                read = await snapshots(recorded, notebook)

    def content(events: Sequence[HostEvent]) -> list[tuple[str, dict[str, Any]]]:
        # A stream lists the attachment of the client that opened it.
        return [
            (event.kind, event.data) for event in events if event.kind != "attachment"
        ]

    assert content(read) == content(received)
    text = json.dumps(content(read))
    assert SHOWN in text
    assert [marker for marker in (*SOURCE, *RESULTS) if marker in text] == []
    record = next(event.data["notebook"] for event in read if event.kind == "notebook")
    assert "runtime.run" in record["operations"]
    assert "notebook.edit" not in record["operations"]


async def test_an_export_leaves_out_streams_studio_opened(tmp_path: Path) -> None:
    async with FakeHost(tmp_path) as host:
        notebook = await ran(host)
        surface = Upstream(
            host, frozenset(host.project.operations), notebook=notebook
        ).surface("view:report", Grant.for_view(()))
        async with (
            host.events(notebook),
            ViewHost(host, partial(surface.rule, host)) as recorded,
        ):
            held = (await host.notebook(notebook)).messages(
                "attachment", protocol.AttachmentMessage
            )
            read = await recorded.snapshot(notebook)

    assert held
    assert "attachment" not in {event.kind for event in read}


async def test_an_export_reads_streams_alone_through_the_view(tmp_path: Path) -> None:
    async with FakeHost(tmp_path) as host:
        notebook = host.add_notebook("report.py", ("summary",))
        async with ViewHost(host, whole) as recorded:
            with pytest.raises(HostError) as raised:
                await recorded.start(notebook)

    assert raised.value.code == "forbidden"
    assert host.forwarded == []


async def test_a_host_that_goes_silent_or_away_fails_the_read(tmp_path: Path) -> None:
    host = FakeHost(tmp_path)
    notebook = host.add_notebook("report.py", ("summary",))
    await host.aclose()

    async with ViewHost(host, whole) as recorded:
        with pytest.raises(HostError) as raised, anyio.fail_after(5):
            await recorded.snapshot(notebook)

    assert raised.value.code == "closed"


class Channel:
    """A widget channel that records what reaches it."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.models: tuple[dict[str, Any], ...] = ()

    async def read(self, notebook_id: str) -> WidgetState:
        self.calls.append("read")
        return WidgetState("rt-1", {}, self.models)

    async def send(
        self, notebook_id: str, request: dict[str, Any], **_: object
    ) -> dict[str, Any]:
        self.calls.append("send")
        return {"id": "rt-1"}


class Reader:
    """A value reader whose reads find no representation."""

    def check(self, reads: Mapping[str, ReadSpec], rules: Sequence[Rules]) -> None: ...

    async def read(self, notebook_id: str, variable_id: str, **_: object) -> ValueRead:
        raise HostError(
            "not-acceptable",
            "No representation.",
            problem={
                "type": "urn:marimo:problem:not-acceptable",
                "title": "Not acceptable",
                "status": 406,
            },
        )

    async def read_media(
        self, notebook_id: str, handle: MediaHandle, **_: object
    ) -> bytes:
        return b""


@pytest.fixture
async def client() -> AsyncIterator[HostClient]:
    async with HostClient("http://127.0.0.1:9/api/marimo/v1", "token") as client:
        yield client


@pytest.fixture
async def page(tmp_path: Path) -> AsyncIterator[ViewHost]:
    host = FakeHost(tmp_path)
    page = ViewHost(host, whole)
    async with host, page:
        yield page


@pytest.fixture
def channel(client: HostClient, monkeypatch: pytest.MonkeyPatch) -> Channel:
    """The channel behind the drivers marimo-export binds for `client`."""
    channel = Channel()

    async def bound(client: HostClient, notebook: str) -> HostDrivers:
        capabilities: Any = None
        context = AdapterContext(client, notebook, capabilities)
        return HostDrivers(inputs=MarimoWidgetDriver(context, channel), values=Reader())

    monkeypatch.setattr(view_host, "resolve_drivers", bound)
    return channel


@pytest.mark.parametrize(
    ("words", "reached"),
    [((), []), (("values",), []), (("controls",), ["read", "send"])],
    ids=["nothing", "values", "controls"],
)
async def test_an_export_reaches_widgets_as_the_grant_does(
    client: HostClient,
    page: ViewHost,
    channel: Channel,
    words: tuple[ViewCapability, ...],
    reached: list[str],
) -> None:
    inputs = (await view_drivers(client, page, "nb-1", Grant.for_view(words))).inputs

    if reached:
        assert isinstance(inputs, MarimoWidgetDriver)
        await inputs.channel.read("nb-1")
        await inputs.channel.send("nb-1", {}, key="k-1")
    else:
        # The recorder captures no widget state behind a closed driver.
        assert isinstance(inputs, ClosedDriver)
    assert channel.calls == reached


async def test_an_export_of_a_read_only_view_sends_nothing_to_widgets(
    client: HostClient, page: ViewHost, channel: Channel
) -> None:
    grant = Grant(frozenset({operations.WIDGET_READ}))
    inputs = (await view_drivers(client, page, "nb-1", grant)).inputs

    assert isinstance(inputs, MarimoWidgetDriver)
    with pytest.raises(HostError) as raised:
        await inputs.channel.send("nb-1", {}, key="k-1")
    assert raised.value.code == "forbidden"
    assert channel.calls == []


@pytest.mark.parametrize(
    ("cells", "models"),
    [
        (frozenset({"summary"}), ["m-child", "m-shown"]),
        (None, ["m-child", "m-shown"]),
        (frozenset(), []),
    ],
    ids=["shown", "any cell", "not shown"],
)
async def test_an_export_reads_the_models_its_page_shows(
    tmp_path: Path, channel: Channel, cells: frozenset[str] | None, models: list[str]
) -> None:
    def model(model_id: str, **state: str) -> dict[str, Any]:
        return {"model_id": model_id, "message": {"state": state}}

    channel.models = (
        model("m-child"),
        model("m-hidden", parent="IPY_MODEL_m-shown"),
        model("m-shown", layout="IPY_MODEL_m-child"),
    )
    async with FakeHost(tmp_path) as host:
        notebook = host.add_notebook("report.py", ("summary",))
        host.script_cell(
            notebook,
            "summary",
            media=protocol.Media(
                data='<marimo-anywidget data-model-id="m-shown">', mimetype="text/html"
            ),
        )
        await host.start_runtime(
            notebook, protocol.StartRuntimeRequest(), RequestKey("author-start")
        )
        await host.run(
            notebook,
            protocol.RunRequest(
                cells=(protocol.RequestedCell(id=protocol.CellId("cell-summary")),)
            ),
            RequestKey("author-run"),
        )
        grant = Grant.for_view(("controls",), cells=cells)
        surface = Upstream(
            host, frozenset(host.project.operations), notebook=notebook
        ).surface("view:report", grant)
        page = ViewHost(host, partial(surface.rule, host))
        async with page:
            inputs = (await view_drivers(page, page, notebook, grant)).inputs
            assert isinstance(inputs, MarimoWidgetDriver)
            state = await inputs.channel.read(notebook)

    shown = [model for model in channel.models if model["model_id"] in models]
    assert list(state.models) == shown


@pytest.mark.usefixtures("channel")
async def test_a_failed_read_keeps_the_problem_a_page_receives(
    client: HostClient, page: ViewHost
) -> None:
    granted = (
        await view_drivers(client, page, "nb-1", Grant.for_view(("values",)))
    ).values
    denied = (await view_drivers(client, page, "nb-1", Grant.for_view(()))).values

    assert granted is not None and denied is not None
    with pytest.raises(HostError) as failed:
        await granted.read("nb-1", "v-1")
    with pytest.raises(HostError) as refused:
        await denied.read("nb-1", "v-1")

    assert failed.value.problem is not None
    assert failed.value.problem["type"] == "urn:marimo-studio:problem:not-acceptable"
    assert refused.value.code == "forbidden"
