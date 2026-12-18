"""Widget sends, reads, and messages through the gateway.

The gateway runs in front of a `FakeHost` with the widgets capability over
`FakeWidgetChannel`. One view grants `controls`, another grants nothing.
"""

from __future__ import annotations

from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Collection,
    Iterator,
    Mapping,
)
from contextlib import AbstractAsyncContextManager, ExitStack, asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import httpx
import msgspec
import pytest

from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._capabilities.widgets.routes import routes
from marimo_studio._delivery.asgi_client import client_for
from marimo_studio._gateway.app import Gateway, ViewSite
from marimo_studio._gateway.protocol.grants import serves
from marimo_studio._host.capability import Capability
from marimo_studio._host.grant import Grant, ViewCapability
from marimo_studio._host.keys import new_key
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import Frame, FrameReader
from marimo_studio._views.build import publish_view
from marimo_studio._workspace.project_manifest import encode_view_manifest

from ..capabilities.widgets_support import FakeWidgetChannel, model_body
from ..helpers import load_standalone_project
from ..upstream.support import STABLE_OPERATIONS, Credentials, FakeHost, until_ready
from ..workspace_api.fakes import StaticViews
from .asgi_support import composed_gateway, redeem

pytestmark = pytest.mark.anyio

PORT = 49271
STUDIO_PORT = 49272
ORIGIN = f"http://127.0.0.1:{PORT}"
TOKEN = "widgets-gateway-token"
BEARER = {"Authorization": f"Bearer {TOKEN}"}
PAGE = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
API = "/api/marimo/v1"
WIDGET_OPERATIONS = {"studio.widget.send", "studio.widget.read"}
STAMP = "2026-11-23T12:00:00.123456Z"
SET_SLIDER = {"kind": "set_values", "values": {"Xref-0": 55}}
MODEL_UPDATE = (
    b'{"marimo":{"op":"model-lifecycle","model_id":"m-1","message":'
    b'{"method":"update","state":{"count":4},"buffer_paths":[],"buffers":[]}}}'
)
# A record every view receives as the host sent it, to mark a point on a stream.
MARKER = b'{"document":{"notebook_id":"marker","order":[]}}'


def publish(
    root: Path, name: str, capabilities: tuple[ViewCapability, ...]
) -> ArtifactLease:
    project_root = root / "views" / name
    project_root.mkdir(parents=True, exist_ok=True)
    (project_root / "view.toml").write_text(
        encode_view_manifest("marimo-studio/vanilla", capabilities), encoding="utf-8"
    )
    (project_root / "index.html").write_text(
        "<!doctype html><html><head><title>View</title></head><body>"
        '<main id="app-shell"></main>'
        "</body></html>",
        encoding="utf-8",
    )
    return publish_view(load_standalone_project(project_root), "development")


class Setup:
    def __init__(
        self,
        fake: FakeHost,
        channel: FakeWidgetChannel,
        notebook_id: protocol.NotebookId,
    ) -> None:
        self.fake = fake
        self.channel = channel
        self.notebook_id = notebook_id

    def path(self, view: str | None = None, *, send: bool = False) -> str:
        base = API if view is None else f"/{view}{API}"
        suffix = "/send" if send else ""
        return f"{base}/notebooks/{self.notebook_id}/runtime/studio/widgets{suffix}"


@pytest.fixture
async def setup(tmp_path: Path) -> AsyncIterator[Setup]:
    async with FakeHost(tmp_path, credentials=Credentials.EDITOR) as fake:
        notebook_id = fake.add_notebook("widgets.py", ("filters",))
        runtime = (
            await fake.start_runtime(
                notebook_id, protocol.StartRuntimeRequest(), new_key()
            )
        ).runtime
        channel = FakeWidgetChannel()
        channel.serve(notebook_id, runtime, {"m-1": model_body("m-1", {"count": 0})})
        yield Setup(fake, channel, notebook_id)


@pytest.fixture
def views(tmp_path: Path) -> Iterator[dict[str, ArtifactLease]]:
    published = {
        "controls": publish(tmp_path, "controls", ("controls",)),
        "plain": publish(tmp_path, "plain", ()),
    }
    with ExitStack() as stack:
        for view in published.values():
            stack.callback(view.close)
        yield published


