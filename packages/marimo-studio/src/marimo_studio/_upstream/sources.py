"""Inspect selected notebooks through one short-lived discovery probe."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import anyio
import msgspec

from marimo_studio._host.errors import HostError
from marimo_studio._protocol import protocol, workspace
from marimo_studio._upstream.configured import ConfiguredHost, status_of
from marimo_studio._upstream.discovery import select
from marimo_studio._upstream.inventory import inventory
from marimo_studio._upstream.marimo import MarimoHost
from marimo_studio._upstream.port import (
    AmbiguousTarget,
    Target,
    TargetError,
    UpstreamHost,
)
from marimo_studio._upstream.targets import probe

Status = Literal[
    "connected", "offline", "ambiguous", "unavailable", "unauthorized", "forbidden"
]


@dataclass(frozen=True)
class Input:
    alias: str | None
    path: Path | None
    views: tuple[str, ...] = ()
    binding: tuple[str, str] | None = None
    active: tuple[UpstreamHost, protocol.NotebookId] | None = None


def _editor(
    host: UpstreamHost, notebook_id: protocol.NotebookId
) -> tuple[str, str] | None:
    if not isinstance(host, MarimoHost) or host.launched_notebook != notebook_id:
        return None
    url = host.client.editor_url
    if host.editor_key is None or url is None:
        return None
    return f"/editor/{host.editor_key}", url


def editor_links(
    connections: Iterable[tuple[UpstreamHost, protocol.NotebookId]],
) -> dict[str, str]:
    return dict(link for connection in connections if (link := _editor(*connection)))


def public(target: Target) -> workspace.SourceTarget:
    return workspace.SourceTarget(
        host_id=target.host_id,
        notebook_id=target.notebook_id,
        name=target.name,
        path=str(target.path) if target.path else None,
    )


async def inspect_sources(
    inputs: Sequence[Input],
    environment: Mapping[str, str] | None = None,
    hosts: Sequence[ConfiguredHost] = (),
) -> workspace.SourceList:
    found = await probe(environment, hosts)
    try:
        available = tuple(
            target
            for catalog in found.catalogs
            if catalog.name != "Marimo Studio"
            for target in catalog.targets
        )
        results: dict[str | None, workspace.NotebookSource] = {}
        used: set[Target] = set()

        async def read(source: Input) -> None:
            selected = None
            status: Status = "offline"
            items: tuple[workspace.SourceItem, ...] = ()
            try:
                if source.active is not None and isinstance(
                    source.active[0], MarimoHost
                ):
                    api_url = source.active[0].client.api_url
                    notebook_id = source.active[1]
                    selected = next(
                        (
                            target
                            for catalog in found.catalogs
                            if catalog.url.rstrip("/") == api_url
                            for target in catalog.targets
                            if target.notebook_id == notebook_id
                        ),
                        None,
                    )
                elif source.binding is not None:
                    host_id, notebook_id = source.binding
                    status = found.refused.get(host_id, status)
                    selected = select(
                        found.targets,
                        notebook=None,
                        host_id=host_id,
                        notebook_id=notebook_id,
                    )
                elif source.path is not None:
                    selected = select(available, notebook=source.path)
            except AmbiguousTarget:
                status = "ambiguous"
            except TargetError:
                pass
            if selected is not None:
                used.add(selected)
            connection = source.active
            if connection is None and selected is not None:
                connection = (
                    found.owner_of(selected).host,
                    protocol.NotebookId(selected.notebook_id),
                )
            if connection is not None:
                try:
                    with anyio.fail_after(5):
                        rows = await inventory(*connection)
                    items = msgspec.convert(rows, type=tuple[workspace.SourceItem, ...])
                    status = "connected"
                except HostError as error:
                    status = status_of(error)
                except (TimeoutError, msgspec.DecodeError, OSError):
                    status = "unavailable"
            editor = _editor(*source.active) if source.active else None
            results[source.alias] = workspace.NotebookSource(
                alias=source.alias,
                path=str(source.path) if source.path else None,
                views=source.views,
                items=items,
                editor=editor[0] if editor else None,
                target=public(selected) if selected else None,
                status=status,
            )

        async with anyio.create_task_group() as tasks:
            for source in inputs:
                tasks.start_soon(read, source)
        return workspace.SourceList(
            sources=tuple(results[source.alias] for source in inputs),
            available=tuple(
                public(target) for target in available if target not in used
            ),
        )
    finally:
        await found.aclose()
