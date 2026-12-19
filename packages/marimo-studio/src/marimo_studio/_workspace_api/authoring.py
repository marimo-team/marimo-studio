"""`Authoring`: the workspace API's operations, over Studio's authoring
services and the development loop.

Reads answer from the loop's records. Mutations bind to the state the client
read: each takes the etag or revision the client sent as `If-Match`, checks
it against the files on disk, and passes it on to the authoring service,
which checks it again under its locks before it commits. A stale one raises
an error carrying the record as it now is. After a mutation commits, the loop
refreshes, so the stream reports the change before the response returns.
"""

from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import TypeVar

import anyio
from msgspec import UnsetType

from marimo_studio._processes.cancellation import run_provider_operation
from marimo_studio._protocol import workspace
from marimo_studio._providers.host.identity import DEFAULT_STARTER_ID
from marimo_studio._views.catalog import starter_preview, starters
from marimo_studio._views.create import create_view
from marimo_studio._views.default_view import set_default_view
from marimo_studio._views.provider_diagnostics import diagnose_providers
from marimo_studio._views.records import ViewChoices
from marimo_studio._views.remove import delete_view
from marimo_studio._views.rename import rename_view
from marimo_studio._views.sources import (
    read_document,
    read_site_document,
    source_path,
    write_document,
    write_site_document,
)
from marimo_studio._workspace.config import load_studio, load_studio_definition
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio._workspace.view_owners import PresentViewOwner
from marimo_studio._workspace_api.development import Development
from marimo_studio._workspace_api.errors import (
    ReadOnlyDocument,
    StaleDocument,
    StaleView,
    StaleWorkspace,
)
from marimo_studio._workspace_api.feed import Feed, Record
from marimo_studio._workspace_api.port import Preview
from marimo_studio._workspace_api.records import (
    content_record,
    document_id,
    provider_record,
    starter_record,
    view_record,
    workspace_of,
)
from marimo_studio.errors import (
    MarimoStudioError,
    SourceConflictError,
    SourceNotFoundError,
    SourceValidationError,
    ViewGenerationConflictError,
    ViewNotFoundError,
    ViewProjectMissingError,
    WorkspaceGenerationConflictError,
)

T = TypeVar("T")


def _given(value: T | UnsetType) -> T | None:
    """A request member's value, or None when the client left it out."""
    return None if isinstance(value, UnsetType) else value


