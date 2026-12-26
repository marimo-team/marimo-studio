"""Create, edit, build, and export the views of a notebook or a studio.toml."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path, PurePosixPath
from typing import TypeAlias, TypeVar

from marimo_studio._delivery.export import ExportResult
from marimo_studio._delivery.progress import StaticExportProgress
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._notebook.inspection import inspect_notebook_result
from marimo_studio._notebook.ports import RUNTIME_TIMEOUT
from marimo_studio._notebook.records import (
    CellSelector,
    InspectionContext,
    InspectionResult,
)
from marimo_studio._notebook.runtime_inspection import inspect_runtime
from marimo_studio._processes.cancellation import run_provider_operation
from marimo_studio._upstream.port import Launch
from marimo_studio._views.build import build_view
from marimo_studio._views.catalog import starters
from marimo_studio._views.create import create_view
from marimo_studio._views.creation_plan import new_view_tools
from marimo_studio._views.default_view import set_default_view
from marimo_studio._views.inspect import inspect_notebook_view
from marimo_studio._views.overview import overview
from marimo_studio._views.provider_diagnostics import ProviderReport, diagnose_providers
from marimo_studio._views.publication_hold import (
    DEFAULT_PUBLICATION_HOLD_SECONDS,
    PublicationHold,
    hold_view_publication,
    release_view_publication,
)
from marimo_studio._views.records import (
    Starter,
    StudioOverview,
    ViewBuild,
    ViewCatalog,
    ViewChoices,
    ViewDocument,
    ViewInspection,
)
from marimo_studio._views.remove import delete_view
from marimo_studio._views.rename import rename_view
from marimo_studio._views.sources import read_document, write_document
from marimo_studio._views.validation.records import ValidationLevel, ValidationReport
from marimo_studio._views.validation.workspace import validate_workspace
from marimo_studio._workspace.config import (
    discover_studio_definition,
    load_studio,
    load_studio_definition,
    workspace_path,
)
from marimo_studio._workspace.generation import (
    provider_free_catalog_generation,
    unconfigured_catalog_generation,
    view_name_generation,
)
from marimo_studio._workspace.locations import STUDIO_NAME
from marimo_studio._workspace.models import (
    StudioDefinition,
    StudioWorkspace,
    WorkspaceInitializationError,
)
from marimo_studio._workspace.view_owners import (
    ObservedViewOwner,
    PresentViewOwner,
    observed_view_owner,
    workspace_view_owner,
)
from marimo_studio.errors import (
    ConfigurationError,
    ViewNotFoundError,
    WorkspaceGenerationConflictError,
)
from marimo_studio.view_providers import BuildProfile

__all__ = [
    "CellSelector",
    "ExportResult",
    "InspectionContext",
    "InspectionResult",
    "ProviderReport",
    "PublicationHold",
    "Starter",
    "StaticExportProgress",
    "StudioOverview",
    "ValidationLevel",
    "ValidationReport",
    "View",
    "ViewBuild",
    "ViewCatalog",
    "ViewDocument",
    "ViewInspection",
    "Workspace",
    "doctor",
    "open_workspace",
]


Attach: TypeAlias = str | Mapping[str | None, str] | None
"""The running notebook to read, by the ID `marimo pair list` prints, or one for
each notebook the workspace names, by its name."""

_Workspace = TypeVar("_Workspace", bound="Workspace")
_View = TypeVar("_View", bound="View")


def _definition_catalog_generation(definition: StudioDefinition) -> str:
    try:
        return provider_free_catalog_generation(definition)
    except (ConfigurationError, OSError):
        return definition.config_generation


def _require_saved(notebook: Path) -> None:
    from marimo_studio._composition import require_saved

    require_saved(notebook)


@dataclass(frozen=True, init=False)
class Workspace:
    """A Studio workspace opened for authoring.

    `path` is the file that names it: a notebook, or a `studio.toml`.
    """

    path: Path
    notebook: Path | None
    """The default notebook, or None in a workspace without one."""
    _catalog_generation: str | None

    def __init__(self, *_args: object, **_kwargs: object) -> None:
        raise TypeError("Use marimo_studio.authoring.open_workspace()")

    @classmethod
    def _create(cls: type[_Workspace], path: Path) -> _Workspace:
        workspace = object.__new__(cls)
        definition = discover_studio_definition(path)
        path = path if definition is None else definition.path
        object.__setattr__(workspace, "path", path)
        notebook = path if definition is None else definition.notebook
        object.__setattr__(workspace, "notebook", notebook)
        if definition is None:
            studio = None
        else:
            try:
                studio = load_studio(path)
            except (ConfigurationError, WorkspaceInitializationError):
                studio = None
        object.__setattr__(
            workspace,
            "_catalog_generation",
            (
                studio.catalog_generation
                if studio is not None
                else (
                    _definition_catalog_generation(definition)
                    if definition is not None
                    else None
                )
            ),
        )
        return workspace

    def _capture_workspace(self, studio: StudioWorkspace) -> None:
        object.__setattr__(self, "_catalog_generation", studio.catalog_generation)

    def _current_workspace(self) -> StudioWorkspace:
        studio = load_studio(self.path)
        if (
            self._catalog_generation is not None
            and studio.catalog_generation != self._catalog_generation
        ):
            raise WorkspaceGenerationConflictError()
        if self._catalog_generation is None:
            self._capture_workspace(studio)
        return studio

    def _fallback_view_generation(self, name: str) -> str | None:
        definition = discover_studio_definition(self.path)
        if definition is None:
            return None
        try:
            return view_name_generation(definition.view_root, name)
        except (ConfigurationError, OSError):
            return None

    async def status(self) -> StudioOverview:
        """Return the configuration and view state of this workspace."""
        return await run_provider_operation(partial(overview, self.path))

    async def inspect_notebook(
        self,
        *,
        runtime: bool = False,
        include_code: bool = False,
        selectors: tuple[CellSelector, ...] = (),
        may_display_output: bool = False,
        context: InspectionContext = "selected",
        limit: int | None = None,
        runtime_timeout: float = RUNTIME_TIMEOUT,
        attach: Attach = None,
        marimo: Sequence[str] = ("marimo",),
        arguments: Sequence[str] = (),
    ) -> InspectionResult:
        """Return selected saved cells, and with `runtime` each one's latest
        execution on a marimo host. A running host that serves the notebook
        answers with the results it has. Without results there, the cells run
        on a private copy of the notebook's folder. `attach` selects the running
        notebook by its ID. `marimo` starts a host when one is
        needed, with `arguments` added to its `marimo edit`. Raises
        `ConfigurationError` for a workspace without a default notebook."""
        notebook = self.notebook
        if notebook is None:
            raise ConfigurationError(
                f"{self.path} has no default notebook. Open one of its notebooks to "
                "inspect it."
            )
        if runtime:
            from marimo_studio._composition import create_notebook_runner

            return await inspect_runtime(
                notebook,
                include_code=include_code,
                selectors=selectors,
                may_display_output=may_display_output,
                context=context,
                limit=limit,
                runtime_timeout=runtime_timeout,
                run_notebook=create_notebook_runner(
                    Launch(marimo, arguments), self.path, attach=_references(attach)
                ),
            )
        return await asyncio.to_thread(
            inspect_notebook_result,
            notebook,
            include_code=include_code,
            selectors=selectors,
            may_display_output=may_display_output,
            context=context,
            limit=limit,
        )

    async def starters(self) -> tuple[Starter, ...]:
        """Return installed view starters and their availability."""
        return await run_provider_operation(
            partial(starters, new_view_tools(self.path))
        )

    async def create_view(
        self,
        name: str,
        *,
        starter: str | Starter | None = None,
        title: str | None = None,
        settings: Mapping[str, str | bool] | None = None,
        make_default: bool = False,
    ) -> View:
        """Create one named view and return its handle.

        ``title`` replaces the title derived from ``name``. ``settings`` sets
        values for the starter's declared settings, and ``make_default`` opens
        the workspace on the view.
        """
        operation = partial(
            create_view,
            self.path,
            name,
            starter=starter,
            choices=ViewChoices(title=title, settings=dict(settings or {})),
            make_default=make_default,
            expected_catalog_generation=self._catalog_generation,
            require_saved=_require_saved,
        )
        result = await run_provider_operation(operation)
        assert result.workspace is not None
        self._capture_workspace(result.workspace)
        return View._create(
            self,
            result.name,
            owner=workspace_view_owner(result.workspace, result.name),
        )

    def view(self, name: str) -> View:
        """Return a handle for one named view."""
        if not isinstance(name, str) or not name:
            raise ValueError("view name must be a non-empty string")
        try:
            studio = self._current_workspace()
        except ConfigurationError:
            return View._create(
                self,
                name,
                owner=observed_view_owner(
                    self._catalog_generation
                    if self._catalog_generation is not None
                    else unconfigured_catalog_generation(self.path),
                    self._fallback_view_generation(name),
                ),
            )
        return View._create(
            self,
            name,
            owner=workspace_view_owner(studio, name),
        )

    async def export(
        self,
        output: Path,
        *,
        force: bool = False,
        attach: Attach = None,
        marimo: Sequence[str] = ("marimo",),
        arguments: Sequence[str] = (),
        progress: Callable[[StaticExportProgress], None] | None = None,
    ) -> ExportResult:
        """Export every view as one folder of static files in `output`, each
        below its name. See `View.export`."""
        return await self._export(
            output,
            view=None,
            force=force,
            attach=attach,
            launch=Launch(marimo, arguments),
            progress=progress,
        )

    async def _export(
        self,
        output: Path,
        *,
        view: str | None,
        owner: PresentViewOwner | None = None,
        force: bool,
        attach: Attach,
        launch: Launch,
        progress: Callable[[StaticExportProgress], None] | None,
    ) -> ExportResult:
        from marimo_studio._composition import export_views

        return await export_views(
            self.path,
            output,
            launch,
            view=view,
            owner=owner,
            force=force,
            attach=_references(attach),
            progress=progress,
        )

    async def validate(
        self,
        *,
        level: ValidationLevel = "static",
        view: str | None = None,
        runtime_timeout: float = RUNTIME_TIMEOUT,
        attach: Attach = None,
        marimo: Sequence[str] = ("marimo",),
        arguments: Sequence[str] = (),
    ) -> ValidationReport:
        """Validate the saved notebooks, view projects, and projections, and at
        the runtime level the projections against each notebook's results, as
        `inspect_notebook` reads them with `runtime`."""
        runner = None
        if level == "runtime":
            from marimo_studio._composition import create_notebook_runner

            runner = create_notebook_runner(
                Launch(marimo, arguments), self.path, attach=_references(attach)
            )
        return await validate_workspace(
            self.path,
            level=level,
            view=view,
            runtime_timeout=runtime_timeout,
            run_notebook=runner,
        )


def _references(attach: Attach) -> dict[str | None, NotebookRef]:
    if attach is None:
        return {}
    named = {None: attach} if isinstance(attach, str) else attach
    return {name: NotebookRef.parse(text) for name, text in named.items()}


def open_workspace(target: str | Path) -> Workspace:
    """Open a notebook, or the workspace a `studio.toml` configures, for
    authoring."""
    path = Path(target).expanduser().resolve()
    return Workspace._create(
        workspace_path(path / STUDIO_NAME if path.is_dir() else path)
    )


@dataclass(frozen=True, init=False)
class View:
    """One named view of a workspace."""

    workspace: Workspace
    name: str
    _owner: ObservedViewOwner

    def __init__(self, *_args: object, **_kwargs: object) -> None:
        raise TypeError("Create views through a Studio authoring workspace")

    @classmethod
    def _create(
        cls: type[_View],
        workspace: Workspace,
        name: str,
        *,
        owner: ObservedViewOwner,
    ) -> _View:
        view = object.__new__(cls)
        object.__setattr__(view, "workspace", workspace)
        object.__setattr__(view, "name", name)
        object.__setattr__(view, "_owner", owner)
        return view

    @property
    def catalog_generation(self) -> str:
        """Return the catalog generation captured by this handle."""
        return self._owner.catalog_generation

    @property
    def generation(self) -> str | None:
        """Return the captured generation when the view was present."""
        return self._owner.view_generation

    async def inspect(self) -> ViewInspection:
        """Inspect source documents, diagnostics, and build state."""
        return await inspect_notebook_view(
            self.workspace.path,
            self.name,
            expected_catalog_generation=self.catalog_generation,
            expected_generation=self.generation,
        )

    async def read(self, path: str | PurePosixPath) -> ViewDocument:
        """Read one document with its current content revision."""
        operation = partial(
            read_document,
            self.workspace.path,
            self.name,
            path,
            owner=self._present_owner(),
        )
        return await run_provider_operation(operation)

    async def write(
        self,
        path: str | PurePosixPath,
        content: str,
        *,
        expected_revision: str,
    ) -> ViewDocument:
        """Conditionally replace one editable document."""
        operation = partial(
            write_document,
            self.workspace.path,
            self.name,
            path,
            content,
            expected_revision=expected_revision,
            expected_catalog_generation=self.catalog_generation,
            expected_generation=self.generation,
        )
        return await run_provider_operation(operation)

    async def build(
        self,
        *,
        profile: BuildProfile = "development",
    ) -> ViewBuild:
        """Build this view and return the resulting page revision."""
        return await build_view(
            self.workspace.path,
            self.name,
            profile=profile,
            expected_catalog_generation=self.catalog_generation,
            expected_generation=self.generation,
        )

    async def export(
        self,
        output: Path,
        *,
        force: bool = False,
        attach: Attach = None,
        marimo: Sequence[str] = ("marimo",),
        arguments: Sequence[str] = (),
        progress: Callable[[StaticExportProgress], None] | None = None,
    ) -> ExportResult:
        """Export this view as a folder of static files in `output`.

        `marimo` is the command that runs marimo in the notebook's
        environment, and `arguments` are added to its `marimo edit`. `attach`
        records the state the running notebook has instead, and runs none of its
        cells. See
        `marimo-studio view export`.
        """
        return await self.workspace._export(
            output,
            view=self.name,
            owner=self._present_owner(),
            force=force,
            attach=attach,
            launch=Launch(marimo, arguments),
            progress=progress,
        )

    async def hold_publication(
        self,
        *,
        owner: str,
        ttl: float = DEFAULT_PUBLICATION_HOLD_SECONDS,
    ) -> PublicationHold:
        """Hold replacement publication until release or expiry, in seconds.

        Source editing remains available through the filesystem and Studio.
        Keep the returned token for ``release_publication`` across executions.
        """
        present = self._present_owner()
        operation = partial(
            hold_view_publication,
            self.workspace.path,
            self.name,
            owner=owner,
            ttl=ttl,
            expected_generation=present.view_generation,
        )
        return await run_provider_operation(operation)

    async def release_publication(self, token: str) -> PublicationHold | None:
        """Release the matching hold. Source edits remain on disk."""
        present = self._present_owner()
        operation = partial(
            release_view_publication,
            self.workspace.path,
            self.name,
            token,
            expected_generation=present.view_generation,
        )
        return await run_provider_operation(operation)

    async def validate(
        self,
        *,
        level: ValidationLevel = "static",
        runtime_timeout: float = RUNTIME_TIMEOUT,
        attach: Attach = None,
        marimo: Sequence[str] = ("marimo",),
        arguments: Sequence[str] = (),
    ) -> ValidationReport:
        """Validate this view's project and projections against its notebooks,
        and at the runtime level against their results, as
        `Workspace.inspect_notebook` reads them with `runtime`."""
        runner = None
        if level == "runtime":
            from marimo_studio._composition import create_notebook_runner

            runner = create_notebook_runner(
                Launch(marimo, arguments),
                self.workspace.path,
                attach=_references(attach),
            )
        return await validate_workspace(
            self.workspace.path,
            level=level,
            view=self.name,
            runtime_timeout=runtime_timeout,
            run_notebook=runner,
            expected_catalog_generation=self.catalog_generation,
            expected_generation=self.generation,
        )

    async def make_default(self: _View) -> _View:
        """Open the workspace on this view.

        Returns a handle bound to the committed catalog.
        """
        owner = self._present_owner()
        studio = await run_provider_operation(
            lambda: set_default_view(
                load_studio_definition(self.workspace.path),
                self.name,
                owner=owner,
                require_saved=_require_saved,
            )
        )
        return self._handle_in(studio, self.name)

    async def rename(self: _View, new_name: str) -> _View:
        """Move this view to a new name and return the handle for that name.

        The old name stops identifying a view, so view operations on handles
        bound to it raise ``ViewGenerationConflictError``.
        """
        owner = self._present_owner()
        studio = await run_provider_operation(
            lambda: rename_view(
                load_studio(self.workspace.path),
                self.name,
                new_name,
                owner=owner,
                require_saved=_require_saved,
            )
        )
        return self._handle_in(studio, new_name)

    async def remove(self) -> ViewCatalog:
        """Remove this view and return the remaining catalog."""
        owner = self._present_owner()
        studio = await run_provider_operation(
            lambda: delete_view(
                load_studio(self.workspace.path),
                self.name,
                owner=owner,
                require_saved=_require_saved,
            )
        )
        self.workspace._capture_workspace(studio)
        return ViewCatalog.of(studio)

    def _present_owner(self) -> PresentViewOwner:
        # A handle taken while its name was absent never identified a view.
        if not isinstance(self._owner, PresentViewOwner):
            raise ViewNotFoundError(self.name)
        return self._owner

    def _handle_in(self: _View, studio: StudioWorkspace, name: str) -> _View:
        self.workspace._capture_workspace(studio)
        return self._create(
            self.workspace,
            name,
            owner=PresentViewOwner(
                studio.catalog_generation, studio.view_generations[name]
            ),
        )


async def doctor(provider: str | None = None) -> ProviderReport:
    """Return installed provider diagnostics."""
    return await run_provider_operation(partial(diagnose_providers, provider))
