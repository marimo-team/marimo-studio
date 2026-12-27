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
from marimo_studio._capabilities.media.held import HeldMedia
from marimo_studio._capabilities.media.routes import handles, output_files
from marimo_studio._capabilities.values.client import ClientValueReader
from marimo_studio._capabilities.values.port import ValueReader
from marimo_studio._capabilities.values.routes import routes as value_routes
from marimo_studio._capabilities.widgets.client import ClientWidgets
from marimo_studio._capabilities.widgets.routes import routes as widget_routes
from marimo_studio._filesystem.errors import FolderTooLargeError
from marimo_studio._gateway.protocol.api import Upstream
from marimo_studio._host import operations
from marimo_studio._host.capability import Capability
from marimo_studio._protocol import protocol
from marimo_studio._renders.service import Renders
from marimo_studio._upstream.connection import start_upstream
from marimo_studio._upstream.discovery import (
    DiscoveryLocator,
    process_liveness,
    record_at,
)
from marimo_studio._upstream.marimo import MarimoHost, file_of
from marimo_studio._upstream.port import (
    Credentials,
    Launch,
    NotebookRef,
    PrivateCopy,
    SelectionError,
    UpstreamHost,
)
from marimo_studio._workspace.locations import ARTIFACT_DIRECTORY
from marimo_studio._workspace.view_owners import VIEW_OWNER_DIRECTORY
from marimo_studio._workspace_api.port import Views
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
    `started` tells a host Studio started from one it found running, whose
    cells Studio runs only when the user asks. `alive` reports whether the
    host's process runs. `reference` names the notebook for `--attach`, or is
    None for a folder and a host without a discovery record. `reader` reads the
    notebook's values, or is None on a host that offers no way to.
    """

    notebook: protocol.NotebookId | None = None
    started: bool
    alive: Callable[[], bool]
    reference: NotebookRef | None
    reader: ValueReader | None

    @property
    def client(self) -> HostClient | None:
        """The host client behind the connection to a marimo host."""
        return _client(self.host)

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
    private: PrivateCopy | None = None,
    views: Views | None = None,
    lens: bool = False,
) -> AsyncGenerator[Attachment]:
    """Attach to `reference`: a notebook file, a folder, or a notebook a
    running host serves.

    A file attaches to the running host that serves it, and `launch` starts
    a host in place when none does. A folder always gets a host of its own.
    A `NotebookRef` never starts one, and `file` is the notebook file the
    caller takes it for. `private` starts a host on a private
    copy of the file's folder, whichever hosts run. `views` and `lens`
    are `attach_host`'s. Leaving the context closes the
    connection and stops the host it started.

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
                attach_running(reference, launch, file=file, views=views, lens=lens)
            )
            if running is not None:
                yield running
                return
        assert isinstance(reference, Path)
        host, ids = await _start(stack, reference, launch, private)
        notebook = None
        if reference.is_file():
            if len(ids) != 1:
                raise ConfigurationError(f"The marimo host does not serve {reference}")
            notebook = ids[0]
        yield await stack.enter_async_context(
            attach_host(
                host,
                notebook,
                started=True,
                record=await _record(host, _records(launch)),
                views=views,
                lens=lens,
            )
        )


@asynccontextmanager
async def attach_running(
    reference: Path | NotebookRef,
    launch: Launch,
    *,
    file: Path | None = None,
    views: Views | None = None,
    lens: bool = False,
) -> AsyncGenerator[Attachment | None]:
    """Attach to the running host that serves `reference`, or yield None when
    none serves the file at a path. `launch` says which hosts are discovered,
    and `file` is the notebook file the caller takes a `NotebookRef` for.

    Raises `ConfigurationError` as `attach` does for a running host.
    """
    records = _records(launch)
    async with AsyncExitStack() as stack:
        try:
            found = await stack.enter_async_context(
                DiscoveryLocator(records).locate(reference)
            )
        except SelectionError as error:
            raise _unselected(error) from None
        if found is None:
            yield None
            return
        host, notebook = found
        if file is not None and isinstance(reference, NotebookRef):
            listed = file_of(await host.catalog(), notebook)
            if listed is not None and await anyio.to_thread.run_sync(
                _is_another, listed, file
            ):
                raise ConfigurationError(
                    f"The notebook {notebook!r} of host {reference.host_id!r} is "
                    f"{listed}, not {file}. Pass --attach the notebook that runs "
                    f"{file.name}, or leave it out."
                )
        yield await stack.enter_async_context(
            attach_host(
                host,
                notebook,
                record=await _record(host, records),
                views=views,
                lens=lens,
            )
        )