def gateway_for(
    setup: Setup,
    views: Mapping[str, ArtifactLease] | StaticViews,
    tmp_path: Path,
) -> Gateway:
    capabilities = [Capability(routes(setup.channel))]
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
        site=ViewSite(
            setup.notebook_id,
            views if isinstance(views, StaticViews) else StaticViews(views),
            assets,
            framing=(STUDIO_PORT,),
        ),
    )


@asynccontextmanager
async def browser(
    gateway: Gateway, view: str = "controls"
) -> AsyncGenerator[httpx.AsyncClient]:
    origin = gateway.view(view, PORT)
    async with client_for(origin, port=PORT) as (http, _):
        opened = await redeem(http, origin.launch_link())
        assert opened.status_code == 204
        yield http


async def frames(response: httpx.Response) -> AsyncIterator[Frame]:
    reader = FrameReader()
    async for chunk in response.aiter_raw():
        for frame in reader.feed(chunk):
            yield frame


def problem_of(response: httpx.Response) -> protocol.Problem:
    assert response.headers["content-type"] == "application/problem+json"
    problem = msgspec.json.decode(response.content, type=protocol.Problem)
    assert problem.status == response.status_code
    return problem


@pytest.mark.parametrize(
    ("query", "status"),
    [("runtime_id=old", 409), ("runtime_id=", 400), ("runtime_id=x&runtime_id=y", 400)],
)
async def test_rejects_a_widget_send_for_an_invalid_or_stale_runtime(
    setup: Setup,
    views: dict[str, ArtifactLease],
    tmp_path: Path,
    query: str,
    status: int,
) -> None:
    async with browser(gateway_for(setup, views, tmp_path)) as http:
        response = await http.post(
            f"{setup.path('controls', send=True)}?{query}",
            json=SET_SLIDER,
            headers={**PAGE, "Idempotency-Key": "k-1"},
        )
    assert problem_of(response).status == status
    assert setup.channel.sent == []


# Composition


