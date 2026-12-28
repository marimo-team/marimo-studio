"""Attach Studio to one notebook on a marimo host.

Every consumer of a host goes through here: `open`, the dock in marimo's
editor, `serve`'s readers, export, and runtime checks. `attach` finds the
host that runs the notebook, or starts one, and `attach_host` takes a host
already connected. Both yield an `Attachment`: the host with the
capabilities and the render service Studio composes in front of it.
"""

from __future__ import annotations

import os
import shlex
import shutil
from collections.abc import AsyncGenerator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import anyio
from marimo_export.host import (
    CopyLimitError,
    HostClient,
    HostError,
    HostRecord,
    hosts_directory,
    measure_copy,
)

from marimo_studio._capabilities.lens.client import ClientLens
from marimo_studio._capabilities.lens.routes import routes as lens_routes
from marimo_studio._capabilities.media.client import ClientFiles
from marimo_studio._capabilities.media.held import HeldMedia
from marimo_studio._capabilities.media.routes import handles, output_files
from marimo_studio._capabilities.values.client import ClientValueReader
from marimo_studio._capabilities.values.port import ValueReader
from marimo_studio._capabilities.values.routes import routes as value_routes
from marimo_studio._capabilities.widgets.client import ClientWidgets
from marimo_studio._capabilities.widgets.routes import routes as widget_routes
from marimo_studio._filesystem.errors import FolderTooLargeError
from marimo_studio._gateway.protocol.api import Upstream
from marimo_studio._gateway.record import records_directory
from marimo_studio._host import operations
from marimo_studio._host.adapter import read_backend
from marimo_studio._host.capability import Capability
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._protocol import protocol
from marimo_studio._renders.capture import RenderSource
from marimo_studio._upstream.connection import start_upstream
from marimo_studio._upstream.discovery import (
    Locator,
    process_liveness,
    record_at,
    started_by_studio,
)
from marimo_studio._upstream.marimo import MarimoHost
from marimo_studio._upstream.port import (
    Launch,
    PrivateCopy,
    SelectionError,
    UpstreamHost,
)
from marimo_studio._workspace.locations import ARTIFACT_DIRECTORY, studio_command
from marimo_studio._workspace.view_owners import VIEW_OWNER_DIRECTORY
from marimo_studio.errors import (
    ConfigurationError,
    MarimoStudioError,
    NoHostRecordError,
)

_COPY_EXCLUDE = (ARTIFACT_DIRECTORY, ".locks", VIEW_OWNER_DIRECTORY)


@dataclass(frozen=True, kw_only=True)
class Attachment(Upstream):
    """A host with what Studio composes in front of it.

    `notebook` is the host's ID of the notebook, or None for a folder.
    Studio runs the notebook's cells once, only on a host it started, which
    `started` tells. `alive` reports whether the host's process runs, as far as
    this machine can tell. `reference` names the notebook for
    `--attach`, or is None for a folder and a host without a discovery record.
    `reader` reads the notebook's values, or is None on a host that offers no
    way to. `studio` tells whether another Studio started a host found on this
    machine, or is None when Studio cannot tell.
    """

    notebook: protocol.NotebookId | None = None
    started: bool
    alive: Callable[[], bool]
    reference: NotebookRef | None
    reader: ValueReader | None
    studio: bool | None = None

    @property
    def connected(self) -> bool:
        """Whether the attachment can still answer. A host the workspace names
        refuses Studio once its token changes, and only a new attachment reads
        the token again."""
        named = self.reference is not None and self.reference.host is not None
        refused = isinstance(self.host, MarimoHost) and self.host.refused
        return self.alive() and not (named and refused)

    @property
    def rendering(self) -> RenderSource | None:
        """The notebook as renders read it, or None when the host offers no
        value reads."""
        if self.reader is None or self.notebook is None:
            return None
        return RenderSource(self.host, self.reader, self.notebook)

    @property
    def client(self) -> HostClient | None:
        """The host client behind the connection to a marimo host."""
        return _client(self.host)

    @property
    def limits(self) -> str | None:
        """What pages lack of the notebook because of its host, whatever their
        grant, as the start of a sentence. None when they lack nothing."""
        editor = self.client is not None and self.client.editor_access
        lacking = [
            text
            for text, offered in (
                ("values are missing", self.reader is not None),
                ("controls are read-only", operations.WIDGET_SEND in self.extended),
                ("linked files are missing", editor),
            )
            if not offered
        ]
        if not lacking:
            return None
        *some, last = lacking
        listed = f"{', '.join(some)} and {last}" if some else last
        return listed[0].upper() + listed[1:]

    @property
    def editor(self) -> str | None:
        """The link that opens marimo's editor on the host, or None without
        the editor's credential."""
        return None if self.client is None else self.client.editor_url


