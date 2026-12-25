"""The Studio API served by the gateway in front of a `FakeHost`."""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator, Collection
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import httpx
import msgspec
import pytest

from marimo_studio._delivery.asgi_client import client_for
from marimo_studio._gateway.app import Gateway
from marimo_studio._gateway.protocol.grants import serves
from marimo_studio._host.capability import Caller, Capability, Receive, Scope, Send
from marimo_studio._host.errors import HostError, TimedOut, Unauthorized, Unreachable
from marimo_studio._host.grant import Grant
from marimo_studio._host.keys import RequestKey, new_key
from marimo_studio._host.operations import ROUTE_BY_OPERATION, Operation
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import Forward, Frame, FrameReader, Reply

from ..upstream.support import STABLE_OPERATIONS, Credentials, FakeHost

pytestmark = pytest.mark.anyio

PORT = 49231
TOKEN = "gateway-test-token"
BEARER = {"Authorization": f"Bearer {TOKEN}"}
API = "/api/marimo/v1"
EVERYTHING = Grant(serves(()))
AGENT_MESSAGE = (
    b'{"custom":{"type":"marimo.pair.agent-message","data":{"text":"hi"}},'
    b'"time":"2026-11-23T12:00:00Z"}'
)
# Waits in these tests are bounded so a broken relay fails instead of hanging.
DEADLINE = 10.0


class TrackedHost(FakeHost):
    """A `FakeHost` that counts the forwarded requests still open."""

    open_forwards = 0

    @asynccontextmanager
    async def forward(self, request: Forward) -> AsyncGenerator[Reply]:
        self.open_forwards += 1
        try:
            async with super().forward(request) as reply:
                yield reply
        finally:
            self.open_forwards -= 1


class FailingHost(FakeHost):
    """A `FakeHost` whose forwarded requests raise `failure`."""

    failure: HostError = Unreachable("connection refused")

    @asynccontextmanager
    async def forward(self, request: Forward) -> AsyncGenerator[Reply]:
        raise self.failure
        yield  # pragma: no cover


@pytest.fixture
async def fake(tmp_path: Path) -> AsyncIterator[TrackedHost]:
    host = TrackedHost(tmp_path, credentials=Credentials.EDITOR)
    async with host:
        yield host


@pytest.fixture
def notebook_id(fake: FakeHost) -> protocol.NotebookId:
    return fake.add_notebook("small.py", ("answer",))


def gateway(
    upstream: FakeHost,
    *,
    grant: Grant = EVERYTHING,
    capabilities: Collection[Capability] = (),
    ping: float = 60.0,
) -> Gateway:
    return Gateway(
        upstream,
        offered=upstream.project.operations,
        capabilities=tuple(capabilities),
        grant=grant,
        token=TOKEN,
        port=PORT,
        ping=ping,
    )


async def frames(response: httpx.Response) -> AsyncIterator[Frame]:
    reader = FrameReader()
    async for chunk in response.aiter_raw():
        for frame in reader.feed(chunk):
            yield frame


async def until_ready(stream: AsyncIterator[Frame]) -> list[Frame]:
    seen: list[Frame] = []
    async for frame in stream:
        seen.append(frame)
        if frame.event == "ready":
            return seen
    raise AssertionError("The stream ended before `ready`")


def problem_of(response: httpx.Response) -> protocol.Problem:
    assert response.headers["content-type"] == "application/problem+json"
    problem = msgspec.json.decode(response.content, type=protocol.Problem)
    assert problem.status == response.status_code
    return problem


# Forwarding


