"""Turn supported configuration files into Studio definitions and workspaces.

The loader resolves an unambiguous target, reads ``[tool.marimo-studio]`` from
PEP 723 metadata or ``pyproject.toml``, or the sources in ``studio.toml``,
validates names and settings, and discovers contained view projects through
``view.toml``. Discovery can return ``None`` for an unconfigured notebook. A
``StudioDefinition`` can represent a workspace that still needs its first view,
while materialization requires at least one valid view and a valid default.

This is the single parsing and target-selection path used by Studio's command,
server, agent, build, validation, and export entry points.
"""

from __future__ import annotations

import hashlib
import re
import stat
from collections.abc import Callable, Iterable, Iterator, Mapping, MutableMapping
from dataclasses import fields, replace
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Any, Literal, TypeAlias

import tomlkit

from marimo_studio._filesystem.errors import UnsafePathError
from marimo_studio._filesystem.files import ConditionalWriteError, FileTree
from marimo_studio._filesystem.names import is_temporary_name
from marimo_studio._filesystem.paths import (
    is_within,
    validate_portable_path_component,
)
from marimo_studio._filesystem.settle import while_unchanged
from marimo_studio._host.notebooks import HostAddress, NotebookRef
from marimo_studio._workspace.generation import (
    directory_generation,
    view_generation,
    workspace_catalog_generation,
)
from marimo_studio._workspace.locations import (
    STATE_DIR_ENV,
    STUDIO_NAME,
    VIEW_MANIFEST,
    CatalogLocations,
    default_view_root,
    studio_command,
)
from marimo_studio._workspace.metadata import (
    _provider_dependency_requirements,
    notebook_config,
    notebook_config_source,
    updated_notebook_config_source,
)
from marimo_studio._workspace.models import (
    DEFAULT_VIEW_NAME,
    PYPROJECT_NAME,
    RESERVED_VIEW_NAMES,
    VIEW_NAME_MAX_BYTES,
    VIEW_PATTERN,
    Source,
    StudioDefinition,
    StudioWorkspace,
    WorkspaceInitializationError,
)
from marimo_studio._workspace.mutation_lock import workspace_catalog_lock
from marimo_studio._workspace.project_manifest import (
    CatalogProject,
    load_view_project,
    validate_source_alias,
)
from marimo_studio._workspace.toml import parse_toml, read_toml
from marimo_studio._workspace.view_owners import reconcile_view_owners
from marimo_studio.errors import (
    ConfigurationError,
    InvalidViewNameError,
    UnknownConfigurationError,
    WorkspaceGenerationConflictError,
)

_SOURCE_FIELDS = frozenset({"notebook", "attach", "delivery"})
_COMMON_CONFIG_FIELDS = frozenset(
    {
        "attach",
        "default",
        "delivery",
        "hosts",
        "runtime",
        "sources",
        "state_dir",
        "title",
        "view_root",
        "views",
    }
)
_OWN_FIELD = {
    "notebook": "provider_dependencies",
    "pyproject": "notebook",
    "studio": "notebook",
}
"""The field each configuration file holds beside the common ones."""
_VIEWS_DIRECTORY = "views"
_RUNTIMES = ("browser", "server")
_HOST_NAME = re.compile(r"[a-z][a-z0-9-]*")
_WORKSPACE_MATERIALIZATION_LIMIT = 8


ConfigSource: TypeAlias = Literal["notebook", "pyproject", "studio"]


def _config_source(path: Path) -> ConfigSource:
    if path.name == PYPROJECT_NAME:
        return "pyproject"
    return "studio" if path.name == STUDIO_NAME else "notebook"


def _reject_unknown_config_fields(data: Mapping[str, Any], path: Path) -> None:
    config_source = _config_source(path)
    unknown = sorted(set(data) - _COMMON_CONFIG_FIELDS - {_OWN_FIELD[config_source]})
    if unknown:
        table = "" if config_source == "studio" else "[tool.marimo-studio] "
        raise UnknownConfigurationError(
            f"Unsupported {table}field {unknown[0]!r}: {path}"
        )
    if config_source == "notebook":
        _provider_dependency_requirements(data)


