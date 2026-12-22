"""Check notebook, project, and view provider requirements against the runtime."""

from __future__ import annotations

import ast
import importlib.metadata
import importlib.util
import sys
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from packaging.markers import UndefinedEnvironmentName
from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

from marimo_studio._providers.host.registry import provider_registry
from marimo_studio._workspace.config import (
    discover_studio_definition,
    discover_views,
)
from marimo_studio._workspace.locations import CatalogLocations
from marimo_studio._workspace.metadata import read_notebook_metadata
from marimo_studio._workspace.python_project import (
    pixi_declarations,
    project_environment,
    project_metadata,
)
from marimo_studio.errors import (
    ConfigurationError,
    MarimoStudioError,
    WorkspaceGenerationConflictError,
)

Environment = Literal["script", "current"]
"""Where a dependency report looked: `script` is the environment uv builds
from the notebook's PEP 723 script block, which runs its kernel when Studio
starts marimo, and `current` is the Python that runs Studio."""

_MISSING_HINTS: Mapping[Environment, str] = {
    "script": "Add the package to the notebook's PEP 723 dependencies.",
    "current": (
        "Install the package in the environment that runs marimo, or list "
        "marimo and the notebook's packages in a PEP 723 script block."
    ),
}


@dataclass(frozen=True)
class DependencyIssue:
    code: str
    message: str
    hint: str | None = None


@dataclass(frozen=True)
class ImportResolution:
    module: str
    available: bool
    distributions: tuple[str, ...]
    local: bool


@dataclass(frozen=True)
class DependencyReport:
    notebook: Path
    project: Path | None
    environment: Environment
    python: str
    declarations: Mapping[str, tuple[str, ...]]
    installed: Mapping[str, str | None]
    imports: tuple[ImportResolution, ...]
    issues: tuple[DependencyIssue, ...]

    @property
    def ok(self) -> bool:
        return not self.issues

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": 1,
            "ok": self.ok,
            "notebook": str(self.notebook),
            "project": str(self.project) if self.project else None,
            "environment": self.environment,
            "python": self.python,
            "declarations": {
                key: list(value) for key, value in self.declarations.items()
            },
            "installed": dict(self.installed),
            "imports": [asdict(item) for item in self.imports],
            "issues": [
                {key: value for key, value in asdict(item).items() if value is not None}
                for item in self.issues
            ],
        }


def _requirements(values: object) -> tuple[Requirement, ...]:
    if not isinstance(values, list | tuple):
        raise ConfigurationError("Dependencies must be an array of requirements")
    result = []
    for value in values:
        if not isinstance(value, str):
            raise ConfigurationError("Dependencies must be strings")
        try:
            requirement = Requirement(value)
            active = requirement.marker is None or requirement.marker.evaluate()
        except (InvalidRequirement, UndefinedEnvironmentName) as error:
            raise ConfigurationError(f"Invalid dependency: {value}") from error
        if active:
            result.append(requirement)
    return tuple(result)


def _by_name(requirements: Iterable[Requirement]) -> dict[str, set[Requirement]]:
    result: dict[str, set[Requirement]] = {}
    for requirement in requirements:
        result.setdefault(canonicalize_name(requirement.name), set()).add(requirement)
    return result


def _installed_requirements(
    requirements: Iterable[Requirement],
    issues: list[DependencyIssue],
    installed: dict[str, str | None],
) -> dict[str, set[str]]:
    """Resolve installed dependency and extra closure without importing packages."""
    pending = list(requirements)
    visited: set[Requirement] = set()
    enabled: dict[str, set[str]] = {}
    while pending:
        requirement = pending.pop()
        if requirement in visited:
            continue
        visited.add(requirement)
        name = canonicalize_name(requirement.name)
        extras = {canonicalize_name(extra) for extra in requirement.extras}
        enabled.setdefault(name, set()).update(extras)
        try:
            distribution = importlib.metadata.distribution(name)
        except importlib.metadata.PackageNotFoundError:
            installed[name] = None
            issues.append(
                DependencyIssue("missing-distribution", f"{name} is not installed")
            )
            continue
        installed[name] = distribution.version
        if not requirement.specifier.contains(distribution.version, prereleases=True):
            issues.append(
                DependencyIssue(
                    "version-mismatch",
                    f"{requirement} excludes installed {distribution.version}",
                )
            )
        if requirement.url:
            issues.append(
                DependencyIssue(
                    "unverified-source", f"Verify the installed source for {name}"
                )
            )
        provided = {
            canonicalize_name(extra)
            for extra in distribution.metadata.get_all("Provides-Extra", [])
        }
        for extra in sorted(extras - provided):
            issues.append(
                DependencyIssue(
                    "unknown-extra", f"{name} does not provide extra {extra!r}"
                )
            )
        for dependency in distribution.requires or ():
            try:
                selected = Requirement(dependency)
                active = selected.marker is None or any(
                    selected.marker.evaluate({"extra": extra})
                    for extra in {"", *extras}
                )
            except (InvalidRequirement, UndefinedEnvironmentName):
                issues.append(
                    DependencyIssue(
                        "invalid-dependency",
                        f"{name} declares an invalid dependency: {dependency}",
                    )
                )
                continue
            if active:
                pending.append(selected)
    return enabled


