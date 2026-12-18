"""Find the notebooks running hosts serve through their discovery records.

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

from collections.abc import (
    AsyncGenerator,
    Callable,
    Collection,
    Iterable,
    Mapping,
)
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import anyio
import msgspec
import psutil
from marimo_export.host import HostRecord, discover_hosts, hosts_directory

from marimo_studio._host.errors import HostError
from marimo_studio._protocol import protocol
from marimo_studio._upstream.marimo import (
    MarimoHost,
    _same_file_key,
    catalog_notebooks,
)
from marimo_studio._upstream.port import (
    NotebookRef,
    SelectionError,
    Target,
    UpstreamHost,
)

PROBE_TIMEOUT = 5.0
PROBE_GRACE = 1.0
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


@dataclass(frozen=True)
class Listing:
    """The notebooks each running host serves, by the host's ID and in the
    order of the hosts' records, or None for a host that did not answer with
    them. It carries no host URL and no token."""

    hosts: Mapping[str, tuple[Target, ...] | None]

    @property
    def targets(self) -> tuple[Target, ...]:
        return tuple(target for found in self.hosts.values() for target in found or ())


async def targets(environment: Mapping[str, str] | None = None) -> tuple[Target, ...]:
    """Every notebook the running hosts serve, in the order of their records.
    A host that does not answer lists nothing."""
    return (await listing(environment)).targets


async def listing(
    environment: Mapping[str, str] | None = None,
    wanted: Collection[Path | NotebookRef] = (),
) -> Listing:
    """What the running hosts serve, or with `wanted`, what the hosts that may
    serve one of those notebooks do."""
    return await locator(environment).listing(wanted)


def locator(environment: Mapping[str, str] | None = None) -> DiscoveryLocator:
    """The locator of the hosts that publish their records in `environment`."""
    return DiscoveryLocator(hosts_directory(environment))


def select(
    listed: Listing, reference: Path | NotebookRef, *, file: Path | None = None
) -> Target | None:
    """The notebook `reference` names among those `listed`, or None when none has the
    file at a path. A path passes over relayed notebooks. `file` is the
    notebook file the caller takes a `NotebookRef` for.

    Raises `SelectionError` when several hosts serve that file, when no host
    serves the notebook a `NotebookRef` names, and when its host lists it at
    another file of this machine.
    """
    matches = [target for target in listed.targets if names(reference, target)]
    if isinstance(reference, Path):
        if len(matches) > 1:
            raise SelectionError(
                f"{len(matches)} running marimo hosts serve {reference}.",
                [target.ref for target in matches],
            )
        return matches[0] if matches else None
    if matches:
        path = matches[0].path
        if file is not None and path is not None and _is_another(path, file):
            raise SelectionError(
                f"The notebook {reference.notebook_id!r} of host "
                f"{reference.host_id!r} is {path}, not {file}."
            )
        return matches[0]
    if reference.host_id not in listed.hosts:
        raise SelectionError(
            f"No running marimo host has the ID {reference.host_id!r}."
        )
    raise SelectionError(
        f"The marimo host {reference.host_id!r} did not answer with its notebooks."
        if listed.hosts[reference.host_id] is None
        else f"The marimo host {reference.host_id!r} serves no notebook "
        f"{reference.notebook_id!r}."
    )


def names(reference: Path | NotebookRef, target: Target) -> bool:
    """Whether `reference` names `target`. A path passes over relayed notebooks."""
    if isinstance(reference, NotebookRef):
        return target.ref == reference
    return (
        not target.relayed
        and target.path is not None
        and _same_file_key(target.path) == _same_file_key(reference)
    )


def _is_another(listed: Path, file: Path) -> bool:
    """Whether `listed`, a path on the host's machine, is here a file other
    than `file`. A path this machine does not have, such as one inside a
    container, says nothing."""
    try:
        return not listed.samefile(file)
    except OSError:
        return False


class DiscoveryLocator:
    """Read the catalogs of running hosts and select a notebook from them.

    The trusted records that may serve a wanted notebook are probed at once,
    all within `probe_timeout`. Once every wanted notebook has a host, the
    others have `probe_grace` left to say that they serve one too. A host
    whose catalog cannot be read is not a candidate: it fails with a
    `HostError`, answers data outside the protocol's schemas, or misses the
    deadline. Its record belongs to another process, possibly another marimo
    version, so it is skipped. The connection holds only the record's bearer
    token, so it has no editor access. `connect` opens a connection from a
    trusted record.
    """

    def __init__(
        self,
        directory: Path | None = None,
        *,
        connect: Callable[[HostRecord], UpstreamHost] | None = None,
        probe_timeout: float = PROBE_TIMEOUT,
        probe_grace: float = PROBE_GRACE,
    ) -> None:
        self._directory = directory or hosts_directory()
        self._connect = MarimoHost.from_record if connect is None else connect
        self._probe_timeout = probe_timeout
        self._probe_grace = probe_grace

    async def listing(self, wanted: Collection[Path | NotebookRef] = ()) -> Listing:
        """What the running hosts serve, or with `wanted`, what the hosts that
        may serve one of those notebooks do."""
        async with self.probe(wanted) as (listed, _hosts):
            return listed

    @asynccontextmanager
    async def locate(
        self, reference: Path | NotebookRef, *, file: Path | None = None
    ) -> AsyncGenerator[tuple[UpstreamHost, protocol.NotebookId] | None]:
        """Yield the host that serves `reference` and its ID of the notebook,
        or None when no host serves the file at a path.

        Every other connection closes before the body runs. Raises what
        `select` raises.
        """
        async with self.probe((reference,)) as (listed, hosts):
            found = await anyio.to_thread.run_sync(
                partial(select, listed, reference, file=file)
            )
            chosen = None if found is None else found.ref.host_id
            await _close([hosts.pop(id) for id in tuple(hosts) if id != chosen])
            if found is None:
                yield None
            else:
                yield (
                    hosts[found.ref.host_id],
                    protocol.NotebookId(found.ref.notebook_id),
                )

    @asynccontextmanager
    async def probe(
        self, wanted: Collection[Path | NotebookRef] = ()
    ) -> AsyncGenerator[tuple[Listing, dict[str, UpstreamHost]]]:
        """Yield what the running hosts serve, or with `wanted`, what the hosts
        that may serve one of those notebooks do, and the connection to each
        by its record's ID. Leaving closes the connections the body did not
        take out."""
        records = [
            record
            for _path, record in await anyio.to_thread.run_sync(
                read_records, self._directory
            )
            if not wanted or any(_may_serve(record, item) for item in wanted)
        ]
        hosts: dict[str, UpstreamHost] = {}
        listed: dict[str, tuple[Target, ...]] = {}
        search = anyio.CancelScope()

        def located(reference: Path | NotebookRef) -> bool:
            return any(
                names(reference, target)
                for found in listed.values()
                for target in found
            )

        async def probe(record: HostRecord) -> None:
            host = hosts[record.id] = self._connect(record)
            try:
                notebooks = catalog_notebooks(await host.catalog())
            except (HostError, msgspec.DecodeError):
                return
            listed[record.id] = tuple(
                Target(
                    NotebookRef(record.id, notebook.id),
                    notebook.name,
                    notebook.path,
                    relayed=record.name == GATEWAY_NAME,
                )
                for notebook in notebooks
            )
            if wanted and all(located(reference) for reference in wanted):
                grace = anyio.current_time() + self._probe_grace
                search.deadline = min(search.deadline, grace)

        try:
            with search:
                search.deadline = anyio.current_time() + self._probe_timeout
                async with anyio.create_task_group() as probes:
                    for record in records:
                        probes.start_soon(probe, record)
            yield Listing({item.id: listed.get(item.id) for item in records}), hosts
        finally:
            await _close(hosts.values())


def _may_serve(record: HostRecord, reference: Path | NotebookRef) -> bool:
    if isinstance(reference, NotebookRef):
        return record.id == reference.host_id
    return record.name != GATEWAY_NAME


async def _close(hosts: Iterable[UpstreamHost]) -> None:
    """Close every host, also when closing one of them fails."""
    failure: Exception | None = None
    with anyio.CancelScope(shield=True):
        for host in hosts:
            try:
                await host.aclose()
            except Exception as error:
                failure = failure or error
    if failure is not None:
        raise failure
