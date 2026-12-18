"""Reach hosts that configuration names by URL, and read their catalogs.

A configured host has no discovery record. Its id is the name the
configuration gives it, and the connection holds the bearer token the
configuration points to. marimo-export's `HostClient` decides which URLs it
reaches, so Studio adds no address rule of its own here.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import anyio
import msgspec

from marimo_studio._host.errors import HostError, Rejected, Unauthorized
from marimo_studio._upstream.discovery import (
    HostCatalog,
    Probe,
    catalog_targets,
    close_all,
)
from marimo_studio._upstream.marimo import CALL_TIMEOUT, MarimoHost
from marimo_studio._upstream.port import HostStatus


@dataclass(frozen=True)
class ConfiguredHost:
    """A host named `id` at the API URL `url`. `token` stays out of `repr`."""

    id: str
    url: str
    token: str = field(repr=False)

    def connect(self) -> MarimoHost:
        """A new connection. Raises `ValueError` when the host client
        refuses the URL or the token."""
        return MarimoHost.connect(self.url, self.token)


def status_of(error: HostError) -> HostStatus:
    """How a host refused Studio: its token, its permission, or otherwise."""
    if isinstance(error, Unauthorized):
        return "unauthorized"
    if isinstance(error, Rejected) and error.problem.status == 403:
        return "forbidden"
    return "unavailable"


async def probe_configured(
    hosts: Sequence[ConfiguredHost], timeout: float = CALL_TIMEOUT
) -> Probe:
    """Read every configured host's catalog at once.

    A host that answers becomes a catalog. A host that refuses or fails is
    recorded in `Probe.refused` with its reason and its connection closed.
    """
    slots: list[HostCatalog | None] = [None] * len(hosts)
    refused: dict[str, HostStatus] = {}
    causes: dict[str, str] = {}

    async def read(index: int, configured: ConfiguredHost) -> None:
        host = configured.connect()
        try:
            with anyio.fail_after(timeout):
                snapshot = await host.catalog()
            slots[index] = HostCatalog(
                configured.id,
                None,
                configured.url.rstrip("/"),
                host,
                catalog_targets(configured.id, snapshot),
            )
        except HostError as error:
            await close_all((host,))
            refused[configured.id] = status_of(error)
            causes[configured.id] = f"{configured.url} answered: {error}"
        except msgspec.DecodeError:
            await close_all((host,))
            refused[configured.id] = "unavailable"
            causes[configured.id] = (
                f"{configured.url} answered with something other than a host "
                "protocol catalog"
            )
        except TimeoutError:
            await close_all((host,))
            refused[configured.id] = "unavailable"
            causes[configured.id] = (
                f"{configured.url} did not answer within {timeout:g} seconds"
            )
        except BaseException:
            await close_all((host,))
            raise

    try:
        async with anyio.create_task_group() as probes:
            for index, configured in enumerate(hosts):
                probes.start_soon(read, index, configured)
    except BaseException:
        await close_all(catalog.host for catalog in slots if catalog is not None)
        raise
    return Probe(
        tuple(catalog for catalog in slots if catalog is not None), refused, causes
    )
