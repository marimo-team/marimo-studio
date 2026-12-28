"""What the gateway serves from the workspace: its views' pages and its API.

`Views` is what the view surface reads to serve each view's page, and
`Workspace` is what the workspace API calls. `Development` and `Authoring`
implement them for a notebook on disk.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, TypeAlias

from marimo_studio._artifacts.records import ViewArtifact
from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._filesystem.budgets import BUILD_INPUT_BUDGET
from marimo_studio._protocol import workspace
from marimo_studio._workspace_api.feed import Feed, Record

SOURCE_LIMIT = BUILD_INPUT_BUDGET.max_file_bytes
"""The largest source document, in bytes, that Studio reads or writes."""


@dataclass(frozen=True)
class Published:
    """A view whose page serves `artifact`.

    `named`, after the view's latest build failed, holds the capability words
    its `view.toml` on disk names for each notebook source, keyed None for
    the default notebook. A page then reaches only what both its publication
    and `named` grant, and a source `named` lacks names none. None when the
    latest build published `artifact`, or nothing on disk can change it.
    """

    artifact: ViewArtifact
    named: Mapping[str | None, tuple[str, ...]] | None = None


@dataclass(frozen=True)
class Unpublished:
    """A view without a publication, because its builds failed."""

    code: str
    message: str
    hint: str


Served: TypeAlias = Published | Unpublished


@dataclass(frozen=True)
class Preview:
    """A starter's preview image."""

    content: bytes = field(repr=False)
    media_type: str
    digest: str


class Views(Protocol):
    """The views whose pages the gateway serves.

    Owner: the composition, which keeps them open while the gateway serves.
    Reads are pure lookups of the current state. `feed` carries each change
    to a view's record.
    """

    @property
    def feed(self) -> Feed: ...

    def tools(self, source: str | None) -> Path | None:
        """The notebook whose environment supplies the tools that renders of
        `source` run, or None for a source without a file here."""
        ...

    def served(self, name: str) -> Served | None:
        """What view `name`'s page serves, or None for no such view."""
        ...

    async def lease(self, name: str) -> ArtifactLease | None:
        """A lease of the publication view `name` serves, which the caller
        closes after one response. None when it has none."""
        ...

    def view(self, name: str) -> workspace.View | None:
        """View `name`'s record, or None for no such view."""
        ...


class Workspace(Protocol):
    """The operations of the workspace API.

    Owner: the composition, beside the views. Safe for concurrent calls.
    Raises Studio's errors: `StaleDocument`, `StaleView`, and
    `StaleWorkspace` for a stale precondition, `ReadOnlyDocument`, and the
    errors of Studio's authoring services. Cancelling a mutation leaves its
    commit to finish or roll back in the authoring service.
    """

    @property
    def feed(self) -> Feed: ...

    def snapshot(self) -> list[Record]:
        """Every record the workspace stream's snapshot carries."""
        ...

    def read_workspace(self) -> workspace.Workspace: ...

    def views(self) -> tuple[workspace.View, ...]: ...

    def view(self, name: str) -> workspace.View: ...

    def builds(self) -> tuple[workspace.Build, ...]: ...

    def documents(self, name: str) -> workspace.DocumentList: ...

    async def providers(self) -> workspace.ProviderList: ...

    async def starters(self) -> workspace.StarterList: ...

    async def starter_preview(self, identity: str) -> Preview: ...

    async def read_document(
        self, name: str, path: str
    ) -> workspace.DocumentContent: ...

    async def write_document(
        self, name: str, path: str, content: str, revision: str
    ) -> workspace.Document: ...

    async def create_view(
        self, request: workspace.CreateViewRequest, etag: str
    ) -> workspace.View: ...

    async def update_view(
        self, name: str, request: workspace.UpdateViewRequest, etag: str
    ) -> workspace.View: ...

    async def delete_view(self, name: str, etag: str) -> None: ...
