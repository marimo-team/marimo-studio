"""Plan atomic view creation from validated workspace state."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from types import MappingProxyType

from marimo_studio._artifacts.inputs import (
    BuildInputState,
    build_input_state,
    project_revision_snapshot,
)
from marimo_studio._filesystem.files import Version
from marimo_studio._notebook.inspection import inspect_notebook
from marimo_studio._notebook.records import CellRef, NotebookSpec
from marimo_studio._providers.host.identity import DEFAULT_STARTER_ID
from marimo_studio._providers.host.registry import provider_registry
from marimo_studio._providers.host.requirements import (
    resolve_launch_requirements,
)
from marimo_studio._providers.host.starters import (
    resolve_starter_settings,
)
from marimo_studio._views.catalog import resolve_starter
from marimo_studio._views.project_inspection import (
    inspect_view_project_sync,
    project_provenance,
)
from marimo_studio._views.records import DEFAULT_VIEW_CHOICES, Starter, ViewChoices
from marimo_studio._workspace.config import (
    catalog_source,
    discover_studio_definition,
    discover_views,
)
from marimo_studio._workspace.config_snapshot import WorkspaceConfigSnapshot
from marimo_studio._workspace.locations import CatalogLocations
from marimo_studio._workspace.metadata import (
    configured_notebook_source,
    script_header_changes,
)
from marimo_studio._workspace.models import StudioDefinition
from marimo_studio._workspace.project_manifest import (
    CatalogProject,
    ViewSource,
    encode_view_manifest,
    validate_view_title,
    view_title,
)
from marimo_studio._workspace.view_owners import view_owner_transition
from marimo_studio.errors import ConfigurationError
from marimo_studio.view_providers import (
    ProjectInspection,
    ProviderStarter,
    SettingValue,
    StarterCellTarget,
    StarterContext,
    StarterPlan,
    ViewProject,
    ViewProvider,
)


@dataclass(frozen=True)
class PreparedExistingView:
    project: ViewProject
    inspection: ProjectInspection
    input_state: BuildInputState


@dataclass(frozen=True)
class SavedNotebook:
    """The notebook a new view starts from, as saved. `path` is None in a
    workspace whose notebooks all run elsewhere."""

    path: Path | None
    notebook: NotebookSpec
    source: str
    identity: Version | None


@dataclass(frozen=True)
class PreparedStarter:
    starter: Starter
    provider: ViewProvider
    provider_starter: ProviderStarter
    choices: ViewChoices
    observed_studio: StudioDefinition | None
    observed_config_identity: Version | None
    observed_notebook: NotebookSpec
    planned_notebook: NotebookSpec
    planned_source: str
    plans: dict[str, StarterPlan]


@dataclass(frozen=True)
class ValidatedViewCreation:
    path: Path
    saved_notebook: SavedNotebook
    config_snapshot: WorkspaceConfigSnapshot[StudioDefinition] | None
    studio: StudioDefinition | None
    config_identity: Version | None
    selected: str
    default_view: str
    locations: CatalogLocations
    new_views: tuple[str, ...]


@dataclass(frozen=True)
class ViewCreationPlan:
    transaction_root: Path
    writes: Mapping[Path, str | bytes]
    expected_identities: Mapping[Path, Version | None]
    new_directories: tuple[Path, ...]
    path: Path
    notebook: Path | None
    config_path: Path
    name: str
    root: Path
    provider: str
    documents: tuple[Path, ...]
    created: tuple[Path, ...]
    updated: tuple[Path, ...]
    launch_requirements: tuple[str, ...]
    header_changes: tuple[tuple[str, object, object], ...] = ()


@dataclass(frozen=True)
class _ConfigurationTransition:
    transaction_root: Path
    config_path: Path
    write: tuple[Path, str] | None
    expected_identities: dict[Path, Version | None]


@dataclass(frozen=True)
class _NewProjectWrites:
    writes: dict[Path, str | bytes]
    manifests: dict[Path, str]
    expected_identities: dict[Path, Version | None]
    new_directories: tuple[Path, ...]
    documents: dict[str, tuple[Path, ...]]


@dataclass(frozen=True)
class _SelectedView:
    provider: str
    documents: tuple[Path, ...]


def prepare_existing_view(project: CatalogProject) -> PreparedExistingView:
    inspection = inspect_view_project_sync(project)
    snapshot = project_revision_snapshot(
        project,
        inspection,
        project_provenance(project),
    )
    return PreparedExistingView(project, inspection, snapshot.state)


def select_starter(
    value: str | Starter | None,
    notebook: Path | None,
) -> tuple[Starter, ViewProvider, ProviderStarter]:
    identity = value.id if isinstance(value, Starter) else value or DEFAULT_STARTER_ID
    starter, provider, provider_starter = resolve_starter(identity, notebook)
    if starter.availability.available:
        return starter, provider, provider_starter
    reason = starter.availability.reason or "The provider is unavailable."
    action = starter.availability.action
    detail = f" {action}" if action is not None else ""
    raise ConfigurationError(f"Starter {identity!r} is unavailable: {reason}{detail}")


def workspace_provider_ids(
    locations: CatalogLocations,
    starter: Starter | None,
) -> tuple[str, ...]:
    provider_ids = {project.provider for project in discover_views(locations).values()}
    if starter is not None:
        provider_ids.add(starter.provider)
    return tuple(sorted(provider_ids))


def workspace_provider_requirements(
    locations: CatalogLocations,
    starter: Starter | None,
) -> tuple[str, ...]:
    registry = provider_registry()
    return tuple(
        registry.get(provider_id).requirement
        for provider_id in workspace_provider_ids(locations, starter)
    )


def new_view_sources(locations: CatalogLocations) -> tuple[str | None, ...]:
    """The sources a new view grants: the default notebook, or every source
    of a workspace without one."""
    return (None,) if None in locations.notebooks else tuple(locations.notebooks)


def new_view_tools(path: Path) -> Path | None:
    """The notebook whose environment supplies the tools a view created in the
    workspace `path` names uses."""
    definition = discover_studio_definition(path)
    if definition is None:
        return path
    return definition.locations.tools(new_view_sources(definition.locations))


def catalog_after(
    studio: StudioDefinition, locations: CatalogLocations, new_views: tuple[str, ...]
) -> tuple[str, ...]:
    """The view names once `new_views` exist, in the order pages list them."""
    current = (*(studio.order or ()), *discover_views(locations))
    return tuple(dict.fromkeys((*current, *new_views)))


def configured_notebook(
    notebook: Path,
    studio: StudioDefinition | None,
    locations: CatalogLocations,
    default_view: str,
    new_views: tuple[str, ...],
    starter: Starter | None,
    source: str,
) -> str:
    """The notebook's source with the script header the new catalog needs."""
    configured = configured_notebook_source(
        notebook,
        default_view,
        workspace_provider_requirements(locations, starter),
        source=source,
    )
    if studio is None:
        return configured
    return catalog_source(
        replace(studio, default_view=default_view),
        configured,
        views=catalog_after(studio, locations, new_views),
        default_view=default_view,
    )


