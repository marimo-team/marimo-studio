"""Attach to running hosts through their trusted discovery records.

A host writes `<marimo state dir>/hosts-v1/<uuid>.json` with its API URL,
bearer token, and process identity. marimo-export's `discover_hosts` reads
the records marimo's own discovery trusts: private files of this user that
name a loopback URL and a live process. Other records belong to other
processes, so they are skipped and never removed.

`DiscoveryLocator` reads every trusted host's catalog before selecting, so
a path several hosts serve is ambiguous instead of a race. `targets.py`
builds its list and attach selection on the same probe.

A Studio gateway publishes a record named `GATEWAY_NAME` whose catalog
relays its upstream host's notebooks under the same paths. Its targets are
marked `gateway`, and selection by path passes over them, so a notebook
that Studio relays has one candidate: the host that runs it.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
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
    AmbiguousTarget,
    HostStatus,
    MissingTarget,
    Snapshot,
    Target,
    UnexpectedTarget,
    UpstreamHost,
)

PROBE_TIMEOUT = 5.0
GATEWAY_NAME = "Marimo Studio"
"""The name of the discovery record a Studio gateway publishes."""


def select(
    available: Sequence[Target],
    *,
    notebook: Path | None,
    host_id: str | None = None,
    notebook_id: str | None = None,
) -> Target:
    """Select one target from a catalog listing.

    Pass `notebook` to select by its file, or both `host_id` and
    `notebook_id` to select by identity. A path selects only when exactly one
    listed notebook has that file, leaving out notebooks a Studio gateway
    relays. An explicit id must name a host in `available` and a notebook in
    that host's listing, and may name a gateway.

    Raises `MissingTarget` when no host or no notebook at the path is listed,
    `UnexpectedTarget` when the selector is incomplete, mixes path with ids,
    or names a notebook the host does not serve, and `AmbiguousTarget` when
    more than one listing matches.
    """
    if notebook is None:
        if host_id is None or notebook_id is None:
            raise UnexpectedTarget(
                "Name a notebook path, or both host_id and notebook_id."
            )
        return _by_identity(available, host_id, notebook_id)
    if host_id is not None or notebook_id is not None:
        raise UnexpectedTarget(
            "Pass either a notebook path or host_id and notebook_id, not both."
        )
    matches = at_path(available, notebook)
    if not matches:
        raise MissingTarget(
            f"No running marimo host serves {notebook}. Start its host or run "
            "`marimo-studio site targets` to list running notebooks."
        )
    if len(matches) > 1:
        raise AmbiguousTarget(_path_message(notebook, matches), matches)
    return matches[0]


def _by_identity(available: Sequence[Target], host_id: str, notebook_id: str) -> Target:
    on_host = [target for target in available if target.host_id == host_id]
    if not on_host:
        known = ", ".join(dict.fromkeys(target.host_id for target in available))
        found = f" Known host ids: {known}." if known else ""
        raise MissingTarget(
            f"No discovered or configured host has id {host_id!r}.{found}"
        )
    matches = [target for target in on_host if target.notebook_id == notebook_id]
    if not matches:
        raise UnexpectedTarget(
            f"Host {host_id!r} does not serve notebook {notebook_id!r}."
        )
    if len(matches) > 1:
        raise AmbiguousTarget(
            f"Host {host_id!r} lists notebook {notebook_id!r} more than once. "
            "Refresh `marimo-studio site targets` and select one entry.",
            matches,
        )
    return matches[0]


def at_path(available: Sequence[Target], notebook: Path) -> list[Target]:
    """The listed notebooks whose file is `notebook`, leaving out the ones a
    Studio gateway relays."""
    return [
        target
        for target in available
        if not target.gateway and _at_path(target, notebook)
    ]


def _at_path(target: Target, notebook: Path) -> bool:
    wanted = _same_file_key(notebook)
    return target.path is not None and _same_file_key(target.path) == wanted


def _path_message(notebook: Path, matches: Sequence[Target]) -> str:
    choices = ", ".join(
        f"host {target.host_id} notebook {target.notebook_id}" for target in matches
    )
    return f"{len(matches)} running marimo hosts serve {notebook}: {choices}."


def catalog_targets(
    host_id: str, snapshot: Snapshot, *, gateway: bool = False
) -> tuple[Target, ...]:
    """The targets of the notebooks a catalog snapshot lists. `gateway`
    marks the catalog of a Studio gateway."""
    return tuple(
        Target(
            host_id=host_id,
            notebook_id=notebook.id,
            name=notebook.name,
            path=notebook.path,
            gateway=gateway,
        )
        for notebook in catalog_notebooks(snapshot)
    )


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


@dataclass(frozen=True, slots=True)
class HostCatalog:
    """One host's open connection and catalog targets.

    `host_id` is a discovery record ID or a configured host's name, `name`
    the label of a discovery record, and `url` the host's API URL.
    """

    host_id: str
    name: str | None
    url: str
    host: UpstreamHost
    targets: tuple[Target, ...]

    def serves(self, target: Target) -> bool:
        return target.host_id == self.host_id and any(
            held.notebook_id == target.notebook_id for held in self.targets
        )


class Probe:
    """The connections one catalog read opened, and their current catalogs.

    `refused` maps each configured host whose catalog could not be read to
    the reason, and `causes` maps it to what happened at its URL. `aclose`
    closes every connection except optionally `keep`.
    Call it as soon as a caller has chosen a target so unselected hosts do
    not stay open for the caller's whole attachment. Its owner is the
    context that started it.
    """

    def __init__(
        self,
        catalogs: Sequence[HostCatalog],
        refused: Mapping[str, HostStatus] | None = None,
        causes: Mapping[str, str] | None = None,
    ) -> None:
        self.catalogs = tuple(catalogs)
        self.refused: dict[str, HostStatus] = dict(refused or {})
        self.causes: dict[str, str] = dict(causes or {})
        self._open = {id(catalog.host): catalog.host for catalog in self.catalogs}

    @property
    def targets(self) -> tuple[Target, ...]:
        return tuple(target for catalog in self.catalogs for target in catalog.targets)

    def owner_of(self, target: Target) -> HostCatalog:
        return next(catalog for catalog in self.catalogs if catalog.serves(target))

    async def aclose(self, *, keep: UpstreamHost | None = None) -> None:
        """Close owned connections, leaving `keep` open and owned.

        A later call without `keep` closes it. Calls are idempotent.
        """
        closing = [host for host in self._open.values() if host is not keep]
        for host in closing:
            self._open.pop(id(host), None)
        await close_all(closing)


async def close_all(hosts: Iterable[UpstreamHost]) -> None:
    """Close every host, even when one close fails, without cancellation."""
    with anyio.CancelScope(shield=True):
        failure: BaseException | None = None
        for host in hosts:
            try:
                await host.aclose()
            except BaseException as error:
                failure = error if failure is None else failure
        if failure is not None:
            raise failure


class DiscoveryLocator:
    """Read trusted host catalogs and select a notebook from them.

    Every trusted record is probed at once, each catalog read bounded by
    `probe_timeout`. A host whose catalog cannot be read is not a candidate:
    it fails with a `HostError`, answers data outside the protocol's schemas,
    or misses the deadline. Its record belongs to another process, possibly
    another marimo version, so it is skipped. The connection holds only the
    record's bearer token, so it has no editor access.

    `probe` returns a `Probe` whose owner closes every connection. `locate`
    selects the one target whose file is `notebook` and closes the rest before
    yielding it. A path several catalogs serve raises `AmbiguousTarget`
    through `targets.select`.
    """

    def __init__(
        self,
        directory: Path | None = None,
        *,
        environment: Mapping[str, str] | None = None,
        connect: Callable[[HostRecord], UpstreamHost] | None = None,
        probe_timeout: float = PROBE_TIMEOUT,
    ) -> None:
        if directory is not None and environment is not None:
            raise ValueError("Pass either directory or environment.")
        self._directory = (
            directory if directory is not None else hosts_directory(environment)
        )
        self._connect = MarimoHost.from_record if connect is None else connect
        self._probe_timeout = probe_timeout

    async def probe(self) -> Probe:
        """Read all trusted catalogs, closing every connection on failure.

        Catalogs keep discovery record order, so a caller that names a host
        gets the same answer even when another answers first.
        """
        records = await anyio.to_thread.run_sync(read_records, self._directory)
        slots: list[HostCatalog | None] = [None] * len(records)

        async def read(index: int, record: HostRecord) -> None:
            slots[index] = await self._catalog(record)

        try:
            async with anyio.create_task_group() as probes:
                for index, (_path, record) in enumerate(records):
                    probes.start_soon(read, index, record)
        except BaseException:
            await close_all(catalog.host for catalog in slots if catalog is not None)
            raise
        return Probe(tuple(catalog for catalog in slots if catalog is not None))

    async def _catalog(self, record: HostRecord) -> HostCatalog | None:
        """Read one record, owning its connection until it becomes a catalog.

        A host that cannot answer, or whose catalog is malformed or late, is
        skipped and closed here. Cancellation closes the connection before it
        propagates. A programming error does the same and reaches the caller.
        """
        host = self._connect(record)
        try:
            with anyio.fail_after(self._probe_timeout):
                snapshot = await host.catalog()
            targets = catalog_targets(
                record.id, snapshot, gateway=record.name == GATEWAY_NAME
            )
        except (HostError, msgspec.DecodeError, TimeoutError):
            await close_all((host,))
            return None
        except BaseException:
            await close_all((host,))
            raise
        return HostCatalog(record.id, record.name, record.url, host, targets)

    @asynccontextmanager
    async def locate(
        self, notebook: Path
    ) -> AsyncGenerator[tuple[UpstreamHost, protocol.NotebookId] | None]:
        """Yield the host serving `notebook` and the notebook's id there, or
        None when no host does.

        Selection is the same as `targets.select`: a path served by several
        catalogs raises `AmbiguousTarget` rather than choosing by timing.
        Unselected connections close before the selected one is yielded.
        """
        probe = await self.probe()
        try:
            try:
                selected = select(probe.targets, notebook=notebook)
            except MissingTarget:
                yield None
                return
            catalog = probe.owner_of(selected)
            await probe.aclose(keep=catalog.host)
            yield catalog.host, protocol.NotebookId(selected.notebook_id)
        finally:
            await probe.aclose()
