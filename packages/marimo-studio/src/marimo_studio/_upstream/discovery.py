"""`DiscoveryLocator`: find a running host through its discovery record.

A host writes `<marimo state dir>/hosts-v1/<uuid>.json` with its API URL,
bearer token, and process identity. marimo-export's `discover_hosts` reads
the records marimo's own discovery trusts: private files of this user that
name a loopback URL and a live process. Other records belong to other
processes, so they are skipped and never removed.

A Studio gateway publishes a record of its own, named `GATEWAY_NAME`, whose
catalog relays its upstream host's notebooks under the same paths. A search
by path passes over it, so a notebook Studio relays has one candidate: the
host that runs it.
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
from marimo_studio._protocol import protocol
from marimo_studio._upstream.marimo import MarimoHost
from marimo_studio._upstream.port import NotebookRef, SelectionError, UpstreamHost

PROBE_TIMEOUT = 5.0
"""Seconds a host may take to answer with its catalog."""
PROBE_GRACE = 1.0
"""Seconds the other hosts may still take once one serves the notebook."""
GATEWAY_NAME = "Marimo Studio"
"""The name of the discovery record a Studio gateway publishes."""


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


def record_at(url: str, directory: Path) -> HostRecord | None:
    """The trusted record of the host at `url`, or None without one."""
    for record in discover_hosts(directory=directory):
        if record.url.rstrip("/") == url:
            return record
    return None


def process_liveness(record: HostRecord) -> Callable[[], bool]:
    """Return a live check for the process that published `record`."""
    try:
        process = psutil.Process(record.pid)
        if abs(process.create_time() - record.started_at.timestamp()) < 1:
            return lambda: _running(process)
    except psutil.NoSuchProcess:
        pass
    return lambda: False


def _running(process: psutil.Process) -> bool:
    try:
        return process.is_running() and process.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


class DiscoveryLocator:
    """Find the running host that serves a notebook.

    Every trusted record is probed at once, each catalog read bounded by
    `probe_timeout`. Once one host serves the notebook, the others have
    `probe_grace` left to say that they serve it too. A host whose catalog
    cannot be read is not a candidate: it fails with a `HostError`, answers
    data outside the protocol's schemas, or misses the deadline. Its record
    belongs to another process, possibly another marimo version, so it is
    skipped. The connection holds only the record's bearer token, so its
    credentials are `Credentials.BEARER`. `connect` opens a connection from a
    trusted record.
    """

    def __init__(
        self,
        directory: Path | None = None,
        *,
        connect: Callable[[HostRecord], UpstreamHost] = MarimoHost.from_record,
        probe_timeout: float = PROBE_TIMEOUT,
        probe_grace: float = PROBE_GRACE,
    ) -> None:
        self._directory = directory or hosts_directory()
        self._connect = connect
        self._probe_timeout = probe_timeout
        self._probe_grace = probe_grace

    @asynccontextmanager
    async def locate(
        self, reference: Path | NotebookRef
    ) -> AsyncGenerator[tuple[UpstreamHost, protocol.NotebookId] | None]:
        """Yield the host that serves `reference` and its ID of the notebook,
        or None when no host serves the file at a path.

        Raises `SelectionError` when several hosts serve that file, and when
        no host serves the notebook a `NotebookRef` names.
        """
        records = [
            record
            for _path, record in await anyio.to_thread.run_sync(
                read_records, self._directory
            )
            if (
                record.id == reference.host_id
                if isinstance(reference, NotebookRef)
                else record.name != GATEWAY_NAME
            )
        ]
        found: dict[str, tuple[UpstreamHost, protocol.NotebookId]] = {}
        answered: set[str] = set()
        search = anyio.CancelScope()

        async def probe(record: HostRecord) -> None:
            host = self._connect(record)
            try:
                try:
                    notebook = await _serves(host, reference)
                except (HostError, msgspec.DecodeError):
                    return
                answered.add(record.id)
                if notebook is not None:
                    found[record.id] = host, notebook
                    grace = anyio.current_time() + self._probe_grace
                    search.deadline = min(search.deadline, grace)
            finally:
                if record.id not in found:
                    await _close(host)

        try:
            with search:
                search.deadline = anyio.current_time() + self._probe_timeout
                async with anyio.create_task_group() as probes:
                    for record in records:
                        probes.start_soon(probe, record)
            if isinstance(reference, NotebookRef) and not found:
                if not records:
                    reason = f"No running marimo host has the ID {reference.host_id!r}."
                elif not answered:
                    reason = (
                        f"The marimo host {reference.host_id!r} did not answer with "
                        "its notebooks."
                    )
                else:
                    reason = (
                        f"The marimo host {reference.host_id!r} serves no notebook "
                        f"{reference.notebook_id!r}."
                    )
                raise SelectionError(reason)
            if len(found) > 1:
                raise SelectionError(
                    f"{len(found)} running marimo hosts serve {reference}.",
                    [
                        NotebookRef(host_id, found[host_id][1])
                        for host_id in sorted(found)
                    ],
                )
            yield next(iter(found.values()), None)
        finally:
            for host, _notebook in found.values():
                await _close(host)


async def _close(host: UpstreamHost) -> None:
    with anyio.CancelScope(shield=True):
        await host.aclose()


async def _serves(
    host: UpstreamHost, reference: Path | NotebookRef
) -> protocol.NotebookId | None:
    """The host's ID of the notebook, or None when it does not serve it."""
    if isinstance(reference, Path):
        return await host.resolve(reference)
    catalog = await host.catalog()
    return next(
        (
            message.notebook.id
            for message in catalog.messages("notebook", protocol.NotebookMessage)
            if message.notebook.id == reference.notebook_id
        ),
        None,
    )
