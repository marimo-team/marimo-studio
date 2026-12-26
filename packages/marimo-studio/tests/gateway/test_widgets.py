"""Widget sends, reads, and messages through the gateway.

The gateway runs in front of a `FakeHost` with the widgets capability over
`FakeWidgetChannel`. The notebook's cell `filters` renders the slider
`Xref-0` and the widget model `m-1`, and its cell `hidden` renders the
slider `Hid-0` and the model `m-hidden`. The views `controls` (granting
`controls`) and `plain` (granting nothing) show `filters`. The view
`elsewhere` grants `controls` and shows no cell. The view `panel` shows the
cell `panel`, which a test runs with the output it needs.
"""

from __future__ import annotations

from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Collection,
    Iterator,
    Mapping,
    Sequence,
)
from contextlib import AbstractAsyncContextManager, ExitStack, asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import httpx
import msgspec
import pytest
from marimo_export.recording import MediaValue

from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._capabilities.media.held import HeldMedia
from marimo_studio._capabilities.values.port import ReadInfo
from marimo_studio._capabilities.values.routes import routes as value_routes
from marimo_studio._capabilities.widgets.routes import routes
from marimo_studio._gateway.app import Gateway, ViewSite
from marimo_studio._gateway.protocol.grants import serves
from marimo_studio._host.capability import Capability
from marimo_studio._host.grant import Grant, ViewCapability
from marimo_studio._host.keys import new_key, new_shared_key
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import Frame, FrameReader
from marimo_studio._views.build import publish_view
from marimo_studio._workspace.project_manifest import encode_view_manifest

from ..asgi_client import client_for
from ..capabilities.values_support import FakeValueReader
from ..capabilities.widgets_support import FakeWidgetChannel, model_body
from ..helpers import load_standalone_project
from ..upstream.support import STABLE_OPERATIONS, Credentials, FakeHost, until_ready
from ..workspace_api.fakes import StaticViews
from .asgi_support import composed_gateway, redeem
from .marimo_markup import array, control, widget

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
HIDDEN_UPDATE = (
    b'{"marimo":{"op":"model-lifecycle","model_id":"m-hidden","message":'
    b'{"method":"update","state":{"count":9},"buffer_paths":[],"buffers":[]}}}'
)
FILTERS = (
    "<marimo-ui-element object-id='Xref-0' random-id='r1'>"
    "<marimo-slider data-initial-value='20'></marimo-slider></marimo-ui-element>"
    "<marimo-ui-element object-id='Xref-1' random-id='r2'>"
    "<marimo-anywidget data-model-id='&quot;m-1&quot;'></marimo-anywidget>"
    "</marimo-ui-element>"
)
HIDDEN = (
    "<marimo-ui-element object-id='Hid-0' random-id='r3'>"
    "<marimo-slider data-initial-value='1'></marimo-slider></marimo-ui-element>"
    "<marimo-anywidget data-model-id='&quot;m-hidden&quot;'></marimo-anywidget>"
)
# A record every view receives as the host sent it, to mark a point on a stream.
MARKER = b'{"document":{"notebook_id":"marker","order":[]}}'