def starter_context(
    notebook: NotebookSpec,
    view_name: str,
    *,
    title: str | None = None,
    settings: Mapping[str, SettingValue] = MappingProxyType({}),
) -> StarterContext:
    """Return one detached notebook snapshot with a target for each named cell.

    Without a ``title``, the view's title comes from its name.
    """
    targets: dict[CellRef, StarterCellTarget] = {
        cell.ref: StarterCellTarget(cell.ref, cell.name)
        for cell in notebook.cells
        if cell.kind == "cell" and cell.name is not None
    }
    return StarterContext(
        view_name=view_name,
        notebook_name=notebook.path.stem,
        notebook=notebook,
        cell_targets=MappingProxyType(targets),
        title=title if title is not None else view_title(view_name),
        settings=MappingProxyType(dict(settings)),
    )


def _provider_plans(
    provider: ViewProvider,
    starter: ProviderStarter,
    notebook: NotebookSpec,
    view_names: tuple[str, ...],
    selected: str,
    choices: ViewChoices,
) -> dict[str, StarterPlan]:
    """Create each new view, applying ``choices`` to the ``selected`` one.

    A configured default view that is still missing starts with defaults.
    """
    chosen = (
        validate_view_title(choices.title) if choices.title is not None else None,
        resolve_starter_settings(starter, choices.settings),
    )
    defaults = (None, resolve_starter_settings(starter, {}))
    plans: dict[str, StarterPlan] = {}
    for view_name in view_names:
        title, settings = chosen if view_name == selected else defaults
        plans[view_name] = provider.create(
            starter,
            starter_context(notebook, view_name, title=title, settings=settings),
        )
    return plans


