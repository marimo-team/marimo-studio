"""`PublishedViews`: views served from fixed publications, as an export and
`marimo-studio serve` serve them."""

from __future__ import annotations

from collections.abc import Mapping

import anyio

from marimo_studio._artifacts.records import ViewArtifact
from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._host.grant import Grant, parse_view_capabilities
from marimo_studio._protocol import workspace
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio._workspace.site import Site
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
        self, studio: StudioWorkspace | Site, leases: Mapping[str, ArtifactLease]
    ) -> None:
        self._studio = studio
        self._leases = dict(leases)
        self.feed = Feed()

    @property
    def site(self) -> Site | None:
        return self._studio if isinstance(self._studio, Site) else None

    def served(self, name: str) -> Served | None:
        lease = self._leases.get(name)
        return None if lease is None else Published(lease.artifact)

    async def lease(self, name: str) -> ArtifactLease | None:
        lease = self._leases.get(name)
        if lease is None:
            return None
        return await anyio.to_thread.run_sync(lease.share)

    def view(self, name: str) -> workspace.View | None:
        lease = self._leases.get(name)
        if lease is None:
            return None
        return view_record(self._studio, name, lease.artifact.artifact_revision)


def served_grant(served: Published, source: str | None = None) -> Grant:
    """The grant a page of `served` holds for `source`: its publication's,
    narrowed to the capability words its manifest on disk names after a
    failed build."""
    grant = grant_for(served.artifact, source)
    if served.named is None:
        return grant
    return grant.naming(parse_view_capabilities(served.named.get(source, ())))


def grant_for(artifact: ViewArtifact, source: str | None = None) -> Grant:
    """Return the capabilities, values, and shown cells for the selected
    notebook source."""
    if source is None:
        return Grant.for_view(artifact.capabilities, artifact.values, artifact.cells)
    try:
        declaration = artifact.sources[source]
    except KeyError:
        raise KeyError(
            f"Artifact {artifact.artifact_revision} has no source {source!r}"
        ) from None
    return Grant.for_view(
        declaration.capabilities,
        artifact.source_values(source),
        artifact.source_cells(source),
    )
