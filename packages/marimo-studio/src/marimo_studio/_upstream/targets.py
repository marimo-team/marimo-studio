"""Select notebooks on discovered and configured hosts.

`targets` lists every notebook the trusted discovered hosts and the
configured hosts serve. `attach` selects one by path, or by host id and the
host's opaque notebook id, and yields its open connection. A host id is a
discovery record id or a configured host's name. Selection reads the hosts'
catalogs and never launches a host or starts a runtime.

The connection belongs to the caller's context. It holds only the bearer
token from the host's private discovery record or its configuration, and
closes when the context exits. Discovered hosts whose catalog cannot be read
are skipped as in `DiscoveryLocator`. Configured hosts that refuse are
recorded in `Probe.refused`.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Mapping, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

from marimo_studio._protocol import protocol
from marimo_studio._upstream.configured import ConfiguredHost, probe_configured
from marimo_studio._upstream.discovery import DiscoveryLocator, Probe, select
from marimo_studio._upstream.port import (
    AmbiguousTarget,
    MissingTarget,
    Target,
    TargetError,
    UnexpectedTarget,
    UpstreamHost,
    refusal,
)

__all__ = [
    "AmbiguousTarget",
    "MissingTarget",
    "Target",
    "TargetError",
    "UnexpectedTarget",
    "attach",
    "probe",
    "select",
    "targets",
]


async def probe(
    environment: Mapping[str, str] | None = None,
    hosts: Sequence[ConfiguredHost] = (),
) -> Probe:
    """One probe that owns the connections to every discovered and
    configured host whose catalog it read."""
    discovered = await DiscoveryLocator(environment=environment).probe()
    try:
        configured = await probe_configured(hosts)
    except BaseException:
        await discovered.aclose()
        raise
    return Probe(
        discovered.catalogs + configured.catalogs,
        configured.refused,
        configured.causes,
    )


async def targets(
    environment: Mapping[str, str] | None = None,
    hosts: Sequence[ConfiguredHost] = (),
) -> Sequence[Target]:
    """Every notebook the trusted discovered hosts and `hosts` currently
    serve.

    The result carries host ids and host-catalog notebook ids, never host
    URLs or bearer tokens. Hosts are read concurrently, and a host that
    fails or times out is omitted. A notebook whose host cannot be read
    cannot be attached and is therefore not listed.
    """
    found = await probe(environment, hosts)
    await found.aclose()
    return found.targets


@asynccontextmanager
async def attach(
    *,
    notebook: Path | None,
    host_id: str | None = None,
    notebook_id: str | None = None,
    environment: Mapping[str, str] | None = None,
    hosts: Sequence[ConfiguredHost] = (),
) -> AsyncGenerator[tuple[UpstreamHost, protocol.NotebookId]]:
    """Attach to a discovered or configured host serving one notebook.

    Select by `notebook` path, or by explicit `host_id` (a discovery record
    id or a configured host's name) and `notebook_id` (the host catalog's
    opaque id). The selected host
    must confirm the notebook in its current catalog. Missing hosts or
    notebooks raise `MissingTarget`, mismatched ids raise `UnexpectedTarget`,
    and a path served by more than one target raises `AmbiguousTarget`.

    This never launches a host or starts a runtime. The yielded connection
    closes with the context.
    """
    found = await probe(environment, [host for host in hosts if host.id == host_id])
    try:
        if host_id in found.refused:
            raise MissingTarget(refusal(host_id, found.refused[host_id]))
        selected = select(
            found.targets,
            notebook=notebook,
            host_id=host_id,
            notebook_id=notebook_id,
        )
        catalog = found.owner_of(selected)
        await found.aclose(keep=catalog.host)
        yield catalog.host, protocol.NotebookId(selected.notebook_id)
    finally:
        await found.aclose()
