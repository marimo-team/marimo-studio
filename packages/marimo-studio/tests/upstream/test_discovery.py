"""Trust only verified discovery records, and attach to the host that serves
the notebook."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import (
    AsyncIterator,
    Callable,
    Coroutine,
    Mapping,
)
from datetime import datetime, timezone
from pathlib import Path
from typing import cast
from uuid import uuid4

import anyio
import httpx
import msgspec
import psutil
import pytest
from marimo_export.host import HostRecord

from marimo_studio._host.errors import Closed, Unauthorized
from marimo_studio._host.notebooks import HostAddress, NotebookRef
from marimo_studio._protocol import protocol
from marimo_studio._upstream import discovery
from marimo_studio._upstream.configured import connect
from marimo_studio._upstream.discovery import (
    Found,
    Listing,
    Locator,
    read_records,
    select,
    started_by_studio,
)
from marimo_studio._upstream.marimo import (
    CatalogNotebook,
    MarimoHost,
    catalog_notebooks,
    notebook_at,
)
from marimo_studio._upstream.port import (
    Frame,
    SelectionError,
    Snapshot,
    Target,
    UpstreamHost,
)
from marimo_studio._upstream.unsaved import unsaved_hosts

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
    return tmp_path / "state" / "marimo" / "hosts-v1"


@pytest.fixture
def hosts(tmp_path: Path) -> Hosts:
    return Hosts(tmp_path / "small.py")


async def located(
    records: Path, hosts: Hosts, reference: Path | NotebookRef | None = None
) -> Found | None:
    locator = Locator(records, connect=hosts)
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

    locator = Locator(records, connect=hosts)

    async with locator.locate(hosts.notebook) as found:
        assert found is not None
        host, notebook_id = found.host, found.notebook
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

    with pytest.raises(SelectionError, match="2 running marimo servers") as refused:
        await located(records, hosts)

    assert len(refused.value.choices) == 2
    for host in hosts.opened:
        with pytest.raises(Closed):
            await host.operations()


@pytest.mark.parametrize(
    ("reference", "message"),
    [
        (NotebookRef("nb-other"), "`marimo pair list` prints the ID"),
        (NotebookRef("nb-other", "hub"), "The workspace names no host 'hub'"),
    ],
    ids=["here", "named"],
)
async def test_an_id_no_host_serves_is_refused(
    records: Path, hosts: Hosts, reference: NotebookRef, message: str
) -> None:
    write(records, "a.json", record_data())

    with pytest.raises(SelectionError, match=message):
        await located(records, hosts, reference)


async def test_an_id_no_host_serves_names_a_host_that_stays_silent(
    records: Path,
) -> None:
    write(records, "a.json", record_data(url="http://127.0.0.1:1001/api/marimo/v1"))
    upstream = Upstream({1001: silent(anyio.Event())})
    locator = Locator(records, connect=upstream, probe_timeout=0.05)

    with pytest.raises(SelectionError, match="1001/api/marimo/v1 did not answer"):
        async with locator.locate(NotebookRef("nb-1")):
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

    with pytest.raises(SelectionError, match="2 running marimo servers"):
        async with Locator(records, connect=upstream).locate(notebook):
            pass


async def test_leaving_the_context_closes_the_attached_connection(
    records: Path, hosts: Hosts
) -> None:
    write(records, "a.json", record_data())

    found = await located(records, hosts)

    assert found is not None
    with pytest.raises(Closed):
        await found.host.operations()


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

    async with Locator(records, connect=upstream).locate(notebook) as found:
        assert found is not None
        assert await found.host.resolve(notebook) is not None

    assert sorted(upstream.closed) == [1001, 1002]


async def test_a_host_that_never_reaches_ready_is_passed_over_for_a_healthy_one(
    records: Path, tmp_path: Path
) -> None:
    notebook = tmp_path / "small.py"
    two_hosts(records)
    opened = anyio.Event()
    upstream = Upstream({1001: silent(opened), 1002: serving(notebook)})
    # The silent host has an hour to answer until the other one matches.
    locator = Locator(records, connect=upstream, probe_timeout=3600, probe_grace=0.05)

    with anyio.fail_after(30):
        async with locator.locate(notebook) as found:
            assert found is not None
            assert upstream.closed == [1001]
        wanted = await locator.listing([notebook])

    assert [target.path for target in wanted.targets] == [notebook]
    assert opened.is_set()
    assert sorted(upstream.closed) == [1001, 1001, 1002, 1002]


async def test_a_host_that_misses_the_probe_deadline_is_skipped(
    records: Path, tmp_path: Path
) -> None:
    notebook = tmp_path / "small.py"
    write(records, "a.json", record_data(url="http://127.0.0.1:1001/api/marimo/v1"))
    upstream = Upstream({1001: silent(anyio.Event())})
    locator = Locator(records, connect=upstream, probe_timeout=0.05)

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
    locator = Locator(records, connect=lambda _record: Broken(tmp_path))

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

    listed = (await Locator(environment=_environment(records)).listing()).targets

    assert list(listed) == [
        Target("a", NotebookRef("nb-first"), "first", Path("/project/first.py")),
        Target("a", NotebookRef("nb-second"), "second", Path("/project/second.py")),
        Target("b", NotebookRef("nb-third"), "third", Path("/project/third.py")),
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
        await Locator(environment=_environment(records)).listing()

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

    listed = (await Locator(environment=_environment(records)).listing()).targets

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

    with pytest.raises(SelectionError) as ambiguous:
        async with Locator(records).locate(Path("/project/same.py")):
            pytest.fail("an ambiguous path was located")

    assert len(ambiguous.value.choices) == 2


def test_select_uses_path_identity_and_requires_one_match(tmp_path: Path) -> None:
    same = tmp_path / "same.py"
    first = Target("host-a", NotebookRef("nb-1"), "First", same)
    second = Target("host-b", NotebookRef("nb-2"), "Second", same)
    other = Target("host-a", NotebookRef("nb-3"), "Other", tmp_path / "other.py")
    listed = Listing(
        {
            "host-a": (first, other),
            "silent": "The one at http://127.0.0.1:9 did not answer.",
            "hub": "Host 'hub' refused Studio's token.",
            "empty": (),
        }
    )

    assert select(listed, same) == first
    assert select(listed, other.ref) == other
    assert select(listed, tmp_path / "absent.py") is None

    for reference, message in (
        (second.ref, "http://127.0.0.1:9 did not answer"),
        (NotebookRef("nb-1", "hub"), "refused Studio's token"),
        (NotebookRef("nb-1", "lab"), "names no host 'lab'"),
    ):
        with pytest.raises(SelectionError, match=message):
            select(listed, reference)
    with pytest.raises(SelectionError) as ambiguous:
        select(Listing({"host-a": (first,), "host-b": (second,)}), same)
    assert ambiguous.value.choices == (first.ref, second.ref)


async def test_locating_a_path_closes_the_other_connections_first(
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

    async with Locator(records).locate(Path("/project/first.py")) as found:
        assert found is not None
        assert (found.host, found.notebook) == (shared.only("a").host, "nb-first")
        assert shared.closed == ["b"]
        assert "a-secret" not in repr(found)
        assert "b-secret" not in repr(found)

    assert sorted(shared.closed) == ["a", "b"]


async def test_locating_an_id_keeps_the_host_that_serves_it(
    records: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_at(records, "a.json", "http://127.0.0.1:1001/api/marimo/v1")
    _write_at(records, "b.json", "http://127.0.0.1:1002/api/marimo/v1")
    shared = Shared({"a": ("first.py", "second.py"), "b": ("third.py",)})
    _connect_to(shared, monkeypatch)

    async with Locator(records).locate(NotebookRef("nb-second")) as found:
        assert found is not None
        assert (found.host, found.notebook) == (shared.only("a").host, "nb-second")
        assert shared.closed == ["b"]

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

    locator = Locator(records, connect=connect)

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

    locator = Locator(records, connect=connect)

    with pytest.raises(SelectionError):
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

    with pytest.raises(RuntimeError, match="close failed"):
        await Locator(records, connect=Failing).listing()

    assert sorted(closed) == ["a", "b"]


async def test_a_host_with_unsaved_changes_is_reported_until_it_saves(
    records: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_at(records, "marimo.json", "http://127.0.0.1:1002/api/marimo/v1")
    shared = Shared({"marimo": ("same.py",)})
    _connect_to(shared, monkeypatch)
    edited: list[FakeHost] = []

    def connect(record: HostRecord) -> UpstreamHost:
        host = shared(record)
        assert isinstance(host, FakeHost)
        host.edit_unsaved(protocol.NotebookId("nb-same"))
        edited.append(host)
        return host

    monkeypatch.setattr(
        MarimoHost, "from_record", classmethod(lambda _cls, r: connect(r))
    )
    notebook = Path("/project/same.py")
    environment = _environment(records)

    unsaved = await unsaved_hosts(notebook, environment=environment, wait=0.3)

    async def save_soon() -> None:
        await anyio.sleep(0.2)
        edited[-1].save(protocol.NotebookId("nb-same"))

    saved: tuple[str, ...] = ("not checked",)
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(save_soon)
        saved = await unsaved_hosts(notebook, environment=environment, wait=2)

    assert unsaved == ("marimo",)
    assert saved == ()
    assert sorted(shared.closed).count("marimo") == 2


HUB = HostAddress("http://127.0.0.1:9/hub/api", token_env="HUB_TOKEN")


class Remote(FakeHost):
    """A host that answers 401 to a token it does not know."""

    token = ""

    async def catalog(self) -> Snapshot:
        if self.token != "good":
            raise Unauthorized("The host refused Studio's token")
        return await super().catalog()


async def test_a_named_host_answers_beside_the_ones_of_this_machine(
    records: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same path on another machine is another notebook, and looking for a
    file asks no other machine."""
    notebook = tmp_path / "small.py"
    write(records, "a.json", record_data(url="http://127.0.0.1:1001/api/marimo/v1"))
    here = FakeHost(tmp_path)
    local = here.add_notebook("small.py", ("answer",))
    remote = Remote(tmp_path)
    other = remote.add_notebook("small.py", ("answer",))
    asked: list[str] = []

    def connect(name: str, address: HostAddress, environment: object) -> UpstreamHost:
        assert address == HUB
        asked.append(name)
        remote.token = cast("dict[str, str]", environment)["HUB_TOKEN"]
        return remote.connection()

    monkeypatch.setattr(discovery, "connect", connect)

    def locator(token: str) -> Locator:
        return Locator(
            records,
            hosts={"hub": HUB},
            environment={"HUB_TOKEN": token},
            connect=lambda _record: here.connection(),
        )

    async with locator("good").locate(notebook) as found:
        assert found is not None and found.notebook == local
        assert found.record is not None
    assert asked == []
    listed = await locator("good").listing()
    async with locator("good").locate(NotebookRef(other, "hub")) as found:
        assert found is not None and found.notebook == other
        assert found.record is None

    assert [(item.ref.host, item.path) for item in listed.targets][1:] == [
        ("hub", None)
    ]
    with pytest.raises(SelectionError, match=f"It serves hub/{other} \\(small\\)"):
        async with locator("good").locate(NotebookRef("nb-gone", "hub")):
            pytest.fail("Located a notebook its host does not serve")
    refused = await locator("stale").listing()
    assert refused.refusal("hub") == (
        "Host 'hub' refused Studio's token. Check the one in HUB_TOKEN."
    )
    with pytest.raises(SelectionError, match="refused Studio's token"):
        async with locator("stale").locate(NotebookRef(other, "hub")):
            pytest.fail("Located a notebook on a host that refused the token")