async def test_a_request_and_its_reply_pass_through_as_bytes(
    fake: TrackedHost, notebook_id: protocol.NotebookId
) -> None:
    path = f"/notebooks/{notebook_id}/edits"
    answer = b'{"document":{"future":[1.50]},"versions":{}}'
    fake.reply("POST", path, 200, answer, {"content-type": "application/json"})
    sent = b'{"edits": [],  "unknown": {"kept": true}}'

    async with client_for(gateway(fake), port=PORT) as (http, _):
        response = await http.post(
            f"{API}{path}",
            content=sent,
            headers={**BEARER, "Idempotency-Key": "k-1", "Cookie": "token=x"},
        )

    assert (response.status_code, response.content) == (200, answer)
    forwarded = fake.forwarded[-1]
    assert (forwarded.method, forwarded.path, forwarded.body) == ("POST", path, sent)
    headers = {name.lower(): value for name, value in forwarded.headers}
    assert headers["idempotency-key"] == "k-1"
    assert "authorization" not in headers
    assert "cookie" not in headers


async def test_an_upstream_problem_passes_through_unchanged(fake: TrackedHost) -> None:
    async with client_for(gateway(fake), port=PORT) as (http, _):
        response = await http.get(f"{API}/notebooks/nb-absent/events", headers=BEARER)

    assert isinstance(problem_of(response), protocol.NotFoundProblem)
    assert response.json()["detail"] == "No notebook nb-absent"


async def test_attachment_headers_reach_the_upstream_stream(
    fake: TrackedHost, notebook_id: protocol.NotebookId
) -> None:
    attachment = {
        "Marimo-Attachment-Identity": "reader-7",
        "Marimo-Attachment-Kind": "studio-view",
        "Marimo-Attachment-Name": "Dashboard",
    }

    async with (
        client_for(gateway(fake), port=PORT) as (http, _),
        http.stream(
            "GET",
            f"{API}/notebooks/{notebook_id}/events",
            headers={**BEARER, **attachment},
        ) as response,
    ):
        await until_ready(frames(response))

    headers = dict(fake.forwarded[-1].headers)
    assert {name: headers[name.lower()] for name in attachment} == attachment


# The stream relay


async def test_a_live_event_keeps_its_upstream_cursor(
    fake: TrackedHost, notebook_id: protocol.NotebookId
) -> None:
    with anyio.fail_after(DEADLINE):
        async with (
            client_for(gateway(fake), port=PORT) as (http, _),
            http.stream(
                "GET", f"{API}/notebooks/{notebook_id}/events", headers=BEARER
            ) as response,
        ):
            stream = frames(response)
            await until_ready(stream)
            sent = fake.publish(notebook_id, "custom", AGENT_MESSAGE)
            received = await anext(stream)

    assert response.headers["content-type"].startswith("text/event-stream")
    assert (received.event, received.id, received.raw) == ("custom", sent.id, sent.raw)


@pytest.mark.parametrize("cursor", ["header", "query"])
async def test_a_cursor_replays_the_events_after_it(
    fake: TrackedHost, notebook_id: protocol.NotebookId, cursor: str
) -> None:
    async with client_for(gateway(fake), port=PORT) as (http, _):
        with anyio.fail_after(DEADLINE):
            async with http.stream("GET", f"{API}/events", headers=BEARER) as response:
                ready = (await until_ready(frames(response)))[-1]
            published = fake.publish(None, "custom", AGENT_MESSAGE)
            assert ready.id is not None
            headers = (
                {**BEARER, "Last-Event-ID": ready.id} if cursor == "header" else BEARER
            )
            params = {"cursor": ready.id} if cursor == "query" else {}
            async with http.stream(
                "GET", f"{API}/events", headers=headers, params=params
            ) as response:
                replayed = await until_ready(frames(response))

    assert [(frame.event, frame.id) for frame in replayed] == [
        ("custom", published.id),
        ("ready", published.id),
    ]


async def test_kinds_select_what_the_relayed_stream_sends(
    fake: TrackedHost, notebook_id: protocol.NotebookId
) -> None:
    async with (
        client_for(gateway(fake), port=PORT) as (http, _),
        http.stream(
            "GET", f"{API}/events", headers=BEARER, params={"kinds": "host"}
        ) as response,
    ):
        opening = await until_ready(frames(response))

    assert [frame.event for frame in opening] == ["host", "ready"]


