"""Check what `MarimoHost` sends to a host and how it reads each answer."""

from __future__ import annotations

import gzip
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass

import anyio
import httpx
import msgspec
import pytest
from marimo_export.host import HostClient

from marimo_studio._capabilities.media.client import ClientFiles
from marimo_studio._host.errors import (
    FileTooLarge,
    Rejected,
    TimedOut,
    Unauthorized,
    Unreachable,
    Unsupported,
)
from marimo_studio._host.keys import is_own, new_key
from marimo_studio._protocol import protocol
from marimo_studio._upstream import marimo
from marimo_studio._upstream.marimo import MarimoHost
from marimo_studio._upstream.port import Forward

API = "http://127.0.0.1:2718/api/marimo/v1"
NOTEBOOK = protocol.NotebookId("nb-1")

pytestmark = pytest.mark.anyio

Handler = Callable[[httpx.Request], httpx.Response]


class Body(httpx.AsyncByteStream):
    """A response body that arrives over the network, unread."""

    def __init__(self, data: bytes) -> None:
        self._data = data

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self._data


def respond(status: int, data: bytes = b"", **headers: str) -> httpx.Response:
    return httpx.Response(
        status,
        stream=Body(data),
        headers={k.replace("_", "-"): v for k, v in headers.items()},
    )


def host(handler: Handler, *, access_token: str | None = None) -> MarimoHost:
    return MarimoHost.connect(
        API,
        "host-token",
        access_token=access_token,
        transport=httpx.MockTransport(handler),
    )


def problem(status: int, body: dict[str, object]) -> Handler:
    return lambda _request: respond(
        status, msgspec.json.encode(body), content_type="application/problem+json"
    )


async def execute(upstream: MarimoHost) -> protocol.Run:
    return await upstream.execute(
        NOTEBOOK, protocol.ExecuteRequest(code="1"), new_key()
    )


@dataclass(frozen=True)
class Record:
    url: str
    token: str = "host-token"
    name: str | None = "marimo"


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1:2718/api/marimo/v1",
        "http://192.168.1.2:2718/api/marimo/v1",
        "http://localhost:2718/api/marimo/v1",
        "http://127.1:2718/api/marimo/v1",
        "http://user@127.0.0.1:2718/api/marimo/v1",
        "http://127.0.0.1:2718/api/marimo/v1?x=1",
        "http://127.0.0.1:2718/api/marimo/v1#x",
        "http://127.0.0.1:2718\\@example.com/api/marimo/v1",
        "http://127.0.0.1:0/api/marimo/v1",
    ],
)
def test_a_discovery_record_must_name_plain_http_to_loopback(url: str) -> None:
    with pytest.raises(ValueError, match="loopback"):
        MarimoHost.from_record(Record(url))


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1:2718/api/marimo/v1", "http://[::1]:2718/api/marimo/v1"]
)
def test_a_loopback_host_url_is_accepted(url: str) -> None:
    assert not MarimoHost.from_record(Record(url)).client.editor_access


def test_a_configured_url_reaches_the_host_client_unchanged() -> None:
    # `localhost` passes the host client although discovery refuses it.
    upstream = MarimoHost.connect("http://localhost:2718/hub/api/host/v1/", "t")
    assert upstream.client.api_url == "http://localhost:2718/hub/api/host/v1"
    assert upstream.client.name is None


def test_the_host_client_decides_which_configured_urls_it_reaches() -> None:
    url = "http://192.168.1.2:2718/api/host/v1"
    with pytest.raises(ValueError) as client:
        HostClient(url, "t")
    with pytest.raises(ValueError) as studio:
        MarimoHost.connect(url, "t")
    assert str(studio.value) == str(client.value)


RUN = {
    "created_at": "2026-11-23T16:00:56Z",
    "id": "run-1",
    "notebook_id": NOTEBOOK,
    "origin": {"kind": "code", "code": "1"},
    "runtime_id": "rt-1",
    "state": {"status": "queued"},
}
STARTING = {
    "type": "urn:marimo:problem:internal",
    "title": "Service Unavailable",
    "status": 503,
}


