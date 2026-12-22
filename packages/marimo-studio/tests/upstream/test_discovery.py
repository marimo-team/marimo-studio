"""Trust only verified discovery records, and attach to the host that serves
the notebook."""

from __future__ import annotations

import os
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Callable,
    Coroutine,
    Mapping,
)
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import anyio
import httpx
import msgspec
import psutil
import pytest
from marimo_export.host import HostRecord

from marimo_studio._composition import create_notebook_runner
from marimo_studio._host.errors import Closed
from marimo_studio._host.keys import RequestKey
from marimo_studio._protocol import protocol
from marimo_studio._upstream import connection, discovery
from marimo_studio._upstream.connection import open_upstream
from marimo_studio._upstream.discovery import DiscoveryLocator
from marimo_studio._upstream.marimo import (
    CatalogNotebook,
    MarimoHost,
    catalog_notebooks,
    notebook_at,
)
from marimo_studio._upstream.port import (
    AmbiguousTarget,
    Frame,
    MissingTarget,
    Snapshot,
    Target,
    UnexpectedTarget,
    UpstreamHost,
)
from marimo_studio._upstream.targets import attach, select, targets
from marimo_studio._upstream.unsaved import unsaved_hosts
from marimo_studio.errors import ConfigurationError

from ..upstream.support import Credentials, FakeHost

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

    def __call__(self, record: HostRecord) -> UpstreamHost:
        self.connected.append(record)
        host = FakeHost(self.notebook.parent)
        if self.serving(record.url):
            host.add_notebook(self.notebook.name, ("answer",))
        return host


@pytest.fixture
def records(tmp_path: Path) -> Path:
    return tmp_path / "state" / "marimo" / "hosts-v1"


@pytest.fixture
def hosts(tmp_path: Path) -> Hosts:
    return Hosts(tmp_path / "small.py")


async def located(
    records: Path, hosts: Hosts
) -> tuple[UpstreamHost, protocol.NotebookId] | None:
    async with DiscoveryLocator(records, connect=hosts).locate(hosts.notebook) as found:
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


async def test_leaving_the_context_closes_the_attached_connection(
    records: Path, hosts: Hosts
) -> None:
    write(records, "a.json", record_data())

    found = await located(records, hosts)

    assert found is not None
    host, _notebook_id = found
    with pytest.raises(Closed):
        await host.operations()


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
        host, _notebook_id = found
        assert await host.resolve(notebook) is not None

    assert sorted(upstream.closed) == [1001, 1002]


async def test_a_silent_host_is_skipped_after_its_probe_deadline(
    records: Path, tmp_path: Path
) -> None:
    notebook = tmp_path / "small.py"
    two_hosts(records)
    opened = anyio.Event()
    upstream = Upstream({1001: silent(opened), 1002: serving(notebook)})
    locator = DiscoveryLocator(records, connect=upstream, probe_timeout=0.05)

    async with locator.locate(notebook) as found:
        assert found is not None
        # The silent host misses the deadline and closes. The healthy one
        # stays owned until this context exits.
        assert upstream.closed == [1001]

    assert opened.is_set()
    assert sorted(upstream.closed) == [1001, 1002]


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
        async def catalog(self) -> Snapshot:
            raise KeyError("catalog")

    write(records, "a.json", record_data())
    locator = DiscoveryLocator(records, connect=lambda _record: Broken(tmp_path))

    with pytest.RaisesGroup(KeyError):
        async with locator.locate(tmp_path / "small.py"):
            pass


class Opened:
    """One connection's discovery record and host."""

    def __init__(self, record: HostRecord, host: FakeHost) -> None:
        self.record = record
        self.host = host


class Shared:
    """One fake catalog per discovery record, tracking every connection."""

    def __init__(self, paths: Mapping[str, tuple[str, ...]]) -> None:
        self.paths = paths
        self.opened: list[Opened] = []
        self.closed: list[str] = []

    def __call__(self, record: HostRecord) -> UpstreamHost:
        host = FakeHost(Path("/project"))
        for path in self.paths.get(record.id, ()):
            _add_notebook(host, path)
        opened = Opened(record, host)
        self.opened.append(opened)
        close = host.aclose

        async def tracked() -> None:
            self.closed.append(record.id)
            await close()

        host.aclose = tracked  # type: ignore[method-assign]
        return host

    def only(self, record_id: str) -> Opened:
        matches = [opened for opened in self.opened if opened.record.id == record_id]
        assert len(matches) == 1
        return matches[0]