def prepare_starter(
    path: Path,
    saved: SavedNotebook,
    studio: StudioDefinition | None,
    config_identity: Version | None,
    locations: CatalogLocations,
    default_view: str,
    view_names: tuple[str, ...],
    selected: str,
    choices: ViewChoices,
    starter: Starter,
    provider: ViewProvider,
    provider_starter: ProviderStarter,
) -> PreparedStarter:
    initial = _provider_plans(
        provider,
        provider_starter,
        saved.notebook,
        view_names,
        selected,
        choices,
    )
    if studio is not None and not studio.uses_notebook_config:
        return PreparedStarter(
            starter,
            provider,
            provider_starter,
            choices,
            studio,
            config_identity,
            saved.notebook,
            saved.notebook,
            saved.source,
            initial,
        )

    planned_source = partial(
        configured_notebook,
        path,
        studio,
        locations,
        default_view,
        view_names,
        starter,
        saved.source,
    )
    configured = planned_source()
    if configured == saved.source:
        return PreparedStarter(
            starter,
            provider,
            provider_starter,
            choices,
            studio,
            config_identity,
            saved.notebook,
            saved.notebook,
            saved.source,
            initial,
        )

    planned_notebook = inspect_notebook(
        path,
        include_code=True,
        source=configured,
    )
    planned = _provider_plans(
        provider,
        provider_starter,
        planned_notebook,
        view_names,
        selected,
        choices,
    )
    if any(
        planned[view_name].cell_targets != initial[view_name].cell_targets
        for view_name in view_names
    ):
        raise ConfigurationError(
            "Starter cell selection changed after notebook configuration was "
            "planned. Run the operation again."
        )
    final_source = planned_source()
    if final_source != configured:
        raise ConfigurationError(
            "Starter configuration changed after provider planning. "
            "Run the operation again."
        )
    return PreparedStarter(
        starter,
        provider,
        provider_starter,
        choices,
        studio,
        config_identity,
        saved.notebook,
        planned_notebook,
        final_source,
        planned,
    )


def _revalidate_prepared_starter(
    validated: ValidatedViewCreation,
    prepared: PreparedStarter,
) -> PreparedStarter:
    saved = validated.saved_notebook
    current_revision = saved.notebook.revision
    if current_revision not in {
        prepared.observed_notebook.revision,
        prepared.planned_notebook.revision,
    }:
        raise ConfigurationError(
            "The notebook changed while starter files were prepared. "
            "Run the operation again."
        )
    if (
        validated.studio == prepared.observed_studio
        and validated.config_identity == prepared.observed_config_identity
    ):
        return prepared
    expected_notebook_transition = (
        (
            prepared.observed_studio is None
            or prepared.observed_studio.uses_notebook_config
        )
        and validated.studio is not None
        and validated.studio.uses_notebook_config
        and current_revision == prepared.planned_notebook.revision
        and saved.source == prepared.planned_source
    )
    if expected_notebook_transition:
        return prepared
    if prepared.observed_studio is None and (
        validated.studio is not None and validated.studio.uses_notebook_config
    ):
        return prepare_starter(
            validated.path,
            saved,
            validated.studio,
            validated.config_identity,
            validated.locations,
            validated.default_view,
            validated.new_views,
            validated.selected,
            prepared.choices,
            prepared.starter,
            prepared.provider,
            prepared.provider_starter,
        )
    raise ConfigurationError(
        "Studio configuration changed while starter files were prepared. "
        "Run the operation again."
    )