def _import_resolutions(
    notebook: Path,
    project: Path | None,
    declared: set[str],
    issues: list[DependencyIssue],
) -> tuple[ImportResolution, ...]:
    try:
        tree = ast.parse(notebook.read_text(encoding="utf-8"))
    except SyntaxError as error:
        raise ConfigurationError(f"Cannot inspect notebook imports: {error}") from error
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module.split(".")[0])
    distributions = importlib.metadata.packages_distributions()
    imports = []
    for module in sorted(modules - sys.stdlib_module_names):
        local = (notebook.parent / f"{module}.py").is_file() or (
            notebook.parent / module
        ).is_dir()
        spec = importlib.util.find_spec(module)
        names = tuple(distributions.get(module, []))
        if project is not None and spec is not None and not names:
            locations = (
                (spec.origin,)
                if spec.origin is not None
                else tuple(spec.submodule_search_locations or ())
            )
            source_roots = (project, project / "src")
            local = local or any(
                Path(location).resolve() == (root / f"{module}.py").resolve()
                or Path(location).resolve().is_relative_to((root / module).resolve())
                for root in source_roots
                for location in locations
            )
        available = local or sys.modules.get(module) is not None or spec is not None
        imports.append(ImportResolution(module, available, names, local))
        if not available:
            issues.append(
                DependencyIssue(
                    "missing-import",
                    f"Import {module!r} is unavailable in this interpreter",
                )
            )
        elif not local and not any(
            canonicalize_name(name) in declared for name in names
        ):
            issues.append(
                DependencyIssue(
                    "undeclared-import",
                    f"Import {module!r} is outside the declared dependency environment",
                )
            )
    return tuple(imports)


def diagnose_dependencies(
    notebook: Path, environment: Environment = "current"
) -> DependencyReport:
    """Inspect project and notebook dependencies in the running interpreter,
    which is `environment`, without executing notebook cells."""
    inline = read_notebook_metadata(notebook) or {}
    owner = project_environment(notebook)
    root = owner.root if owner is not None else None
    metadata = project_metadata(root) if root is not None else None
    project = metadata.get("project", {}) if metadata else {}
    conda_packages: frozenset[str] = frozenset()
    if owner is not None and owner.manager == "pixi":
        project_values, conda_packages = pixi_declarations(owner)
    else:
        project_values = (
            project.get("dependencies", ()) if isinstance(project, Mapping) else ()
        )
    declarations = {
        "notebook": _requirements(inline.get("dependencies", ())),
        "project": _requirements(project_values),
    }
    issues: list[DependencyIssue] = []
    # pixi workspaces also install conda packages, which PyPI requirements in
    # the notebook cannot be compared with.
    if owner is not None and owner.manager == "uv" and "dependencies" in inline:
        sandbox, owning = (
            _by_name(declarations[key]) for key in ("notebook", "project")
        )
        for name in sorted(sandbox.keys() | owning.keys()):
            if sandbox.get(name, set()) != owning.get(name, set()):
                issues.append(
                    DependencyIssue(
                        "metadata-drift",
                        f"{name}: project and notebook requirements differ",
                    )
                )
    providers: list[str] = []
    registry = provider_registry()
    try:
        definition = discover_studio_definition(notebook)
    except (ConfigurationError, WorkspaceGenerationConflictError) as error:
        issues.append(DependencyIssue(error.code, str(error)))
        definition = None
    try:
        locations = (
            definition.locations
            if definition is not None
            else CatalogLocations.default(notebook)
        )
        views = discover_views(locations)
    except ConfigurationError as error:
        issue = DependencyIssue(error.code, str(error))
        if issue not in issues:
            issues.append(issue)
        views = {}
    for view in views.values():
        try:
            requirement = registry.get(view.provider).requirement
        except MarimoStudioError as error:
            issues.append(
                DependencyIssue("provider-unavailable", f"{view.provider}: {error}")
            )
            continue
        if requirement not in providers:
            providers.append(requirement)
    declarations["providers"] = _requirements(providers)
    installed: dict[str, str | None] = {}
    authored_requirements = (*declarations["project"], *declarations["notebook"])
    # The script environment holds the notebook's own requirements. The
    # project around it can still declare Studio and the views' providers.
    script = environment == "script"
    authored = _installed_requirements(
        declarations["notebook"] if script else authored_requirements,
        issues,
        installed,
    )
    declaring = (
        _installed_requirements(authored_requirements, [], {}) if script else authored
    )
    for requirement in declarations["providers"]:
        name = canonicalize_name(requirement.name)
        extras = {canonicalize_name(extra) for extra in requirement.extras}
        if name not in declaring or not extras.issubset(declaring[name]):
            issues.append(
                DependencyIssue(
                    "undeclared-provider",
                    f"Declare {requirement} in the notebook or project environment",
                )
            )
    provided = _installed_requirements(declarations["providers"], issues, installed)
    if script:
        # Studio and its providers run the check here and stay out of the
        # kernel `open` starts.
        declared = set(
            _installed_requirements(
                (
                    requirement
                    for requirement in declarations["notebook"]
                    if canonicalize_name(requirement.name) != "marimo-studio"
                ),
                [],
                {},
            )
        )
    else:
        declared = (
            set(authored)
            | set(provided)
            | {canonicalize_name(name) for name in conda_packages}
        )
        if isinstance(project, Mapping) and isinstance(project.get("name"), str):
            declared.add(canonicalize_name(project["name"]))
    imports = _import_resolutions(notebook, root, declared, issues)
    issues = [
        DependencyIssue(issue.code, issue.message, _MISSING_HINTS[environment])
        if issue.code in {"missing-distribution", "missing-import"}
        else issue
        for issue in issues
    ]
    return DependencyReport(
        notebook=notebook,
        project=owner.manifest if owner is not None else None,
        environment=environment,
        python=sys.executable,
        declarations={
            source: tuple(map(str, values)) for source, values in declarations.items()
        },
        installed=installed,
        imports=imports,
        issues=tuple(dict.fromkeys(issues)),
    )
