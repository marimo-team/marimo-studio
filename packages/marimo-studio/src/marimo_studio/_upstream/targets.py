"""Select notebooks on running hosts discovered through marimo's records.

`targets` lists every notebook the trusted hosts serve. `attach` selects one
by path, or by discovery record id and the host's opaque notebook id, and
yields its open connection. Selection reads the hosts' catalogs and never
launches a host or starts a runtime.

The connection belongs to the caller's context. It holds only the bearer
token from the host's private discovery record and closes when the context
exits. Hosts whose catalog cannot be read are skipped as in `DiscoveryLocator`.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Mapping, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

from marimo_studio._protocol import protocol
from marimo_studio._upstream.discovery import DiscoveryLocator, select
from marimo_studio._upstream.port import (
    AmbiguousTarget,
    MissingTarget,
    Target,
    TargetError,
    UnexpectedTarget,
    UpstreamHost,
)

__all__ = [
    "AmbiguousTarget",
    "MissingTarget",
    "Target",
    "TargetError",
    "UnexpectedTarget",
    "attach",
    "select",
    "targets",
]


async def targets(
    environment: Mapping[str, str] | None = None,
) -> Sequence[Target]:
    """Every notebook the trusted discovered hosts currently serve.

    The result carries discovery record ids and host-catalog notebook ids,
    never host URLs or bearer tokens. Hosts are read concurrently, and a host
    that fails or times out is omitted. A notebook whose host cannot be read
    cannot be attached and is therefore not listed.
    """
    locator = DiscoveryLocator(environment=environment)
    probe = await locator.probe()
    try:
        return probe.targets
    finally:
        await probe.aclose()


@asynccontextmanager
async def attach(
    *,
    notebook: Path | None,
    host_id: str | None = None,
    notebook_id: str | None = None,
    environment: Mapping[str, str] | None = None,
) -> AsyncGenerator[tuple[UpstreamHost, protocol.NotebookId]]:
    """Attach to a trusted discovered host serving one selected notebook.

    Select by `notebook` path, or by explicit `host_id` (a discovery record
    id) and `notebook_id` (the host catalog's opaque id). The selected host
    must confirm the notebook in its current catalog. Missing hosts or
    notebooks raise `MissingTarget`, mismatched ids raise `UnexpectedTarget`,
    and a path served by more than one target raises `AmbiguousTarget`.

    This never launches a host or starts a runtime. The yielded connection
    closes with the context.
    """
    locator = DiscoveryLocator(environment=environment)
    probe = await locator.probe()
    try:
        selected = select(
            probe.targets,
            notebook=notebook,
            host_id=host_id,
            notebook_id=notebook_id,
        )
        catalog = probe.owner_of(selected)
        await probe.aclose(keep=catalog.host)
        yield catalog.host, protocol.NotebookId(selected.notebook_id)
    finally:
        await probe.aclose()