async def test_records_advertise_only_granted_operations(
    fake: TrackedHost, notebook_id: protocol.NotebookId
) -> None:
    granted = Grant(frozenset({Operation("events"), Operation("runtime.run")}))

    async with (
        client_for(gateway(fake, grant=granted), port=PORT) as (http, _),
        http.stream("GET", f"{API}/events", headers=BEARER) as response,
    ):
        opening = await until_ready(frames(response))

    advertised = {
        frame.event: set(msgspec.json.decode(frame.data)[frame.event]["operations"])
        for frame in opening
        if frame.event in {"host", "project", "notebook"}
    }
    # A host that offers `runtime.run` accepts interrupt and cancel from any
    # client that may run, so the records list them too.
    allowed = {"runtime.run", "runtime.interrupt", "runtime.cancel"}
    assert advertised == {"host": allowed, "project": allowed, "notebook": allowed}


async def test_runs_of_studio_s_own_requests_never_reach_a_client(
    fake: TrackedHost, notebook_id: protocol.NotebookId
) -> None:
    await fake.start_runtime(notebook_id, protocol.StartRuntimeRequest(), new_key())
    before = await fake.notebook(notebook_id)
    code = protocol.ExecuteRequest(code="1")

    async with client_for(gateway(fake), port=PORT) as (http, _):
        with anyio.fail_after(DEADLINE):
            async with http.stream(
                "GET",
                f"{API}/notebooks/{notebook_id}/events",
                headers=BEARER,
                params={"kinds": "run"},
            ) as response:
                stream = frames(response)
                await until_ready(stream)
                await fake.execute(notebook_id, code, new_key())
                await fake.execute(notebook_id, code, RequestKey("client-1"))
                live = [await anext(stream) for _ in range(3)]
            async with http.stream(
                "GET",
                f"{API}/notebooks/{notebook_id}/events",
                headers={**BEARER, "Last-Event-ID": before.cursor},
                params={"kinds": "run"},
            ) as response:
                replayed = (await until_ready(frames(response)))[:-1]

    def keys(seen: list[Frame]) -> set[object]:
        return {frame.decode(protocol.RunMessage).request_id for frame in seen}

    assert keys(live) == {"client-1"}
    assert keys(replayed) == {"client-1"}
    assert len(replayed) == 3


async def test_a_snapshot_omits_records_of_studio_s_own_requests(
    fake: TrackedHost, notebook_id: protocol.NotebookId
) -> None:
    own = Frame.of(
        "run", msgspec.json.encode({"run": {"id": "r1"}, "request_id": new_key()})
    )
    client = Frame.of("run", b'{"run":{"id":"r2"},"request_id":"client-1"}')
    ready = Frame.of("ready", b"{}", "e-1")
    fake.reply(
        "GET",
        f"/notebooks/{notebook_id}/events",
        200,
        own.raw + client.raw + ready.raw,
        {"content-type": "text/event-stream"},
    )

    async with (
        client_for(gateway(fake), port=PORT) as (http, _),
        http.stream(
            "GET", f"{API}/notebooks/{notebook_id}/events", headers=BEARER
        ) as response,
    ):
        opening = await until_ready(frames(response))

    assert [frame.raw for frame in opening] == [client.raw, ready.raw]


MODEL_UPDATE = (
    b'{"marimo":{"op":"model-lifecycle","model_id":"m1","message":'
    b'{"method":"update","state":{"count":4},"buffer_paths":[],"buffers":[]}}}'
)
COMPLETED_RUN = b'{"marimo":{"op":"completed-run","run_id":"r1"}}'


async def answer_nothing(
    _caller: Caller, _scope: Scope, _receive: Receive, send: Send
) -> None:
    await send({"type": "http.response.start", "status": 204, "headers": []})
    await send({"type": "http.response.body", "body": b""})


WIDGETS = Capability(
    {
        ROUTE_BY_OPERATION[Operation(name)]: answer_nothing
        for name in ("studio.widget.send", "studio.widget.read")
    },
)


