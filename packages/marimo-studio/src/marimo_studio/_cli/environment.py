"""Resolve the environment that owns a CLI target and re-enter it.

uv projects and standalone notebooks re-enter through `uv run`. A pixi
workspace runs Studio in place: pixi activates the workspace environment,
which provides Studio, its providers, and their system tools, so Studio
requires that it already runs there instead of starting another process.
"""

from __future__ import annotations

import copy
import json
import os
import platform
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Callable, Generator, Mapping, MutableMapping
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import dataclass
from importlib.metadata import metadata
from io import StringIO
from pathlib import Path
from threading import Event, Thread
from typing import Protocol, TextIO

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

from packaging.markers import default_environment
from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import Version

from marimo_studio._providers.host.identity import (
    BUILTIN_PROVIDER_REQUIREMENTS,
)
from marimo_studio._providers.host.installation import (
    requirement_installed as _installed_requirement_satisfies,
)
from marimo_studio._workspace.config import (
    discover_studio_definition,
    discover_views,
)
from marimo_studio._workspace.environment_requirements import (
    MarkerEnvironment,
    allows_source_checkout,
    bootstrap_launch_requirements,
    dependency_constraint,
    effective_dependency_requirement,
    replace_studio_launch_requirement,
    studio_dependency_constraint,
    uses_dependency_source,
)
from marimo_studio._workspace.installation import (
    InvokingDistribution,
    distribution_source,
    invoking_distribution,
    invoking_studio,
)
from marimo_studio._workspace.metadata import (
    read_notebook_metadata,
    set_package_requirement,
)
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio._workspace.python_project import (
    ProjectEnvironment,
    project_environment,
)
from marimo_studio._workspace.python_project import (
    declares_project_environment as _declares_project_environment,
)
from marimo_studio._workspace.python_project import (
    project_metadata as _project_metadata,
)
from marimo_studio.errors import ConfigurationError, DependencyError

SANDBOX_ENV = "MARIMO_STUDIO_SANDBOX_BOOTSTRAPPED"
# Activation state from an enclosing virtual, conda, or pixi environment. A uv
# child started from it would otherwise adopt that environment's interpreter.
_ACTIVATION_ENV = (
    "CONDA_DEFAULT_ENV",
    "CONDA_PREFIX",
    "PIXI_ENVIRONMENT_NAME",
    "PIXI_PROJECT_MANIFEST",
    "PIXI_PROJECT_ROOT",
    "VIRTUAL_ENV",
)
_RESULT_CHANNEL_ENV = "MARIMO_STUDIO_RESULT_CHANNEL"
_DIAGNOSTIC_CHANNEL_ENV = "MARIMO_STUDIO_DIAGNOSTIC_CHANNEL"
# uv passes these on to the CLI it runs. Windows delivers a console Ctrl+C
# to every process attached to the console.
_FORWARDED_SIGNALS = (signal.SIGINT, signal.SIGTERM) if os.name == "posix" else ()
_STUDIO_DISTRIBUTION = canonicalize_name("marimo-studio")
_EXPORT_DISTRIBUTION = canonicalize_name("marimo-export")


class EnvironmentTarget(Protocol):
    @property
    def root(self) -> Path: ...

    @property
    def notebook(self) -> Path: ...


@dataclass(frozen=True)
class EnvironmentRunResult:
    """Return one re-entered CLI process status and trusted result document."""

    returncode: int
    result: str = ""


@dataclass(frozen=True)
class _BootstrapEnvironment:
    launch_requirements: tuple[str, ...]
    marker_environment: MarkerEnvironment | None
    uses_declared_source: bool


@dataclass(frozen=True)
class _ProviderEnvironmentTarget:
    root: Path
    notebook: Path
    provider_ids: tuple[str, ...]


def include_provider_ids(
    target: EnvironmentTarget,
    provider_ids: tuple[str, ...],
) -> EnvironmentTarget:
    """Include providers selected before they are saved to the workspace."""
    existing = (
        target.provider_ids if isinstance(target, _ProviderEnvironmentTarget) else ()
    )
    return _ProviderEnvironmentTarget(
        root=target.root,
        notebook=target.notebook,
        provider_ids=tuple(sorted({*existing, *provider_ids})),
    )


def shell_command(arguments: list[str]) -> str:
    """Quote a command for the current platform's shell."""
    if os.name == "nt":
        return subprocess.list2cmdline(arguments)
    return shlex.join(arguments)


