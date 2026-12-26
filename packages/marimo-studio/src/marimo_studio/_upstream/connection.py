"""Start a marimo host through marimo-export."""

from __future__ import annotations

import os
from collections.abc import AsyncGenerator, Collection
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

from marimo_export.host import LaunchCommand, MarimoLauncher, open_host

from marimo_studio._host.adapter import StudioAdapter
from marimo_studio._host.keys import new_key
from marimo_studio._protocol import protocol
from marimo_studio._upstream.marimo import READ_DEADLINE, MarimoHost
from marimo_studio._upstream.port import Launch, PrivateCopy, UpstreamHost

STARTED_BY_STUDIO = "MARIMO_STUDIO_UPSTREAM"
"""Set in the environment of every marimo host Studio starts. Studio's
extension of marimo's server stays out of such a host, so its editor never
carries a Studio dock of its own."""


class _Launcher(MarimoLauncher):
    """Start `marimo edit`, with the notebook's own arguments after `--`."""

    def __init__(self, launch: Launch) -> None:
        super().__init__(launch.command, arguments=launch.options)
        self._notebook = tuple(launch.arguments)

    def command(self, served: Path, *, port: int, secret: str) -> LaunchCommand:
        command = super().command(served, port=port, secret=secret)
        if not self._notebook:
            return command
        return replace(command, argv=(*command.argv, "--", *self._notebook))


@asynccontextmanager
async def start_upstream(
    notebook: Path,
    launch: Launch,
    *,
    private: PrivateCopy | None = None,
    exclude: Collection[str] = (),
) -> AsyncGenerator[tuple[UpstreamHost, tuple[protocol.NotebookId, ...]]]:
    """Yield the managed host and the notebook IDs in its ready catalog.

    The host serves `notebook`, a file or a folder, in place, or on the
    `private` copy of its folder, which omits the paths `exclude` matches.
    """
    environment = {
        **(os.environ if launch.environment is None else launch.environment),
        STARTED_BY_STUDIO: "1",
    }
    async with open_host(
        notebook,
        launcher=_Launcher(launch),
        adapters=(StudioAdapter(),),
        environment=environment,
        key_factory=new_key,
        copy=private is not None,
        copy_limit=None if private is None else private.limit,
        exclude=exclude if private is not None else (),
        share_cache=private is None or private.share_cache,
        startup_timeout=60.0,
        timeout=READ_DEADLINE,
        required_operations=(),
    ) as (client, ids):
        yield MarimoHost(client), tuple(map(protocol.NotebookId, ids))
