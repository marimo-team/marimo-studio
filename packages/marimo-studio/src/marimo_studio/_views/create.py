"""Create the first or an additional view as one recoverable transaction.

View setup combines provider-owned starter files with Studio-owned workspace
configuration, provider requirements, workspace ignore rules, and
``view.toml``. The provider chooses the frontend project shape while Studio
chooses the durable manifest and the workspace's configuration.

Planning and provider work happen before the final workspace mutation. View
creation applies the notebook and complete view plan through one recoverable
file transaction. On failure it restores prior files or preserves recovery
copies when an external edit prevents rollback. A dry run returns the same plan
without changing files.
"""

from __future__ import annotations

import hashlib
from contextlib import ExitStack, nullcontext
from dataclasses import replace
from pathlib import Path

from marimo_studio._artifacts.retention import artifact_exclusion_guard
from marimo_studio._artifacts.store import remove_artifact_state
from marimo_studio._filesystem.files import FileTree, Version
from marimo_studio._notebook.inspection import inspect_notebook
from marimo_studio._notebook.records import NotebookSpec
from marimo_studio._providers.host.requirements import (
    resolve_launch_requirements,
)
from marimo_studio._views.creation_plan import (
    PreparedExistingView,
    PreparedStarter,
    SavedNotebook,
    ValidatedViewCreation,
    ViewCreationPlan,
    build_view_creation_plan,
    configured_notebook,
    new_view_sources,
    prepare_existing_view,
    prepare_starter,
    select_starter,
    workspace_provider_ids,
)
from marimo_studio._views.records import (
    DEFAULT_VIEW_CHOICES,
    Starter,
    ViewChoices,
    ViewSetupResult,
)
from marimo_studio._workspace.config import (
    discover_studio_definition,
    discover_views,
    load_studio,
    validate_view_name,
    workspace_path,
)
from marimo_studio._workspace.config_snapshot import (
    WorkspaceConfigSnapshot,
    snapshot_workspace_config,
)
from marimo_studio._workspace.generation import unconfigured_catalog_generation
from marimo_studio._workspace.locations import CatalogLocations
from marimo_studio._workspace.models import (
    DEFAULT_VIEW_NAME,
    StudioDefinition,
    StudioWorkspace,
    WorkspaceInitializationError,
)
from marimo_studio._workspace.mutation_lock import (
    RequireSaved,
    notebook_write_lock,
    view_build_lock,
    view_mutation_lock,
    workspace_catalog_lock,
)
from marimo_studio._workspace.project_manifest import CatalogProject
from marimo_studio._workspace.transactions import workspace_transaction
from marimo_studio.errors import (
    ConfigurationError,
    ViewExistsError,
    ViewInUseError,
    WorkspaceGenerationConflictError,
)


def _text_snapshot(path: Path) -> tuple[str, Version]:
    snapshot = FileTree(path.parent).read(path)
    try:
        return snapshot.content.decode("utf-8"), snapshot.version
    except UnicodeDecodeError as error:
        raise ConfigurationError(f"Workspace file is not UTF-8 text: {path}") from error


def _studio_snapshot(
    path: Path,
) -> WorkspaceConfigSnapshot[StudioDefinition] | None:
    initial = discover_studio_definition(path)
    if initial is None:
        if discover_studio_definition(path) is not None:
            raise ConfigurationError(
                "Studio configuration changed during discovery. "
                "Run the operation again."
            )
        return None

    def reload_studio(_path: Path) -> StudioDefinition:
        current = discover_studio_definition(path)
        if current is None:
            raise ConfigurationError(
                "Studio configuration changed during discovery. "
                "Run the operation again."
            )
        return current

    return snapshot_workspace_config(initial, reload_studio=reload_studio)


def _require_notebook_config_identity(
    snapshot: WorkspaceConfigSnapshot[StudioDefinition] | None,
    notebook: SavedNotebook,
) -> None:
    if (
        snapshot is not None
        and snapshot.studio.uses_notebook_config
        and snapshot.config_identity != notebook.identity
    ):
        raise ConfigurationError(
            "The notebook changed while Studio read its configuration. "
            "Run the operation again."
        )