@pytest.mark.parametrize(
    ("address", "environment", "message"),
    [
        (HUB, {}, "Set HUB_TOKEN to the bearer token of host 'hub'"),
        (HostAddress(HUB.url, token_file=Path("gone")), {}, "could not read the token"),
        (
            HostAddress("ftp://hub.example/api", token_env="T"),
            {"T": "secret"},
            "cannot reach host 'hub' at ftp://hub.example/api",
        ),
        (
            HostAddress("http://hub.example.com/api", token_env="T"),
            {"T": "secret"},
            "must use https",
        ),
        (HUB, {"HUB_TOKEN": "secrét"}, "host 'hub' in HUB_TOKEN must be one line"),
        (HUB, {"HUB_TOKEN": "secret\nother"}, "in HUB_TOKEN must be one line"),
    ],
    ids=["variable", "file", "address", "cleartext", "accent", "lines"],
)
async def test_a_named_host_studio_cannot_ask_says_why(
    records: Path, address: HostAddress, environment: dict[str, str], message: str
) -> None:
    listed = await Locator(
        records, hosts={"hub": address}, environment=environment
    ).listing()

    assert message in (listed.refusal("hub") or "")
    assert "secret" not in str(listed)


def test_a_token_file_is_read_as_studio_connects(tmp_path: Path) -> None:
    token = tmp_path / "token"
    token.write_text("from-file\n")

    host = connect("hub", HostAddress(HUB.url, token_file=token), {})

    assert host.client.api_url == HUB.url
    token.write_text("first\nsecond\n")
    with pytest.raises(ValueError, match=f"in {token} must be one line of ASCII"):
        connect("hub", HostAddress(HUB.url, token_file=token), {})