async def next_after_marimo_events(
    fake: FakeHost,
    notebook_id: protocol.NotebookId,
    http: httpx.AsyncClient,
    params: dict[str, str] | None = None,
) -> Frame:
    """The first frame a client receives after upstream publishes a widget
    notification, another marimo event, and an agent message, in order."""
    async with http.stream(
        "GET",
        f"{API}/notebooks/{notebook_id}/events",
        headers=BEARER,
        params=params or {},
    ) as response:
        stream = frames(response)
        await until_ready(stream)
        fake.publish(notebook_id, "marimo", MODEL_UPDATE)
        fake.publish(notebook_id, "marimo", COMPLETED_RUN)
        fake.publish(notebook_id, "custom", AGENT_MESSAGE)
        return await anext(stream)


async def test_no_marimo_event_reaches_a_client_without_widgets(
    fake: TrackedHost, notebook_id: protocol.NotebookId
) -> None:
    async with client_for(gateway(fake), port=PORT) as (http, _):
        with anyio.fail_after(DEADLINE):
            received = await next_after_marimo_events(fake, notebook_id, http)

    assert received.data == AGENT_MESSAGE


async def test_a_client_with_widgets_receives_widget_messages_only(
    fake: TrackedHost, notebook_id: protocol.NotebookId
) -> None:
    served = gateway(
        fake, grant=Grant(serves(WIDGETS.operations)), capabilities=[WIDGETS]
    )
    async with client_for(served, port=PORT) as (http, _):
        with anyio.fail_after(DEADLINE):
            async with http.stream(
                "GET", f"{API}/notebooks/{notebook_id}/events", headers=BEARER
            ) as response:
                stream = frames(response)
                await until_ready(stream)
                sent = fake.publish(notebook_id, "marimo", MODEL_UPDATE)
                fake.publish(notebook_id, "marimo", COMPLETED_RUN)
                fake.publish(notebook_id, "custom", AGENT_MESSAGE)
                received = [await anext(stream), await anext(stream)]

    message = received[0].decode(protocol.CustomMessage)
    assert (received[0].event, received[0].id) == ("custom", sent.id)
    assert message.custom.type == "studio.widget-message"
    data = msgspec.convert(message.custom.data, dict[str, Any])
    assert data["message"]["model_id"] == "m1"
    assert received[1].data == AGENT_MESSAGE


async def test_custom_kinds_select_widget_messages(
    fake: TrackedHost, notebook_id: protocol.NotebookId
) -> None:
    served = gateway(
        fake, grant=Grant(serves(WIDGETS.operations)), capabilities=[WIDGETS]
    )
    async with client_for(served, port=PORT) as (http, _):
        with anyio.fail_after(DEADLINE):
            received = await next_after_marimo_events(
                fake, notebook_id, http, {"kinds": "custom"}
            )

    assert received.event == "custom"
    assert b"studio.widget-message" in received.data


async def test_custom_kinds_reach_upstream_unchanged_without_widgets(
    fake: TrackedHost, notebook_id: protocol.NotebookId
) -> None:
    async with client_for(gateway(fake), port=PORT) as (http, _):
        with anyio.fail_after(DEADLINE):
            received = await next_after_marimo_events(
                fake, notebook_id, http, {"kinds": "custom"}
            )

    assert received.data == AGENT_MESSAGE
    assert fake.forwarded[-1].query == "kinds=custom"


async def test_marimo_is_not_an_event_kind(
    fake: TrackedHost, notebook_id: protocol.NotebookId
) -> None:
    async with client_for(gateway(fake), port=PORT) as (http, _):
        response = await http.get(
            f"{API}/notebooks/{notebook_id}/events",
            headers=BEARER,
            params={"kinds": "cell,marimo"},
        )

    assert isinstance(problem_of(response), protocol.InvalidRequestProblem)
    assert fake.forwarded == []