def validate_view_name(name: str) -> str:
    if not VIEW_PATTERN.fullmatch(name):
        raise InvalidViewNameError(
            "View names must start with a lowercase letter and contain lowercase "
            "letters, digits, or hyphens."
        )
    if name in RESERVED_VIEW_NAMES:
        raise InvalidViewNameError(f"View name {name!r} is reserved.")
    try:
        validate_portable_path_component(
            name,
            field="View name",
            max_bytes=VIEW_NAME_MAX_BYTES,
        )
    except ValueError as error:
        raise InvalidViewNameError(str(error)) from error
    return name


def _hosts(config_path: Path, data: Mapping[str, Any]) -> dict[str, HostAddress]:
    tables = data.get("hosts", {})
    if not isinstance(tables, dict):
        raise ConfigurationError(f"hosts must be a TOML table in {config_path}")
    return {name: _address(config_path, name, table) for name, table in tables.items()}


def _address(config_path: Path, name: str, table: object) -> HostAddress:
    field = f"hosts.{name}"
    if _HOST_NAME.fullmatch(name) is None:
        raise ConfigurationError(
            f"Invalid host name {name!r} in {config_path}. Use lowercase letters, "
            "digits, and dashes, starting with a letter."
        )
    if not isinstance(table, dict):
        raise ConfigurationError(f"{field} must be a TOML table in {config_path}")
    if unknown := sorted(set(table) - {"url", "token_env", "token_file"}):
        raise ConfigurationError(
            f"Unsupported field {field}.{unknown[0]} in {config_path}"
        )
    values = {
        key: value.strip()
        for key, value in table.items()
        if isinstance(value, str) and value.strip()
    }
    if "url" not in values or len(values) != 2 or len(table) != 2:
        raise ConfigurationError(
            f"Set {field}.url, and either {field}.token_env or {field}.token_file, "
            f"in {config_path}"
        )
    if (variable := values.get("token_env")) is not None:
        if not variable.isidentifier():
            raise ConfigurationError(
                f"{field}.token_env must name an environment variable in {config_path}"
            )
        return HostAddress(values["url"], token_env=variable)
    root = config_path.parent.resolve()
    file = root / Path(values["token_file"]).expanduser()
    if file.resolve().is_relative_to(root):
        raise ConfigurationError(
            f"{field}.token_file in {config_path} is inside {root}. Keep the token "
            "outside the project's folder, or name a variable with token_env."
        )
    return HostAddress(values["url"], token_file=file)


def _pyproject_config(
    data: Mapping[str, Any],
    path: Path,
    *,
    required: bool,
) -> Mapping[str, Any] | None:
    tool = data.get("tool")
    config = tool.get("marimo-studio") if isinstance(tool, dict) else None
    if config is None:
        if required:
            raise ConfigurationError(
                f"Studio configuration not found: add [tool.marimo-studio] to {path}"
            )
        return None
    if not isinstance(config, dict):
        raise ConfigurationError(f"[tool.marimo-studio] must be a TOML table: {path}")
    _reject_unknown_config_fields(config, path)
    return config


def _directories(start: Path) -> Iterator[Path]:
    yield start
    yield from start.parents


def _config_in(directory: Path) -> tuple[Path, Mapping[str, Any]] | None:
    studio = directory / STUDIO_NAME
    if studio.is_file():
        return studio, read_toml(studio)
    pyproject = directory / PYPROJECT_NAME
    if pyproject.is_file():
        data = read_toml(pyproject)
        config = _pyproject_config(data, pyproject, required=False)
        if config is not None:
            return pyproject, config
    return None