def pixi_run_command(project: ProjectEnvironment, arguments: list[str]) -> list[str]:
    """Return the command that runs an executable in a pixi workspace."""
    return ["pixi", "run", "--manifest-path", str(project.manifest), "-x", *arguments]


def _runs_in(project: ProjectEnvironment) -> bool:
    manifest = os.environ.get("PIXI_PROJECT_MANIFEST")
    prefix = os.environ.get("CONDA_PREFIX")
    return (
        manifest is not None
        and prefix is not None
        and Path(manifest).resolve() == project.manifest.resolve()
        and Path(prefix).resolve() == Path(sys.prefix).resolve()
    )


def _runs_in_pixi_workspace(target: EnvironmentTarget) -> bool:
    """Return whether a pixi workspace owns the target, which Studio runs in.

    Raises ``DependencyError`` with the command to use when a pixi workspace
    owns the target and Studio runs outside its activated environment.
    """
    project = project_environment(target.notebook)
    if project is None or project.manager != "pixi":
        return False
    if _runs_in(project):
        return True
    command = shell_command(pixi_run_command(project, ["marimo-studio", *sys.argv[1:]]))
    raise DependencyError(
        f"{target.notebook.name} uses the pixi workspace at {project.root}, and "
        f"Studio is running outside it. Run `{command}`. The workspace must "
        'declare Studio, for example with `pixi add --pypi "marimo-studio"`.'
    )


def environment_root(target: EnvironmentTarget) -> Path:
    return next(
        (
            parent
            for parent in target.notebook.parents
            if (parent / "pyproject.toml").is_file()
        ),
        target.root,
    )


def _read_target_notebook_metadata(path: Path) -> dict[str, object] | None:
    try:
        data = read_notebook_metadata(path)
    except FileNotFoundError as error:
        raise ConfigurationError(f"Target does not exist: {path}") from error
    except OSError as error:
        raise ConfigurationError(f"Could not read notebook: {path}") from error
    except UnicodeError as error:
        raise ConfigurationError(f"Notebook must be UTF-8 text: {path}") from error
    return dict(data) if data is not None else None


def _package_version() -> Version:
    try:
        package_version = metadata("marimo-studio")["Version"]
    except KeyError as error:
        raise DependencyError(
            "marimo-studio package metadata has no version"
        ) from error
    if package_version is None:
        raise DependencyError("marimo-studio package metadata has no version")
    return Version(package_version)


def _dependency_values(metadata: dict[str, object]) -> tuple[str, ...]:
    project = metadata.get("project")
    values = (
        project.get("dependencies", ())
        if isinstance(project, dict)
        else metadata.get("dependencies", ())
    )
    if not isinstance(values, list | tuple) or not all(
        isinstance(value, str) for value in values
    ):
        raise ConfigurationError("Python dependencies must be an array of strings")
    return tuple(values)


def _provider_distributions(provider_ids: tuple[str, ...]) -> frozenset[str]:
    names = {_STUDIO_DISTRIBUTION}
    for provider_id in provider_ids:
        distribution, separator, _registration = provider_id.partition("/")
        if not separator:
            raise ConfigurationError(f"Invalid view provider identity: {provider_id!r}")
        names.add(canonicalize_name(distribution))
    return frozenset(names)


def _target_marker_environment(
    notebook_metadata: dict[str, object],
    project_metadata: dict[str, object] | None,
    provider_ids: tuple[str, ...],
) -> MarkerEnvironment | None:
    distributions = _provider_distributions(provider_ids) | {_EXPORT_DISTRIBUTION}
    documents = (
        (notebook_metadata,)
        if project_metadata is None
        else (
            notebook_metadata,
            project_metadata,
        )
    )
    has_markers = False
    for document in documents:
        for value in _dependency_values(document):
            try:
                requirement = Requirement(value)
            except InvalidRequirement:
                continue
            if (
                canonicalize_name(requirement.name) in distributions
                and requirement.marker is not None
            ):
                has_markers = True
                break
    if not has_markers:
        return None
    environment = default_environment()
    current = Version(environment["python_full_version"])
    requires_python = [notebook_metadata.get("requires-python")]
    if project_metadata is not None:
        project = project_metadata.get("project")
        if isinstance(project, dict):
            requires_python.append(project.get("requires-python"))
    for value in requires_python:
        if value is None:
            continue
        if not isinstance(value, str):
            raise ConfigurationError("requires-python must be a string")
        try:
            compatible = SpecifierSet(value).contains(current, prereleases=True)
        except InvalidSpecifier as error:
            raise ConfigurationError(
                f"Invalid requires-python constraint: {error}"
            ) from error
        if not compatible:
            raise ConfigurationError(
                "Cannot evaluate dependency markers because uv must select a "
                "different target Python"
            )
    return {key: str(value) for key, value in environment.items()}