def publish(
    root: Path,
    name: str,
    capabilities: tuple[ViewCapability, ...],
    shows: str = '<marimo-cell name="filters"></marimo-cell>',
) -> ArtifactLease:
    project_root = root / "views" / name
    project_root.mkdir(parents=True, exist_ok=True)
    (project_root / "view.toml").write_text(
        encode_view_manifest("marimo-studio/vanilla", capabilities), encoding="utf-8"
    )
    (project_root / "index.html").write_text(
        "<!doctype html><html><head><title>View</title></head><body>"
        f'<main id="app-shell">{shows}</main>'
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

    async def show(
        self,
        cell: str,
        media: protocol.Media,
        variables: Sequence[protocol.Variable] = (),
    ) -> None:
        """Run `cell`, which binds `variables`, with `media` as its output."""
        self.fake.script_cell(self.notebook_id, cell, media=media, variables=variables)
        await self.fake.run(
            self.notebook_id,
            protocol.RunRequest(
                cells=(protocol.RequestedCell(id=protocol.CellId(f"cell-{cell}")),)
            ),
            new_key(),
        )


@pytest.fixture
async def setup(tmp_path: Path) -> AsyncIterator[Setup]:
    async with FakeHost(tmp_path, credentials=Credentials.EDITOR) as fake:
        notebook_id = fake.add_notebook(
            "widgets.py", ("filters", "hidden", "panel", "inputs")
        )
        runtime = (
            await fake.start_runtime(
                notebook_id, protocol.StartRuntimeRequest(), new_key()
            )
        ).runtime
        channel = FakeWidgetChannel()
        served = Setup(fake, channel, notebook_id)
        for cell, markup in (("filters", FILTERS), ("hidden", HIDDEN)):
            await served.show(cell, protocol.Media(mimetype="text/html", data=markup))
        channel.serve(
            notebook_id,
            runtime,
            {
                "m-1": model_body("m-1", {"count": 0}),
                "m-hidden": model_body("m-hidden", {"count": 1}),
            },
        )
        yield served


@pytest.fixture
def views(tmp_path: Path) -> Iterator[dict[str, ArtifactLease]]:
    published = {
        "controls": publish(tmp_path, "controls", ("controls",)),
        "plain": publish(tmp_path, "plain", ()),
        "elsewhere": publish(tmp_path, "elsewhere", ("controls",), shows=""),
        "panel": publish(
            tmp_path, "panel", (), shows='<marimo-cell name="panel"></marimo-cell>'
        ),
        "values": publish(
            tmp_path,
            "values",
            ("values",),
            shows='<marimo-output value="level"></marimo-output>',
        ),
    }
    with ExitStack() as stack:
        for view in published.values():
            stack.callback(view.close)
        yield published


def gateway_for(
    setup: Setup,
    views: Mapping[str, ArtifactLease] | StaticViews,
    tmp_path: Path,
    *others: Capability,
) -> Gateway:
    """A gateway with the widgets capability and `others`."""
    capabilities = [Capability(routes(setup.channel)), *others]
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
    assert [model["model_id"] for model in state["models"]] == ["m-1", "m-hidden"]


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


async def test_a_view_without_controls_reads_widget_state_and_may_not_send(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    await setup.channel.send(
        setup.notebook_id,
        protocol.SetValues(values={"Xref-0": 25, "Hid-0": 7}),
        new_key(),
    )
    async with browser(gateway_for(setup, views, tmp_path), "plain") as http:
        send = await http.post(
            setup.path("plain", send=True),
            json=SET_SLIDER,
            headers={**PAGE, "Idempotency-Key": new_key()},
        )
        read = await http.get(setup.path("plain"), headers=PAGE)

    assert isinstance(problem_of(send), protocol.ForbiddenProblem)
    assert len(setup.channel.sent) == 1
    assert read.status_code == 200
    state = msgspec.json.decode(read.content, type=protocol.WidgetState)
    assert state.values == {"Xref-0": 25}
    assert [model["model_id"] for model in state.models] == ["m-1"]


@pytest.mark.parametrize("view", ["controls", "elsewhere"])
async def test_a_view_reads_only_the_controls_its_shown_cells_render(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path, view: str
) -> None:
    await setup.channel.send(
        setup.notebook_id,
        protocol.SetValues(values={"Xref-0": 25, "Hid-0": 7}),
        new_key(),
    )
    async with browser(gateway_for(setup, views, tmp_path), view) as http:
        read = await http.get(setup.path(view), headers=PAGE)

    state = msgspec.json.decode(read.content, type=protocol.WidgetState)
    shown = view == "controls"
    assert state.values == ({"Xref-0": 25} if shown else {})
    assert [model["model_id"] for model in state.models] == (["m-1"] if shown else [])


@pytest.mark.parametrize(
    ("mimetype", "data", "values", "models"),
    [
        ("text/plain", HIDDEN, {}, []),
        (
            "text/html",
            array("Arr-0", control("Hid-0"), widget("Hid-1", "m-hidden")),
            {"Hid-0": 7},
            ["m-hidden"],
        ),
    ],
    ids=["a control's markup as text", "mo.ui.array of a slider and a widget"],
)
async def test_a_view_reads_the_controls_its_page_mounts_for_an_output(
    setup: Setup,
    views: dict[str, ArtifactLease],
    tmp_path: Path,
    mimetype: str,
    data: str,
    values: dict[str, int],
    models: list[str],
) -> None:
    await setup.show("panel", protocol.Media(mimetype=mimetype, data=data))
    await setup.channel.send(
        setup.notebook_id,
        protocol.SetValues(values={"Xref-0": 25, "Hid-0": 7}),
        new_key(),
    )
    async with browser(gateway_for(setup, views, tmp_path), "panel") as http:
        read = await http.get(setup.path("panel"), headers=PAGE)

    state = msgspec.json.decode(read.content, type=protocol.WidgetState)
    assert state.values == values
    assert [model["model_id"] for model in state.models] == models


def model_update(model: str, **state: object) -> dict[str, object]:
    message = {"kind": "update", "state": state, "buffer_paths": []}
    return {"kind": "model", "model_id": model, "message": message, "buffers": []}


def call(control: str) -> dict[str, object]:
    return {"kind": "invoke", "namespace": control, "name": "search", "args": {}}


@pytest.mark.parametrize(
    "request_body",
    [
        {"kind": "set_values", "values": {"Hid-0": 5}},
        {"kind": "set_values", "values": {"Xref-0": 5, "Hid-0": 5}},
        model_update("m-hidden", count=5),
        model_update("m-1", child="anywidget:m-hidden"),
        call("Hid-0"),
    ],
    ids=["value", "one of two", "model", "a model it names", "function"],
)
async def test_a_view_reaches_no_control_it_does_not_show(
    setup: Setup,
    views: dict[str, ArtifactLease],
    tmp_path: Path,
    request_body: dict[str, object],
) -> None:
    async with browser(gateway_for(setup, views, tmp_path)) as http:
        response = await http.post(
            setup.path("controls", send=True),
            json=request_body,
            headers={**PAGE, "Idempotency-Key": new_key()},
        )

    assert isinstance(problem_of(response), protocol.ForbiddenProblem)
    assert setup.channel.sent == []


async def set_controls(
    http: httpx.AsyncClient, setup: Setup, view: str, **controls: object
) -> httpx.Response:
    return await http.post(
        setup.path(view, send=True),
        json={"kind": "set_controls", "controls": controls},
        headers={**PAGE, "Idempotency-Key": new_key()},
    )


async def test_a_page_sets_a_control_it_shows_by_its_variable(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    setup.channel.held = {"level": "Xref-0", "secret": "Hid-0"}
    async with browser(gateway_for(setup, views, tmp_path)) as http:
        accepted = await set_controls(http, setup, "controls", level=30)
        refused = await set_controls(http, setup, "controls", level=101)
        hidden = [
            await set_controls(http, setup, "controls", **{name: 30})
            for name in ("secret", "missing")
        ]
        both = await set_controls(http, setup, "controls", level=40, secret=40)

    assert accepted.status_code == 202
    assert isinstance(problem_of(refused), protocol.InvalidRequestProblem)
    # An answer does not tell a hidden control from a variable without one.
    assert [problem_of(answer).detail for answer in hidden] == [
        "This view shows no control named secret",
        "This view shows no control named missing",
    ]
    assert isinstance(problem_of(both), protocol.ForbiddenProblem)
    ((_, sent, _),) = setup.channel.sent
    assert sent == protocol.SetValues(values={"Xref-0": 30})


async def up_to(stream: AsyncIterator[Frame], last: Frame) -> AsyncIterator[Frame]:
    async for frame in stream:
        yield frame
        if frame.id == last.id:
            return


async def test_the_result_of_a_call_reaches_the_view_that_made_it(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    def path(view: str) -> str:
        return f"/{view}{API}/notebooks/{setup.notebook_id}/events"

    def returned(key: str) -> bytes:
        result = {
            "op": "function-call-result",
            "function_call_id": key,
            "return_value": {"html": control("Lazy-0")},
        }
        return msgspec.json.encode({"marimo": result})

    gateway = gateway_for(setup, views, tmp_path)
    with anyio.fail_after(5):
        async with (
            browser(gateway) as http,
            browser(gateway, "plain") as other,
            http.stream("GET", path("controls"), headers=PAGE) as mine,
            other.stream("GET", path("plain"), headers=PAGE) as theirs,
        ):
            heard, unheard = frames(mine), frames(theirs)
            await until_ready(heard)
            await until_ready(unheard)
            key = new_shared_key()
            move = {"kind": "set_values", "values": {"Lazy-0": 5}}

            async def post(body: Mapping[str, object], key: str) -> httpx.Response:
                return await http.post(
                    setup.path("controls", send=True),
                    json=body,
                    headers={**PAGE, "Idempotency-Key": key},
                )

            assert (await post(move, new_key())).status_code == 403
            assert (await post(call("Xref-0"), key)).status_code == 202
            setup.fake.publish(setup.notebook_id, "marimo", returned(new_shared_key()))
            own = setup.fake.publish(setup.notebook_id, "marimo", returned(key))
            marker = setup.fake.publish(setup.notebook_id, "document", MARKER)
            for stream, last, results in ((heard, own, 1), (unheard, marker, 0)):
                seen = [frame async for frame in up_to(stream, last)]
                assert [f.event for f in seen].count("custom") == results

            # The page shows what the function returned.
            assert (await post(move, new_key())).status_code == 202


class DisplayedControl(FakeValueReader):
    """A reader that displays each value as the control `Inp-0`, as marimo does
    for a variable that holds one."""

    async def read(
        self, *arguments: Any, **options: Any
    ) -> tuple[ReadInfo, MediaValue]:
        info, _ = await super().read(*arguments, **options)
        data = control("Inp-0").encode()
        return info, MediaValue("text/html", len(data), data)


async def test_a_view_reads_the_control_a_value_host_shows_and_not_its_neighbors(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    # The cell `inputs`, which the page does not show, binds the control
    # `level`, which the page displays, and renders it beside another widget.
    reader = DisplayedControl()
    rendered = protocol.Media(
        mimetype="text/html", data=control("Inp-0") + widget("Inp-1", "m-hidden")
    )

    async def run_inputs() -> protocol.Variable:
        level = reader.run([("level = 1", ("level",))], setup.notebook_id).variables[
            "level"
        ]
        await setup.show("inputs", rendered, [level])
        return level

    async def read_state(
        http: httpx.AsyncClient, view: str = "values"
    ) -> tuple[dict[str, Any], list[Any]]:
        read = await http.get(setup.path(view), headers=PAGE)
        state = msgspec.json.decode(read.content, type=protocol.WidgetState)
        return state.values, [model["model_id"] for model in state.models]

    value = f"/values{API}/notebooks/{setup.notebook_id}/studio/values/level@display"
    first = await run_inputs()
    await setup.channel.send(
        setup.notebook_id,
        protocol.SetValues(values={"Xref-0": 25, "Inp-0": 7}),
        new_key(),
    )
    served = Capability(value_routes(reader, HeldMedia()))
    gateway = gateway_for(setup, views, tmp_path, served)
    async with browser(gateway, "values") as http:
        unread = await read_state(http)
        assert (await http.get(value, headers=PAGE)).status_code == 200
        shown = await read_state(http)
        async with browser(gateway, "elsewhere") as other:
            elsewhere = await read_state(other, "elsewhere")

        # The cell runs again, and marimo gives its next control the same id.
        setup.fake.unbind(setup.notebook_id, first.id)
        await run_inputs()
        rebound = await read_state(http)
        assert (await http.get(value, headers=PAGE)).status_code == 200
        shown_again = await read_state(http)

    assert shown == shown_again == ({"Inp-0": 7}, [])
    assert unread == elsewhere == rebound == ({}, [])


async def test_a_view_reads_the_models_inside_a_model_it_shows(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    runtime = setup.fake._notebook(setup.notebook_id).runtime
    assert runtime is not None
    setup.channel.serve(
        setup.notebook_id,
        runtime,
        {
            "m-child": model_body("m-child", {}),
            "m-1": model_body("m-1", {"children": ["anywidget:m-child"]}),
            "m-hidden": model_body("m-hidden", {"children": ["IPY_MODEL_m-1"]}),
        },
    )
    async with browser(gateway_for(setup, views, tmp_path), "plain") as http:
        read = await http.get(setup.path("plain"), headers=PAGE)

    state = msgspec.json.decode(read.content, type=protocol.WidgetState)
    assert [model["model_id"] for model in state.models] == ["m-child", "m-1"]


@pytest.mark.parametrize(
    ("view", "operations"),
    [("controls", WIDGET_OPERATIONS), ("plain", {"studio.widget.read"})],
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


@pytest.mark.parametrize("view", ["controls", "plain"])
@pytest.mark.parametrize("event", ["marimo", "custom"])
async def test_widget_messages_reach_every_view_that_shows_their_control(
    setup: Setup,
    views: dict[str, ArtifactLease],
    tmp_path: Path,
    view: str,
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
        setup.fake.publish(setup.notebook_id, "marimo", HIDDEN_UPDATE)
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
    assert widget_messages == [expected]


async def test_a_view_that_shows_no_control_receives_no_widget_message(
    setup: Setup, views: dict[str, ArtifactLease], tmp_path: Path
) -> None:
    path = f"/elsewhere{API}/notebooks/{setup.notebook_id}/events"
    with anyio.fail_after(3):
        async with (
            browser(gateway_for(setup, views, tmp_path), "elsewhere") as http,
            http.stream("GET", path, headers=PAGE) as stream,
        ):
            events = frames(stream)
            await until_ready(events)
            setup.fake.publish(setup.notebook_id, "marimo", MODEL_UPDATE)
            setup.fake.publish(setup.notebook_id, "marimo", HIDDEN_UPDATE)
            marker = setup.fake.publish(setup.notebook_id, "document", MARKER)
            assert (await anext(events)).id == marker.id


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
                async with http.stream(
                    "GET", path, headers=PAGE, params={"kinds": "notebook"}
                ) as reopened:
                    (record,) = await until_ready(frames(reopened))

    advertised = msgspec.json.decode(record.data)["notebook"]["operations"]
    assert "studio.widget.send" not in advertised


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
