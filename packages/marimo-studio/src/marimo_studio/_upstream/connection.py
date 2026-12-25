"""Attach to a discovered host or start one through marimo-export."""

from __future__ import annotations

import os
from collections.abc import AsyncGenerator, Collection, Mapping, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

from marimo_export.host import MarimoLauncher, hosts_directory, open_host

from marimo_studio._host.adapter import StudioAdapter
from marimo_studio._host.keys import new_key
from marimo_studio._protocol import protocol
from marimo_studio._upstream.discovery import DiscoveryLocator
from marimo_studio._upstream.marimo import READ_DEADLINE, MarimoHost
from marimo_studio._upstream.port import UpstreamHost
from marimo_studio._upstream.targets import attach

STARTED_BY_STUDIO = "MARIMO_STUDIO_UPSTREAM"
"""Set in the environment of every marimo host Studio starts. Studio's
extension of marimo's server stays out of such a host, so its editor never
carries a Studio dock of its own."""


@asynccontextmanager
async def open_upstream(
    notebook: Path,
    *,
    command: Sequence[str],
    arguments: Sequence[str] = (),
    environment: Mapping[str, str] | None = None,
    target: tuple[str, str] | None = None,
) -> AsyncGenerator[tuple[UpstreamHost, protocol.NotebookId | None]]:
    """Attach to a host serving `notebook`, or start one in place.

    Yields the host and the id of the notebook to use on it, which is None
    when `notebook` is a folder. `target`, a host id and a notebook id,
    attaches to that notebook, whatever path its host lists it under, and
    never starts a host. Raises `TargetError` when it is not running.
    """
    if target is not None:
        async with attach(
            notebook=None,
            host_id=target[0],
            notebook_id=target[1],
            environment=environment,
        ) as selected:
            yield selected
        return
    discovery = DiscoveryLocator(hosts_directory(environment))
    async with discovery.locate(notebook) as attached:
        if attached is not None:
            yield attached
            return
    async with start_upstream(
        notebook,
        command=command,
        arguments=arguments,
        environment=environment,
        copy=False,
    ) as (host, ids):
        yield host, ids[0] if notebook.is_file() and len(ids) == 1 else None


@asynccontextmanager
async def start_upstream(
    notebook: Path,
    *,
    command: Sequence[str],
    arguments: Sequence[str] = (),
    environment: Mapping[str, str] | None = None,
    copy: bool,
    copy_limit: int | None = None,
    share_cache: bool = True,
    exclude: Collection[str] = (),
) -> AsyncGenerator[tuple[UpstreamHost, tuple[protocol.NotebookId, ...]]]:
    """Yield the managed host and the notebook IDs in its ready catalog."""
    environment = {
        **(os.environ if environment is None else environment),
        STARTED_BY_STUDIO: "1",
    }
    async with open_host(
        notebook,
        launcher=MarimoLauncher(command, arguments=arguments),
        adapters=(StudioAdapter(),),
        environment=environment,
        key_factory=new_key,
        copy=copy,
        copy_limit=copy_limit,
        exclude=exclude,
        share_cache=share_cache,
        startup_timeout=60.0,
        timeout=READ_DEADLINE,
        required_operations=(),
    ) as (client, ids):
        notebooks = tuple(map(protocol.NotebookId, ids))
        launched = notebooks[0] if len(notebooks) == 1 and notebook.is_file() else None
        yield MarimoHost(client, launched_notebook=launched), notebooks