def _add_notebook(host: FakeHost, path: str) -> None:
    """Add a notebook with an id stable across connections."""
    generated = host.add_notebook(path, ("answer",))
    notebook_id = protocol.NotebookId(f"nb-{Path(path).stem}")
    notebook = host._notebooks.pop(generated)
    notebook.record = msgspec.structs.replace(notebook.record, id=notebook_id)
    notebook.document = msgspec.structs.replace(
        notebook.document, notebook_id=notebook_id
    )
    notebook.cells = tuple(
        msgspec.structs.replace(cell, notebook_id=notebook_id)
        for cell in notebook.cells
    )
    host._notebooks[notebook_id] = notebook


def _write_at(records: Path, name: str, url: str, *, token: str = "host-token") -> None:
    write(records, name, record_data(url=url, token=token))


def _environment(records: Path) -> Mapping[str, str]:
    state = records.parents[1]
    return {"XDG_STATE_HOME": str(state), "HOME": str(state)}


def _connect_to(shared: Shared, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        discovery.MarimoHost,
        "from_record",
        classmethod(lambda _cls, record: shared(record)),
    )


def _frame(kind: str, body: object) -> Frame:
    return Frame.of(kind, msgspec.json.encode({kind: body}))


def _project(root: str | None = "/project") -> protocol.Project:
    return protocol.Project(
        id=protocol.ProjectId("project-1"),
        message=None,
        name="Project",
        operations=(),
        root=root,
        status="indexed",
    )


def _notebook(
    notebook_id: str = "nb-1",
    *,
    name: str = "Notebook",
    path: str | None = "notebook.py",
    project_id: str = "project-1",
) -> protocol.Notebook:
    return protocol.Notebook(
        id=protocol.NotebookId(notebook_id),
        modified_at=None,
        name=name,
        operations=(),
        path=path,
        project_id=protocol.ProjectId(project_id),
    )


def _snapshot(*frames: Frame) -> Snapshot:
    return Snapshot(tuple(frames), "cursor")


def _removed(kind: str, record_id: str) -> Frame:
    return Frame.of(kind, msgspec.json.encode({"id": record_id}))


def test_catalog_notebooks_reduces_updates_removals_and_resets() -> None:
    old = _notebook()
    new = _notebook(name="Renamed", path="renamed.py")
    assert catalog_notebooks(
        _snapshot(_frame("project", _project()), _frame("notebook", old))
    ) == (CatalogNotebook(old.id, "Notebook", Path("/project/notebook.py")),)

    assert catalog_notebooks(
        _snapshot(
            _frame("project", _project()),
            _frame("notebook", old),
            _frame("notebook", new),
        )
    ) == (CatalogNotebook(new.id, "Renamed", Path("/project/renamed.py")),)

    assert (
        catalog_notebooks(
            _snapshot(
                _frame("project", _project()),
                _frame("notebook", old),
                _removed("notebook.removed", old.id),
            )
        )
        == ()
    )

    assert catalog_notebooks(
        _snapshot(
            _frame("project", _project()),
            _frame("notebook", old),
            Frame.of("reset", b"{}"),
            _frame("project", _project()),
            _frame("notebook", new),
        )
    ) == (CatalogNotebook(new.id, "Renamed", Path("/project/renamed.py")),)

    assert catalog_notebooks(
        _snapshot(
            _frame("project", _project()),
            _frame("notebook", old),
            _removed("project.removed", "project-1"),
        )
    ) == (CatalogNotebook(old.id, "Notebook", None),)


