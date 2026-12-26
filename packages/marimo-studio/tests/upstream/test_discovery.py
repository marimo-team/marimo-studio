"""Trust only verified discovery records, and attach to the host that serves
the notebook."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Callable, Coroutine
from datetime import datetime, timezone
from pathlib import Path

import anyio
import httpx
import msgspec
import psutil
import pytest
from marimo_export.host import HostRecord

from marimo_studio._host.errors import Closed
from marimo_studio._protocol import protocol
from marimo_studio._upstream.discovery import GATEWAY_NAME, DiscoveryLocator
from marimo_studio._upstream.marimo import MarimoHost
from marimo_studio._upstream.port import (
    Frame,
    NotebookRef,
    SelectionError,
    UpstreamHost,
)

from ..upstream.support import FakeHost

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(os.name != "posix", reason="records are private files on POSIX"),
]


def started_at(pid: int) -> datetime:
    return datetime.fromtimestamp(psutil.Process(pid).create_time(), tz=timezone.utc)


def record_data(**changes: object) -> dict[str, object]:
    data: dict[str, object] = {
        "version": 1,
        "name": "marimo",
        "process": {
            "pid": os.getpid(),
            "started_at": started_at(os.getpid()).isoformat(),
        },
        "url": "http://127.0.0.1:2718/api/marimo/v1",
        "token": "host-token",
    }
    data.update(changes)
    return data


def write(directory: Path, name: str, data: object, mode: int = 0o600) -> Path:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / name
    path.write_bytes(data if isinstance(data, bytes) else msgspec.json.encode(data))
    path.chmod(mode)
    return path


class Hosts:
    """Connects every record to a host serving the notebook, and keeps the
    records it was asked to connect."""

    def __init__(
        self, notebook: Path, serving: Callable[[str], bool] = lambda _url: True
    ) -> None:
        self.notebook = notebook
        self.serving = serving
        self.connected: list[HostRecord] = []
        self.opened: list[UpstreamHost] = []

    def __call__(self, record: HostRecord) -> UpstreamHost:
        self.connected.append(record)
        host = FakeHost(self.notebook.parent)
        if self.serving(record.url):
            host.add_notebook(self.notebook.name, ("answer",))
        self.opened.append(host)
        return host


@pytest.fixture
def records(tmp_path: Path) -> Path:
    return tmp_path / "state" / "hosts-v1"


@pytest.fixture
def hosts(tmp_path: Path) -> Hosts:
    return Hosts(tmp_path / "small.py")


async def located(
    records: Path, hosts: Hosts, reference: Path | NotebookRef | None = None
) -> tuple[UpstreamHost, protocol.NotebookId] | None:
    locator = DiscoveryLocator(records, connect=hosts)
    async with locator.locate(reference or hosts.notebook) as found:
        return found


async def test_a_verified_record_is_attached(records: Path, hosts: Hosts) -> None:
    write(records, "a.json", record_data())

    assert await located(records, hosts) is not None
    assert [record.token for record in hosts.connected] == ["host-token"]


async def test_a_missing_directory_finds_nothing(records: Path, hosts: Hosts) -> None:
    assert await located(records, hosts) is None


async def test_a_host_that_does_not_serve_the_notebook_is_passed_over(
    records: Path, tmp_path: Path
) -> None:
    hosts = Hosts(tmp_path / "small.py", serving=lambda url: ":1001/" in url)
    write(records, "a.json", record_data(url="http://127.0.0.1:1001/api/marimo/v1"))
    write(records, "b.json", record_data(url="http://127.0.0.1:1002/api/marimo/v1"))

    locator = DiscoveryLocator(records, connect=hosts)

    async with locator.locate(hosts.notebook) as found:
        assert found is not None
        host, notebook_id = found
        assert await host.resolve(hosts.notebook) == notebook_id


async def test_no_host_serving_the_notebook_finds_nothing(
    records: Path, tmp_path: Path
) -> None:
    hosts = Hosts(tmp_path / "small.py", serving=lambda _url: False)
    write(records, "a.json", record_data())

    assert await located(records, hosts) is None


async def test_a_file_several_hosts_serve_is_a_choice(
    records: Path, hosts: Hosts
) -> None:
    write(records, "a.json", record_data())
    write(records, "b.json", record_data(url="http://127.0.0.1:1002/api/marimo/v1"))

    with pytest.raises(SelectionError, match="2 running marimo hosts") as refused:
        await located(records, hosts)

    assert [choice.host_id for choice in refused.value.choices] == ["a", "b"]
    for host in hosts.opened:
        with pytest.raises(Closed):
            await host.operations()


async def test_a_studio_gateway_is_attached_by_id_alone(
    records: Path, hosts: Hosts
) -> None:
    write(records, "gateway.json", record_data(name=GATEWAY_NAME))

    assert await located(records, hosts) is None
    assert hosts.connected == []

    gateway = FakeHost(hosts.notebook.parent)
    notebook_id = gateway.add_notebook(hosts.notebook.name, ("answer",))
    locator = DiscoveryLocator(records, connect=lambda _record: gateway)
    async with locator.locate(NotebookRef("gateway", notebook_id)) as found:
        assert found == (gateway, notebook_id)


@pytest.mark.parametrize(
    ("host_id", "message"),
    [("a", "serves no notebook 'nb-other'"), ("b", "No running marimo host")],
)
async def test_an_id_no_host_serves_is_refused(
    records: Path, hosts: Hosts, host_id: str, message: str
) -> None:
    write(records, "a.json", record_data())

    with pytest.raises(SelectionError, match=message):
        await located(records, hosts, NotebookRef(host_id, "nb-other"))


async def test_a_host_named_by_id_that_stays_silent_did_not_answer(
    records: Path,
) -> None:
    write(records, "a.json", record_data(url="http://127.0.0.1:1001/api/marimo/v1"))
    upstream = Upstream({1001: silent(anyio.Event())})
    locator = DiscoveryLocator(records, connect=upstream, probe_timeout=0.05)

    with pytest.raises(SelectionError, match="'a' did not answer"):
        async with locator.locate(NotebookRef("a", "nb-1")):
            pass

    assert upstream.closed == [1001]


async def test_a_slower_host_that_serves_the_file_too_is_still_a_choice(
    records: Path, tmp_path: Path
) -> None:
    notebook = tmp_path / "small.py"
    two_hosts(records)
    prompt = serving(notebook)

    async def slow(request: httpx.Request) -> httpx.Response:
        await anyio.sleep(0.05)
        return await prompt(request)

    upstream = Upstream({1001: slow, 1002: prompt})

    with pytest.raises(SelectionError, match="2 running marimo hosts"):
        async with DiscoveryLocator(records, connect=upstream).locate(notebook):
            pass


async def test_leaving_the_context_closes_the_attached_connection(
    records: Path, hosts: Hosts
) -> None:
    write(records, "a.json", record_data())

    found = await located(records, hosts)

    assert found is not None
    with pytest.raises(Closed):
        await found[0].operations()


class Upstream:
    """Stub hosts over HTTP. `answer` maps a record's port to the handler of
    every request that host receives. `closed` lists the ports whose
    connection was closed."""

    def __init__(self, answer: dict[int, Handler]) -> None:
        self.answer = answer
        self.closed: list[int] = []

    def __call__(self, record: HostRecord) -> UpstreamHost:
        port = httpx.URL(record.url).port
        assert port is not None
        upstream = self

        class Tracked(MarimoHost):
            async def aclose(self) -> None:
                upstream.closed.append(port)
                await super().aclose()

        return Tracked(
            MarimoHost.connect(
                record.url,
                record.token,
                transport=httpx.MockTransport(self.answer[port]),
            ).client
        )


Handler = Callable[[httpx.Request], Coroutine[None, None, httpx.Response]]


class Stream(httpx.AsyncByteStream):
    def __init__(self, chunks: AsyncIterator[bytes]) -> None:
        self._chunks = chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for chunk in self._chunks:
            yield chunk


def events(chunks: AsyncIterator[bytes]) -> httpx.Response:
    return httpx.Response(
        200, headers={"content-type": "text/event-stream"}, stream=Stream(chunks)
    )


async def catalog_of(notebook: Path, *, drop: str | None = None) -> bytes:
    """The catalog stream of a host serving `notebook`, through `ready`.
    `drop` removes one field from each notebook record."""
    async with FakeHost(notebook.parent) as fake:
        fake.add_notebook(notebook.name, ("answer",))
        snapshot = await fake.catalog()
    frames = []
    for frame in snapshot.frames:
        if frame.event == "notebook" and drop is not None:
            data = msgspec.json.decode(frame.data)
            del data["notebook"][drop]
            frame = Frame.of(frame.event, msgspec.json.encode(data), frame.id)
        frames.append(frame.raw)
    frames.append(Frame.of("ready", b"{}", snapshot.cursor).raw)
    return b"".join(frames)


def serving(notebook: Path, *, drop: str | None = None) -> Handler:
    async def handler(_request: httpx.Request) -> httpx.Response:
        catalog = await catalog_of(notebook, drop=drop)

        async def chunks() -> AsyncIterator[bytes]:
            yield catalog

        return events(chunks())

    return handler


def not_found() -> Handler:
    async def handler(_request: httpx.Request) -> httpx.Response:
        problem = {"type": "about:blank", "status": 404, "title": "Not Found"}

        async def chunks() -> AsyncIterator[bytes]:
            yield msgspec.json.encode(problem)

        return httpx.Response(
            404,
            headers={"content-type": "application/problem+json"},
            stream=Stream(chunks()),
        )

    return handler


def refusing() -> Handler:
    async def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)

    return handler


def silent(opened: anyio.Event) -> Handler:
    """A host that opens the stream and never sends a frame."""

    async def handler(_request: httpx.Request) -> httpx.Response:
        async def chunks() -> AsyncIterator[bytes]:
            opened.set()
            await anyio.sleep_forever()
            yield b""

        return events(chunks())

    return handler


def two_hosts(records: Path) -> None:
    write(records, "a.json", record_data(url="http://127.0.0.1:1001/api/marimo/v1"))
    write(records, "b.json", record_data(url="http://127.0.0.1:1002/api/marimo/v1"))


@pytest.mark.parametrize(
    "unreadable",
    [
        lambda notebook: serving(notebook, drop="modified_at"),
        lambda _notebook: not_found(),
        lambda _notebook: refusing(),
    ],
    ids=["older-record-shape", "no-events-route", "connection-refused"],
)
async def test_a_host_whose_catalog_cannot_be_read_is_skipped(
    records: Path, tmp_path: Path, unreadable: Callable[[Path], Handler]
) -> None:
    notebook = tmp_path / "small.py"
    two_hosts(records)
    upstream = Upstream({1001: unreadable(notebook), 1002: serving(notebook)})

    async with DiscoveryLocator(records, connect=upstream).locate(notebook) as found:
        assert found is not None
        assert await found[0].resolve(notebook) is not None

    assert sorted(upstream.closed) == [1001, 1002]


async def test_a_host_that_never_reaches_ready_is_passed_over_for_a_healthy_one(
    records: Path, tmp_path: Path
) -> None:
    notebook = tmp_path / "small.py"
    two_hosts(records)
    opened = anyio.Event()
    upstream = Upstream({1001: silent(opened), 1002: serving(notebook)})
    # The silent host has an hour to answer until the other one matches.
    locator = DiscoveryLocator(
        records, connect=upstream, probe_timeout=3600, probe_grace=0.05
    )

    with anyio.fail_after(30):
        async with locator.locate(notebook) as found:
            assert found is not None
            assert upstream.closed == [1001]

    assert opened.is_set()


async def test_a_host_that_misses_the_probe_deadline_is_skipped(
    records: Path, tmp_path: Path
) -> None:
    notebook = tmp_path / "small.py"
    write(records, "a.json", record_data(url="http://127.0.0.1:1001/api/marimo/v1"))
    upstream = Upstream({1001: silent(anyio.Event())})
    locator = DiscoveryLocator(records, connect=upstream, probe_timeout=0.05)

    async with locator.locate(notebook) as found:
        assert found is None

    assert upstream.closed == [1001]


async def test_a_programming_error_in_a_probe_propagates(
    records: Path, tmp_path: Path
) -> None:
    class Broken(FakeHost):
        async def resolve(self, path: Path) -> protocol.NotebookId | None:
            raise KeyError(path)

    write(records, "a.json", record_data())
    locator = DiscoveryLocator(records, connect=lambda _record: Broken(tmp_path))

    with pytest.RaisesGroup(KeyError):
        async with locator.locate(tmp_path / "small.py"):
            pass
