"""`DiscoveryLocator`: attach to a running host through its discovery record.

A host writes `<marimo state dir>/hosts-v1/<uuid>.json` with its API URL,
bearer token, and process identity. marimo-export's `discover_hosts` reads
the records marimo's own discovery trusts: private files of this user that
name a loopback URL and a live process. Other records belong to other
processes, so they are skipped and never removed.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import anyio
import msgspec
import psutil
from marimo_export.host import HostRecord, discover_hosts, hosts_directory

from marimo_studio._host.errors import HostError
from marimo_studio._upstream.marimo import MarimoHost
from marimo_studio._upstream.port import UpstreamHost

PROBE_TIMEOUT = 5.0


def read_records(directory: Path) -> list[tuple[Path, HostRecord]]:
    """The trusted records in a `hosts-v1` directory, with their files."""
    return [
        (directory / f"{record.id}.json", record)
        for record in discover_hosts(directory=directory)
    ]


def record_of(pid: int, directory: Path | None = None) -> HostRecord | None:
    """The trusted record of the host that runs in process `pid`, or None
    until it publishes one."""
    for record in discover_hosts(directory=directory or hosts_directory()):
        if record.pid == pid:
            return record
    return None


def process_liveness(url: str, directory: Path) -> Callable[[], bool]:
    """Return a live check for the process that published the host at `url`."""
    for record in discover_hosts(directory=directory):
        if record.url.rstrip("/") != url:
            continue
        try:
            process = psutil.Process(record.pid)
            if abs(process.create_time() - record.started_at.timestamp()) < 1:
                return lambda: _running(process)
        except psutil.NoSuchProcess:
            break
    return lambda: False


def _running(process: psutil.Process) -> bool:
    try:
        return process.is_running() and process.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


class DiscoveryLocator:
    """Attach to a running host whose catalog contains a notebook.

    Every trusted record is probed at once, each catalog read bounded by
    `probe_timeout`, and the first host that serves the notebook is attached.
    A host whose catalog cannot be read is not a candidate: it fails with a
    `HostError`, answers data outside the protocol's schemas, or misses the
    deadline. Its record belongs to another process, possibly another marimo
    version, so it is skipped. The connection holds only the record's bearer
    token, so its credentials are `Credentials.BEARER`. `connect` opens a
    connection from a trusted record.
    """

    def __init__(
        self,
        directory: Path | None = None,
        *,
        connect: Callable[[HostRecord], UpstreamHost] = MarimoHost.from_record,
        probe_timeout: float = PROBE_TIMEOUT,
    ) -> None:
        self._directory = directory or hosts_directory()
        self._connect = connect
        self._probe_timeout = probe_timeout

    @asynccontextmanager
    async def locate(self, notebook: Path) -> AsyncGenerator[UpstreamHost | None]:
        records = await anyio.to_thread.run_sync(read_records, self._directory)
        found: UpstreamHost | None = None

        async def probe(record: HostRecord) -> None:
            nonlocal found
            host = self._connect(record)
            try:
                with anyio.move_on_after(self._probe_timeout):
                    if await _serves(host, notebook) and found is None:
                        found = host
                        probes.cancel_scope.cancel()
            finally:
                if found is not host:
                    with anyio.CancelScope(shield=True):
                        await host.aclose()

        async with anyio.create_task_group() as probes:
            for _path, record in records:
                probes.start_soon(probe, record)
        try:
            yield found
        finally:
            if found is not None:
                with anyio.CancelScope(shield=True):
                    await found.aclose()


async def _serves(host: UpstreamHost, notebook: Path) -> bool:
    try:
        return await host.resolve(notebook) is not None
    except (HostError, msgspec.DecodeError):
        return False