@pytest.fixture
def quick_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(marimo, "RETRY_DELAY", 0.0)


@pytest.mark.usefixtures("quick_retries")
async def test_a_keyed_mutation_repeats_its_key_while_the_host_answers_503() -> None:
    keys: list[str | None] = []

    def answer(request: httpx.Request) -> httpx.Response:
        keys.append(request.headers.get("idempotency-key"))
        if len(keys) < 3:
            return respond(
                503,
                msgspec.json.encode(STARTING),
                content_type="application/problem+json",
                retry_after="0",
            )
        return respond(202, msgspec.json.encode(RUN), content_type="application/json")

    key = new_key()
    run = await host(answer).execute(NOTEBOOK, protocol.ExecuteRequest(code="1"), key)

    assert run.id == "run-1"
    assert keys == [key, key, key]


@pytest.mark.usefixtures("quick_retries")
async def test_a_keyed_mutation_repeats_its_key_after_an_attempt_times_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(marimo, "CALL_TIMEOUT", 0.2)
    keys: list[str | None] = []

    async def answer(request: httpx.Request) -> httpx.Response:
        keys.append(request.headers.get("idempotency-key"))
        if len(keys) == 1:
            await anyio.sleep(5)
        return respond(202, msgspec.json.encode(RUN), content_type="application/json")

    key = new_key()
    upstream = MarimoHost.connect(
        API, "host-token", transport=httpx.MockTransport(answer)
    )
    run = await upstream.execute(NOTEBOOK, protocol.ExecuteRequest(code="1"), key)

    assert run.id == "run-1"
    assert keys == [key, key]


@pytest.mark.usefixtures("quick_retries")
async def test_a_keyed_mutation_repeats_its_key_after_its_connection_times_out() -> (
    None
):
    keys: list[str | None] = []

    def answer(request: httpx.Request) -> httpx.Response:
        keys.append(request.headers.get("idempotency-key"))
        if len(keys) == 1:
            raise httpx.ReadTimeout("Operation timed out", request=request)
        return respond(202, msgspec.json.encode(RUN), content_type="application/json")

    key = new_key()
    run = await host(answer).execute(NOTEBOOK, protocol.ExecuteRequest(code="1"), key)

    assert run.id == "run-1"
    assert keys == [key, key]