def _project_notebook(
    config_path: Path,
    data: Mapping[str, Any],
) -> Path:
    root = config_path.parent.resolve()
    notebook = _path(root, data.get("notebook"), "notebook")
    try:
        notebook.relative_to(root)
    except ValueError as error:
        raise ConfigurationError(
            f"notebook must stay inside the project directory: {config_path}"
        ) from error
    return notebook


def _studio_naming(
    studio: Path, notebook: Path
) -> tuple[Path, Mapping[str, Any]] | None:
    """The `studio.toml` at `studio` when it names `notebook`, whatever else is
    wrong with it. A mistake in one that names other notebooks is theirs."""
    try:
        data = read_toml(studio)
    except ConfigurationError:
        if notebook.name in studio.read_text(encoding="utf-8", errors="replace"):
            raise
        return None
    tables = data.get("sources")
    declared = [data, *(tables.values() if isinstance(tables, dict) else ())]
    named = (table.get("notebook") for table in declared if isinstance(table, dict))
    root = studio.parent.resolve()
    if any(isinstance(name, str) and root / name == notebook for name in named):
        return studio, data
    return None


def _project_for_notebook(
    notebook: Path, *, configured: bool
) -> tuple[Path, Mapping[str, Any]] | None:
    """The configuration above `notebook` that names it. A notebook that is
    `configured` in its own header can share it with a `studio.toml` alone, so
    those are passed over."""
    for directory in notebook.parents:
        studio = directory / STUDIO_NAME
        if not configured and studio.is_file():
            named = _studio_naming(studio, notebook)
            if named is not None:
                return named
        config_path = directory / PYPROJECT_NAME
        if not config_path.is_file():
            continue
        try:
            document = read_toml(config_path)
        except ConfigurationError:
            continue
        tool = document.get("tool")
        data = tool.get("marimo-studio") if isinstance(tool, dict) else None
        if not isinstance(data, dict):
            continue
        _reject_unknown_config_fields(data, config_path)
        named_notebook = data.get("notebook")
        if not isinstance(named_notebook, str) or not named_notebook.strip():
            continue
        if _project_notebook(config_path, data) == notebook:
            return config_path, data
    return None


def _configuration_for_notebook(
    notebook: Path,
) -> tuple[Path, Mapping[str, Any]] | None:
    try:
        inline = notebook_config(notebook)
        project = _project_for_notebook(notebook, configured=inline is not None)
    except FileNotFoundError as error:
        raise WorkspaceGenerationConflictError() from error
    if inline is not None and project is not None:
        raise ConfigurationError(
            f"Studio configuration for {notebook.name} appears in both "
            f"{notebook} and {project[0]}. Keep one configuration source."
        )
    if inline is not None:
        return notebook, inline
    return project


def _notebook_configured_in(directory: Path) -> tuple[Path, Mapping[str, Any]] | None:
    configured: list[tuple[Path, Mapping[str, Any]]] = []
    for notebook in sorted(directory.glob("*.py")):
        config = notebook_config(notebook)
        if config is not None:
            configured.append((notebook.resolve(), config))
    if len(configured) > 1:
        names = ", ".join(path.name for path, _ in configured)
        raise ConfigurationError(
            f"Multiple configured notebooks found in {directory}: {names}. "
            "Pass a notebook path."
        )
    return configured[0] if configured else None


