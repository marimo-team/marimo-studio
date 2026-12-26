"""Inspect the notebooks of a workspace and the running ones it could add."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import anyio
import msgspec

from marimo_studio._host.errors import HostError
from marimo_studio._protocol import protocol, workspace
from marimo_studio._upstream.discovery import Listing, locator, select
from marimo_studio._upstream.inventory import inventory
from marimo_studio._upstream.port import (
    NotebookRef,
    SelectionError,
    Target,
    UpstreamHost,
)

Connection = tuple[UpstreamHost, protocol.NotebookId]


@dataclass(frozen=True)
class Input:
    """A notebook of the workspace, by its `name` there. `reference` finds it
    among the running hosts, `path` is its file, and `views` read it. `active`
    is the connection Studio holds to it, which it reads whatever discovery
    finds, and `editor` the path that opens marimo's editor on it."""

    name: str | None
    reference: Path | NotebookRef | None
    path: Path | None = None
    views: tuple[str, ...] = ()
    active: Connection | None = None
    editor: str | None = None


def _running(target: Target) -> workspace.RunningNotebook:
    return workspace.RunningNotebook(
        attach=str(target.ref),
        name=target.name,
        path=str(target.path) if target.path else None,
    )


def _find(source: Input, listed: Listing) -> Target | None:
    return (
        None
        if source.reference is None
        else select(listed, source.reference, file=source.path)
    )


async def inspect_sources(
    inputs: Sequence[Input],
    environment: Mapping[str, str] | None = None,
) -> workspace.SourceList:
    """The results each input has, and the other running notebooks. It reads
    snapshots and runs nothing."""
    async with locator(environment).probe() as (listed, hosts):
        results: dict[str | None, workspace.NotebookSource] = {}
        used: set[Target] = set()

        async def read(source: Input) -> None:
            selected = None
            status: Literal["connected", "offline", "ambiguous", "unavailable"] = (
                "offline"
            )
            items: tuple[workspace.SourceItem, ...] = ()
            try:
                selected = await anyio.to_thread.run_sync(_find, source, listed)
            except SelectionError as error:
                if error.choices:
                    status = "ambiguous"
            connection = source.active
            if selected is not None:
                used.add(selected)
                if connection is None:
                    connection = (
                        hosts[selected.ref.host_id],
                        protocol.NotebookId(selected.ref.notebook_id),
                    )
            if connection is not None:
                try:
                    with anyio.fail_after(5):
                        rows = await inventory(*connection)
                    items = msgspec.convert(rows, type=tuple[workspace.SourceItem, ...])
                    status = "connected"
                except (HostError, TimeoutError, msgspec.DecodeError, OSError):
                    status = "unavailable"
            results[source.name] = workspace.NotebookSource(
                name=source.name,
                path=str(source.path) if source.path else None,
                views=source.views,
                items=items,
                editor=source.editor,
                running=_running(selected) if selected else None,
                status=status,
            )

        async with anyio.create_task_group() as tasks:
            for source in inputs:
                tasks.start_soon(read, source)
        return workspace.SourceList(
            sources=tuple(results[source.name] for source in inputs),
            available=tuple(
                _running(target)
                for target in listed.targets
                if not target.relayed and target not in used
            ),
        )
