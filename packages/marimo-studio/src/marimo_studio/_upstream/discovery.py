"""Find the notebooks that hosts serve.

A `Locator` searches the hosts running on this machine, through their discovery
records, and those a workspace names by address. A notebook file finds a host of
this machine alone, since a path on another host names a file there. Everything
past the locator holds an open connection and does not ask where it came from.

A host writes `<marimo state dir>/hosts-v1/<uuid>.json` with its API URL,
bearer token, and process identity. marimo-export's `discover_hosts` reads
the records marimo's own discovery trusts: private files of this user that
name a loopback URL and a live process. Other records belong to other
processes, so they are skipped and never removed.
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
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

import anyio
import msgspec
import psutil
from marimo_export.host import HostRecord, discover_hosts, hosts_directory

from marimo_studio._host.errors import HostError, Unauthorized
from marimo_studio._host.notebooks import HostAddress, NotebookRef
from marimo_studio._protocol import protocol
from marimo_studio._upstream.configured import connect, editor_page, refusal
from marimo_studio._upstream.marimo import (
    CALL_TIMEOUT,
    MarimoHost,
    _same_file_key,
    catalog_notebooks,
)
from marimo_studio._upstream.port import (
    Launch,
    SelectionError,
    Target,
    UpstreamHost,
)

PROBE_TIMEOUT = 5.0
PROBE_GRACE = 1.0
_SHOWN = 10
"""How many notebooks of a named host an error lists."""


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


def started_by_studio(record: HostRecord, studios: Path) -> bool | None:
    """Whether a running Studio started the host that published `record`: one
    of the Studios with a record in `studios` is the host's process or above
    it. None when that cannot be told, as for a Studio that has not written
    its record yet.
    """
    try:
        process = psutil.Process(record.pid)
        if abs(process.create_time() - record.started_at.timestamp()) >= 1:
            return None
        family = [process, *process.parents()]
        pids = {member.pid for member in family}
        if any(studio.pid in pids for studio in discover_hosts(directory=studios)):
            return True
        return None if any(map(_runs_studio, family)) else False
    except (psutil.Error, OSError):
        return None


def _runs_studio(process: psutil.Process) -> bool:
    """Whether the command of `process` names Studio's program or module. The
    system hides the command of another user's process, which is no Studio of
    this one's."""
    try:
        command = process.cmdline()[:4]
    except psutil.Error:
        return False
    return any(
        part == "marimo_studio"
        or (Path(part).stem == "marimo-studio" and not Path(part).is_dir())
        for part in command
    )


def _running(process: psutil.Process) -> bool:
    try:
        return process.is_running() and process.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


@dataclass(frozen=True)
class Listing:
    """The notebooks each host serves, by the host's ID, with the hosts of this
    machine first, or the reason a host did not answer with them.
    `unauthorized` holds the hosts that refused Studio's token. It carries no
    token."""

    hosts: Mapping[str, tuple[Target, ...] | str]
    unauthorized: Collection[str] = frozenset()

    @property
    def targets(self) -> tuple[Target, ...]:
        return tuple(
            target
            for found in self.hosts.values()
            if not isinstance(found, str)
            for target in found
        )

    def refusal(self, host_id: str) -> str | None:
        """Why host `host_id` did not answer, or None for one that did."""
        found = self.hosts.get(host_id)
        return found if isinstance(found, str) else None


@dataclass(frozen=True)
class Found:
    """A notebook a locator found, on the open connection to its host. `record`
    is the discovery record of a host on this machine."""

    host: UpstreamHost
    target: Target
    record: HostRecord | None = field(repr=False)

    @property
    def notebook(self) -> protocol.NotebookId:
        return protocol.NotebookId(self.target.ref.notebook_id)


def select(
    listed: Listing, reference: Path | NotebookRef, *, file: Path | None = None
) -> Target | None:
    """The notebook `reference` names among those `listed`, or None when none has the
    file at a path. It passes over relayed notebooks. `file` is the
    notebook file the caller takes a `NotebookRef` for.

    Raises `SelectionError` when several hosts serve that file, when no host
    serves the notebook a `NotebookRef` names, and when its host lists it at
    another file of this machine.
    """
    matches = [target for target in listed.targets if names(reference, target)]
    if isinstance(reference, Path):
        if len(matches) > 1:
            raise SelectionError(
                f"{len(matches)} running marimo servers serve {reference}.",
                [target.ref for target in matches],
            )
        return matches[0] if matches else None
    if matches:
        path = matches[0].path
        if file is not None and path is not None and _is_another(path, file):
            raise SelectionError(
                f"The notebook {str(reference)!r} is {path}, not {file}."
            )
        return matches[0]
    raise SelectionError(
        _unserved(listed, reference), unauthorized=reference.host in listed.unauthorized
    )


