"""Run the upstream contracts against marimo hosts."""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator, Iterator
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import anyio
import httpx
import pytest
from marimo_export.host import HostRecord

from marimo_studio._attach import attach
from marimo_studio._capabilities.media.client import ClientFiles
from marimo_studio._gateway.startup import OpenRun, Ran
from marimo_studio._host.keys import new_key
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._protocol import protocol
from marimo_studio._upstream.connection import start_upstream
from marimo_studio._upstream.discovery import (
    Locator,
    read_records,
)
from marimo_studio._upstream.marimo import MarimoHost
from marimo_studio._upstream.port import (
    Forward,
    Launch,
    UpstreamHost,
)

from ..live_support import (
    MARIMO,
    SMALL,
    environment,
    processes_of,
    records_in,
)
from ..upstream.support import UpstreamHostContract

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.marimo_host,
    pytest.mark.xdist_group("marimo-host"),
    pytest.mark.skipif(os.name != "posix", reason="live hosts are verified on POSIX"),
]


@dataclass(frozen=True)
class Live:
    state: Path
    notebook: Path

    @property
    def environment(self) -> dict[str, str]:
        return environment(self.state)

    @property
    def records(self) -> Path:
        return self.state / "marimo" / "hosts-v1"

    def managed(
        self,
    ) -> AbstractAsyncContextManager[
        tuple[UpstreamHost, tuple[protocol.NotebookId, ...]]
    ]:
        return start_upstream(
            self.notebook, Launch(MARIMO, environment=self.environment)
        )


@pytest.fixture
def live(tmp_path: Path) -> Iterator[Live]:
    notebook = tmp_path / "notebooks" / "small.py"
    notebook.parent.mkdir()
    notebook.write_text(SMALL, encoding="utf-8")
    state = tmp_path / "state"
    yield Live(state, notebook)
    assert processes_of(state) == []
    assert records_in(state) == []


@dataclass(frozen=True)
class KitHost:
    directory: Path
    records: Path
    host: UpstreamHost


@pytest.fixture(scope="module")
async def kit_host(tmp_path_factory: pytest.TempPathFactory) -> AsyncIterator[KitHost]:
    """One host serving a directory. Each kit case adds its own notebook, so
    each case has its own runtime."""
    root = tmp_path_factory.mktemp("kit")
    directory = root / "notebooks"
    directory.mkdir()
    state = root / "state"
    async with (
        start_upstream(directory, Launch(MARIMO, environment=environment(state))) as (
            host,
            _ids,
        ),
    ):
        yield KitHost(directory, state / "marimo" / "hosts-v1", host)
    assert processes_of(state) == []
    assert records_in(state) == []


class TestLiveMarimoHost(UpstreamHostContract):
    @pytest.fixture
    def notebook(self, kit_host: KitHost) -> Path:
        path = kit_host.directory / f"kit_{uuid4().hex[:8]}.py"
        path.write_text(SMALL, encoding="utf-8")
        return path

    @pytest.fixture
    async def upstream(
        self, kit_host: KitHost, notebook: Path
    ) -> AsyncIterator[UpstreamHost]:
        async with Locator(kit_host.records).locate(notebook) as found:
            assert found is not None
            yield found.host
        notebook_id = await kit_host.host.resolve(notebook)
        stop = Forward(
            "DELETE",
            f"/notebooks/{notebook_id}/runtime",
            headers=(("Idempotency-Key", new_key()),),
        )
        async with kit_host.host.forward(stop):
            pass


async def test_a_managed_host_is_found_by_its_record(live: Live) -> None:
    async with live.managed() as (host, _ids):
        records = read_records(live.records)
        assert isinstance(host, MarimoHost)
        editor_access = host.client.editor_access
        served = await host.resolve(live.notebook)

    assert len(records) == 1
    assert editor_access
    assert served is not None


async def test_the_bearer_token_opens_the_host_api_only(live: Live) -> None:
    async with live.managed():
        ((_path, record),) = read_records(live.records)
        server = record.url.removesuffix("/api/marimo/v1")
        bearer = {"Authorization": f"Bearer {record.token}"}
        async with httpx.AsyncClient(trust_env=False, headers=bearer) as client:
            async with client.stream(
                "GET", f"{record.url}/events?kinds=host"
            ) as stream:
                api = stream.status_code
            editor = (await client.get(f"{server}/")).status_code
            kernel = (
                await client.post(f"{server}/api/kernel/set_ui_element_value")
            ).status_code

    assert (api, editor, kernel) == (200, 303, 401)