def package_source_root() -> Path | None:
    candidate = Path(__file__).resolve().parents[3]
    pyproject = candidate / "pyproject.toml"
    if not pyproject.is_file():
        return None
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError:
        return None
    if data.get("project", {}).get("name") != "marimo-studio":
        return None
    return candidate


def _bootstrap_requirements(
    target: EnvironmentTarget,
    *,
    project_metadata: dict[str, object] | None,
) -> _BootstrapEnvironment:
    notebook_metadata = _read_target_notebook_metadata(target.notebook) or {}
    providers = _target_providers(target)
    marker_environment = _target_marker_environment(
        notebook_metadata,
        project_metadata,
        tuple(sorted(providers)),
    )
    requirements = bootstrap_launch_requirements(
        studio_requirement=f"marimo-studio=={_package_version()}",
        providers=providers,
        builtin_requirements=BUILTIN_PROVIDER_REQUIREMENTS,
        notebook_metadata=notebook_metadata,
        project_metadata=project_metadata,
        marker_environment=marker_environment,
    )
    documents = (
        (notebook_metadata,)
        if project_metadata is None
        else (notebook_metadata, project_metadata)
    )
    uses_declared_source = any(
        uses_dependency_source(
            dependency_constraint(document, Requirement(value).name),
            marker_environment=marker_environment,
        )
        for value in requirements
        for document in documents
    )
    return _BootstrapEnvironment(
        requirements,
        marker_environment,
        uses_declared_source,
    )


def provider_bootstrap_required(target: EnvironmentTarget) -> bool:
    """Return whether configured providers require environment re-entry."""
    if os.environ.get(SANDBOX_ENV) == "1" or _runs_in_pixi_workspace(target):
        return False
    root = environment_root(target)
    project_metadata = _project_metadata(root)
    selected_project = (
        project_metadata if _declares_project_environment(project_metadata) else None
    )
    bootstrap = _bootstrap_requirements(
        target,
        project_metadata=selected_project,
    )
    return bootstrap.uses_declared_source or any(
        not _installed_requirement_satisfies(value)
        for value in bootstrap.launch_requirements
    )


@contextmanager
def _live_diagnostics(path: Path, relay: Callable[[TextIO], None]) -> Generator[None]:
    stopped = Event()
    failures: list[BaseException] = []

    def follow() -> None:
        try:
            with path.open(encoding="utf-8", errors="replace") as source:
                while True:
                    terminal = stopped.is_set()
                    batch = StringIO()
                    while batch.tell() < 64 * 1024:
                        position = source.tell()
                        line = source.readline()
                        if not line:
                            break
                        if not line.endswith("\n") and not terminal:
                            source.seek(position)
                            break
                        batch.write(line)
                    full_batch = batch.tell() >= 64 * 1024
                    if batch.tell():
                        batch.seek(0)
                        relay(batch)
                    if full_batch:
                        continue
                    if terminal:
                        return
                    stopped.wait(0.1)
        except BaseException as error:
            failures.append(error)

    worker = Thread(target=follow, name="studio-diagnostics")
    worker.start()
    try:
        yield
    finally:
        stopped.set()
        worker.join()
        if failures and sys.exc_info()[0] is None:
            raise failures[0]