async def test_a_silent_stream_receives_pings(fake: TrackedHost) -> None:
    async with client_for(gateway(fake, ping=0.01), port=PORT) as (http, _):
        with anyio.fail_after(DEADLINE):
            async with http.stream(
                "GET", f"{API}/events", headers=BEARER, params={"kinds": "host"}
            ) as response:
                received = b""
                async for chunk in response.aiter_raw():
                    received += chunk
                    if b"\n: ping\n\n" in received:
                        break

    assert received.startswith(b"event: host\n")


async def test_a_client_disconnect_closes_the_upstream_stream(
    fake: TrackedHost,
) -> None:
    async with client_for(gateway(fake), port=PORT) as (http, transport):
        with anyio.fail_after(DEADLINE):
            async with http.stream("GET", f"{API}/events", headers=BEARER) as response:
                await until_ready(frames(response))
                assert fake.open_forwards == 1
            await transport.finished[-1].wait()

    assert fake.open_forwards == 0


async def test_closing_the_gateway_ends_relays_and_refuses_new_requests(
    fake: TrackedHost,
) -> None:
    app = gateway(fake)

    async with client_for(app, port=PORT) as (http, transport):
        with anyio.fail_after(DEADLINE):
            async with http.stream("GET", f"{API}/events", headers=BEARER) as response:
                stream = frames(response)
                await until_ready(stream)
                await app.aclose()
                rest = [frame async for frame in stream]
            await transport.finished[-1].wait()
            after = await http.get(f"{API}/events", headers=BEARER)

    assert rest == []
    assert fake.open_forwards == 0
    assert isinstance(problem_of(after), protocol.InternalProblem)


# Problems


async def test_a_request_without_the_token_is_unauthorized(fake: TrackedHost) -> None:
    async with client_for(gateway(fake), port=PORT) as (http, _):
        missing = await http.get(f"{API}/events")
        cookie = await http.get(f"{API}/events", headers={"Cookie": f"token={TOKEN}"})

    assert isinstance(problem_of(missing), protocol.UnauthorizedProblem)
    assert isinstance(problem_of(cookie), protocol.UnauthorizedProblem)
    assert missing.headers["www-authenticate"] == "Bearer"
    assert fake.forwarded == []


async def test_a_request_from_another_machine_is_forbidden(fake: TrackedHost) -> None:
    async with client_for(gateway(fake), port=PORT, client=("192.168.1.5", 50000)) as (
        http,
        _,
    ):
        response = await http.get(f"{API}/events", headers=BEARER)

    assert isinstance(problem_of(response), protocol.ForbiddenProblem)


async def test_a_host_header_naming_another_name_is_forbidden(
    fake: TrackedHost,
) -> None:
    async with client_for(gateway(fake), port=PORT) as (http, _):
        response = await http.get(
            f"{API}/events", headers={**BEARER, "Host": f"rebound.example:{PORT}"}
        )

    assert isinstance(problem_of(response), protocol.ForbiddenProblem)


@pytest.mark.parametrize(
    "path", [f"{API}/nowhere", f"{API}/notebooks/%2E%2E/events", "/"]
)
async def test_an_unknown_route_is_not_found(fake: TrackedHost, path: str) -> None:
    async with client_for(gateway(fake), port=PORT) as (http, _):
        response = await http.get(path, headers=BEARER)

    assert isinstance(problem_of(response), protocol.NotFoundProblem)
    assert fake.forwarded == []


async def test_a_wrong_method_is_not_allowed_and_names_the_allowed_ones(
    fake: TrackedHost,
) -> None:
    async with client_for(gateway(fake), port=PORT) as (http, _):
        response = await http.request(
            "OPTIONS",
            f"{API}/events",
            headers={
                **BEARER,
                "Origin": "https://example.invalid",
                "Access-Control-Request-Method": "GET",
            },
        )

    assert isinstance(problem_of(response), protocol.MethodNotAllowedProblem)
    assert response.headers["allow"] == "GET"
    assert not any(name.startswith("access-control-") for name in response.headers)