async def test_managed_host_opens_the_editor_routes(live: Live) -> None:
    async with live.managed() as (host, _ids):
        assert isinstance(host, MarimoHost)
        async with host.client.forward("GET", "/", editor=True) as reply:
            assert reply.status_code == 200


async def test_directory_host_reads_the_selected_notebooks_public_file(
    tmp_path: Path,
) -> None:
    root = tmp_path / "notebooks"
    reports = []
    for name in ("first", "second"):
        folder = root / name
        public = folder / "public"
        public.mkdir(parents=True)
        (public / "style.css").write_text(f".{name} {{ color: red }}", encoding="utf-8")
        notebook = folder / "report.py"
        notebook.write_text(SMALL, encoding="utf-8")
        reports.append(notebook)

    async with start_upstream(
        root, Launch(MARIMO, environment=environment(tmp_path / "state"))
    ) as (host, _ids):
        for notebook in reports:
            notebook_id = await host.resolve(notebook)
            assert notebook_id is not None
            assert isinstance(host, MarimoHost)
            result = await ClientFiles(host.client).read_public_file(
                notebook_id, "public/style.css", max_bytes=64
            )
            content = f".{notebook.parent.name} {{ color: red }}".encode()
            assert result == ("text/css; charset=utf-8", content)


async def test_files_the_notebook_does_not_have_are_not_found(live: Live) -> None:
    async with live.managed() as (host, _ids):
        assert isinstance(host, MarimoHost)
        notebook = await host.resolve(live.notebook)
        assert notebook is not None
        files = ClientFiles(host.client)
        output = await files.read_output_file("5-nope.txt", max_bytes=10)
        public = await files.read_public_file(notebook, "public/nope.css", max_bytes=10)

    assert (output, public) == (None, None)


async def test_discovery_attaches_to_a_running_host(live: Live) -> None:
    async with (
        live.managed() as (started, _ids),
        Locator(live.records).locate(live.notebook) as attached,
    ):
        assert attached is not None
        host, notebook_id = attached.host, attached.notebook
        assert isinstance(host, MarimoHost)
        editor_access = host.client.editor_access
        ids = (notebook_id, await started.resolve(live.notebook))

    assert not editor_access
    assert ids[0] == ids[1]


async def test_discovery_ignores_a_stale_record(live: Live, tmp_path: Path) -> None:
    connected: list[str] = []

    def connect(record: HostRecord) -> UpstreamHost:
        connected.append(record.url)
        return MarimoHost.from_record(record)

    async with live.managed():
        ((path, record),) = read_records(live.records)
        stale = path.with_name("stale.json")
        stale.write_bytes(
            path.read_bytes().replace(
                record.url.encode(), b"http://127.0.0.1:9/api/marimo/v1"
            )
        )
        stale.chmod(0o600)
        stale_data = stale.read_text().replace(str(record.pid), str(2**22 - 1))
        stale.write_text(stale_data)
        async with Locator(live.records, connect=connect).locate(
            live.notebook
        ) as found:
            assert found is not None
        stale.unlink(missing_ok=True)

    assert connected == [record.url]


async def test_attaching_to_a_file_starts_a_host_when_none_serves_it(
    live: Live,
) -> None:
    async with attach(
        live.notebook, Launch(MARIMO, environment=live.environment)
    ) as attachment:
        assert isinstance(attachment.host, MarimoHost)
        editor_access = attachment.host.client.editor_access
        served = await attachment.host.resolve(live.notebook)
        started, alive = attachment.started, attachment.alive()

    assert started and alive
    assert editor_access
    assert attachment.notebook == served
    assert not attachment.alive()


async def test_attach_takes_the_id_marimo_prints(live: Live) -> None:
    async with live.managed() as (host, (notebook_id,)):
        assert isinstance(await OpenRun(host, notebook_id).run(), Ran)
        listed = await anyio.run_process(
            [*MARIMO, "pair", "list"], env=live.environment
        )
        (printed,) = json.loads(listed.stdout)["notebooks"]
        launch = Launch(("marimo-not-started",), environment=live.environment)
        async with attach(NotebookRef.parse(printed["id"]), launch) as attachment:
            assert attachment.notebook == notebook_id
            assert str(attachment.reference) == printed["id"]


async def test_attaching_to_a_file_or_an_id_finds_the_host_that_runs(
    live: Live,
) -> None:
    launch = Launch(("marimo-not-started",), environment=live.environment)
    async with live.managed() as (_host, (notebook_id,)):
        for reference in (live.notebook, NotebookRef(notebook_id)):
            async with attach(reference, launch) as attachment:
                assert not attachment.started
                assert attachment.alive()
                assert attachment.notebook == notebook_id
                assert isinstance(attachment.host, MarimoHost)
                assert not attachment.host.client.editor_access