def _run_command(
    command: list[str],
    child_env: dict[str, str],
    capture_result: bool,
    diagnostic_stream: Callable[[TextIO], None] | None,
    process_stream: Callable[[TextIO], None] | None,
) -> EnvironmentRunResult:
    if not capture_result and diagnostic_stream is None and process_stream is None:
        return EnvironmentRunResult(_wait_for(command, child_env))
    with ExitStack() as stack:
        directory = Path(
            stack.enter_context(
                tempfile.TemporaryDirectory(prefix="marimo-studio-cli-")
            )
        )
        result_channel = directory / "result"
        diagnostic_channel = directory / "diagnostics"
        if capture_result:
            result_channel.touch()
            child_env[_RESULT_CHANNEL_ENV] = str(result_channel)
        if diagnostic_stream is not None:
            diagnostic_channel.touch()
            child_env[_DIAGNOSTIC_CHANNEL_ENV] = str(diagnostic_channel)
        stdout = (
            stack.enter_context(
                tempfile.TemporaryFile(
                    mode="w+t",
                    encoding="utf-8",
                    errors="replace",
                )
            )
            if capture_result
            else None
        )
        stderr = stack.enter_context(
            tempfile.TemporaryFile(
                mode="w+t",
                encoding="utf-8",
                errors="replace",
            )
        )
        if diagnostic_stream is not None:
            live = _live_diagnostics(diagnostic_channel, diagnostic_stream)
        else:
            live = nullcontext()
        with live:
            returncode = _wait_for(command, child_env, stdout=stdout, stderr=stderr)
        captured_result = (
            result_channel.read_text(encoding="utf-8") if capture_result else ""
        )
        if process_stream is not None:
            for output in (stdout, stderr):
                if output is None:
                    continue
                output.seek(0)
                process_stream(output)
        return EnvironmentRunResult(returncode, captured_result)