async def test_upstream_cors_headers_never_reach_a_client(
    fake: TrackedHost, notebook_id: protocol.NotebookId
) -> None:
    path = f"/notebooks/{notebook_id}/save"
    fake.reply("POST", path, 200, b"{}", {"access-control-allow-origin": "*"})

    async with client_for(gateway(fake), port=PORT) as (http, _):
        response = await http.post(f"{API}{path}", headers=BEARER)

    assert "access-control-allow-origin" not in response.headers


@pytest.mark.parametrize(
    "operation", ["studio.value.read", "studio.widget.read", "studio.widget.send"]
)
async def test_a_studio_operation_without_its_capability_is_unsupported(
    fake: TrackedHost, notebook_id: protocol.NotebookId, operation: str
) -> None:
    route = ROUTE_BY_OPERATION[Operation(operation)]
    path = route.path.format(notebook_id=notebook_id, name="total")

    async with client_for(gateway(fake), port=PORT) as (http, _):
        response = await http.request(route.method, f"{API}{path}", headers=BEARER)

    assert isinstance(problem_of(response), protocol.UnsupportedOperationProblem)


async def test_a_media_handle_without_value_reads_is_not_found(
    fake: TrackedHost, notebook_id: protocol.NotebookId
) -> None:
    async with client_for(gateway(fake), port=PORT) as (http, _):
        response = await http.get(
            f"{API}/notebooks/{notebook_id}/studio/media/m-1", headers=BEARER
        )

    assert isinstance(problem_of(response), protocol.NotFoundProblem)


async def test_an_operation_the_upstream_host_does_not_offer_is_unsupported(
    tmp_path: Path,
) -> None:
    offered = STABLE_OPERATIONS - {"notebook.edit"}
    async with FakeHost(tmp_path, operations=offered) as fake:
        notebook_id = fake.add_notebook("small.py", ("answer",))
        async with client_for(gateway(fake), port=PORT) as (http, _):
            response = await http.post(
                f"{API}/notebooks/{notebook_id}/edits", content=b"{}", headers=BEARER
            )

    assert isinstance(problem_of(response), protocol.UnsupportedOperationProblem)
    assert fake.forwarded == []


async def test_an_operation_outside_the_grant_is_forbidden(
    fake: TrackedHost, notebook_id: protocol.NotebookId
) -> None:
    granted = Grant(serves(()) - {Operation("notebook.edit")})

    async with client_for(gateway(fake, grant=granted), port=PORT) as (http, _):
        response = await http.post(
            f"{API}/notebooks/{notebook_id}/edits", content=b"{}", headers=BEARER
        )

    assert isinstance(problem_of(response), protocol.ForbiddenProblem)
    assert fake.forwarded == []


@pytest.mark.parametrize(
    ("failure", "kind"),
    [
        (Unreachable("connection refused"), "host-unavailable"),
        (TimedOut("silent"), "host-unavailable"),
        (Unauthorized("Send the host record's token as a bearer"), "host-unauthorized"),
    ],
    ids=["unreachable", "timed out", "token refused"],
)
async def test_an_upstream_host_that_fails_is_a_bad_gateway_problem(
    tmp_path: Path, failure: HostError, kind: str
) -> None:
    fake = FailingHost(tmp_path)
    fake.failure = failure
    async with fake, client_for(gateway(fake), port=PORT) as (http, _):
        response = await http.get(f"{API}/events", headers=BEARER)

    assert response.status_code == 502
    problem = msgspec.json.decode(response.content)
    assert problem["type"] == f"urn:marimo-studio:problem:{kind}"
    assert problem["status"] == 502
    assert "bearer" not in response.text


# Capabilities