def _saved_notebook(path: Path, studio: StudioDefinition | None) -> SavedNotebook:
    """The notebook a starter reads its cells from: the default one, or in a
    workspace without one the first with a file. Its cells and variables carry
    its name when the new view reads several notebooks."""
    if studio is None:
        name, file = None, path
    else:
        granted = new_view_sources(studio.locations)
        files = ((name, studio.sources[name].notebook) for name in granted)
        name, file = next((item for item in files if item[1] is not None), (None, None))
        name = name if len(granted) > 1 else None
    if file is None:
        revision = hashlib.sha256(path.read_bytes()).hexdigest()
        return SavedNotebook(None, NotebookSpec(path, revision, (), {}), "", None)
    source, identity = _text_snapshot(file)
    notebook = inspect_notebook(file, include_code=True, source=source)
    if name is not None:
        notebook = replace(
            notebook,
            cells=tuple(
                replace(
                    cell,
                    name=None if cell.name is None else f"{name}:{cell.name}",
                    definitions=tuple(f"{name}:{item}" for item in cell.definitions),
                )
                for cell in notebook.cells
            ),
        )
    return SavedNotebook(file, notebook, source, identity)


def _reject_manifestless_view_directories(
    view_root: Path,
    view_names: tuple[str, ...],
) -> None:
    for view_name in view_names:
        directory = view_root / view_name
        manifest = directory / "view.toml"
        occupied = directory.exists() or directory.is_symlink()
        if occupied and (
            directory.is_symlink() or not manifest.is_file() or manifest.is_symlink()
        ):
            raise ViewExistsError(view_name, missing_manifest=True)


def _validate_view_creation(
    target: str | Path,
    name: str | None = None,
    *,
    fail_if_exists: bool = False,
    make_default: bool = False,
) -> ValidatedViewCreation:
    path = workspace_path(target)
    config_snapshot = _studio_snapshot(path)
    studio = config_snapshot.studio if config_snapshot is not None else None
    path = studio.path if studio is not None else path
    saved_notebook = _saved_notebook(path, studio)
    config_identity = (
        config_snapshot.config_identity if config_snapshot is not None else None
    )
    _require_notebook_config_identity(config_snapshot, saved_notebook)
    selected = (
        name
        if name is not None
        else studio.default_view
        if studio is not None
        else DEFAULT_VIEW_NAME
    )
    validate_view_name(selected)
    locations = (
        studio.locations if studio is not None else CatalogLocations.default(path)
    )
    view_root = locations.view_root
    if fail_if_exists and (view_root / selected / "view.toml").is_file():
        raise ViewExistsError(selected)
    default_view = (
        studio.default_view if studio is not None and not make_default else selected
    )
    workspace_root = studio.root if studio is not None else path.parent
    # stat refuses a view root reached through a link before plain path checks.
    FileTree(workspace_root).stat(view_root)
    view_names = tuple(dict.fromkeys((default_view, selected)))
    _reject_manifestless_view_directories(view_root, view_names)
    new_views = tuple(
        view_name
        for view_name in view_names
        if not (view_root / view_name / "view.toml").is_file()
    )
    return ValidatedViewCreation(
        path=path,
        saved_notebook=saved_notebook,
        config_snapshot=config_snapshot,
        studio=studio,
        config_identity=config_identity,
        selected=selected,
        default_view=default_view,
        locations=locations,
        new_views=new_views,
    )


def _commit_view_creation_plan(
    plan: ViewCreationPlan, require_saved: RequireSaved | None
) -> StudioWorkspace:
    transaction = (
        workspace_transaction(
            "View creation",
            plan.transaction_root,
            plan.writes,
            expected=plan.expected_identities,
            new_directories=plan.new_directories,
        )
        if plan.writes
        else nullcontext()
    )
    with (
        notebook_write_lock(plan.config_path, plan.writes, require_saved),
        transaction,
    ):
        return load_studio(plan.config_path)


def _discard_leftover_state(project: CatalogProject) -> None:
    try:
        with artifact_exclusion_guard(project):
            remove_artifact_state(project)
    except ViewInUseError:
        return


def _view_setup_result(
    plan: ViewCreationPlan,
    *,
    workspace: StudioWorkspace | None,
    dry_run: bool,
) -> ViewSetupResult:
    return ViewSetupResult(
        workspace=workspace,
        path=plan.path,
        notebook=plan.notebook,
        config_path=plan.config_path,
        name=plan.name,
        root=plan.root,
        provider=plan.provider,
        documents=plan.documents,
        created=plan.created,
        updated=plan.updated,
        dry_run=dry_run,
        launch_requirements=plan.launch_requirements,
        header_changes=plan.header_changes,
    )


