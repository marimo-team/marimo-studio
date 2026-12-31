"""`PublishedViews`: views served from fixed publications, as an export and
`marimo-studio serve` serve them."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path, PurePosixPath

import anyio

from marimo_studio._artifacts.records import ViewArtifact
from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._host.grant import (
    READER_OPERATIONS,
    Grant,
    parse_view_capabilities,
)
from marimo_studio._protocol import workspace
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio._workspace_api.feed import Feed
from marimo_studio._workspace_api.port import Published, Served
from marimo_studio._workspace_api.records import view_record


class PublishedViews:
    """The `Views` of a gateway that serves each view of `studio` that
    `leases` names from its lease alone. Nothing changes while it serves, so
    its feed stays quiet.

    Owner: the composition, which closes the leases after the gateway stops.
    """

    def __init__(
        self, studio: StudioWorkspace, leases: Mapping[str, ArtifactLease]
    ) -> None:
        self.studio = studio
        self._leases = dict(leases)
        self.feed = Feed()

    def served(self, name: str) -> Served | None:
        lease = self._leases.get(name)
        return None if lease is None else Published(lease.artifact)

    def tools(self, source: str | None) -> Path | None:
        found = self.studio.sources.get(source)
        return None if found is None else found.notebook

    async def lease(self, name: str) -> ArtifactLease | None:
        lease = self._leases.get(name)
        if lease is None:
            return None
        return await anyio.to_thread.run_sync(lease.share)

    def view(self, name: str) -> workspace.View | None:
        lease = self._leases.get(name)
        if lease is None:
            return None
        return view_record(self.studio, name, lease.artifact.artifact_revision)


def served_grant(served: Published, source: str | None = None) -> Grant:
    """The grant a page of `served` holds for `source`: its publication's,
    narrowed to the capability words its manifest on disk names after a
    failed build."""
    grant = grant_for(served.artifact, source)
    if served.named is None:
        return grant
    return grant.naming(parse_view_capabilities(served.named.get(source, ())))


def grant_for(artifact: ViewArtifact, source: str | None = None) -> Grant:
    """What the view may do with one notebook it reads. Its page docks the
    Lens of its own notebook alone."""
    grant = Grant.for_view(
        artifact.sources[source].capabilities,
        artifact.source_values(source),
        artifact.source_cells(source),
    )
    return grant if source is None else replace(grant, lens=False)


def recorded_grant(artifact: ViewArtifact, source: str | None = None) -> Grant:
    """What the recording of one notebook holds: what a reader of the page
    receives, since anyone who opens the page can read it."""
    return grant_for(artifact, source).within(READER_OPERATIONS)


def source_root(source: str | None) -> PurePosixPath:
    """Where a view keeps what belongs to `source`, below its own root."""
    return PurePosixPath() if source is None else PurePosixPath("sources", source)


def page_sources(
    artifact: ViewArtifact,
    reach: Callable[[str | None], Mapping[str, str]],
    grant: Callable[[str | None], Grant],
) -> dict[str | None, dict[str, object]]:
    """The notebooks the page of `artifact` reads. `reach` gives the `snapshot`
    or `browser` entry of one, or nothing when it runs behind the gateway, and
    `grant` what the page holds of one that is not recorded. The page shows the
    results of `cells`, or of every cell without it, and tracebacks with
    `code`."""
    sources: dict[str | None, dict[str, object]] = {}
    for name, declared in artifact.sources.items():
        sources[name] = dict(reach(name))
        if variables := declared.values.variables:
            sources[name]["values"] = dict(sorted(variables.items()))
        recorded = "snapshot" in sources[name]
        held = recorded_grant(artifact, name) if recorded else grant(name)
        if held.shown is not None:
            sources[name]["cells"] = sorted(held.shown)
        if held.shows_code:
            sources[name]["code"] = True
    return sources
