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
from marimo_studio._upstream.discovery import DiscoveryLocator, process_liveness
from marimo_studio._upstream.marimo import MarimoHost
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
    host's process runs. `reader` reads the notebook's values, or is None on
    a host that offers no way to.
    """

    notebook: protocol.NotebookId | None = None
    started: bool
    alive: Callable[[], bool]
    reader: ValueReader | None

    @property
    def editor(self) -> str | None:
        """The link that opens marimo's editor on the host, or None without
        the editor's credential."""
        client = _client(self.host)
        return None if client is None else client.editor_url


@asynccontextmanager
async def attach(
    reference: Path | NotebookRef,
    launch: Launch,
    *,
    private: PrivateCopy | None = None,
    views: Views | None = None,
    lens: bool = False,
    value_bytes: int | None = None,
) -> AsyncGenerator[Attachment]:
    """Attach to `reference`: a notebook file, a folder, or a notebook a
    running host serves.

    A file attaches to the running host that serves it, and `launch` starts
    a host in place when none does. A folder always gets a host of its own.
    A `NotebookRef` never starts one. `private` starts a host on a private
    copy of the file's folder, whichever hosts run. `views`, `lens`, and
    `value_bytes` are `attach_host`'s. Leaving the context closes the
    connection and stops the host it started.

    Raises `ConfigurationError` when several hosts serve the file, when no
    host serves the notebook a `NotebookRef` names, and for a private copy
    of one, `FolderTooLargeError` for a copy above its limit,
    `NoHostRecordError` when the started host publishes no record, and
    `HostStartupError` when it does not become ready.
    """
    environment = os.environ if launch.environment is None else launch.environment
    records = hosts_directory(environment)
    async with AsyncExitStack() as stack:
        found = None
        if isinstance(reference, NotebookRef) and private is not None:
            raise ConfigurationError("A private copy needs the notebook's file.")
        if private is None and (
            isinstance(reference, NotebookRef) or reference.is_file()
        ):
            try:
                found = await stack.enter_async_context(
                    DiscoveryLocator(records).locate(reference)
                )
            except SelectionError as error:
                raise _unselected(error) from None
        if found is not None:
            host, notebook = found
        else:
            assert isinstance(reference, Path)
            host, ids = await _start(stack, reference, launch, private)
            notebook = None
            if reference.is_file():
                if len(ids) != 1:
                    raise ConfigurationError(
                        f"The marimo host does not serve {reference}"
                    )
                notebook = ids[0]
        alive = (
            await anyio.to_thread.run_sync(
                process_liveness, host.client.api_url, records
            )
            if isinstance(host, MarimoHost)
            else lambda: True
        )
        yield await stack.enter_async_context(
            attach_host(
                host,
                notebook,
                started=found is None,
                alive=alive,
                views=views,
                lens=lens,
                value_bytes=value_bytes,
            )
        )


@asynccontextmanager
async def attach_host(
    host: UpstreamHost,
    notebook: protocol.NotebookId | None,
    *,
    started: bool = False,
    alive: Callable[[], bool] = lambda: True,
    views: Views | None = None,
    lens: bool = False,
    value_bytes: int | None = None,
) -> AsyncGenerator[Attachment]:
    """Attach to `notebook` on `host`, a connection the caller owns.

    With `views`, the attachment renders their renders from the notebook's
    results. `lens` adds the notebook's Lens dock, which authoring pages
    show, beside the widgets that drive it, when the host runs scratch code.
    `value_bytes` bounds one value a client reads, and what the held values
    use together.
    """
    async with AsyncExitStack() as stack:
        offered = frozenset(await host.operations())
        held = HeldMedia() if value_bytes is None else HeldMedia(budget=value_bytes)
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
            served = ClientValueReader(client, max_bytes=value_bytes)
            capabilities.append(
                Capability({**value_routes(served, held), **handles(held, host)})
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
            alive=alive,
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


def _client(host: UpstreamHost) -> HostClient | None:
    """The host client behind a connection to a marimo host."""
    return host.client if isinstance(host, MarimoHost) else None


def _unselected(error: SelectionError) -> ConfigurationError:
    if not error.choices:
        return ConfigurationError(str(error))
    choices = " or ".join(f"--attach {choice}" for choice in error.choices)
    return ConfigurationError(
        f"{error} Stop all but one, or pass `marimo-studio open` one of {choices}."
    )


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