@asynccontextmanager
async def attach(
    reference: Path | NotebookRef,
    launch: Launch,
    *,
    file: Path | None = None,
    source: str | None = None,
    private: PrivateCopy | None = None,
    lens: bool = False,
) -> AsyncGenerator[Attachment]:
    """Attach to `reference`: a notebook file, a folder, or a notebook a
    running host serves.

    A file attaches to the running host that serves it, and `launch` starts
    a host in place when none does. A folder always gets a host of its own.
    A `NotebookRef` never starts one, and `file` is the notebook file the
    caller takes it for. `source` is the name the workspace gives the notebook,
    for errors. `private` starts a host on a private copy of the file's folder,
    whichever hosts run. `lens` is `attach_host`'s. Leaving the context closes
    the connection and stops the host it started.

    Raises `ConfigurationError` when several hosts serve the file, when no
    host serves the notebook a `NotebookRef` names or its host lists it at
    another file of this machine, and for a private copy of one,
    `FolderTooLargeError` for a copy above its limit,
    `NoHostRecordError` when the started host publishes no record, and
    `HostStartupError` when it does not become ready.
    """
    async with AsyncExitStack() as stack:
        if isinstance(reference, NotebookRef) and private is not None:
            raise ConfigurationError("A private copy needs the notebook's file.")
        if private is None and (
            isinstance(reference, NotebookRef) or reference.is_file()
        ):
            running = await stack.enter_async_context(
                attach_running(reference, launch, file=file, source=source, lens=lens)
            )
            if running is not None:
                yield running
                return
        assert isinstance(reference, Path)
        host, ids = await _start(stack, reference, launch, private)
        notebook = None
        if reference.is_file():
            if len(ids) != 1:
                raise ConfigurationError(f"marimo does not serve {reference}")
            notebook = ids[0]
        record = await _record(host, hosts_directory(launch.environment))
        yield await stack.enter_async_context(
            attach_host(
                host,
                notebook,
                started=True,
                reference=None
                if record is None or notebook is None
                else NotebookRef(notebook),
                record=record,
                lens=lens,
            )
        )


@asynccontextmanager
async def attach_running(
    reference: Path | NotebookRef,
    launch: Launch,
    *,
    file: Path | None = None,
    source: str | None = None,
    lens: bool = False,
) -> AsyncGenerator[Attachment | None]:
    """Attach to the running host that serves `reference`, or yield None when
    none serves the file at a path. `launch` says which hosts Studio reaches,
    and `file` is the notebook file the caller takes a `NotebookRef` for.

    Raises `ConfigurationError` as `attach` does for a running host.
    """
    async with AsyncExitStack() as stack:
        try:
            found = await stack.enter_async_context(
                Locator.of(launch).locate(reference, file=file)
            )
        except SelectionError as error:
            raise _unselected(error, reference, file, source) from None
        if found is None:
            yield None
            return
        yield await stack.enter_async_context(
            attach_host(
                found.host,
                found.notebook,
                reference=found.target.ref,
                record=found.record,
                studio=None
                if found.record is None
                else await anyio.to_thread.run_sync(
                    started_by_studio,
                    found.record,
                    records_directory(hosts_directory(launch.environment)),
                ),
                lens=lens,
            )
        )