@asynccontextmanager
async def attach_host(
    host: UpstreamHost,
    notebook: protocol.NotebookId | None,
    *,
    started: bool = False,
    record: HostRecord | None = None,
    views: Views | None = None,
    lens: bool = False,
) -> AsyncGenerator[Attachment]:
    """Attach to `notebook` on `host`, a connection the caller owns.

    `record` is the host's discovery record, when it has one. With `views`,
    the attachment renders their renders from the notebook's
    results. `lens` adds the notebook's Lens dock, which authoring pages
    show, beside the widgets that drive it, when the host runs scratch code.
    """
    async with AsyncExitStack() as stack:
        offered = frozenset(await host.operations())
        held = HeldMedia()
        stack.callback(held.clear)
        client = _client(host)
        editor = host.credentials is Credentials.EDITOR
        reader: ValueReader | None = None
        capabilities: list[Capability] = []
        if (
            client is not None
            and {operations.VALUE_READ, operations.RUNTIME_EXECUTE} & offered
        ):
            reader = ClientValueReader(client)
            capabilities.append(
                Capability({**value_routes(reader, held), **handles(held, host)})
            )
        if editor:
            capabilities.append(Capability({}, output_files(host)))
        if client is not None and (
            editor or {operations.WIDGET_SEND, operations.WIDGET_READ} <= offered
        ):
            capabilities.append(Capability(widget_routes(ClientWidgets(client))))
            if lens and operations.RUNTIME_EXECUTE in offered:
                capabilities.append(Capability(lens_routes(ClientLens(client))))
        renders = None
        if views is not None and notebook is not None and reader is not None:
            renders = await stack.enter_async_context(
                Renders(host, reader, notebook, views)
            )
        yield Attachment(
            host,
            offered,
            tuple(capabilities),
            notebook=notebook,
            renders=renders,
            started=started,
            alive=(lambda: True) if record is None else process_liveness(record),
            reference=None
            if record is None or notebook is None
            else NotebookRef(record.id, notebook),
            reader=reader,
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
        await anyio.to_thread.run_sync(
            partial(measure_copy, notebook, exclude=_COPY_EXCLUDE, limit=private.limit)
        )
    except CopyLimitError as error:
        raise _folder_too_large(error) from None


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
        super().__init__(f"The marimo host did not become ready. {cause}")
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


def _is_another(listed: Path, file: Path) -> bool:
    """Whether `listed`, a path on the host's machine, is here a file other
    than `file`. A path this machine does not have, such as one inside a
    container, says nothing."""
    try:
        return not listed.samefile(file)
    except OSError:
        return False


def _records(launch: Launch) -> Path:
    return hosts_directory(launch.environment)


async def _record(host: UpstreamHost, records: Path) -> HostRecord | None:
    if not isinstance(host, MarimoHost):
        return None
    return await anyio.to_thread.run_sync(record_at, host.client.api_url, records)


def _client(host: UpstreamHost) -> HostClient | None:
    """The host client behind a connection to a marimo host."""
    return host.client if isinstance(host, MarimoHost) else None


def _unselected(error: SelectionError) -> ConfigurationError:
    if not error.choices:
        return ConfigurationError(str(error))
    choices = " or ".join(f"--attach {choice}" for choice in error.choices)
    return ConfigurationError(f"{error} Stop all but one, or pass {choices}.")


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