def _prepared_starter_for_plan(
    validated: ValidatedViewCreation,
    *,
    starter: str | Starter | None,
    choices: ViewChoices,
    dry_run: bool,
    preplanned: PreparedStarter | None,
) -> PreparedStarter | None:
    if not validated.new_views:
        return None
    if preplanned is not None:
        return _revalidate_prepared_starter(validated, preplanned)
    if not dry_run:
        raise ConfigurationError(
            "The view catalog changed before starter planning completed. "
            "Run the operation again."
        )
    selected, provider, provider_starter = select_starter(
        starter, validated.locations.tools(new_view_sources(validated.locations))
    )
    return prepare_starter(
        validated.path,
        validated.saved_notebook,
        validated.studio,
        validated.config_identity,
        validated.locations,
        validated.default_view,
        validated.new_views,
        validated.selected,
        choices,
        selected,
        provider,
        provider_starter,
    )


def _configuration_transition(
    validated: ValidatedViewCreation,
    prepared: PreparedStarter | None,
) -> _ConfigurationTransition:
    studio = validated.studio
    saved = validated.saved_notebook
    path = validated.path
    expected: dict[Path, Version | None] = {}
    if studio is None or studio.uses_notebook_config:
        expected[path] = saved.identity
        configured = configured_notebook(
            path,
            studio,
            validated.locations,
            validated.default_view,
            validated.new_views,
            prepared.starter if prepared is not None else None,
            saved.source,
        )
        if prepared is not None:
            prospective = (
                saved.notebook
                if configured == saved.source
                else inspect_notebook(
                    path,
                    include_code=True,
                    source=configured,
                )
            )
            if prospective.revision != prepared.planned_notebook.revision:
                raise ConfigurationError(
                    "Notebook configuration changed while starter files were "
                    "prepared. Run the operation again."
                )
        write = (path, configured) if configured != saved.source else None
        return _ConfigurationTransition(path.parent, path, write, expected)

    if prepared is not None and saved.path is not None:
        expected[saved.path] = saved.identity
    snapshot = validated.config_snapshot
    assert snapshot is not None
    expected.update(snapshot.expected_identities)
    configured = catalog_source(
        studio,
        snapshot.source,
        views=catalog_after(studio, validated.locations, validated.new_views),
        default_view=validated.default_view,
    )
    write = (studio.config_path, configured) if configured != snapshot.source else None
    return _ConfigurationTransition(
        studio.root,
        studio.config_path,
        write,
        expected,
    )


def _new_project_writes(
    validated: ValidatedViewCreation,
    prepared: PreparedStarter | None,
) -> _NewProjectWrites:
    writes: dict[Path, str | bytes] = {}
    manifests: dict[Path, str] = {}
    expected: dict[Path, Version | None] = {}
    new_directories: list[Path] = []
    documents: dict[str, tuple[Path, ...]] = {}
    if prepared is None:
        if validated.new_views:
            raise ConfigurationError(
                "The view catalog changed while starter files were prepared. "
                "Run the operation again."
            )
        return _NewProjectWrites(writes, manifests, expected, (), documents)

    for view_name in validated.new_views:
        plan = prepared.plans.get(view_name)
        if plan is None:
            raise ConfigurationError(
                "The view catalog changed while starter files were prepared. "
                "Run the operation again."
            )
        project_root = validated.locations.view_root / view_name
        manifest = project_root / "view.toml"
        new_directories.append(project_root)
        documents[view_name] = (
            manifest,
            *(project_root / path for path in prepared.starter.documents),
        )
        expected[manifest] = None
        for relative, payload in plan.files.items():
            path = project_root / relative
            expected[path] = None
            writes[path] = payload
        capabilities = prepared.provider_starter.capabilities
        granted = new_view_sources(validated.locations)
        manifests[manifest] = encode_view_manifest(
            prepared.starter.provider,
            capabilities if None in granted else None,
            sources={
                name: ViewSource(capabilities) for name in granted if name is not None
            },
            title=prepared.choices.title if view_name == validated.selected else None,
        )
        owner_writes, owner_expected = view_owner_transition(
            validated.locations.view_root,
            view_name,
            present=True,
        )
        expected.update(owner_expected)
        writes.update(owner_writes)
    return _NewProjectWrites(
        writes, manifests, expected, tuple(new_directories), documents
    )