@asynccontextmanager
async def attach_host(
    host: UpstreamHost,
    notebook: protocol.NotebookId | None,
    *,
    started: bool = False,
    reference: NotebookRef | None = None,
    record: HostRecord | None = None,
    studio: bool | None = None,
    lens: bool = False,
) -> AsyncGenerator[Attachment]:
    """Attach to `notebook` on `host`, a connection the caller owns.

    `reference` is the notebook as `--attach` names it, and `record` the host's
    discovery record, when it has one. `studio` is the attachment's. `lens` adds the
    notebook's Lens dock, which authoring pages show, beside the widgets that
    drive it, when the host offers it or runs scratch code.
    """
    async with AsyncExitStack() as stack:
        offered = frozenset(await host.operations())
        held = HeldMedia()
        stack.callback(held.clear)
        client = _client(host)
        reader: ValueReader | None = None
        capabilities: list[Capability] = []
        if (
            client is not None
            and read_backend(client, offered, operations.VALUE_READ) is not None
        ):
            reader = ClientValueReader(client)
            capabilities.append(
                Capability({**value_routes(reader, held), **handles(held, host)})
            )
        if client is not None:
            if client.editor_access:
                capabilities.append(Capability({}, output_files(ClientFiles(client))))
            widgets = {
                route: handler
                for route, handler in widget_routes(ClientWidgets(client)).items()
                if client.editor_access or route.operation in offered
            }
            if widgets:
                capabilities.append(Capability(widgets))
                if lens and read_backend(client, offered, operations.LENS_READ):
                    capabilities.append(Capability(lens_routes(ClientLens(client))))
        yield Attachment(
            host,
            offered,
            tuple(capabilities),
            notebook=notebook,
            started=started,
            alive=(lambda: True) if record is None else process_liveness(record),
            reference=reference,
            reader=reader,
            studio=studio,
        )


async def check_launch(notebook: Path, launch: Launch, private: PrivateCopy) -> None:
    """Raise what `attach` would for a command that is not on `PATH` or a
    folder too large to copy, before any host starts."""
    environment = os.environ if launch.environment is None else launch.environment
    search_path = os.pathsep.join(os.get_exec_path(environment))
    program = await anyio.to_thread.run_sync(
        partial(shutil.which, launch.command[0], path=search_path)
    )
    if program is None:
        raise _missing_program(launch.command[0])
    try:
        await _measure(notebook, private.limit)
    except CopyLimitError as error:
        raise _folder_too_large(error) from None


_MEASURE_ATTEMPTS = 3
_MEASURE_PAUSE_SECONDS = 0.05


async def _measure(notebook: Path, limit: int | None) -> None:
    """Measure the private copy of the folder of `notebook`. A measurement
    that overlaps a write to the folder, such as an edit in an open Studio,
    runs again after a pause that lets the writer finish."""
    measure = partial(measure_copy, notebook, exclude=_COPY_EXCLUDE, limit=limit)
    for _attempt in range(_MEASURE_ATTEMPTS - 1):
        try:
            await anyio.to_thread.run_sync(measure)
            return
        except CopyLimitError:
            raise
        except OSError:
            await anyio.sleep(_MEASURE_PAUSE_SECONDS)
    try:
        await anyio.to_thread.run_sync(measure)
    except CopyLimitError:
        raise
    except OSError as error:
        raise ConfigurationError(
            f"Studio could not measure the folder of {notebook.name}: {error}"
        ) from error


class HostStartupError(MarimoStudioError):
    """Report a managed launch or readiness failure."""

    code = "host-startup-error"

    def __init__(
        self,
        command: str,
        cause: str,
        *,
        host_code: str | None = None,
        host_status: int | None = None,
    ) -> None:
        super().__init__(f"marimo did not become ready. {cause}")
        self.command = command
        self.cause = cause
        self.host_code = host_code
        self.host_status = host_status
        if host_code == "unsupported-protocol":
            self.public_hint = NoHostRecordError.public_hint

    def diagnostic_details(self) -> dict[str, object]:
        details: dict[str, object] = {"command": self.command, "cause": self.cause}
        if self.host_code is not None:
            details["host_code"] = self.host_code
        if self.host_status is not None:
            details["host_status"] = self.host_status
        return details