def test_a_host_on_another_machine_is_reached_over_https() -> None:
    url = "https://hub.example.com/api/host/v1"

    assert (
        connect("hub", HostAddress(url, token_env="T"), {"T": "t"}).client.api_url
        == url
    )


SLEEPER = "import time; print(flush=True); time.sleep(60)"


def recorded(directory: Path, pid: int) -> HostRecord:
    """The record in `directory` of a host that runs in process `pid`."""
    process = {"pid": pid, "started_at": started_at(pid).isoformat()}
    write(directory, f"{uuid4()}.json", record_data(process=process))
    return next(
        record for _path, record in read_records(directory) if record.pid == pid
    )


def test_a_studio_above_a_host_started_it(tmp_path: Path) -> None:
    hosts, studios = tmp_path / "marimo", tmp_path / "studio"
    with subprocess.Popen([sys.executable, "-c", SLEEPER]) as host:
        try:
            record = recorded(hosts, host.pid)
            assert started_by_studio(record, studios) is False
            # This process stands for a Studio, which published its record.
            recorded(studios, os.getpid())
            assert started_by_studio(record, studios) is True
        finally:
            host.kill()


def test_a_studio_that_has_no_record_yet_leaves_it_open_who_started_a_host(
    tmp_path: Path,
) -> None:
    program = tmp_path / "bin" / "marimo-studio"
    program.parent.mkdir()
    program.write_text(
        "import subprocess, sys\n"
        f"host = subprocess.Popen([sys.executable, '-c', {SLEEPER!r}])\n"
        "print(host.pid, flush=True)\n"
        "host.wait()\n",
        encoding="utf-8",
    )
    with subprocess.Popen(
        [sys.executable, str(program)], stdout=subprocess.PIPE, text=True
    ) as studio:
        assert studio.stdout is not None
        host = int(studio.stdout.readline())
        try:
            record = recorded(tmp_path / "marimo", host)
            assert started_by_studio(record, tmp_path / "studio") is None
        finally:
            psutil.Process(host).kill()