async def test_a_capability_serves_its_route_and_advertises_its_operation(
    fake: TrackedHost, notebook_id: protocol.NotebookId
) -> None:
    seen: list[tuple[str, dict[str, str]]] = []

    async def read(caller: Caller, scope: Scope, receive: Receive, send: Send) -> None:
        seen.append((caller.surface, scope["path_params"]))
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"value"})

    route = ROUTE_BY_OPERATION[Operation("studio.value.read")]
    values = Capability({route: read})
    granted = Grant(serves(values.operations))

    async with client_for(
        gateway(fake, grant=granted, capabilities=[values]), port=PORT
    ) as (http, _):
        response = await http.get(
            f"{API}/notebooks/{notebook_id}/studio/values/a%2Fb",
            headers=BEARER,
        )
        async with http.stream(
            "GET", f"{API}/events", headers=BEARER, params={"kinds": "host"}
        ) as stream:
            (host, _ready) = await until_ready(frames(stream))

    assert (response.status_code, response.content) == (200, b"value")
    assert seen == [("host", {"notebook_id": notebook_id, "name": "a/b"})]
    assert "studio.value.read" in msgspec.json.decode(host.data)["host"]["operations"]


@pytest.mark.parametrize("native", [False, True], ids=["emulates", "forwards"])
async def test_value_reads_follow_each_notebooks_permissions(
    tmp_path: Path, native: bool
) -> None:
    value = Operation("studio.value.read")
    offered = STABLE_OPERATIONS | ({value} if native else set())
    required = value if native else "runtime.execute"
    alternate = {"runtime.execute"} if native else set()
    calls: list[str] = []

    async def read(caller: Caller, scope: Scope, receive: Receive, send: Send) -> None:
        calls.append(scope["path_params"]["notebook_id"])
        await answer_nothing(caller, scope, receive, send)

    capability = Capability({ROUTE_BY_OPERATION[value]: read})
    async with FakeHost(tmp_path, operations=offered) as fake:
        first = fake.add_notebook("first.py", ("answer",))
        second = fake.add_notebook("second.py", ("answer",))
        fake.permit(first, {required})
        fake.permit(second, alternate)
        served = gateway(fake, grant=Grant(serves((value,))), capabilities=[capability])

        async with client_for(served, port=PORT) as (http, _):
            with anyio.fail_after(DEADLINE):
                async with http.stream(
                    "GET", f"{API}/events", headers=BEARER, params={"kinds": "notebook"}
                ) as response:
                    stream = frames(response)
                    opening = (await until_ready(stream))[:-1]
                    books = [
                        frame.decode(protocol.NotebookMessage).notebook
                        for frame in opening
                    ]
                    assert [(book.id, value in book.operations) for book in books] == [
                        (first, True),
                        (second, False),
                    ]
                    first_read = f"{API}/notebooks/{first}/studio/values/answer"
                    second_read = f"{API}/notebooks/{second}/studio/values/answer"
                    assert (
                        await http.get(first_read, headers=BEARER)
                    ).status_code == 204
                    denied = await http.get(second_read, headers=BEARER)
                    assert isinstance(problem_of(denied), protocol.ForbiddenProblem)

                    changed = fake.permit(second, {required})
                    update = await anext(stream)
                    assert (update.event, update.id) == ("notebook", changed.id)
                    assert (
                        value
                        in update.decode(protocol.NotebookMessage).notebook.operations
                    )
                    assert (
                        await http.get(second_read, headers=BEARER)
                    ).status_code == 204

    assert calls == [first, second]


async def test_stable_routes_use_the_notebooks_permission(
    fake: TrackedHost, notebook_id: protocol.NotebookId
) -> None:
    # Runtime.run authorizes interrupt even when execute is forbidden.
    fake.permit(notebook_id, {"runtime.run"})
    base = f"/notebooks/{notebook_id}/runtime"
    fake.reply("POST", f"{base}/interrupt", 202, b"{}")

    async with client_for(gateway(fake), port=PORT) as (http, _):
        denied = await http.post(f"{API}{base}/execute", headers=BEARER)
        interrupt = await http.post(f"{API}{base}/interrupt", headers=BEARER)

    assert isinstance(problem_of(denied), protocol.ForbiddenProblem)
    assert interrupt.status_code == 202
    assert [request.path for request in fake.forwarded] == [f"{base}/interrupt"]