def prepare_view(
    target: str | Path,
    name: str | None = None,
    *,
    starter: str | Starter | None = None,
    choices: ViewChoices = DEFAULT_VIEW_CHOICES,
    make_default: bool = False,
    dry_run: bool = False,
    fail_if_exists: bool = False,
    expected_catalog_generation: str | None = None,
    require_saved: RequireSaved | None = None,
) -> ViewSetupResult:
    """Configure a notebook when needed and create a named view.

    ``target`` is a notebook or the file that configures a workspace.

    ``make_default`` selects the view as the default in the same commit.
    """
    validated = _validate_view_creation(
        target,
        name,
        fail_if_exists=fail_if_exists,
        make_default=make_default,
    )
    if dry_run:
        plan = build_view_creation_plan(
            validated,
            starter=starter,
            choices=choices,
            dry_run=True,
        )
        return _view_setup_result(plan, workspace=None, dry_run=True)
    path = validated.path
    saved_notebook = validated.saved_notebook
    studio = validated.studio
    config_identity = validated.config_identity
    selected = validated.selected
    default_view = validated.default_view
    locations = validated.locations
    view_root = locations.view_root
    missing = validated.new_views
    preplanned: PreparedStarter | None = None
    prepared_existing: PreparedExistingView | None = None
    pending_starter: Starter | None = None
    if missing:
        pending_starter, provider, provider_starter = select_starter(
            starter, locations.tools(new_view_sources(locations))
        )
        preplanned = prepare_starter(
            path,
            saved_notebook,
            studio,
            config_identity,
            locations,
            default_view,
            missing,
            selected,
            choices,
            pending_starter,
            provider,
            provider_starter,
        )
    current_views = discover_views(locations)
    if selected in current_views and selected not in missing:
        prepared_existing = prepare_existing_view(current_views[selected])
    if studio is None or studio.uses_notebook_config:
        configured_notebook(
            path,
            studio,
            locations,
            default_view,
            missing,
            pending_starter,
            saved_notebook.source,
        )
    prevalidated_launch_requirements = resolve_launch_requirements(
        workspace_provider_ids(locations, pending_starter)
    )
    with workspace_catalog_lock(view_root):
        locked_studio = discover_studio_definition(path)
        if expected_catalog_generation is not None:
            if locked_studio is None:
                current_generation = unconfigured_catalog_generation(path)
            else:
                try:
                    current_generation = load_studio(path).catalog_generation
                except WorkspaceInitializationError:
                    current_generation = locked_studio.config_generation
            if current_generation != expected_catalog_generation:
                raise WorkspaceGenerationConflictError()
        locked_selected = (
            name
            if name is not None
            else locked_studio.default_view
            if locked_studio is not None
            else DEFAULT_VIEW_NAME
        )
        validate_view_name(locked_selected)
        locked_default = (
            locked_studio.default_view
            if locked_studio is not None and not make_default
            else locked_selected
        )
        _reject_manifestless_view_directories(
            view_root,
            tuple(dict.fromkeys((locked_default, locked_selected))),
        )
        if fail_if_exists and (view_root / locked_selected / "view.toml").is_file():
            raise ViewExistsError(locked_selected)
        with ExitStack() as locks:
            for view_name in sorted({locked_default, locked_selected}):
                locks.enter_context(view_mutation_lock(view_root, view_name))
            locked = _validate_view_creation(
                path,
                name,
                fail_if_exists=fail_if_exists,
                make_default=make_default,
            )
            if locked.locations != locations:
                raise WorkspaceGenerationConflictError()
            plan = build_view_creation_plan(
                locked,
                starter=starter,
                choices=choices,
                preplanned=preplanned,
                prepared_existing=prepared_existing,
                prevalidated_launch_requirements=prevalidated_launch_requirements,
            )
            workspace = _commit_view_creation_plan(plan, require_saved)
            # A new view starts unbuilt even where an earlier view with its
            # name was deleted outside Studio and left generated state behind.
            # A build or reader of that earlier view can still use the state,
            # and the owner stamp already marks it stale for the new view.
            for view_name in locked.new_views:
                with view_build_lock(view_root, view_name, blocking=False) as idle:
                    if idle:
                        _discard_leftover_state(workspace.view(view_name))
            return _view_setup_result(plan, workspace=workspace, dry_run=False)


def create_view(
    target: str | Path,
    name: str | None = None,
    *,
    starter: str | Starter | None = None,
    choices: ViewChoices = DEFAULT_VIEW_CHOICES,
    make_default: bool = False,
    dry_run: bool = False,
    expected_catalog_generation: str | None = None,
    require_saved: RequireSaved | None = None,
) -> ViewSetupResult:
    """Create one new view and reject an existing name.

    ``make_default`` also opens the workspace on the new view, in the same
    commit. The first view always becomes the default.
    """
    return prepare_view(
        target,
        name,
        starter=starter,
        choices=choices,
        make_default=make_default,
        dry_run=dry_run,
        fail_if_exists=True,
        expected_catalog_generation=expected_catalog_generation,
        require_saved=require_saved,
    )
