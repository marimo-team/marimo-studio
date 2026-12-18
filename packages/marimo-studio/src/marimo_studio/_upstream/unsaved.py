"""Ask the running marimo hosts that serve a notebook whether they hold
changes they have not saved.

Studio writes the notebook file to change a setting in its PEP 723 header.
marimo's editor re-reads that header when it saves, but with `--watch` it
reloads the whole file when the file changes, replacing cells the editor
has not saved. A host's document reports those cells: its `etag` runs ahead
of its `saved_etag` until marimo saves.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import anyio
import msgspec

from marimo_studio._host.errors import HostError
from marimo_studio._protocol import protocol
from marimo_studio._upstream.discovery import DiscoveryLocator, at_path
from marimo_studio._upstream.port import UpstreamHost

SAVE_WAIT = 5.0
"""Seconds to wait for marimo to save, as its autosave does after a pause."""


async def unsaved_hosts(
    notebook: Path,
    *,
    environment: Mapping[str, str] | None = None,
    wait: float = SAVE_WAIT,
    interval: float = 0.2,
) -> tuple[str, ...]:
    """The ids of running hosts that serve `notebook` and still hold unsaved
    changes after `wait` seconds. A host that cannot answer is passed over.
    Every connection closes before this returns."""
    found = await DiscoveryLocator(environment=environment).probe()
    try:
        serving = [
            (target.host_id, found.owner_of(target).host, target.notebook_id)
            for target in at_path(found.targets, notebook)
        ]
        dirty: list[str] = []
        with anyio.move_on_after(wait):
            while True:
                dirty = [
                    host_id
                    for host_id, host, notebook_id in serving
                    if await _unsaved(host, protocol.NotebookId(notebook_id))
                ]
                if not dirty:
                    return ()
                await anyio.sleep(interval)
        return tuple(dirty)
    finally:
        await found.aclose()


async def _unsaved(host: UpstreamHost, notebook_id: protocol.NotebookId) -> bool:
    try:
        documents = (await host.notebook(notebook_id)).messages(
            "document", protocol.DocumentMessage
        )
    except (HostError, msgspec.MsgspecError):
        return False
    if not documents:
        return False
    document = documents[-1].document
    return document.saved_etag is not None and document.etag != document.saved_etag