def _unserved(listed: Listing, reference: NotebookRef) -> str:
    """Why no host serves the notebook `reference` names, and where to find the
    ID of one."""
    if reference.host is None:
        silent = [found for found in listed.hosts.values() if isinstance(found, str)]
        return " ".join(
            (
                "No marimo on this machine serves a notebook with the ID "
                f"{reference.notebook_id!r}.",
                *silent,
                "`marimo pair list` prints the ID of each running notebook.",
            )
        )
    if reference.host not in listed.hosts:
        return f"The workspace names no host {reference.host!r}."
    if (refused := listed.refusal(reference.host)) is not None:
        return refused
    served = [f"{target.ref} ({target.name})" for target in listed.targets]
    shown = ", ".join(served[:_SHOWN])
    more = f", and {len(served) - _SHOWN} more" if len(served) > _SHOWN else ""
    return f"Host {reference.host!r} serves no notebook {reference.notebook_id!r}. " + (
        f"It serves {shown}{more}." if served else "It serves none."
    )


def names(reference: Path | NotebookRef, target: Target) -> bool:
    """Whether `reference` names `target`."""
    if isinstance(reference, NotebookRef):
        return target.ref == reference
    return target.path is not None and _same_file_key(target.path) == _same_file_key(
        reference
    )


def _is_another(listed: Path, file: Path) -> bool:
    """Whether `listed`, a path on the host's machine, is here a file other
    than `file`. A path this machine does not have, such as one inside a
    container, says nothing."""
    try:
        return not listed.samefile(file)
    except OSError:
        return False