def _load_config(target: Path) -> tuple[Path, Mapping[str, Any]]:
    target = target.resolve()
    if not target.exists():
        raise ConfigurationError(f"Target does not exist: {target}")
    if target.is_file() and target.name == PYPROJECT_NAME:
        data = read_toml(target)
        config = _pyproject_config(data, target, required=True)
        assert config is not None
        notebook = _project_notebook(target, config)
        if notebook_config(notebook) is not None:
            raise ConfigurationError(
                f"Studio configuration for {notebook.name} appears in both "
                f"{notebook} and {target}. Keep one configuration source."
            )
        return target, config
    if target.is_file() and target.name == STUDIO_NAME:
        return target, read_toml(target)
    if target.is_file() and target.suffix == ".toml":
        raise ConfigurationError(
            f"Expected {PYPROJECT_NAME} or {STUDIO_NAME}, received {target}"
        )
    if target.is_file():
        configured = _configuration_for_notebook(target)
        if configured is not None:
            return configured
        raise ConfigurationError(
            f"No [tool.marimo-studio] configuration found for {target}. "
            f"Run `{studio_command('view', 'create', target, 'dashboard')}` to "
            "create one."
        )
    start = target if target.is_dir() else target.parent
    # The nearest configured notebook can sit above the start, as for a command
    # run inside its view projects, and still conflicts with project
    # configuration found at its level or above. A folder's studio.toml comes
    # before a notebook in it that has views of its own.
    inline = None
    for directory in _directories(start):
        if inline is None and not (directory / STUDIO_NAME).is_file():
            inline = _notebook_configured_in(directory)
        if inline is not None and (directory / STUDIO_NAME).is_file():
            break
        found = _config_in(directory)
        if found is None:
            continue
        if inline is None:
            return found
        project_notebook = _project_notebook(found[0], found[1])
        if project_notebook == inline[0]:
            raise ConfigurationError(
                f"Studio configuration for {inline[0].name} appears in both "
                f"{inline[0]} and {found[0]}. Keep one configuration source."
            )
        raise ConfigurationError(
            f"{start} contains notebook configuration for {inline[0].name} "
            f"and project configuration for {project_notebook.name}. "
            "Pass a notebook path."
        )
    if inline is not None:
        return inline
    raise ConfigurationError(
        f"No notebook with views found in {start}. Name the notebook, as in "
        "`marimo-studio view create notebook.py dashboard`."
    )