@pytest.mark.parametrize(
    ("credentials", "offered", "widgets"),
    [
        (Credentials.EDITOR, STABLE_OPERATIONS, WIDGET_OPERATIONS),
        (Credentials.BEARER, STABLE_OPERATIONS | WIDGET_OPERATIONS, WIDGET_OPERATIONS),
        (
            Credentials.BEARER,
            STABLE_OPERATIONS | {"studio.widget.read"},
            {"studio.widget.read"},
        ),
        (Credentials.BEARER, STABLE_OPERATIONS, set()),
    ],
    ids=["managed", "both native", "native read", "attached"],
)
async def test_gateway_advertises_widgets_it_can_reach(
    tmp_path: Path,
    credentials: Credentials,
    offered: frozenset[str],
    widgets: set[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with (
        FakeHost(tmp_path, credentials=credentials, operations=offered) as fake,
        composed_gateway(fake, monkeypatch, token=TOKEN, port=PORT) as gateway,
        client_for(gateway, port=PORT) as (http, _),
        http.stream(
            "GET", f"{API}/events", headers=BEARER, params={"kinds": "host"}
        ) as stream,
    ):
        (host,) = await until_ready(frames(stream))

    advertised = set(msgspec.json.decode(host.data)["host"]["operations"])
    assert advertised & WIDGET_OPERATIONS == widgets


async def test_an_attached_host_advertises_no_widget_operations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with FakeHost(tmp_path) as fake:
        notebook_id = fake.add_notebook("widgets.py", ("filters",))
        async with (
            composed_gateway(fake, monkeypatch, token=TOKEN, port=PORT) as gateway,
            client_for(gateway, port=PORT) as (http, _),
            http.stream(
                "GET", f"{API}/events", headers=BEARER, params={"kinds": "notebook"}
            ) as stream,
        ):
            (record,) = await until_ready(frames(stream))
            read = await http.get(
                f"{API}/notebooks/{notebook_id}/runtime/studio/widgets", headers=BEARER
            )

    operations = msgspec.json.decode(record.data)["notebook"]["operations"]
    assert WIDGET_OPERATIONS.isdisjoint(operations)
    assert isinstance(problem_of(read), protocol.UnsupportedOperationProblem)


# Sends and reads


async def test_a_send_answers_202_with_the_runtime(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    key = new_key()
    async with client_for(gateway_for(setup, views, tmp_path), port=PORT) as (http, _):
        response = await http.post(
            setup.path(send=True),
            json=SET_SLIDER,
            headers={**BEARER, "Idempotency-Key": key},
        )

    assert response.status_code == 202
    runtime = msgspec.json.decode(response.content, type=protocol.Runtime)
    assert runtime.notebook_id == setup.notebook_id
    ((notebook_id, request, sent_key),) = setup.channel.sent
    assert (notebook_id, request, sent_key) == (
        setup.notebook_id,
        protocol.SetValues(values={"Xref-0": 55}),
        key,
    )


async def test_a_read_answers_the_widget_state(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    async with client_for(gateway_for(setup, views, tmp_path), port=PORT) as (http, _):
        await http.post(
            setup.path(send=True),
            json=SET_SLIDER,
            headers={**BEARER, "Idempotency-Key": new_key()},
        )
        response = await http.get(setup.path(), headers=BEARER)

    assert response.status_code == 200
    state = msgspec.json.decode(response.content)
    assert state["values"] == {"Xref-0": 55}
    assert [model["model_id"] for model in state["models"]] == ["m-1"]


@pytest.mark.parametrize(
    ("body", "headers"),
    [
        (SET_SLIDER, {}),
        ({**SET_SLIDER, "future": True}, {"Idempotency-Key": "k-1"}),
        ({"kind": "reset"}, {"Idempotency-Key": "k-2"}),
    ],
    ids=["no key", "unknown member", "unknown kind"],
)
async def test_an_invalid_send_is_refused_unsent(
    setup: Setup,
    views: dict[str, ArtifactLease],
    tmp_path: Path,
    body: dict[str, object],
    headers: dict[str, str],
) -> None:
    async with client_for(gateway_for(setup, views, tmp_path), port=PORT) as (http, _):
        response = await http.post(
            setup.path(send=True), json=body, headers={**BEARER, **headers}
        )

    assert isinstance(problem_of(response), protocol.InvalidRequestProblem)
    assert setup.channel.sent == []


async def test_a_key_reused_for_another_request_is_a_conflict(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    headers = {**BEARER, "Idempotency-Key": new_key()}
    async with client_for(gateway_for(setup, views, tmp_path), port=PORT) as (http, _):
        await http.post(setup.path(send=True), json=SET_SLIDER, headers=headers)
        response = await http.post(
            setup.path(send=True),
            json={"kind": "set_values", "values": {"Xref-0": 56}},
            headers=headers,
        )

    assert isinstance(problem_of(response), protocol.ConflictProblem)


async def test_a_notebook_without_a_runtime_answers_no_runtime(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    setup.channel.serve(setup.notebook_id, None)
    async with client_for(gateway_for(setup, views, tmp_path), port=PORT) as (http, _):
        read = await http.get(setup.path(), headers=BEARER)
        send = await http.post(
            setup.path(send=True),
            json=SET_SLIDER,
            headers={**BEARER, "Idempotency-Key": new_key()},
        )

    assert isinstance(problem_of(read), protocol.NoRuntimeProblem)
    assert isinstance(problem_of(send), protocol.NoRuntimeProblem)


# Grants


async def test_a_view_with_controls_sends_and_reads(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    async with browser(gateway_for(setup, views, tmp_path)) as http:
        send = await http.post(
            setup.path("controls", send=True),
            json=SET_SLIDER,
            headers={**PAGE, "Idempotency-Key": new_key()},
        )
        read = await http.get(setup.path("controls"), headers=PAGE)

    assert (send.status_code, read.status_code) == (202, 200)


async def test_a_view_without_controls_may_not_send_or_read(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    async with browser(gateway_for(setup, views, tmp_path), "plain") as http:
        send = await http.post(
            setup.path("plain", send=True),
            json=SET_SLIDER,
            headers={**PAGE, "Idempotency-Key": new_key()},
        )
        read = await http.get(setup.path("plain"), headers=PAGE)

    assert isinstance(problem_of(send), protocol.ForbiddenProblem)
    assert isinstance(problem_of(read), protocol.ForbiddenProblem)
    assert setup.channel.sent == []


@pytest.mark.parametrize(
    ("view", "operations"),
    [("controls", WIDGET_OPERATIONS), ("plain", set())],
)
async def test_a_view_learns_its_widget_operations_from_its_notebook_record(
    setup: Setup,
    views: dict[str, ArtifactLease],
    tmp_path: Path,
    view: str,
    operations: set[str],
) -> None:
    async with (
        browser(gateway_for(setup, views, tmp_path), view) as http,
        http.stream(
            "GET", f"/{view}{API}/events", headers=PAGE, params={"kinds": "notebook"}
        ) as stream,
    ):
        (record,) = await until_ready(frames(stream))

    advertised = set(msgspec.json.decode(record.data)["notebook"]["operations"])
    assert advertised & WIDGET_OPERATIONS == operations


# Widget messages


@pytest.mark.parametrize(
    ("view", "messages"), [("controls", 1), ("plain", 0)], ids=["controls", "plain"]
)
@pytest.mark.parametrize("event", ["marimo", "custom"])
async def test_widget_messages_reach_only_views_with_controls(
    setup: Setup,
    views: dict[str, ArtifactLease],
    tmp_path: Path,
    view: str,
    messages: int,
    event: str,
) -> None:
    expected = {"message": msgspec.json.decode(MODEL_UPDATE)["marimo"]}
    async with (
        browser(gateway_for(setup, views, tmp_path), view) as http,
        http.stream(
            "GET", f"/{view}{API}/notebooks/{setup.notebook_id}/events", headers=PAGE
        ) as stream,
    ):
        events = frames(stream)
        await until_ready(events)
        data = (
            MODEL_UPDATE
            if event == "marimo"
            else msgspec.json.encode(
                {
                    "custom": {
                        "type": "studio.widget-message",
                        "data": expected,
                    },
                    "time": STAMP,
                }
            )
        )
        setup.fake.publish(setup.notebook_id, event, data)
        setup.fake.publish(
            setup.notebook_id, "marimo", b'{"marimo":{"op":"completed-run"}}'
        )
        setup.fake.publish(setup.notebook_id, "document", MARKER)
        received: list[Frame] = []
        async for frame in events:
            received.append(frame)
            if frame.data == MARKER:
                break

    assert all(frame.event == "custom" for frame in received[:-1])
    widget_messages = [
        frame.decode(protocol.CustomMessage).custom.data
        for frame in received
        if frame.data != MARKER
    ]
    assert widget_messages == [expected][:messages]


@pytest.mark.parametrize("timestamp", [STAMP, None], ids=["timestamped", "untimed"])
async def test_widget_replay_preserves_the_upstream_timestamp_and_cursor(
    setup: Setup,
    views: dict[str, ArtifactLease],
    tmp_path: Path,
    timestamp: str | None,
) -> None:
    path = f"/controls{API}/notebooks/{setup.notebook_id}/events"
    notification = msgspec.json.decode(MODEL_UPDATE)
    if timestamp is not None:
        notification["time"] = timestamp
    with anyio.fail_after(3):
        async with browser(gateway_for(setup, views, tmp_path)) as http:
            async with http.stream("GET", path, headers=PAGE) as stream:
                events = frames(stream)
                await until_ready(events)
                marker = setup.fake.publish(setup.notebook_id, "document", MARKER)
                upstream = setup.fake.publish(
                    setup.notebook_id,
                    "marimo",
                    msgspec.json.encode(notification),
                )
                live = await anext(events)
                assert live.id == marker.id
                live = await anext(events)
            assert marker.id is not None
            async with http.stream(
                "GET", path, headers={**PAGE, "Last-Event-ID": marker.id}
            ) as stream:
                replayed = await anext(
                    frame async for frame in frames(stream) if frame.event == "custom"
                )

    assert live.id == replayed.id == upstream.id
    assert msgspec.json.decode(live.data)["time"] == (
        timestamp or "1970-01-01T00:00:00Z"
    )
    assert replayed.data == live.data


async def test_republishing_with_a_new_grant_ends_the_views_stream(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    publications = StaticViews(views)
    gateway = gateway_for(setup, publications, tmp_path)
    path = f"/controls{API}/notebooks/{setup.notebook_id}/events"
    async with (
        browser(gateway) as http,
        http.stream("GET", path, headers=PAGE) as stream,
    ):
        events = frames(stream)
        await until_ready(events)
        with publish(tmp_path, "controls", ()) as new:
            publications.publish("controls", new)
            setup.fake.publish(setup.notebook_id, "marimo", MODEL_UPDATE)
            with anyio.fail_after(2):
                assert [frame async for frame in events] == []
                async with http.stream("GET", path, headers=PAGE) as reopened:
                    reopened_events = frames(reopened)
                    await until_ready(reopened_events)
                    setup.fake.publish(setup.notebook_id, "marimo", MODEL_UPDATE)
                    marker = setup.fake.publish(setup.notebook_id, "document", MARKER)
                    assert (await anext(reopened_events)).id == marker.id


async def test_a_burst_of_widget_messages_reads_permissions_once_per_stream(
    setup: Setup,
    views: dict[str, ArtifactLease],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalogs: list[Collection[str]] = []
    events = setup.fake.events

    def counted(
        notebook_id: protocol.NotebookId | None = None, **options: Any
    ) -> AbstractAsyncContextManager[AsyncIterator[Frame]]:
        if notebook_id is None:
            catalogs.append(options.get("kinds", ()))
        return events(notebook_id, **options)

    monkeypatch.setattr(setup.fake, "events", counted)
    path = f"/controls{API}/notebooks/{setup.notebook_id}/events"
    with anyio.fail_after(3):
        async with (
            browser(gateway_for(setup, views, tmp_path)) as http,
            http.stream("GET", path, headers=PAGE) as stream,
        ):
            received = frames(stream)
            await until_ready(received)
            for _ in range(5):
                setup.fake.publish(setup.notebook_id, "marimo", MODEL_UPDATE)
            setup.fake.publish(setup.notebook_id, "document", MARKER)
            relayed = [await anext(received) for _ in range(6)]

    assert [frame.data == MARKER for frame in relayed] == [False] * 5 + [True]
    assert len(catalogs) == 1


async def test_widget_messages_stop_when_the_notebook_loses_its_path(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    path = f"/controls{API}/notebooks/{setup.notebook_id}/events"
    with anyio.fail_after(3):
        async with (
            browser(gateway_for(setup, views, tmp_path)) as http,
            http.stream(
                "GET", path, headers=PAGE, params={"kinds": "custom,document"}
            ) as stream,
        ):
            received = frames(stream)
            await until_ready(received)
            setup.fake.publish(setup.notebook_id, "marimo", MODEL_UPDATE)
            assert (await anext(received)).event == "custom"
            setup.fake.move(setup.notebook_id, None)
            # The gateway follows the record on its own catalog stream, which
            # carries no order relative to this one.
            await anyio.wait_all_tasks_blocked()
            setup.fake.publish(setup.notebook_id, "marimo", MODEL_UPDATE)
            marker = setup.fake.publish(setup.notebook_id, "document", MARKER)
            assert (await anext(received)).id == marker.id


async def test_a_views_stream_ends_when_its_permission_catalog_ends(
    setup: Setup,
    views: dict[str, ArtifactLease],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = setup.fake.events
    catalog_ends = anyio.Event()

    @asynccontextmanager
    async def ending_catalog(
        notebook_id: protocol.NotebookId | None = None, **options: Any
    ) -> AsyncGenerator[AsyncIterator[Frame]]:
        async with events(notebook_id, **options) as frames:
            if notebook_id is not None:
                yield frames
                return

            async def until_ended() -> AsyncIterator[Frame]:
                async for frame in frames:
                    yield frame
                    if frame.event == "ready":
                        await catalog_ends.wait()
                        return

            yield until_ended()

    monkeypatch.setattr(setup.fake, "events", ending_catalog)
    path = f"/controls{API}/notebooks/{setup.notebook_id}/events"
    with anyio.fail_after(3):
        async with (
            browser(gateway_for(setup, views, tmp_path)) as http,
            http.stream("GET", path, headers=PAGE) as stream,
        ):
            received = frames(stream)
            await until_ready(received)
            catalog_ends.set()
            assert [frame async for frame in received] == []
