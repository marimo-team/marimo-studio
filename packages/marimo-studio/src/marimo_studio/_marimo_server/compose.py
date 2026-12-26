"""Assemble Studio inside marimo's server from Studio's adapters."""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncGenerator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path

import anyio
from marimo_export.host import HostRecord
from starlette.applications import Starlette

from marimo_studio._composition import Attached, EditorOrigin, compose_attached
from marimo_studio._delivery.pages.assets import browser_assets_path
from marimo_studio._gateway.files import Assets
from marimo_studio._marimo_server.dock import Dock
from marimo_studio._marimo_server.runtime import EditorStudio
from marimo_studio._marimo_server.server import (
    Editor,
    editor,
    editor_access_token,
)
from marimo_studio._serving import serving
from marimo_studio._upstream.connection import STARTED_BY_STUDIO
from marimo_studio._upstream.discovery import record_of
from marimo_studio._upstream.marimo import MarimoHost, notebook_for

CATALOG_TIMEOUT = 5.0
"""Seconds a read of marimo's catalog may take when a page asks for Studio."""

_LOGGER = logging.getLogger("marimo_studio")


@asynccontextmanager
async def open_dock(app: Starlette) -> AsyncGenerator[Dock | None]:
    """Studio's dock for marimo's server `app`, or None when Studio stays
    out: in a marimo host Studio started, and in a server that serves no
    editor, such as `marimo run`.

    Studio serves its pages on the editor's origin when browsers reach
    marimo elsewhere than at the root of a loopback address, and on loopback
    origins of its own otherwise.

    Without marimo's editor credential, Studio connects with the host's
    bearer token alone, and the views show controls read-only.
    """
    address = editor(app)
    if os.environ.get(STARTED_BY_STUDIO) or address is None:
        yield None
        return
    access_token = editor_access_token(app)
    if access_token is None:
        _LOGGER.warning(
            "Studio cannot read marimo's editor credential, so views in "
            "marimo's editor show their controls read-only."
        )
    mounted = not address.at_loopback
    studio = EditorStudio(
        find=_own_record,
        resolve=_resolve,
        compose=lambda record, notebook: _compose(
            record, notebook, access_token, address, mounted=mounted
        ),
        report=_LOGGER.warning,
    )
    async with studio:
        yield Dock(address, studio, Assets(browser_assets_path()), mounted=mounted)


async def _own_record() -> HostRecord | None:
    return await anyio.to_thread.run_sync(record_of, os.getpid())


async def _resolve(record: HostRecord, file: str | None) -> Path | None:
    async with MarimoHost.from_record(record) as host:
        with anyio.fail_after(CATALOG_TIMEOUT):
            catalog = await host.catalog()
    return notebook_for(catalog, file)


def _compose(
    record: HostRecord,
    notebook: Path,
    access_token: str | None,
    address: Editor,
    *,
    mounted: bool,
) -> AbstractAsyncContextManager[Attached]:
    return compose_attached(
        notebook,
        MarimoHost.from_record(record, access_token=access_token),
        serve=serving,
        framed_by=EditorOrigin(dict(address.headers)) if mounted else address.port,
    )