class HostUnauthorizedError(ConfigurationError):
    """A host the workspace names refused the token Studio read for it."""


class HostStoppedError(MarimoStudioError):
    """The marimo host that `open` serves the views of `target` from stopped."""

    code = "host-stopped"

    def __init__(self, target: Path, *, started: bool) -> None:
        super().__init__(f"The marimo that serves {target.name} stopped.")
        self.target = target
        self.started = started
        again = studio_command("open", target)
        self.public_hint = (
            f"Run `{again}` to start it again."
            if started
            else f"Open the notebook in marimo again, then run `{again}`."
        )

    def diagnostic_details(self) -> dict[str, object]:
        return {"notebook": str(self.target), "started": self.started}


async def _start(
    stack: AsyncExitStack, notebook: Path, launch: Launch, private: PrivateCopy | None
) -> tuple[UpstreamHost, tuple[protocol.NotebookId, ...]]:
    """Start a host that `stack` owns, naming what failed as a Studio error."""
    command = shlex.join(launch.command)
    try:
        return await stack.enter_async_context(
            start_upstream(notebook, launch, private=private, exclude=_COPY_EXCLUDE)
        )
    except FileNotFoundError as error:
        if error.filename != launch.command[0]:
            raise
        raise _missing_program(launch.command[0]) from None
    except CopyLimitError as error:
        raise _folder_too_large(error) from None
    except HostError as error:
        if error.code == "no-host-record":
            raise NoHostRecordError(command, str(error)) from error
        raise HostStartupError(
            command, str(error), host_code=error.code, host_status=error.status
        ) from error
    except RuntimeError as error:
        raise HostStartupError(command, str(error)) from error
    except ValueError as error:
        raise ConfigurationError(str(error)) from error


async def _record(host: UpstreamHost, records: Path) -> HostRecord | None:
    if not isinstance(host, MarimoHost):
        return None
    return await anyio.to_thread.run_sync(record_at, host.client.api_url, records)


def _client(host: UpstreamHost) -> HostClient | None:
    """The host client behind a connection to a marimo host."""
    return host.client if isinstance(host, MarimoHost) else None


def _unselected(
    error: SelectionError,
    reference: Path | NotebookRef,
    file: Path | None,
    source: str | None,
) -> ConfigurationError:
    prefix = "--attach " if source is None else f"--attach {source}="
    if error.choices:
        choices = " or ".join(f"{prefix}{choice}" for choice in error.choices)
        return ConfigurationError(f"{error} Stop all but one, or pass {choices}.")
    if error.unauthorized:
        return HostUnauthorizedError(str(error))
    if (
        isinstance(reference, Path)
        or reference.host is not None
        or (file is None and source is None)
    ):
        return ConfigurationError(str(error))
    leave = "" if file is None else f" for the notebook that runs {file.name}, or none"
    return ConfigurationError(f"{error} Pass {prefix}NOTEBOOK_ID{leave}.")


def _missing_program(program: str) -> ConfigurationError:
    return ConfigurationError(
        f"{program!r} is not on PATH. Pass --marimo the full command that runs marimo."
    )


def _folder_too_large(error: CopyLimitError) -> FolderTooLargeError:
    return FolderTooLargeError(
        f"{error.path} needs at least {error.size / 1_000_000:,.0f} MB copied "
        f"for each reader. The limit is {error.limit / 1_000_000:,.0f} MB. "
        "Raise --max-copy-size, move read-only data out of the folder, or set "
        "TMPDIR to a folder on the notebook's filesystem if it can clone files.",
        path=error.path,
        size=error.size,
        limit=error.limit,
    )