@pytest.mark.parametrize(
    "path",
    ["/absolute/notebook.py", "../outside.py"],
    ids=["absolute", "parent"],
)
def test_catalog_notebooks_rejects_paths_outside_the_project_root(
    path: str,
) -> None:
    assert catalog_notebooks(
        _snapshot(
            _frame("project", _project()),
            _frame("notebook", _notebook(path=path)),
        )
    ) == (CatalogNotebook(protocol.NotebookId("nb-1"), "Notebook", None),)


def test_notebook_at_uses_the_reduced_catalog() -> None:
    old = _notebook()
    new = _notebook(name="Renamed", path="renamed.py")
    snapshot = _snapshot(
        _frame("project", _project()),
        _frame("notebook", old),
        _frame("notebook", new),
    )

    assert notebook_at(snapshot, Path("/project/renamed.py")) == new.id
    assert notebook_at(snapshot, Path("/project/notebook.py")) is None
    assert (
        notebook_at(
            _snapshot(
                _frame("project", _project()),
                _frame("notebook", old),
                _removed("notebook.removed", old.id),
            ),
            Path("/project/notebook.py"),
        )
        is None
    )


async def test_targets_lists_every_notebook_on_a_shared_host(
    records: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_at(records, "a.json", "http://127.0.0.1:1001/api/marimo/v1")
    _write_at(records, "b.json", "http://127.0.0.1:1002/api/marimo/v1")
    shared = Shared({"a": ("first.py", "second.py"), "b": ("third.py",)})
    _connect_to(shared, monkeypatch)

    listed = await targets(environment=_environment(records))

    assert list(listed) == [
        Target("a", "nb-first", "first", Path("/project/first.py")),
        Target("a", "nb-second", "second", Path("/project/second.py")),
        Target("b", "nb-third", "third", Path("/project/third.py")),
    ]
    assert sorted(shared.closed) == ["a", "b"]
    assert all("host-token" not in repr(target) for target in listed)


async def test_targets_closes_all_hosts_when_a_probe_fails(
    records: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_at(records, "a.json", "http://127.0.0.1:1001/api/marimo/v1")
    _write_at(records, "b.json", "http://127.0.0.1:1002/api/marimo/v1")
    closed: list[str] = []

    class ProbeHost(FakeHost):
        def __init__(self, record: HostRecord) -> None:
            super().__init__(Path("/project"))
            self.record = record

        async def catalog(self) -> Snapshot:
            if self.record.id == "b":
                raise KeyError("catalog")
            return await super().catalog()

        async def aclose(self) -> None:
            closed.append(self.record.id)
            await super().aclose()

    monkeypatch.setattr(
        discovery.MarimoHost,
        "from_record",
        classmethod(lambda _cls, record: ProbeHost(record)),
    )

    with pytest.RaisesGroup(KeyError):
        await targets(environment=_environment(records))

    assert sorted(closed) == ["a", "b"]


async def test_targets_keeps_record_order_and_skips_unreadable_catalogs(
    records: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_at(records, "a.json", "http://127.0.0.1:1001/api/marimo/v1")
    _write_at(records, "b.json", "http://127.0.0.1:1002/api/marimo/v1")
    _write_at(records, "c.json", "http://127.0.0.1:1003/api/marimo/v1")
    c_done = anyio.Event()

    class Ordered(FakeHost):
        def __init__(self, record: HostRecord) -> None:
            super().__init__(Path("/project"))
            self.record = record
            _add_notebook(self, f"{record.id}.py")

        async def catalog(self) -> Snapshot:
            if self.record.id == "b":
                with anyio.fail_after(1):
                    await c_done.wait()
            snapshot = await super().catalog()
            if self.record.id == "c":
                c_done.set()
            return snapshot

    def connect(record: HostRecord) -> UpstreamHost:
        return Ordered(record)

    monkeypatch.setattr(
        discovery.MarimoHost,
        "from_record",
        classmethod(lambda _cls, record: connect(record)),
    )

    listed = await targets(environment=_environment(records))

    assert [target.host_id for target in listed] == ["a", "b", "c"]


async def test_an_ambiguous_path_ignores_a_catalog_that_cannot_be_read(
    records: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_at(records, "a.json", "http://127.0.0.1:1001/api/marimo/v1")
    _write_at(records, "b.json", "http://127.0.0.1:1002/api/marimo/v1")
    _write_at(records, "c.json", "http://127.0.0.1:1003/api/marimo/v1")

    class Catalog(FakeHost):
        def __init__(self, record: HostRecord) -> None:
            super().__init__(Path("/project"))
            self.record = record
            _add_notebook(self, "same.py")

        async def catalog(self) -> Snapshot:
            if self.record.id == "c":
                raise Closed("closed")
            return await super().catalog()

    monkeypatch.setattr(
        discovery.MarimoHost,
        "from_record",
        classmethod(lambda _cls, record: Catalog(record)),
    )

    with pytest.raises(AmbiguousTarget) as ambiguous:
        async with attach(
            notebook=Path("/project/same.py"), environment=_environment(records)
        ):
            pytest.fail("an ambiguous path was attached")

    assert {target.host_id for target in ambiguous.value.targets} == {"a", "b"}


def test_select_uses_path_identity_and_requires_one_match(tmp_path: Path) -> None:
    first = Target("host-a", "nb-1", "First", tmp_path / "same.py")
    second = Target("host-b", "nb-2", "Second", tmp_path / "same.py")
    other = Target("host-a", "nb-3", "Other", tmp_path / "other.py")

    assert select([first, other], notebook=first.path) == first
    assert (
        select([first, other], notebook=None, host_id="host-a", notebook_id="nb-3")
        == other
    )

    with pytest.raises(MissingTarget, match="No running marimo host serves"):
        select([first], notebook=tmp_path / "absent.py")
    with pytest.raises(UnexpectedTarget, match="both host_id and notebook_id"):
        select([first], notebook=None)
    with pytest.raises(UnexpectedTarget, match="not both"):
        select([first], notebook=first.path, host_id="host-a")
    with pytest.raises(MissingTarget, match="host-b"):
        select([first], notebook=None, host_id="host-b", notebook_id="nb-2")
    with pytest.raises(UnexpectedTarget, match="does not serve"):
        select([first], notebook=None, host_id="host-a", notebook_id="nb-2")

    with pytest.raises(AmbiguousTarget) as ambiguous:
        select([first, second], notebook=first.path)
    assert ambiguous.value.targets == (first, second)


async def test_attach_by_path_closes_unselected_then_selected_connections(
    records: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_at(
        records, "a.json", "http://127.0.0.1:1001/api/marimo/v1", token="a-secret"
    )
    _write_at(
        records, "b.json", "http://127.0.0.1:1002/api/marimo/v1", token="b-secret"
    )
    shared = Shared({"a": ("first.py", "second.py"), "b": ("third.py",)})
    _connect_to(shared, monkeypatch)

    async with attach(
        notebook=Path("/project/first.py"), environment=_environment(records)
    ) as (host, notebook_id):
        assert host is shared.only("a").host
        assert notebook_id == "nb-first"
        assert shared.closed == ["b"]
        assert isinstance(host, FakeHost)
        assert host.credentials is Credentials.BEARER
        assert "a-secret" not in repr(host)
        assert "b-secret" not in repr(host)

    assert sorted(shared.closed) == ["a", "b"]


async def test_attach_by_ids_selects_the_host_and_catalog_notebook(
    records: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_at(records, "a.json", "http://127.0.0.1:1001/api/marimo/v1")
    shared = Shared({"a": ("first.py", "second.py")})
    _connect_to(shared, monkeypatch)

    async with attach(
        notebook=None,
        host_id="a",
        notebook_id="nb-second",
        environment=_environment(records),
    ) as (host, notebook_id):
        assert host is shared.only("a").host
        assert notebook_id == "nb-second"

    with pytest.raises(UnexpectedTarget, match="does not serve"):
        async with attach(
            notebook=None,
            host_id="a",
            notebook_id="nb-missing",
            environment=_environment(records),
        ):
            pytest.fail("an id the host does not serve was attached")

    with pytest.raises(MissingTarget, match="host-b"):
        async with attach(
            notebook=None,
            host_id="host-b",
            notebook_id="nb-first",
            environment=_environment(records),
        ):
            pytest.fail("a missing host was attached")

    with pytest.raises(UnexpectedTarget, match="both host_id and notebook_id"):
        async with attach(
            notebook=None, host_id="a", environment=_environment(records)
        ):
            pytest.fail("an incomplete selector was attached")

    assert sorted(shared.closed) == ["a", "a", "a", "a"]


async def test_an_ambiguous_path_reports_targets_and_closes_all(
    records: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_at(
        records, "a.json", "http://127.0.0.1:1001/api/marimo/v1", token="a-secret"
    )
    _write_at(
        records, "b.json", "http://127.0.0.1:1002/api/marimo/v1", token="b-secret"
    )
    shared = Shared({"a": ("same.py",), "b": ("same.py",)})
    _connect_to(shared, monkeypatch)

    with pytest.raises(AmbiguousTarget) as ambiguous:
        async with attach(
            notebook=Path("/project/same.py"), environment=_environment(records)
        ):
            pytest.fail("an ambiguous path was attached")

    assert {target.host_id for target in ambiguous.value.targets} == {"a", "b"}
    assert "a-secret" not in str(ambiguous.value)
    assert "b-secret" not in str(ambiguous.value)
    assert sorted(shared.closed) == ["a", "b"]


async def test_a_studio_gateway_is_listed_and_never_selected_by_path(
    records: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(
        records,
        "gateway.json",
        record_data(name="Marimo Studio", url="http://127.0.0.1:1001/api/marimo/v1"),
    )
    _write_at(records, "marimo.json", "http://127.0.0.1:1002/api/marimo/v1")
    shared = Shared({"gateway": ("same.py",), "marimo": ("same.py",)})
    _connect_to(shared, monkeypatch)

    listed = await targets(environment=_environment(records))
    async with attach(
        notebook=Path("/project/same.py"), environment=_environment(records)
    ) as (host, _notebook_id):
        selected = host
    async with attach(
        notebook=None,
        host_id="gateway",
        notebook_id="nb-same",
        environment=_environment(records),
    ) as (host, _notebook_id):
        chosen = host

    assert {(target.host_id, target.gateway) for target in listed} == {
        ("gateway", True),
        ("marimo", False),
    }

    def record_of(host: UpstreamHost) -> str:
        return next(item.record.id for item in shared.opened if item.host is host)

    assert record_of(selected) == "marimo"
    assert record_of(chosen) == "gateway"


async def test_open_upstream_attaches_the_target_it_is_given(
    records: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_at(records, "a.json", "http://127.0.0.1:1001/api/marimo/v1")
    _write_at(records, "b.json", "http://127.0.0.1:1002/api/marimo/v1")
    shared = Shared({"a": ("same.py",), "b": ("same.py",)})
    _connect_to(shared, monkeypatch)
    monkeypatch.setattr(
        connection, "hosts_directory", lambda _environment=None: records
    )

    async with open_upstream(
        Path("/project/same.py"),
        command=("marimo",),
        environment=_environment(records),
        target=("b", "nb-same"),
    ) as (host, notebook_id):
        attached = [opened.record.id for opened in shared.opened if opened.host is host]

    assert (attached, notebook_id) == (["b"], "nb-same")
    with pytest.raises(MissingTarget, match="c"):
        async with open_upstream(
            Path("/project/same.py"),
            command=("marimo",),
            environment=_environment(records),
            target=("c", "nb-same"),
        ):
            pytest.fail("a host that is not running was attached")


@pytest.mark.parametrize("folder", ["/project", "/checkout"])
async def test_a_runtime_command_runs_the_notebook_attach_names(
    records: Path, monkeypatch: pytest.MonkeyPatch, folder: str
) -> None:
    _write_at(records, "a.json", "http://127.0.0.1:1001/api/marimo/v1")
    shared = Shared({"a": ("first.py", "second.py")})
    _connect_to(shared, monkeypatch)
    ran: list[protocol.NotebookId] = []
    run_notebook = FakeHost.run

    async def run(
        host: FakeHost,
        notebook_id: protocol.NotebookId,
        request: protocol.RunRequest,
        key: RequestKey,
    ) -> protocol.Run:
        ran.append(notebook_id)
        return await run_notebook(host, notebook_id, request, key)

    monkeypatch.setattr(FakeHost, "run", run)
    runner = create_notebook_runner(
        ("marimo",), environment=_environment(records), target=("a", "nb-second")
    )

    await runner(Path(folder, "first.py"))

    assert ran == ["nb-second"]


async def test_a_runtime_command_names_the_attach_choices_of_an_ambiguous_path(
    records: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_at(records, "a.json", "http://127.0.0.1:1001/api/marimo/v1")
    _write_at(records, "b.json", "http://127.0.0.1:1002/api/marimo/v1")
    _connect_to(Shared({"a": ("same.py",), "b": ("same.py",)}), monkeypatch)
    monkeypatch.setattr(
        connection, "hosts_directory", lambda _environment=None: records
    )
    run = create_notebook_runner(("marimo",), environment=_environment(records))

    with pytest.raises(ConfigurationError) as raised:
        await run(Path("/project/same.py"))

    assert "2 running marimo hosts serve /project/same.py" in str(raised.value)
    assert "--attach a nb-same" in raised.value.public_hint
    assert "--attach b nb-same" in raised.value.public_hint


async def test_attach_closes_all_connections_on_an_exception_in_the_context(
    records: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_at(records, "a.json", "http://127.0.0.1:1001/api/marimo/v1")
    _write_at(records, "b.json", "http://127.0.0.1:1002/api/marimo/v1")
    shared = Shared({"a": ("first.py",), "b": ("second.py",)})
    _connect_to(shared, monkeypatch)

    with pytest.raises(RuntimeError, match="boom"):
        async with attach(
            notebook=Path("/project/first.py"), environment=_environment(records)
        ):
            raise RuntimeError("boom")

    assert sorted(shared.closed) == ["a", "b"]


async def test_cancelling_a_probe_closes_every_connection(records: Path) -> None:
    _write_at(records, "a.json", "http://127.0.0.1:1001/api/marimo/v1")
    _write_at(records, "b.json", "http://127.0.0.1:1002/api/marimo/v1")
    closed: list[str] = []
    entered = 0
    both = anyio.Event()

    class Slow(FakeHost):
        def __init__(self, record: HostRecord) -> None:
            super().__init__(Path("/project"))
            self.record = record

        async def catalog(self) -> Snapshot:
            nonlocal entered
            entered += 1
            if entered == 2:
                both.set()
            await anyio.sleep_forever()
            raise AssertionError

        async def aclose(self) -> None:
            closed.append(self.record.id)
            await super().aclose()

    locator = DiscoveryLocator(records, connect=Slow)

    async def probe() -> None:
        await locator.probe()

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(probe)
        with anyio.fail_after(1):
            await both.wait()
        tasks.cancel_scope.cancel()

    assert sorted(closed) == ["a", "b"]


async def test_open_upstream_does_not_launch_when_a_path_is_ambiguous(
    records: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_at(records, "a.json", "http://127.0.0.1:1001/api/marimo/v1")
    _write_at(records, "b.json", "http://127.0.0.1:1002/api/marimo/v1")
    shared = Shared({"a": ("same.py",), "b": ("same.py",)})
    _connect_to(shared, monkeypatch)
    launched: list[Path] = []

    @asynccontextmanager
    async def start(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[tuple[UpstreamHost, tuple[protocol.NotebookId, ...]]]:
        launched.append(Path("started"))
        yield FakeHost(Path("/project")), ()

    monkeypatch.setattr(connection, "start_upstream", start)
    monkeypatch.setattr(
        connection, "hosts_directory", lambda _environment=None: records
    )

    with pytest.raises(AmbiguousTarget):
        async with open_upstream(Path("/project/same.py"), command=("marimo",)):
            pytest.fail("an ambiguous path launched or attached")

    assert launched == []
    assert sorted(shared.closed) == ["a", "b"]


async def test_locate_keeps_the_selected_connection_and_closes_it_after_an_error(
    records: Path,
) -> None:
    _write_at(records, "a.json", "http://127.0.0.1:1001/api/marimo/v1")
    _write_at(records, "b.json", "http://127.0.0.1:1002/api/marimo/v1")
    closed: list[str] = []

    class Located(FakeHost):
        def __init__(self, record: HostRecord, notebook: Path) -> None:
            super().__init__(notebook.parent)
            self.record = record
            if record.id == "a":
                self.add_notebook(notebook.name, ("answer",))

        async def aclose(self) -> None:
            closed.append(self.record.id)
            await super().aclose()

    notebook = Path("/project/small.py")

    def connect(record: HostRecord) -> UpstreamHost:
        return Located(record, notebook)

    locator = DiscoveryLocator(records, connect=connect)

    with pytest.raises(RuntimeError, match="boom"):
        async with locator.locate(notebook) as found:
            assert found is not None
            assert closed == ["b"]
            raise RuntimeError("boom")

    assert sorted(closed) == ["a", "b"]


async def test_locate_closes_unselected_connections_when_selection_fails(
    records: Path,
) -> None:
    _write_at(records, "a.json", "http://127.0.0.1:1001/api/marimo/v1")
    _write_at(records, "b.json", "http://127.0.0.1:1002/api/marimo/v1")
    closed: list[str] = []

    class Located(FakeHost):
        def __init__(self, record: HostRecord, notebook: Path) -> None:
            super().__init__(notebook.parent)
            self.record = record
            self.add_notebook(notebook.name, ("answer",))

        async def aclose(self) -> None:
            closed.append(self.record.id)
            await super().aclose()

    notebook = Path("/project/small.py")

    def connect(record: HostRecord) -> UpstreamHost:
        return Located(record, notebook)

    locator = DiscoveryLocator(records, connect=connect)

    with pytest.raises(AmbiguousTarget):
        async with locator.locate(notebook):
            pytest.fail("an ambiguous path was located")

    assert sorted(closed) == ["a", "b"]


async def test_a_close_failure_does_not_leave_other_connections_open(
    records: Path,
) -> None:
    _write_at(records, "a.json", "http://127.0.0.1:1001/api/marimo/v1")
    _write_at(records, "b.json", "http://127.0.0.1:1002/api/marimo/v1")
    closed: list[str] = []

    class Failing(FakeHost):
        def __init__(self, record: HostRecord) -> None:
            super().__init__(Path("/project"))
            self.record = record

        async def aclose(self) -> None:
            closed.append(self.record.id)
            if self.record.id == "a":
                raise RuntimeError("close failed")

    probe = await DiscoveryLocator(records, connect=Failing).probe()

    with pytest.raises(RuntimeError, match="close failed"):
        await probe.aclose()

    assert sorted(closed) == ["a", "b"]


async def test_a_host_with_unsaved_changes_is_reported_until_it_saves(
    records: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(
        records,
        "gateway.json",
        record_data(name="Marimo Studio", url="http://127.0.0.1:1001/api/marimo/v1"),
    )
    _write_at(records, "marimo.json", "http://127.0.0.1:1002/api/marimo/v1")
    shared = Shared({"gateway": ("same.py",), "marimo": ("same.py",)})
    _connect_to(shared, monkeypatch)
    edited: list[FakeHost] = []

    def connect(record: HostRecord) -> UpstreamHost:
        host = shared(record)
        assert isinstance(host, FakeHost)
        host.edit_unsaved(protocol.NotebookId("nb-same"))
        edited.append(host)
        return host

    monkeypatch.setattr(
        discovery.MarimoHost, "from_record", classmethod(lambda _cls, r: connect(r))
    )
    notebook = Path("/project/same.py")
    environment = _environment(records)

    unsaved = await unsaved_hosts(notebook, environment=environment, wait=0.3)

    async def save_soon() -> None:
        await anyio.sleep(0.2)
        for host in edited[-2:]:
            host.save(protocol.NotebookId("nb-same"))

    saved: tuple[str, ...] = ("not checked",)
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(save_soon)
        saved = await unsaved_hosts(notebook, environment=environment, wait=2)

    assert unsaved == ("marimo",)
    assert saved == ()
    assert sorted(shared.closed).count("marimo") == 2