class Locator:
    """Read the catalogs of hosts and select a notebook from them.

    The hosts that may serve a wanted notebook are probed at once: those with a
    trusted record in `directory`, each within `probe_timeout`, and those in
    `hosts`, whose tokens come from `environment`. A wanted notebook of a named
    host may take that host `CALL_TIMEOUT`, since it may be waking up. Once
    every wanted notebook has a host, the search ends. When one of them is a
    file, the others have `probe_grace` left to say that they serve it too.

    A host on this machine whose catalog cannot be read belongs to another
    process, possibly another marimo version, so it only counts when a caller
    names it. `connect` opens a connection from a trusted record. It holds the
    record's bearer token alone, so it has no editor access.
    """

    def __init__(
        self,
        directory: Path | None = None,
        *,
        hosts: Mapping[str, HostAddress] | None = None,
        environment: Mapping[str, str] | None = None,
        connect: Callable[[HostRecord], UpstreamHost] | None = None,
        probe_timeout: float = PROBE_TIMEOUT,
        probe_grace: float = PROBE_GRACE,
    ) -> None:
        self._directory = directory or hosts_directory(environment)
        self.hosts = dict(hosts or {})
        self._environment = environment
        self._connect = MarimoHost.from_record if connect is None else connect
        self._probe_timeout = probe_timeout
        self._probe_grace = probe_grace

    @classmethod
    def of(cls, launch: Launch) -> Locator:
        """The locator of the hosts `launch` reaches."""
        return cls(hosts=launch.hosts, environment=launch.environment)

    def refusal(
        self, reference: Path | NotebookRef | None, error: Exception
    ) -> str | None:
        """Why the host of `reference` stopped answering, when the workspace
        names that host."""
        name = reference.host if isinstance(reference, NotebookRef) else None
        return (
            refusal(name, self.hosts[name], error)
            if name is not None and name in self.hosts
            else None
        )

    def page(self, reference: Path | NotebookRef | None, shown: str) -> str | None:
        """The page `shown` that the host of `reference` opened, when the author
        has to open it. A host on this machine opens it in their browser."""
        name = reference.host if isinstance(reference, NotebookRef) else None
        return None if name is None else editor_page(self.hosts[name], shown)

    async def listing(self, wanted: Collection[Path | NotebookRef] = ()) -> Listing:
        """What the hosts serve, or with `wanted`, what the hosts that may serve
        one of those notebooks do."""
        async with self.probe(wanted) as (listed, _hosts):
            return listed

    @asynccontextmanager
    async def locate(
        self, reference: Path | NotebookRef, *, file: Path | None = None
    ) -> AsyncGenerator[Found | None]:
        """Yield the notebook `reference` names, or None when no host serves the
        file at a path.

        Every other connection closes before the body runs. Raises what
        `select` raises.
        """
        async with self.probe((reference,)) as (listed, hosts):
            target = await anyio.to_thread.run_sync(
                partial(select, listed, reference, file=file)
            )
            chosen = None if target is None else target.host_id
            await _close([hosts.pop(id)[0] for id in tuple(hosts) if id != chosen])
            if target is None:
                yield None
            else:
                host, record = hosts[target.host_id]
                yield Found(host, target, record)

    @asynccontextmanager
    async def probe(
        self, wanted: Collection[Path | NotebookRef] = ()
    ) -> AsyncGenerator[
        tuple[Listing, dict[str, tuple[UpstreamHost, HostRecord | None]]]
    ]:
        """Yield what the hosts serve, or with `wanted`, what the hosts that may
        serve one of those notebooks do, and the connection to each by its ID,
        with its record. Leaving closes the connections the body did not take
        out."""
        named = {item.host for item in wanted if isinstance(item, NotebookRef)}
        records = [
            record
            for _path, record in await anyio.to_thread.run_sync(
                read_records, self._directory
            )
            if not wanted or any(map(_on_this_machine, wanted))
        ]
        addresses = {
            name: address
            for name, address in self.hosts.items()
            if not wanted or name in named
        }
        hosts: dict[str, tuple[UpstreamHost, HostRecord | None]] = {}
        listed: dict[str, tuple[Target, ...] | str] = {
            record.id: f"The one at {record.url} did not answer." for record in records
        }
        listed |= {
            name: refusal(name, address, None) for name, address in addresses.items()
        }
        unauthorized: set[str] = set()
        search = anyio.CancelScope()

        def located(reference: Path | NotebookRef) -> bool:
            return any(names(reference, target) for target in Listing(listed).targets)

        async def read(
            name: str, host: UpstreamHost, record: HostRecord | None
        ) -> None:
            hosts[name] = host, record
            notebooks = catalog_notebooks(await host.catalog())
            listed[name] = tuple(
                Target(
                    name,
                    NotebookRef(notebook.id, name if record is None else None),
                    notebook.name,
                    None if record is None else notebook.path,
                )
                for notebook in notebooks
            )
            if wanted and all(located(reference) for reference in wanted):
                by_file = any(isinstance(reference, Path) for reference in wanted)
                grace = self._probe_grace if by_file else 0
                search.deadline = min(search.deadline, anyio.current_time() + grace)

        async def discovered(record: HostRecord) -> None:
            with anyio.move_on_after(self._probe_timeout):
                try:
                    await read(record.id, self._connect(record), record)
                except (HostError, msgspec.DecodeError):
                    return

        async def configured(name: str, address: HostAddress) -> None:
            with anyio.move_on_after(CALL_TIMEOUT if wanted else self._probe_timeout):
                try:
                    host = await anyio.to_thread.run_sync(
                        connect, name, address, self._environment
                    )
                    await read(name, host, None)
                except (HostError, msgspec.DecodeError) as error:
                    listed[name] = refusal(name, address, error)
                    if isinstance(error, Unauthorized):
                        unauthorized.add(name)
                except ValueError as error:
                    listed[name] = str(error)

        try:
            with search:
                async with anyio.create_task_group() as probes:
                    for record in records:
                        probes.start_soon(discovered, record)
                    for name, address in addresses.items():
                        probes.start_soon(configured, name, address)
            yield Listing(listed, unauthorized), hosts
        finally:
            await _close([host for host, _record in hosts.values()])


def _on_this_machine(reference: Path | NotebookRef) -> bool:
    """Whether a marimo of this machine may serve `reference`."""
    return isinstance(reference, Path) or reference.host is None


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