async def test_a_keyed_mutation_reports_a_refused_connection_at_once() -> None:
    calls = 0

    def refuse(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ConnectError("Connection refused", request=request)

    with pytest.raises(Unreachable):
        await execute(host(refuse))

    assert calls == 1


async def test_a_keyed_mutation_waits_as_long_as_retry_after_asks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(marimo, "RETRY_DELAY", 0.0)
    monkeypatch.setattr(marimo, "RETRY_DELAY_LIMIT", 0.0)
    asked: list[float] = []

    def answer(_request: httpx.Request) -> httpx.Response:
        asked.append(anyio.current_time())
        if len(asked) == 1:
            return respond(
                503,
                msgspec.json.encode(STARTING),
                content_type="application/problem+json",
                retry_after="1",
            )
        return respond(202, msgspec.json.encode(RUN), content_type="application/json")

    await execute(host(answer))

    assert asked[1] - asked[0] >= 1


async def test_a_retry_after_past_the_deadline_reports_the_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(marimo, "READ_DEADLINE", 5.0)
    calls = 0

    def answer(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return respond(
            503,
            msgspec.json.encode(STARTING),
            content_type="application/problem+json",
            retry_after="60",
        )

    with pytest.raises(Unreachable) as failed:
        await execute(host(answer))

    assert failed.value.problem is not None
    assert failed.value.problem.status == 503
    assert calls == 1


@pytest.mark.usefixtures("quick_retries")
async def test_a_keyed_mutation_reports_503_once_the_deadline_passes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(marimo, "READ_DEADLINE", 0.3)
    monkeypatch.setattr(marimo, "RETRY_DELAY", 0.05)
    calls = 0

    def answer(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return respond(
            503, msgspec.json.encode(STARTING), content_type="application/problem+json"
        )

    with pytest.raises(Unreachable) as failed:
        await execute(host(answer))

    assert failed.value.problem is not None
    assert failed.value.problem.status == 503
    assert calls > 1


async def test_a_forward_without_a_key_passes_503_through_at_once() -> None:
    calls = 0

    def answer(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return respond(
            503, msgspec.json.encode(STARTING), content_type="application/problem+json"
        )

    async with host(answer).forward(
        Forward("POST", f"/notebooks/{NOTEBOOK}/runtime/execute", body=b"{}")
    ) as reply:
        assert reply.status == 503
    assert calls == 1


@pytest.mark.usefixtures("quick_retries")
async def test_a_forwarded_keyed_mutation_reaches_the_client_after_retries() -> None:
    keys: list[str | None] = []

    def answer(request: httpx.Request) -> httpx.Response:
        keys.append(request.headers.get("idempotency-key"))
        if len(keys) == 1:
            return respond(
                503,
                msgspec.json.encode(STARTING),
                content_type="application/problem+json",
                retry_after="0",
            )
        return respond(200, b"{}", content_type="application/json")

    async with host(answer).forward(
        Forward(
            "PUT",
            f"/notebooks/{NOTEBOOK}/runtime",
            headers=(("Idempotency-Key", "page-key"),),
            body=b"{}",
        )
    ) as reply:
        assert reply.status == 200
    assert keys == ["page-key", "page-key"]


async def test_a_call_sends_its_key_body_and_bearer_token() -> None:
    seen: list[httpx.Request] = []
    run = {
        "created_at": "2026-11-23T16:00:56Z",
        "id": "run-1",
        "notebook_id": NOTEBOOK,
        "origin": {"kind": "code", "code": "1"},
        "runtime_id": "rt-1",
        "state": {"status": "queued"},
    }

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return respond(202, msgspec.json.encode(run), content_type="application/json")

    key = new_key()
    accepted = await host(answer).execute(
        NOTEBOOK, protocol.ExecuteRequest(code="1"), key
    )

    (request,) = seen
    assert (request.method, str(request.url)) == (
        "POST",
        f"{API}/notebooks/nb-1/runtime/execute",
    )
    assert request.headers["idempotency-key"] == key
    assert request.headers["authorization"] == "Bearer host-token"
    assert msgspec.json.decode(request.content) == {"code": "1"}
    assert accepted.id == "run-1"


async def test_a_problem_below_500_is_a_rejection() -> None:
    upstream = host(
        problem(
            409,
            {
                "type": "urn:marimo:problem:no-runtime",
                "status": 409,
                "title": "No runtime",
            },
        )
    )

    with pytest.raises(Rejected) as rejected:
        await execute(upstream)

    assert isinstance(rejected.value.problem, protocol.NoRuntimeProblem)


_REFUSED_TOKEN = problem(
    401,
    {
        "type": "urn:marimo:problem:unauthorized",
        "status": 401,
        "title": "Unauthorized",
        "detail": "Send the host record's token as a bearer",
    },
)


async def test_a_refused_token_is_unauthorized_on_every_call() -> None:
    async with host(_REFUSED_TOKEN) as upstream:
        with pytest.raises(Unauthorized):
            await execute(upstream)
        with pytest.raises(Unauthorized):
            await upstream.catalog()
        with pytest.raises(Unauthorized):
            async with upstream.forward(Forward("GET", "/events")):
                pass


async def test_a_problem_of_an_unknown_type_is_a_rejection() -> None:
    upstream = host(
        problem(
            429, {"type": "urn:example:slow-down", "status": 429, "title": "Slow down"}
        )
    )

    with pytest.raises(Rejected) as rejected:
        await execute(upstream)

    assert rejected.value.problem == protocol.UnknownProblem(
        status=429, title="Slow down", type="urn:example:slow-down"
    )


async def test_a_server_error_leaves_the_outcome_unknown() -> None:
    upstream = host(
        problem(
            500,
            {
                "type": "urn:marimo:problem:internal",
                "status": 500,
                "title": "Internal error",
            },
        )
    )

    with pytest.raises(Unreachable) as unreachable:
        await execute(upstream)

    assert isinstance(unreachable.value.problem, protocol.InternalProblem)


async def test_a_problem_whose_status_disagrees_leaves_the_outcome_unknown() -> None:
    upstream = host(
        problem(
            409,
            {
                "type": "urn:marimo:problem:not-found",
                "status": 404,
                "title": "Not found",
            },
        )
    )

    with pytest.raises(Unreachable):
        await execute(upstream)


async def test_an_error_without_a_problem_leaves_the_outcome_unknown() -> None:
    upstream = host(
        lambda _request: respond(404, b"<h1>Not here</h1>", content_type="text/html")
    )

    with pytest.raises(Unreachable) as unreachable:
        await execute(upstream)

    assert unreachable.value.problem is None


async def test_an_answer_outside_the_protocol_leaves_the_outcome_unknown() -> None:
    upstream = host(
        lambda _request: respond(202, b'{"id": 1}', content_type="application/json")
    )

    with pytest.raises(Unreachable):
        await execute(upstream)


async def test_a_refused_connection_leaves_the_outcome_unknown() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(Unreachable):
        await execute(host(refuse))


async def test_an_unreachable_host_names_the_reason() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("certificate verify failed", request=request)

    with pytest.raises(Unreachable, match="certificate verify failed"):
        await host(refuse).catalog()


async def test_a_host_that_stops_answering_times_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(marimo, "READ_DEADLINE", 0.3)
    monkeypatch.setattr(marimo, "RETRY_DELAY", 0.05)

    def stall(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("silent", request=request)

    with pytest.raises(TimedOut):
        await execute(host(stall))


async def test_forward_authenticates_as_the_connection_and_keeps_the_request() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200)

    request = Forward(
        "POST",
        "/notebooks/nb-1/runtime/runs",
        query="a=1&b=%2F&b=2",
        headers=(
            ("Authorization", "Bearer client-token"),
            ("Cookie", "session=client"),
            ("Connection", "keep-alive"),
            ("Idempotency-Key", "client-key"),
        ),
        body=b'{"cells": []}',
    )
    async with host(answer).forward(request):
        pass

    (sent,) = seen
    assert str(sent.url) == f"{API}/notebooks/nb-1/runtime/runs?a=1&b=%2F&b=2"
    assert sent.headers.get_list("authorization") == ["Bearer host-token"]
    assert sent.headers["idempotency-key"] == "client-key"
    assert "cookie" not in sent.headers
    assert sent.content == b'{"cells": []}'


async def test_forward_leaves_the_reader_s_proxy_headers_behind() -> None:
    # marimo's server trusts forwarding headers from loopback, so a reader's
    # address in them would make marimo refuse Studio's own request.
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200)

    request = Forward(
        "GET",
        "/events",
        query="",
        headers=(
            ("Forwarded", "for=100.64.0.9;proto=https"),
            ("X-Forwarded-For", "100.64.0.9"),
            ("X-Forwarded-Host", "notebooks.example.com"),
            ("X-Forwarded-Proto", "https"),
            ("X-Forwarded-Port", "8443"),
            ("X-Real-IP", "100.64.0.9"),
            ("Accept", "text/event-stream"),
        ),
        body=b"",
    )
    async with host(answer).forward(request):
        pass

    (sent,) = seen
    assert sent.headers["accept"] == "text/event-stream"
    for name in ("forwarded", "x-forwarded-for", "x-forwarded-host"):
        assert name not in sent.headers
    for name in ("x-forwarded-proto", "x-forwarded-port", "x-real-ip"):
        assert name not in sent.headers


async def test_forward_returns_the_body_bytes_and_end_to_end_headers() -> None:
    compressed = gzip.compress(b'{"ok": true}')
    upstream = host(
        lambda _request: respond(
            201,
            compressed,
            content_encoding="gzip",
            content_type="application/json",
            connection="close",
        )
    )

    async with upstream.forward(Forward("GET", "/events")) as reply:
        body = b"".join([chunk async for chunk in reply.body])

    headers = dict(reply.headers)
    assert (reply.status, body) == (201, compressed)
    assert headers["content-encoding"] == "gzip"
    assert "connection" not in headers


@pytest.mark.parametrize("path", ["events", "/../sse", "/notebooks/./events"])
async def test_forward_refuses_a_path_outside_its_base(path: str) -> None:
    with pytest.raises(ValueError, match="below the base"):
        async with host(lambda _request: httpx.Response(200)).forward(
            Forward("GET", path)
        ):
            pass


async def test_output_file_reads_use_the_access_token_below_the_server_root() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return respond(200, b"chart", content_type="text/plain; charset=utf-8")

    async with host(answer, access_token="access-token") as upstream:
        output = await ClientFiles(upstream.client).read_output_file(
            "5-chart.txt", max_bytes=5
        )
        assert upstream.client.editor_access

    (sent,) = seen
    assert str(sent.url) == "http://127.0.0.1:2718/@file/5-chart.txt"
    assert sent.headers["authorization"] == "Bearer access-token"
    assert output == ("text/plain; charset=utf-8", b"chart")


@pytest.mark.parametrize(
    ("status", "body"),
    [(200, b""), (200, b"char"), (200, b"charts"), (404, b"")],
)
async def test_a_host_that_cannot_supply_an_output_file_returns_none(
    status: int, body: bytes
) -> None:
    async with host(
        lambda _request: respond(status, body), access_token="access-token"
    ) as upstream:
        files = ClientFiles(upstream.client)
        assert await files.read_output_file("5-chart.txt", max_bytes=10) is None


async def test_an_output_file_marimo_does_not_have_returns_none() -> None:
    class Broken(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            raise httpx.RemoteProtocolError("incomplete chunked read")
            yield b""

    def answer(request: httpx.Request) -> httpx.Response:
        if "/@file/" in str(request.url):
            return httpx.Response(200, stream=Broken())
        return respond(
            200, b"event: ready\ndata: {}\n\n", content_type="text/event-stream"
        )

    async with host(answer, access_token="access-token") as upstream:
        files = ClientFiles(upstream.client)
        assert await files.read_output_file("5-chart.txt", max_bytes=10) is None


async def test_an_output_file_of_a_host_that_is_gone_is_an_upstream_failure() -> None:
    def refuse(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused")

    async with host(refuse, access_token="access-token") as upstream:
        files = ClientFiles(upstream.client)
        with pytest.raises(Unreachable):
            await files.read_output_file("5-chart.txt", max_bytes=10)


@pytest.mark.parametrize("status", [302, 401, 403, 503])
async def test_an_unexpected_upstream_file_status_is_an_upstream_failure(
    status: int,
) -> None:
    async with host(
        lambda _request: respond(status), access_token="access-token"
    ) as upstream:
        files = ClientFiles(upstream.client)
        with pytest.raises(Unreachable, match=f"HTTP {status}"):
            await files.read_output_file("5-chart.txt", max_bytes=10)


async def test_file_reads_require_the_host_access_token() -> None:
    async with host(lambda _request: respond(200, b"chart")) as upstream:
        files = ClientFiles(upstream.client)
        with pytest.raises(Unsupported, match="access token"):
            await files.read_output_file("5-chart.txt", max_bytes=10)
        with pytest.raises(Unsupported, match="access token"):
            await files.read_public_file(NOTEBOOK, "public/style.css", max_bytes=10)


async def test_an_oversized_output_file_is_rejected_before_contacting_the_host() -> (
    None
):
    def answer(_request: httpx.Request) -> httpx.Response:
        pytest.fail("The host received an oversized file request")

    async with host(answer, access_token="access-token") as upstream:
        files = ClientFiles(upstream.client)
        with pytest.raises(FileTooLarge, match="4 bytes"):
            await files.read_output_file("5-chart.txt", max_bytes=4)


@pytest.mark.parametrize(
    "path",
    [
        "@file/5-other.txt",
        "public/../report.py",
        "public/%2e%2e/report.py",
        "public/..\\report.py",
    ],
)
async def test_public_file_reads_refuse_paths_outside_the_public_directory(
    path: str,
) -> None:
    def answer(_request: httpx.Request) -> httpx.Response:
        pytest.fail("The host received a request for a path outside public/")

    async with host(answer, access_token="access-token") as upstream:
        files = ClientFiles(upstream.client)
        assert await files.read_public_file(NOTEBOOK, path, max_bytes=64) is None


async def test_a_notebook_id_stays_in_one_path_segment() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        assert request.url.raw_path == (
            b"/api/marimo/v1/notebooks/report%3Fdraft%23a%2Fb%2520/events"
        )
        return respond(
            200,
            b"id: e-2\nevent: ready\ndata: {}\n\n",
            content_type="text/event-stream",
        )

    async with host(answer) as upstream:
        snapshot = await upstream.notebook(protocol.NotebookId("report?draft#a/b%20"))
    assert snapshot.cursor == "e-2"


async def test_a_stream_sends_its_cursor_kinds_and_run() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return respond(
            200,
            b"id: e-2\nevent: ready\ndata: {}\n\n",
            content_type="text/event-stream; charset=utf-8",
        )

    async with host(answer).events(
        NOTEBOOK,
        cursor="e-1",
        kinds=("run", "execution"),
        run_id=protocol.RunId("run-1"),
    ) as frames:
        events = [frame.event async for frame in frames]

    (sent,) = seen
    assert sent.url.params == httpx.QueryParams(
        {"kinds": "run,execution", "run_id": "run-1"}
    )
    assert sent.headers["last-event-id"] == "e-1"
    assert events == ["ready"]


async def test_a_stream_attaches_with_studio_s_own_identity() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return respond(
            200,
            b"id: e-2\nevent: ready\ndata: {}\n\n",
            content_type="text/event-stream",
        )

    async with host(answer).events(NOTEBOOK) as frames:
        [frame async for frame in frames]

    (sent,) = seen
    assert is_own(sent.headers["marimo-attachment-identity"])


class Stalled(httpx.AsyncByteStream):
    """A stream that sends its snapshot, then nothing, not even a ping."""

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b"id: e-1\nevent: ready\ndata: {}\n\n"
        await anyio.Event().wait()


async def test_a_stream_that_stays_silent_times_out() -> None:
    upstream = MarimoHost.connect(
        API,
        "host-token",
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(
                200, stream=Stalled(), headers={"content-type": "text/event-stream"}
            )
        ),
        silence=0.1,
    )

    events: list[str] = []
    with pytest.raises(TimedOut):
        async with upstream.events(NOTEBOOK) as frames:
            async for frame in frames:
                events.append(frame.event)

    assert events == ["ready"]


async def test_a_refused_stream_raises_its_problem() -> None:
    upstream = host(
        problem(
            400,
            {
                "type": "urn:marimo:problem:invalid-request",
                "status": 400,
                "title": "Invalid request",
            },
        )
    )

    with pytest.raises(Rejected) as rejected:
        async with upstream.events(kinds=("nope",)):
            pass

    assert isinstance(rejected.value.problem, protocol.InvalidRequestProblem)


async def test_a_stream_answered_with_another_media_type_is_refused() -> None:
    upstream = host(lambda _request: httpx.Response(200, json={}))

    with pytest.raises(Unreachable):
        async with upstream.events():
            pass