@pytest.mark.parametrize(
    ("last", "expected"),
    [
        ("notebook", protocol.ForbiddenProblem),
        ("notebook.removed", protocol.NotFoundProblem),
        ("reset", protocol.NotFoundProblem),
    ],
)
async def test_notebook_permissions_are_resolved_at_catalog_ready(
    fake: TrackedHost,
    notebook_id: protocol.NotebookId,
    monkeypatch: pytest.MonkeyPatch,
    last: str,
    expected: type[protocol.ForbiddenProblem | protocol.NotFoundProblem],
) -> None:
    def book(*allowed: str) -> bytes:
        return msgspec.json.encode(
            {"notebook": {"id": notebook_id, "operations": allowed}}
        )

    @asynccontextmanager
    async def events(*, kinds: Collection[str]) -> AsyncGenerator[AsyncIterator[Frame]]:
        assert kinds == ("notebook",)

        async def opening() -> AsyncIterator[Frame]:
            yield Frame.of("notebook", book("notebook.edit"))
            ending = {
                "notebook": book(),
                "notebook.removed": msgspec.json.encode({"id": notebook_id}),
                "reset": b"{}",
            }
            yield Frame.of(
                last, ending[last], "opaque-cursor" if last != "reset" else None
            )
            yield Frame.of("ready", b"{}", "ready-cursor")

        yield opening()

    monkeypatch.setattr(fake, "events", events)
    async with client_for(gateway(fake), port=PORT) as (http, _):
        response = await http.post(
            f"{API}/notebooks/{notebook_id}/edits", headers=BEARER
        )

    assert isinstance(problem_of(response), expected)
    assert fake.forwarded == []


async def test_widget_relay_follows_current_notebook_permissions(
    tmp_path: Path,
) -> None:
    read = Operation("studio.widget.read")
    send = Operation("studio.widget.send")
    widget = (
        b'{"custom":{"type":"studio.widget-message","data":{}},'
        b'"time":"2026-11-23T12:00:00Z"}'
    )
    selected = {"kinds": "notebook,custom"}
    async with FakeHost(tmp_path, operations=STABLE_OPERATIONS | {read, send}) as fake:
        notebook_id = fake.add_notebook("widgets.py", ("slider",))
        fake.permit(notebook_id, {read})
        served = gateway(
            fake, grant=Grant(serves(WIDGETS.operations)), capabilities=[WIDGETS]
        )
        path = f"{API}/notebooks/{notebook_id}/events"
        async with client_for(served, port=PORT) as (http, _):
            with anyio.fail_after(DEADLINE):
                async with http.stream(
                    "GET", path, headers=BEARER, params=selected
                ) as response:
                    stream = frames(response)
                    ready = (await until_ready(stream))[-1]
                    first = fake.publish(notebook_id, "custom", widget)
                    assert (await anext(stream)).id == first.id

                    fake.permit(notebook_id, set())
                    revoked = await anext(stream)
                    assert (
                        revoked.decode(protocol.NotebookMessage).notebook.operations
                        == ()
                    )
                    fake.publish(notebook_id, "custom", widget)
                    marker = fake.publish(notebook_id, "custom", AGENT_MESSAGE)
                    assert (await anext(stream)).raw == marker.raw

                async with http.stream(
                    "GET",
                    path,
                    headers=BEARER,
                    params={**selected, "cursor": ready.id or ""},
                ) as replay:
                    replayed = await until_ready(frames(replay))
                    assert [frame.event for frame in replayed] == [
                        "notebook",
                        "custom",
                        "ready",
                    ]

                async with http.stream(
                    "GET", path, headers=BEARER, params={"cursor": "expired"}
                ) as reset:
                    opening = await until_ready(frames(reset))
                    assert opening[0].event == "reset"
                    book = next(frame for frame in opening if frame.event == "notebook")
                    assert (
                        book.decode(protocol.NotebookMessage).notebook.operations == ()
                    )