def _selected_view(
    validated: ValidatedViewCreation,
    prepared: PreparedStarter | None,
    project_writes: _NewProjectWrites,
    *,
    preplanned: PreparedStarter | None,
    prepared_existing: PreparedExistingView | None,
    dry_run: bool,
) -> _SelectedView:
    selected = validated.selected
    if prepared is not None and selected in project_writes.documents:
        return _SelectedView(
            prepared.starter.provider,
            project_writes.documents[selected],
        )
    if prepared_existing is not None:
        project = discover_views(validated.locations).get(selected)
        if (
            project == prepared_existing.project
            and project is not None
            and build_input_state(project, prepared_existing.inspection)
            == prepared_existing.input_state
        ):
            return _SelectedView(
                project.provider,
                (
                    project.manifest,
                    *(
                        project.root / item.path
                        for item in prepared_existing.inspection.documents
                    ),
                ),
            )
        raise ConfigurationError(
            "The selected view changed while its provider documents were "
            "inspected. Run the operation again."
        )
    if preplanned is not None and selected in preplanned.plans:
        project = discover_views(validated.locations).get(selected)
        if project is not None and project.provider == preplanned.starter.provider:
            return _SelectedView(
                project.provider,
                (
                    project.manifest,
                    *(project.root / path for path in preplanned.starter.documents),
                ),
            )
        raise ConfigurationError(
            "The selected view changed while starter files were prepared. "
            "Run the operation again."
        )
    if dry_run:
        project = discover_views(validated.locations).get(selected)
        if project is not None:
            inspection = inspect_view_project_sync(project)
            return _SelectedView(
                project.provider,
                (
                    project.manifest,
                    *(project.root / item.path for item in inspection.documents),
                ),
            )
        raise ConfigurationError(
            f"View {selected!r} changed while its source plan was prepared. "
            "Run the operation again."
        )
    raise ConfigurationError(
        "The selected view changed while its provider documents were inspected. "
        "Run the operation again."
    )


def build_view_creation_plan(
    validated: ValidatedViewCreation,
    *,
    starter: str | Starter | None = None,
    choices: ViewChoices = DEFAULT_VIEW_CHOICES,
    dry_run: bool = False,
    preplanned: PreparedStarter | None = None,
    prepared_existing: PreparedExistingView | None = None,
    prevalidated_launch_requirements: tuple[str, ...] | None = None,
) -> ViewCreationPlan:
    prepared = _prepared_starter_for_plan(
        validated,
        starter=starter,
        choices=choices,
        dry_run=dry_run,
        preplanned=preplanned,
    )
    selected_starter = prepared.starter if prepared is not None else None
    provider_ids = workspace_provider_ids(validated.locations, selected_starter)
    launch_requirements = resolve_launch_requirements(provider_ids)
    if (
        prevalidated_launch_requirements is not None
        and launch_requirements != prevalidated_launch_requirements
    ):
        raise ConfigurationError(
            "View provider requirements changed before creation. "
            "Run the operation again."
        )

    transition = _configuration_transition(validated, prepared)
    projects = _new_project_writes(validated, prepared)

    writes: dict[Path, str | bytes] = {}
    expected = dict(transition.expected_identities)
    writes.update(projects.writes)
    expected.update(projects.expected_identities)
    if validated.studio is None:
        writes.update(projects.manifests)
        if transition.write is not None:
            writes[transition.write[0]] = transition.write[1]
    else:
        if transition.write is not None:
            writes[transition.write[0]] = transition.write[1]
        writes.update(projects.manifests)

    selected = _selected_view(
        validated,
        prepared,
        projects,
        preplanned=preplanned,
        prepared_existing=prepared_existing,
        dry_run=dry_run,
    )
    return ViewCreationPlan(
        transaction_root=transition.transaction_root,
        writes=MappingProxyType(writes),
        expected_identities=MappingProxyType(expected),
        new_directories=projects.new_directories,
        path=validated.path,
        notebook=validated.locations.notebooks.get(None),
        config_path=transition.config_path,
        name=validated.selected,
        root=validated.locations.view_root / validated.selected,
        provider=selected.provider,
        documents=selected.documents,
        created=tuple(sorted(path for path in writes if not path.exists())),
        updated=tuple(sorted(path for path in writes if path.exists())),
        launch_requirements=launch_requirements,
        header_changes=(
            script_header_changes(
                validated.path,
                validated.saved_notebook.source,
                str(writes[validated.path]),
            )
            if validated.path in writes and validated.path.suffix != ".toml"
            else ()
        ),
    )