def _path(base: Path, value: object, field: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ConfigurationError(f"{field} must be a non-empty path")
    try:
        return (base / value).expanduser().resolve()
    except (OSError, ValueError, RuntimeError) as error:
        raise ConfigurationError(f"{field} is not a usable path: {error}") from error


def _relative_path(config_path: Path, value: object, field: str) -> Path:
    if not isinstance(value, str) or not value:
        raise ConfigurationError(
            f"{field} in {config_path} must be a non-empty relative path"
        )
    relative = PurePosixPath(value)
    if relative.is_absolute() or not relative.parts:
        raise ConfigurationError(
            f"{field} in {config_path} must be a non-empty relative path"
        )
    if relative.parts[0].startswith("~"):
        raise ConfigurationError(
            f"{field} in {config_path} must be a relative path, and {value!r} names a "
            "home directory"
        )
    for component in relative.parts:
        try:
            validate_portable_path_component(component, field=f"{field} component")
        except ValueError as error:
            raise ConfigurationError(f"{error} in {config_path}") from error
    return config_path.parent.joinpath(*relative.parts)


def _sources(
    config_path: Path, data: Mapping[str, Any], default: Path | None
) -> dict[str | None, Source]:
    """The sources a configuration declares. The top level holds the default
    notebook's keys, and each `[sources.NAME]` table the same for another.
    `default` is the default notebook when the file settles it."""
    top = {key: data[key] for key in _SOURCE_FIELDS & data.keys()}
    sources: dict[str | None, Source] = {}
    if top or default is not None:
        source = _source(config_path, top, "")
        if default is not None:
            if source.attach is not None:
                raise ConfigurationError(
                    f"attach in {config_path} names another notebook than its file. "
                    "Move it to a [sources.NAME] table."
                )
            source = replace(source, notebook=default)
        elif source.reference is None:
            raise ConfigurationError(
                f"Set notebook or attach beside {min(top)} in {config_path}, or move "
                "it to a [sources.NAME] table."
            )
        sources[None] = source
    tables = data.get("sources", {})
    if not isinstance(tables, dict):
        raise ConfigurationError(f"sources must be a TOML table in {config_path}")
    for name, table in tables.items():
        validate_source_alias(name, config_path)
        if not isinstance(table, dict):
            raise ConfigurationError(
                f"sources.{name} must be a TOML table in {config_path}"
            )
        sources[str(name)] = _source(config_path, table, f"sources.{name}.")
    if not sources:
        raise ConfigurationError(
            f"Set notebook, or declare one under [sources.NAME], in {config_path}"
        )
    return sources


def _source(config_path: Path, table: Mapping[str, Any], prefix: str) -> Source:
    unknown = sorted(set(table) - _SOURCE_FIELDS)
    if unknown:
        raise ConfigurationError(
            f"Unsupported field {prefix}{unknown[0]!s} in {config_path}"
        )
    notebook = None
    if "notebook" in table:
        root = config_path.parent.resolve()
        field = f"{prefix}notebook"
        relative = _relative_path(config_path, table["notebook"], field)
        notebook = root / relative.relative_to(config_path.parent)
        if ".." in notebook.parts or not FileTree(root).is_file(notebook):
            raise ConfigurationError(
                f"{field} in {config_path} names no notebook file: {notebook}"
            )
    attach = None
    if "attach" in table:
        if notebook is not None:
            raise ConfigurationError(
                f"Set either {prefix}notebook or {prefix}attach in {config_path}"
            )
        try:
            attach = NotebookRef.parse(str(table["attach"]))
        except ValueError as error:
            raise ConfigurationError(
                f"{prefix}attach in {config_path}: {error}"
            ) from None
    delivery = table.get("delivery", "private")
    if delivery not in ("private", "recorded"):
        raise ConfigurationError(
            f'{prefix}delivery must be "private" or "recorded" in {config_path}'
        )
    return Source(notebook, "recorded" if delivery == "recorded" else "private", attach)


def _configured_state_dir(
    config_path: Path,
    data: Mapping[str, Any],
) -> Path | None:
    value = data.get("state_dir")
    if value is None:
        return None
    return _relative_path(config_path, value, "state_dir")


def _require_separate_state(locations: CatalogLocations) -> None:
    if locations.keeps_state_in_views:
        return
    view_root = locations.view_root
    state_root = locations.state_root
    if is_within(view_root, state_root):
        raise ConfigurationError(
            f"view_root {view_root} is inside Studio's view build state "
            f"{state_root}. Keep the views outside that folder, or choose "
            f"another location with state_dir or {STATE_DIR_ENV}."
        )
    try:
        state = FileTree(locations.state_base).stat(state_root)
        if state is not None and not stat.S_ISDIR(state.st_mode):
            raise UnsafePathError(f"Path is not a directory: {state_root}")
    except UnsafePathError as error:
        # A link would let generated-state writes and removals reach another
        # folder.
        raise ConfigurationError(
            f"Studio cannot keep view build state in {state_root}: {error}. "
            "Replace that link or file with a folder, or choose another "
            f"location with state_dir or {STATE_DIR_ENV}."
        ) from error
    except OSError as error:
        raise ConfigurationError(
            f"Studio cannot keep view build state in {state_root}: {error}"
        ) from error


def discover_views(locations: CatalogLocations) -> dict[str, CatalogProject]:
    """Load every view project in a catalog with its generated-state directory."""
    view_root = locations.view_root
    state_root = locations.state_root
    if not view_root.is_dir():
        return {}
    tree = FileTree(view_root)
    views: dict[str, CatalogProject] = {}
    for directory in sorted(view_root.iterdir(), key=lambda path: path.name):
        # Staged view projects publish under their name with one rename.
        if is_temporary_name(directory.name):
            continue
        try:
            if not tree.is_directory(directory) or not tree.is_file(
                directory / "view.toml"
            ):
                continue
        except PermissionError as error:
            raise ConfigurationError(
                f"Studio cannot read view folder {directory}. Fix its "
                f"permissions or move it out of {view_root}, then retry."
            ) from error
        try:
            validate_view_name(directory.name)
        except InvalidViewNameError as error:
            raise ConfigurationError(
                f"View folder {directory} has an invalid name. {error}"
            ) from error
        try:
            project = load_view_project(directory, locations=locations)
        except FileNotFoundError:
            # A concurrent view removal can finish between inventory and load.
            continue
        except ConfigurationError:
            if not directory.is_dir() or not (directory / "view.toml").is_file():
                continue
            raise
        if not locations.keeps_state_in_views:
            _require_state_outside(project, state_root)
        views[directory.name] = project
    return views


def _require_state_outside(project: CatalogProject, state_root: Path) -> None:
    if is_within(state_root, project.root):
        raise ConfigurationError(
            f"View {project.name!r} contains Studio's view build state "
            f"{state_root}. Rename the view, or choose another location with "
            f"state_dir or {STATE_DIR_ENV}."
        )
    folder = project.artifacts.parent
    if (folder / VIEW_MANIFEST).is_file():
        raise ConfigurationError(
            f"Studio keeps build state for view {project.name!r} in {folder}, "
            f"which holds another view project. Move that view out of "
            f"{state_root}, or choose another location with state_dir or "
            f"{STATE_DIR_ENV}."
        )


def _view_names(data: Mapping[str, Any], config_path: Path) -> tuple[str, ...] | None:
    """The views the configuration lists in order, or None without a list."""
    names = data.get("views")
    if names is None:
        return None
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        raise ConfigurationError(f"views must be an array of view names: {config_path}")
    if len(set(names)) != len(names):
        raise ConfigurationError(f"views must not contain duplicates: {config_path}")
    return tuple(validate_view_name(str(name)) for name in names)


def _title(data: Mapping[str, Any], config_path: Path) -> str | None:
    title = data.get("title")
    if title is None:
        return None
    if not isinstance(title, str) or not title.strip():
        raise ConfigurationError(f"title must be a non-empty string: {config_path}")
    return str(title).strip()


def _studio_definition(
    config_path: Path,
    data: Mapping[str, Any],
) -> StudioDefinition:
    config_source = _config_source(config_path)
    _reject_unknown_config_fields(data, config_path)
    if config_source == "studio":
        default, path = None, config_path
        view_root = config_path.parent / _VIEWS_DIRECTORY
    else:
        default = path = (
            _project_notebook(config_path, data)
            if config_source == "pyproject"
            else config_path
        )
        view_root = default_view_root(path)
    # `_project_notebook` allows a project notebook that does not exist yet.
    declared = {key: value for key, value in data.items() if key != "notebook"}
    sources = _sources(config_path, declared if default else data, default)
    hosts = _hosts(config_path, data)
    for source in sources.values():
        if source.attach is None:
            continue
        if source.attach.host is None:
            raise ConfigurationError(
                f'attach = "{source.attach}" in {config_path} needs the name of its '
                f"host, as HOST/{source.attach}."
            )
        if source.attach.host not in hosts:
            raise ConfigurationError(
                f'attach = "{source.attach}" in {config_path} names a host without '
                f"an address. Add a hosts.{source.attach.host} table."
            )
    if data.get("view_root") is not None:
        view_root = _relative_path(config_path, data["view_root"], "view_root")
    FileTree(config_path.parent).stat(view_root)
    locations = CatalogLocations.resolve(
        path,
        view_root,
        _configured_state_dir(config_path, data),
        notebooks={name: source.notebook for name, source in sources.items()},
        configuration=None if config_path == path else config_path,
    )
    _require_separate_state(locations)
    title, order = _title(data, config_path), _view_names(data, config_path)
    default_view = data.get("default")
    if default_view is not None and not isinstance(default_view, str):
        raise ConfigurationError(f"default in {config_path} must name a view")
    try:
        if default_view is not None:
            validate_view_name(default_view)
    except InvalidViewNameError as error:
        raise ConfigurationError(
            f"The default view in {config_path} is invalid. {error}"
        ) from error
    runtime = data.get("runtime", "server")
    if runtime not in _RUNTIMES:
        raise UnknownConfigurationError(
            f"runtime must be one of: {', '.join(_RUNTIMES)}"
        )
    config_generation = hashlib.sha256(
        repr(
            (
                config_path.parent,
                config_source,
                sources,
                title,
                order,
                view_root,
                data.get("state_dir"),
                default_view,
                runtime,
                hosts,
                _provider_dependency_requirements(data),
            )
        ).encode("utf-8")
    ).hexdigest()
    return StudioDefinition(
        config_path=config_path,
        config_source=config_source,
        sources=MappingProxyType(sources),
        locations=locations,
        title=title,
        order=order,
        default_view=default_view,
        runtime=runtime,
        hosts=MappingProxyType(hosts),
        config_generation=config_generation,
    )


def studio_definition_from_source(config_path: Path, source: str) -> StudioDefinition:
    """Decode a Studio definition from one captured configuration source."""
    if config_path.name == PYPROJECT_NAME:
        data = _pyproject_config(
            parse_toml(source, config_path),
            config_path,
            required=True,
        )
    elif config_path.name == STUDIO_NAME:
        data = parse_toml(source, config_path)
    else:
        data = notebook_config_source(config_path, source)
    if data is None:
        raise ConfigurationError(
            f"Studio configuration not found in captured source: {config_path}"
        )
    return _studio_definition(config_path, data)


def load_studio_definition(
    target: str | Path | None = None,
) -> StudioDefinition:
    """Load the configuration that declares a Studio workspace."""
    try:
        config_path, _data = _load_config(Path(target or ".").expanduser())
    except FileNotFoundError as error:
        raise WorkspaceGenerationConflictError() from error
    tree = FileTree(config_path.parent)
    try:
        snapshot = tree.read(config_path)
        source = snapshot.content.decode("utf-8")
        definition = studio_definition_from_source(config_path, source)
        confirmed = tree.version(config_path)
    except FileNotFoundError as error:
        raise WorkspaceGenerationConflictError() from error
    except UnicodeDecodeError as error:
        raise ConfigurationError(
            f"Workspace file is not UTF-8 text: {config_path}"
        ) from error
    if confirmed is None:
        raise WorkspaceGenerationConflictError()
    if confirmed != snapshot.version:
        raise ConfigurationError(
            "Studio configuration changed while it was loaded. Run the operation again."
        )
    return definition


def materialize_studio_workspace(
    definition: StudioDefinition,
) -> StudioWorkspace:
    """Resolve a Studio definition into its initialized workspace."""
    views = discover_views(definition.locations)
    try:
        owner_names = reconcile_view_owners(
            definition.view_root,
            set(views),
            refresh_names=lambda: set(discover_views(definition.locations)),
        )
    except (ConditionalWriteError, FileNotFoundError) as error:
        raise WorkspaceGenerationConflictError() from error
    if owner_names != set(views):
        views = discover_views(definition.locations)
        if set(views) != owner_names:
            raise WorkspaceGenerationConflictError()
    if not views:
        raise WorkspaceInitializationError(definition.path, definition.default_view)
    if definition.default_view is None:
        raise ConfigurationError(
            f"[tool.marimo-studio] in {definition.config_path} names no default "
            f'view. Add default = "{min(views)}" to it.'
        )
    try:
        view_generations = {
            name: view_generation(project) for name, project in views.items()
        }
        root_generation = directory_generation(definition.view_root)
    except FileNotFoundError as error:
        raise WorkspaceGenerationConflictError() from error
    catalog_generation = workspace_catalog_generation(
        definition,
        views,
        view_generations,
        root_generation,
    )
    if discover_views(definition.locations) != views:
        raise WorkspaceGenerationConflictError()
    try:
        generation_changed = any(
            view_generation(project) != view_generations[name]
            for name, project in views.items()
        )
    except FileNotFoundError as error:
        raise WorkspaceGenerationConflictError() from error
    if generation_changed:
        raise WorkspaceGenerationConflictError()
    listed = (name for name in definition.order or () if name in views)
    return StudioWorkspace(
        **{item.name: getattr(definition, item.name) for item in fields(definition)},
        views={name: views[name] for name in dict.fromkeys((*listed, *views))},
        view_generations=view_generations,
        catalog_generation=catalog_generation,
    )


def materialize_studio_workspace_after_conflict(
    definition: StudioDefinition,
) -> StudioWorkspace:
    """Resolve a stable workspace while owning its catalog mutation barrier."""
    with workspace_catalog_lock(definition.view_root):
        conflict: WorkspaceGenerationConflictError | None = None
        for _attempt in range(_WORKSPACE_MATERIALIZATION_LIMIT):
            try:
                return materialize_studio_workspace(definition)
            except WorkspaceGenerationConflictError as error:
                conflict = error
        if conflict is None:
            raise RuntimeError("Workspace materialization made no attempts")
        raise conflict


def load_studio(target: str | Path | None = None) -> StudioWorkspace:
    """Load an initialized Studio workspace."""
    return materialize_studio_workspace(load_studio_definition(target))


def lone_notebook(path: Path) -> StudioDefinition:
    """What Studio takes for the configuration of a notebook without one."""
    return _studio_definition(path, {"default": DEFAULT_VIEW_NAME})


def workspace_path(target: str | Path) -> Path:
    """The resolved notebook or configuration file `target` names. Raises
    `ConfigurationError` for a path that is neither."""
    path = Path(target).expanduser().resolve()
    if not path.is_file():
        raise ConfigurationError(f"Notebook does not exist: {path}")
    if path.suffix != ".py" and path.name not in {PYPROJECT_NAME, STUDIO_NAME}:
        raise ConfigurationError(f"Expected a Python marimo notebook: {path}")
    return path


def discover_studio(path: str | Path) -> StudioWorkspace | None:
    """The workspace `path` names, or None for a notebook without one."""
    definition = discover_studio_definition(path)
    return None if definition is None else load_studio(definition.config_path)


def discover_studio_definition(path: str | Path) -> StudioDefinition | None:
    """The configuration of the workspace `path` names, or None for a notebook
    without one. `path` is a notebook or a configuration file."""
    resolved = Path(path).expanduser().resolve()

    def discover() -> StudioDefinition | None:
        if resolved.suffix == ".toml":
            return load_studio_definition(resolved)
        configured = _configuration_for_notebook(resolved)
        return None if configured is None else load_studio_definition(configured[0])

    return while_unchanged(resolved, discover)


def updated_studio_config_source(
    studio: StudioDefinition,
    source: str,
    update: Callable[[MutableMapping[str, Any]], None],
) -> str:
    """Return configuration source after updating its marimo-studio table."""
    if studio.uses_notebook_config:
        return updated_notebook_config_source(studio.config_path, source, update)
    document = tomlkit.parse(source)
    update(
        document
        if studio.config_source == "studio"
        else document["tool"]["marimo-studio"]
    )
    return tomlkit.dumps(document)


def catalog_source(
    studio: StudioDefinition,
    source: str,
    *,
    views: Iterable[str],
    default_view: str,
) -> str:
    """Return configuration source for the catalog `views`, in order, that
    opens on `default_view`. Only a configuration that lists its views names
    them."""
    order = tuple(views)
    if studio.default_view == default_view and studio.order in (None, order):
        return source

    def select(config: MutableMapping[str, Any]) -> None:
        if studio.default_view != default_view:
            config["default"] = default_view
        if studio.order is not None:
            config["views"] = list(order)

    return updated_studio_config_source(studio, source, select)


def catalog_config_writes(
    studio: StudioDefinition,
    source: str,
    *,
    views: Iterable[str],
    default_view: str,
) -> dict[Path, str]:
    """Return the configuration write for a changed catalog, if it needs one."""
    updated = catalog_source(studio, source, views=views, default_view=default_view)
    return {} if updated == source else {studio.config_path: updated}
