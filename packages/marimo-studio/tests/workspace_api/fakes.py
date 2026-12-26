"""Fixed views and workspace for gateway tests.

`StaticViews` serves publications a test built itself, and `StaticWorkspace`
answers the workspace API's reads from them. Neither changes: a mutation is
a `ConfigurationError`, which the workspace API answers as a conflict.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import anyio

from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._protocol import workspace
from marimo_studio._workspace_api.feed import Feed, Record
from marimo_studio._workspace_api.port import Preview, Published, Served, Unpublished
from marimo_studio._workspace_api.records import page_url
from marimo_studio.errors import ConfigurationError, ViewNotFoundError

_ETAG = workspace.Etag("static")


class StaticViews:
    """Views that serve `views` by name: a lease of a publication, which the
    test owns and closes, or why a view has none."""

    def __init__(
        self,
        views: Mapping[str, ArtifactLease | Unpublished],
        notebook: Path = Path("notebook.py"),
    ) -> None:
        self._views = dict(views)
        self._notebook = notebook
        self.feed = Feed()

    def served(self, name: str) -> Served | None:
        view = self._views.get(name)
        if isinstance(view, ArtifactLease):
            return Published(view.artifact)
        return view

    def publish(self, name: str, lease: ArtifactLease) -> None:
        self._views[name] = lease
        record = self.view(name)
        assert record is not None
        self.feed.publish([record])

    def tools(self, source: str | None) -> Path:
        del source
        return self._notebook

    async def lease(self, name: str) -> ArtifactLease | None:
        view = self._views.get(name)
        if not isinstance(view, ArtifactLease):
            return None
        return await anyio.to_thread.run_sync(view.share)

    def view(self, name: str) -> workspace.View | None:
        view = self._views.get(name)
        if view is None:
            return None
        return workspace.View(
            name=workspace.ViewName(name),
            etag=_ETAG,
            provider=workspace.ProviderKey("marimo-studio/vanilla"),
            default=False,
            url=page_url(name),
            revision=(
                workspace.ViewRevision(view.artifact.artifact_revision)
                if isinstance(view, ArtifactLease)
                else None
            ),
        )

    def views(self) -> tuple[workspace.View, ...]:
        return tuple(
            record for name in self._views if (record := self.view(name)) is not None
        )


class StaticWorkspace:
    """The workspace API's reads over `views`. Every mutation is refused."""

    def __init__(self, views: StaticViews, notebook: str = "notebook.py") -> None:
        self._views = views
        self._notebook = notebook

    @property
    def feed(self) -> Feed:
        return self._views.feed

    def snapshot(self) -> list[Record]:
        return [self.read_workspace(), *self._views.views()]

    def read_workspace(self) -> workspace.Workspace:
        return workspace.Workspace(
            notebook=self._notebook,
            editor=None,
            etag=_ETAG,
            default_view=None,
            view_root="views",
        )

    def views(self) -> tuple[workspace.View, ...]:
        return self._views.views()

    def view(self, name: str) -> workspace.View:
        record = self._views.view(name)
        if record is None:
            raise ViewNotFoundError(name)
        return record

    def builds(self) -> tuple[workspace.Build, ...]:
        return ()

    def documents(self, name: str) -> workspace.DocumentList:
        self.view(name)
        return workspace.DocumentList(documents=(), diagnostics=())

    async def providers(self) -> workspace.ProviderList:
        return workspace.ProviderList(providers=())

    async def starters(self) -> workspace.StarterList:
        return workspace.StarterList(
            starters=(),
            default_starter=workspace.StarterId("marimo-studio/vanilla:default"),
        )

    async def starter_preview(self, identity: str) -> Preview:
        raise ViewNotFoundError(identity)

    async def read_document(self, name: str, path: str) -> workspace.DocumentContent:
        raise ViewNotFoundError(name)

    async def write_document(
        self, name: str, path: str, content: str, revision: str
    ) -> workspace.Document:
        raise ConfigurationError("Static views do not change")

    async def create_view(
        self, request: workspace.CreateViewRequest, etag: str
    ) -> workspace.View:
        raise ConfigurationError("Static views do not change")

    async def update_view(
        self, name: str, request: workspace.UpdateViewRequest, etag: str
    ) -> workspace.View:
        raise ConfigurationError("Static views do not change")

    async def delete_view(self, name: str, etag: str) -> None:
        raise ConfigurationError("Static views do not change")