def _wait_for(
    command: list[str],
    child_env: dict[str, str],
    *,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Run the child CLI to its exit, passing on SIGINT and SIGTERM.

    The child owns the processes and files it starts, so the parent sends it
    each signal it receives and keeps waiting. The child then releases them
    before the parent removes the channel folder.
    """
    process: subprocess.Popen[bytes] | None = None
    received: list[int] = []

    def forward(number: int, _frame: object) -> None:
        if process is None:
            received.append(number)
        else:
            process.send_signal(number)

    previous = {number: signal.signal(number, forward) for number in _FORWARDED_SIGNALS}
    try:
        with subprocess.Popen(
            command, env=child_env, stdout=stdout, stderr=stderr
        ) as process:
            # Signals that arrived before the child started reach it now.
            for number in received:
                process.send_signal(number)
            return process.wait()
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def environment_command(
    target: EnvironmentTarget,
    args: list[str],
    *,
    quiet: bool = False,
    uv: str = "uv",
    child_env: Mapping[str, str] | None = None,
) -> list[str]:
    """Build the uv command for a notebook environment.

    ``uv`` is the executable that starts the command. The default spells the
    command a person runs.
    """
    command = [uv, "run"]
    if quiet:
        command.append("--quiet")
    root = environment_root(target)
    project_metadata = _project_metadata(root)
    compose_project = _declares_project_environment(project_metadata)
    if compose_project:
        command.extend(["--project", str(root)])
        if (root / "uv.lock").is_file():
            command.append("--frozen")
    source_root = package_source_root()
    bootstrap = _bootstrap_requirements(
        target,
        project_metadata=project_metadata if compose_project else None,
    )
    launch_requirements = bootstrap.launch_requirements
    marker_environment = bootstrap.marker_environment
    documents = (_read_target_notebook_metadata(target.notebook) or {},)
    if compose_project:
        assert project_metadata is not None
        documents += (project_metadata,)
    flags = _notebook_environment_flags(
        target.notebook,
        launch_requirements,
        compose_project=compose_project,
        marker_environment=marker_environment,
    )
    if marker_environment is not None:
        while "--python" in flags:
            index = flags.index("--python")
            del flags[index : index + 2]
        flags = ["--python", sys.executable, *flags]
    if compose_project:
        assert project_metadata is not None
        for value in launch_requirements:
            distribution = canonicalize_name(Requirement(value).name)
            constraint = dependency_constraint(project_metadata, distribution)
            if constraint.source_owned and not uses_dependency_source(
                constraint,
                marker_environment=marker_environment,
            ):
                flags.extend(["--no-sources-package", distribution])
    local_source = (
        ["--with-editable", str(source_root)]
        if source_root is not None
        else _invoking_source(invoking_studio())
    )
    use_invoking_studio = bool(local_source) and allows_source_checkout(
        _package_version(),
        (studio_dependency_constraint(document) for document in documents),
        marker_environment=marker_environment,
    )
    if use_invoking_studio:
        flags.extend(local_source)
    export = invoking_distribution(_EXPORT_DISTRIBUTION)
    if export is not None:
        export_version = Version(export.version)
        project_export = (
            dependency_constraint(project_metadata, export.name)
            if compose_project and project_metadata is not None
            else None
        )
        if project_export is not None and not allows_source_checkout(
            export_version,
            (project_export,),
            marker_environment=marker_environment,
        ):
            project_source = _resolved_project_export(
                command,
                flags,
                child_env,
                requires_direct_reference=project_export.source_owned
                or any(value.url is not None for value in project_export.requirements),
            )
            flags.extend(
                [
                    "--no-sync",
                    "--no-sources-package",
                    _EXPORT_DISTRIBUTION,
                    *project_source,
                ]
            )
        elif use_invoking_studio and (source := _invoking_source(export)):
            if allows_source_checkout(
                export_version,
                (
                    dependency_constraint(document, export.name)
                    for document in documents
                ),
                marker_environment=marker_environment,
            ):
                flags.extend(source)
            else:
                # The editable Studio can bring a uv workspace source of its own.
                flags.extend(["--no-sources-package", _EXPORT_DISTRIBUTION])
    command.extend(flags)
    command.extend(["--", *args])
    return command


def _resolved_project_export(
    project: list[str],
    flags: list[str],
    env: Mapping[str, str] | None,
    *,
    requires_direct_reference: bool,
) -> list[str]:
    # Sync with the project's sources before suppressing the workspace source
    # for marimo-export in the provider overlay.
    python = flags[flags.index("--python") + 1] if "--python" in flags else None
    selected_python = ["--python", python] if python is not None else []
    resolved = subprocess.run(
        [
            *project,
            *selected_python,
            "--",
            "python",
            "-I",
            "-c",
            "import json; from importlib.metadata import distribution; "
            "package = distribution('marimo-export'); "
            "recorded = package.read_text('direct_url.json'); "
            "print(json.dumps([package.version, recorded]))",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if resolved.returncode == 0:
        try:
            package_version, recorded = json.loads(resolved.stdout)
        except (ValueError, TypeError):
            pass
        else:
            package = distribution_source(
                _EXPORT_DISTRIBUTION, package_version, recorded
            )
            if source := _invoking_source(package):
                return source
            if not requires_direct_reference:
                return ["--with", package.requirement]
    raise DependencyError(
        "Could not carry the project's marimo-export source into the provider "
        "environment. Install Studio with the view's provider requirements in "
        "the project and run the command through `uv run marimo-studio` there."
    )


def _with_requirement(value: str) -> str:
    """Spell a local path requirement as the file URL that `uv --with` accepts."""
    try:
        parsed = Requirement(value)
    except InvalidRequirement:
        source = value.partition(" ;")[0]
    else:
        if parsed.url is None:
            return value
        source = parsed.url
    if Path(source).is_absolute():
        replacement = Path(source).as_uri()
    elif source.startswith("file:"):
        replacement = source.replace(",", "%2C")
    else:
        return value
    return value.replace(source, replacement, 1)


def _replace_requirement(
    project: MutableMapping[str, object],
    name: str,
    value: str,
) -> None:
    dependencies = project.get("dependencies")
    if dependencies is None:
        dependencies = []
        project["dependencies"] = dependencies
    if not isinstance(dependencies, list):
        raise ConfigurationError("PEP 723 dependencies must be an array of strings")
    matches = []
    for index, dependency in enumerate(dependencies):
        try:
            dependency_name = Requirement(str(dependency)).name
        except InvalidRequirement:
            continue
        if canonicalize_name(dependency_name) == canonicalize_name(name):
            matches.append(index)
    if matches:
        dependencies[matches[0]] = value
        for index in reversed(matches[1:]):
            del dependencies[index]
        return
    dependencies.append(value)


def _uv_settings(project: Mapping[str, object]) -> Mapping[str, object]:
    tool = project.get("tool")
    uv = tool.get("uv") if isinstance(tool, Mapping) else None
    return uv if isinstance(uv, Mapping) else {}


def _remove_dependency_source(
    project: MutableMapping[str, object],
    name: str,
) -> None:
    sources = _uv_settings(project).get("sources")
    if not isinstance(sources, MutableMapping):
        return
    normalized = canonicalize_name(name)
    for source_name in tuple(sources):
        if canonicalize_name(str(source_name)) == normalized:
            del sources[source_name]


def _requirement_lines(
    project: Mapping[str, object], notebook: Path
) -> tuple[str, ...]:
    """Return the notebook's dependencies with `[tool.uv.sources]` applied.

    A git, path, or URL source becomes a direct reference. A path becomes a
    file URL, and a relative path resolves against the notebook's folder.
    """
    dependencies = project.get("dependencies") or []
    if not isinstance(dependencies, list):
        raise ConfigurationError("PEP 723 dependencies must be an array of strings")
    lines = [str(dependency) for dependency in dependencies]
    sources = _uv_settings(project).get("sources")
    if not isinstance(sources, Mapping):
        return tuple(lines)
    for name, source in sources.items():
        if not isinstance(source, Mapping):
            continue
        index = next(
            (
                position
                for position, line in enumerate(lines)
                if line == name or line.startswith(tuple(f"{name}{c}" for c in "=<>~"))
            ),
            None,
        )
        if index is None:
            continue
        if "git" in source:
            reference = source.get("rev") or source.get("branch") or source.get("tag")
            url = f"git+{source['git']}"
            direct = f"{name} @ {url}@{reference}" if reference else f"{name} @ {url}"
        elif "path" in source:
            path = Path(str(source["path"]))
            if not path.is_absolute():
                path = Path(os.path.normpath(notebook.parent / path))
            direct = f"{name} @ {path.as_uri()}"
        elif "url" in source:
            direct = f"{name} @ {source['url']}"
        else:
            continue
        marker = source.get("marker")
        lines[index] = f"{direct}; {marker}" if marker else direct
    return tuple(lines)


def _notebook_environment_flags(
    notebook: Path,
    launch_requirements: tuple[str, ...],
    *,
    compose_project: bool,
    marker_environment: MarkerEnvironment | None,
) -> list[str]:
    """Return self-contained `uv run` flags for the notebook's PEP 723 metadata.

    The launch requirements replace the notebook's own entries for the same
    distributions. A dependency source stays active only where it applies to
    the selected requirement. With ``compose_project`` the flags add to the
    surrounding project's environment instead of an isolated one.
    """
    project: dict[str, object] = copy.deepcopy(
        _read_target_notebook_metadata(notebook) or {}
    )
    resolved = replace_studio_launch_requirement(
        launch_requirements,
        (studio_dependency_constraint(project),),
        marker_environment=marker_environment,
    )
    for requirement in resolved:
        name = canonicalize_name(Requirement(requirement).name)
        constraint = dependency_constraint(project, name)
        source_active = uses_dependency_source(
            constraint,
            marker_environment=marker_environment,
        )
        if name == _STUDIO_DISTRIBUTION:
            if source_active:
                _replace_requirement(project, name, requirement)
            else:
                set_package_requirement(project, requirement)
            continue
        if not source_active:
            _remove_dependency_source(project, name)
        _replace_requirement(
            project,
            name,
            effective_dependency_requirement(
                requirement,
                (constraint,),
                marker_environment=marker_environment,
            ),
        )
    requirements = _requirement_lines(project, notebook)
    flags = [] if compose_project else ["--isolated", "--no-project"]
    flags.append("--compile-bytecode")
    for requirement in requirements:
        flags.extend(["--with", _with_requirement(requirement)])
    if not requirements:
        # uv may reuse a cached environment for an empty requirement set.
        flags.append("--refresh")
    python = project.get("requires-python")
    if isinstance(python, str):
        flags.extend(["--python", python])
    elif not compose_project:
        flags.extend(["--python", platform.python_version()])
    flags.extend(_index_flags(project))
    return flags


def _index_flags(project: Mapping[str, object]) -> list[str]:
    """The `uv run` flags for the package indexes `[tool.uv]` names."""
    flags: list[str] = []
    settings = _uv_settings(project)
    index_url = settings.get("index-url")
    if isinstance(index_url, str):
        flags.extend(["--index-url", index_url])
    extra_index_urls = settings.get("extra-index-url")
    if isinstance(extra_index_urls, list):
        for url in extra_index_urls:
            flags.extend(["--extra-index-url", str(url)])
    indexes = settings.get("index")
    if isinstance(indexes, list):
        for index in indexes:
            if isinstance(index, Mapping) and "url" in index:
                flags.extend(["--index", str(index["url"])])
    return flags


def script_dependencies(notebook: Path) -> tuple[str, ...] | None:
    """The dependencies of the notebook's PEP 723 script block, or None when
    the block lists none."""
    values = (_read_target_notebook_metadata(notebook) or {}).get("dependencies")
    if not isinstance(values, list):
        return None
    return tuple(str(value) for value in values)


def script_environment_required(target: EnvironmentTarget) -> bool:
    """Whether a command that inspects the notebook's packages must re-enter
    the environment uv builds from its PEP 723 script block, the one that
    runs its kernel."""
    if os.environ.get(SANDBOX_ENV) == "1" or _runs_in_pixi_workspace(target):
        return False
    return script_dependencies(target.notebook) is not None


def script_marimo_command(notebook: Path) -> tuple[str, ...] | None:
    """The command that runs marimo in the environment the notebook's PEP 723
    script block declares, or None when the block lists no marimo or uv is
    missing.

    The environment holds the block's dependencies with its
    `[tool.uv.sources]` applied, under its `requires-python` and indexes.
    It leaves out marimo-studio: Studio stays out of a host it starts.
    """
    dependencies = script_dependencies(notebook)
    names = {_requirement_name(value) for value in dependencies or ()}
    if "marimo" not in names or shutil.which("uv") is None:
        return None
    project: dict[str, object] = copy.deepcopy(
        _read_target_notebook_metadata(notebook) or {}
    )
    project["dependencies"] = [
        value
        for value in dependencies or ()
        if _requirement_name(value) != _STUDIO_DISTRIBUTION
    ]
    flags = ["--isolated", "--no-project"]
    for requirement in _requirement_lines(project, notebook):
        flags.extend(["--with", _with_requirement(requirement)])
    python = project.get("requires-python")
    if isinstance(python, str):
        flags.extend(["--python", python])
    flags.extend(_index_flags(project))
    return ("uv", "run", *flags, "--", "marimo")


def marimo_command(given: tuple[str, ...] | None, notebook: Path) -> tuple[str, ...]:
    """The command that starts marimo for `notebook`: `given` when the
    person passed --marimo, otherwise marimo in the notebook's script
    environment when its PEP 723 block lists marimo, otherwise `marimo` from
    PATH. Inside the notebook's environment, which Studio re-enters, that is
    `marimo` from PATH."""
    if given is not None:
        return given
    if (
        os.environ.get(SANDBOX_ENV) != "1"
        and notebook.suffix == ".py"
        and notebook.is_file()
    ):
        script = script_marimo_command(notebook)
        if script is not None:
            return script
    return ("marimo",)


def _requirement_name(value: str) -> str | None:
    try:
        return canonicalize_name(Requirement(value).name)
    except InvalidRequirement:
        return None


def _invoking_source(installed: InvokingDistribution | None) -> list[str]:
    if installed is None:
        return []
    if installed.editable is not None:
        return ["--with-editable", str(installed.editable)]
    if installed.url is not None:
        return ["--with", _with_requirement(installed.requirement)]
    return []


def _target_providers(target: EnvironmentTarget) -> dict[str, tuple[Path, ...]]:
    """Map each provider the target needs to the view manifests selecting it."""
    providers: dict[str, tuple[Path, ...]] = {
        provider: ()
        for provider in (
            target.provider_ids
            if isinstance(target, _ProviderEnvironmentTarget)
            else ()
        )
    }
    if isinstance(target, StudioWorkspace):
        views = tuple(target.views.values())
    else:
        definition = discover_studio_definition(target.notebook)
        if definition is None:
            return providers
        views = tuple(discover_views(definition.locations).values())
    for view in views:
        providers[view.provider] = (*providers.get(view.provider, ()), view.manifest)
    return providers


def run_in_notebook_environment(
    target: EnvironmentTarget,
    args: list[str],
    *,
    capture_result: bool = False,
    diagnostic_stream: Callable[[TextIO], None] | None = None,
    process_stream: Callable[[TextIO], None] | None = None,
) -> EnvironmentRunResult:
    """Re-enter the CLI through the notebook's Python environment."""
    child_env = os.environ.copy()
    child_env[SANDBOX_ENV] = "1"
    for name in _ACTIVATION_ENV:
        child_env.pop(name, None)
    child_env.pop(_RESULT_CHANNEL_ENV, None)
    child_env.pop(_DIAGNOSTIC_CHANNEL_ENV, None)
    uv = shutil.which("uv")
    if uv is None:
        raise DependencyError(
            "uv is required to run this command in the notebook's "
            "environment. Install uv from https://docs.astral.sh/uv/, then retry."
        )
    command = environment_command(
        target,
        ["marimo-studio", *args],
        quiet=capture_result or diagnostic_stream is not None,
        uv=uv,
        child_env=child_env,
    )
    return _run_command(
        command,
        child_env,
        capture_result,
        diagnostic_stream,
        process_stream,
    )