class Authoring:
    """The operations of the workspace API for the notebook `development`
    serves.

    Owner: the composition, beside the development loop it uses. Safe for
    concurrent calls: the authoring services serialize their commits with
    the workspace's locks.
    """

    def __init__(self, development: Development) -> None:
        self._development = development
        self._notebook: Path = development.notebook

    @property
    def feed(self) -> Feed:
        return self._development.feed

    def snapshot(self) -> list[Record]:
        return self._development.snapshot()

    def read_workspace(self) -> workspace.Workspace:
        return self._development.workspace_record()

    def views(self) -> tuple[workspace.View, ...]:
        return self._development.views()

    def builds(self) -> tuple[workspace.Build, ...]:
        return self._development.builds()

    def view(self, name: str) -> workspace.View:
        found = self._development.view(name)
        if found is None:
            raise ViewNotFoundError(name)
        return found

    async def providers(self) -> workspace.ProviderList:
        report = await run_provider_operation(
            partial(diagnose_providers, notebook=self._notebook)
        )
        records = (provider_record(provider) for provider in report.providers)
        return workspace.ProviderList(
            providers=tuple(record for record in records if record is not None)
        )

    async def starters(self) -> workspace.StarterList:
        installed = await run_provider_operation(partial(starters, self._notebook))
        return workspace.StarterList(
            starters=tuple(starter_record(starter) for starter in installed),
            default_starter=workspace.StarterId(DEFAULT_STARTER_ID),
        )

    async def starter_preview(self, identity: str) -> Preview:
        preview = await anyio.to_thread.run_sync(starter_preview, identity)
        if preview is None:
            raise SourceNotFoundError(f"Starter {identity!r} has no preview image.")
        return Preview(preview.content, preview.media_type, preview.digest)

    def documents(self, name: str) -> workspace.DocumentList:
        found = self._development.documents(name)
        if found is None:
            raise ViewNotFoundError(name)
        documents, diagnostics = found
        return workspace.DocumentList(documents=documents, diagnostics=diagnostics)

    async def read_document(self, name: str, path: str) -> workspace.DocumentContent:
        relative = source_path(path)
        root = self._development.root(name)
        if root is not None and not await anyio.to_thread.run_sync(root.exists):
            raise ViewProjectMissingError(name, root)
        site = self._development.site
        operation = (
            partial(read_site_document, site, name, relative)
            if site is not None
            else partial(read_document, self._notebook, name, relative)
        )
        document = await run_provider_operation(operation)
        return content_record(name, document, self._development.label(name, relative))

    async def write_document(
        self, name: str, path: str, content: str, revision: str
    ) -> workspace.Document:
        try:
            current = await self.read_document(name, path)
        except SourceConflictError as error:
            raise StaleDocument(str(error), None) from None
        except SourceNotFoundError:
            raise StaleDocument(f"{path} is no longer on disk.", None) from None
        if current.access != "edit":
            raise ReadOnlyDocument(f"{path} in view {name!r} is read-only.")
        if current.revision != revision:
            raise StaleDocument(f"{path} changed on disk.", current)
        try:
            site = self._development.site
            write = (
                partial(write_site_document, site)
                if site is not None
                else partial(write_document, self._notebook)
            )
            written = await run_provider_operation(
                partial(write, name, path, content, expected_revision=revision)
            )
        except SourceConflictError as error:
            current = await self._current_document(name, path)
            raise StaleDocument(str(error), current) from None
        await self._development.refresh()
        return workspace.Document(
            id=document_id(name, written.path),
            view=workspace.ViewName(name),
            path=workspace.DocumentPath(written.path.as_posix()),
            language=written.language,
            access=written.access,
            label=current.label,
            revision=workspace.Etag(written.revision),
        )

    def _require_notebook(self) -> None:
        if self._development.site is not None:
            raise SourceValidationError("Manage site pages in studio.toml.")

    async def create_view(
        self, request: workspace.CreateViewRequest, etag: str
    ) -> workspace.View:
        self._require_notebook()
        try:
            operation = partial(
                create_view,
                self._notebook,
                request.name,
                starter=request.starter,
                choices=ViewChoices(
                    title=_given(request.title), settings=_given(request.settings) or {}
                ),
                make_default=_given(request.default) or False,
                expected_catalog_generation=etag,
            )
            await run_provider_operation(operation)
        except WorkspaceGenerationConflictError as error:
            raise StaleWorkspace(str(error), await self._current_workspace()) from None
        await self._development.reload()
        return self.view(request.name)

    async def update_view(
        self, name: str, request: workspace.UpdateViewRequest, etag: str
    ) -> workspace.View:
        self._require_notebook()
        owner = await self._owner(name, etag)
        target = name
        new_name = _given(request.name)
        try:
            if new_name is not None and new_name != name:
                async with self._development.retiring(name):
                    studio = await run_provider_operation(
                        lambda: rename_view(
                            load_studio(self._notebook), name, new_name, owner=owner
                        )
                    )
                target = new_name
                owner = PresentViewOwner(
                    studio.catalog_generation, studio.view_generations[new_name]
                )
            if _given(request.default):
                await run_provider_operation(
                    lambda: set_default_view(
                        load_studio_definition(self._notebook), target, owner=owner
                    )
                )
        except (ViewGenerationConflictError, WorkspaceGenerationConflictError) as error:
            raise StaleView(str(error), await self._current_view(target)) from None
        await self._development.reload()
        return self.view(target)

    async def delete_view(self, name: str, etag: str) -> None:
        self._require_notebook()
        owner = await self._owner(name, etag)
        try:
            async with self._development.retiring(name):
                await run_provider_operation(
                    lambda: delete_view(load_studio(self._notebook), name, owner=owner)
                )
        except (ViewGenerationConflictError, WorkspaceGenerationConflictError) as error:
            raise StaleView(str(error), await self._current_view(name)) from None

    async def _owner(self, name: str, etag: str) -> PresentViewOwner:
        studio = await anyio.to_thread.run_sync(load_studio, self._notebook)
        generation = studio.view_generations.get(name)
        if generation is None:
            raise ViewNotFoundError(name)
        if generation != etag:
            raise StaleView(
                f"View {name!r} changed since it was read.",
                self._fresh_view(studio, name),
            )
        return PresentViewOwner(studio.catalog_generation, generation)

    def _fresh_view(self, studio: StudioWorkspace, name: str) -> workspace.View | None:
        if name not in studio.views:
            return None
        served = self._development.view(name)
        return view_record(studio, name, None if served is None else served.revision)

    async def _current_view(self, name: str) -> workspace.View | None:
        try:
            studio = await anyio.to_thread.run_sync(load_studio, self._notebook)
        except MarimoStudioError:
            return None
        return self._fresh_view(studio, name)

    async def _current_workspace(self) -> workspace.Workspace:
        try:
            studio: StudioWorkspace | None = await anyio.to_thread.run_sync(
                load_studio, self._notebook
            )
        except MarimoStudioError:
            studio = None
        return await anyio.to_thread.run_sync(
            workspace_of, self._notebook, studio, self._development.editor
        )

    async def _current_document(
        self, name: str, path: str
    ) -> workspace.DocumentContent | None:
        try:
            return await self.read_document(name, path)
        except (SourceConflictError, SourceNotFoundError, ViewNotFoundError):
            return None
