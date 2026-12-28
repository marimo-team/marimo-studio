"""Enforce Python package dependency direction from source imports."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PACKAGE = Path("packages/marimo-studio/src/marimo_studio")
ROOT = "marimo_studio"
PUBLIC_MODULES = frozenset({"authoring", "errors", "view_providers"})
VIEW_PROVIDER_PACKAGE = "marimo_studio.view_providers"
PROVIDER_RECORDS = f"{VIEW_PROVIDER_PACKAGE}._records"
PROVIDERS = "marimo_studio._providers"
PROVIDER_HOST = f"{PROVIDERS}.host"
PROVIDER_TEST_KIT = f"{VIEW_PROVIDER_PACKAGE}.testing"
BUILTIN_PROVIDERS = f"{PROVIDERS}.builtin"
# Built-in providers import only the public provider SDK, their own package, and
# the shared libraries listed here, so each can move into its own distribution.
BUILTIN_SHARED_LIBRARIES = {
    "_deno": frozenset({"deno_obsnotebook", "deno_react", "deno_svelte"}),
    "_typeset": frozenset({"latex", "typst"}),
}
# Core built-in providers ship with Studio and may also use these core modules.
CORE_BUILTIN_PROVIDERS = {
    "vanilla": (
        "marimo_studio._filesystem",
        "marimo_studio.errors",
        "marimo_studio.view_providers._css_resources",
        "marimo_studio.view_providers._document",
        "marimo_studio.view_providers._targets",
    ),
}
PROTOCOL = "marimo_studio._protocol"
PROTOCOL_MARKER = "# Do not edit. Regenerate with `pnpm protocol:generate`."
COMPOSITION = "marimo_studio._composition"
# Attaches to a marimo host and composes its capabilities and renders, for
# every root that serves or reads one.
ATTACH = "marimo_studio._attach"
# marimo's server loads this package from its entry points and runs Studio
# inside its own process, so it names adapters as `_composition` does.
MARIMO_SERVER = "marimo_studio._marimo_server"
COMPOSITION_ROOTS = (COMPOSITION, ATTACH, MARIMO_SERVER)
SERVING = "marimo_studio._serving"
HOST = "marimo_studio._host"
UPSTREAM = "marimo_studio._upstream"
GATEWAY = "marimo_studio._gateway"
CAPABILITIES = "marimo_studio._capabilities"
WORKSPACE_API = "marimo_studio._workspace_api"
RENDERS = "marimo_studio._renders"
FILESYSTEM = "marimo_studio._filesystem"
PROCESSES = "marimo_studio._processes"
NOTEBOOK = "marimo_studio._notebook"
WORKSPACE = "marimo_studio._workspace"
ARTIFACTS = "marimo_studio._artifacts"
VIEWS = "marimo_studio._views"
PROJECTIONS = f"{VIEWS}.projections"
VALIDATION = f"{VIEWS}.validation"
DELIVERY = "marimo_studio._delivery"
PAGES = f"{DELIVERY}.pages"
CLI = "marimo_studio._cli"
NOTEBOOK_RUNNER = f"{NOTEBOOK}.host_runner"
ERRORS = "marimo_studio.errors"
AUTHORING = "marimo_studio.authoring"

OWNER_DEPENDENCIES = {
    ROOT: (f"{NOTEBOOK}.records", f"{NOTEBOOK}.inspection"),
    PROTOCOL: (),
    ERRORS: (),
    AUTHORING: (
        COMPOSITION,
        DELIVERY,
        NOTEBOOK,
        PROCESSES,
        f"{HOST}.notebooks",
        f"{UPSTREAM}.port",
        VIEWS,
        WORKSPACE,
        ERRORS,
        VIEW_PROVIDER_PACKAGE,
    ),
    HOST: (PROTOCOL,),
    FILESYSTEM: (ERRORS,),
    PROCESSES: (),
    UPSTREAM: (PROTOCOL, HOST, PROCESSES, FILESYSTEM),
    CAPABILITIES: (PROTOCOL, HOST, f"{UPSTREAM}.port"),
    NOTEBOOK: (FILESYSTEM, ERRORS),
    NOTEBOOK_RUNNER: (
        f"{NOTEBOOK}.cell_refs",
        f"{NOTEBOOK}.ports",
        f"{NOTEBOOK}.records",
        PROTOCOL,
        HOST,
        f"{CAPABILITIES}.values.port",
        f"{UPSTREAM}.port",
        ERRORS,
    ),
    f"{NOTEBOOK}.ports": (f"{NOTEBOOK}.records",),
    f"{NOTEBOOK}.records": (ERRORS,),
    VIEWS: (
        ARTIFACTS,
        FILESYSTEM,
        f"{HOST}.notebooks",
        f"{HOST}.values",
        f"{NOTEBOOK}.inspection",
        f"{NOTEBOOK}.records",
        PROCESSES,
        PROVIDER_HOST,
        f"{PROVIDERS}.regions",
        WORKSPACE,
        VIEW_PROVIDER_PACKAGE,
        ERRORS,
    ),
    PROJECTIONS: (
        f"{HOST}.references",
        f"{HOST}.values",
        f"{NOTEBOOK}.records",
        f"{NOTEBOOK}.ports",
        f"{WORKSPACE}.models",
        f"{VIEW_PROVIDER_PACKAGE}._artifact_sites",
        PROVIDER_RECORDS,
        f"{VIEW_PROVIDER_PACKAGE}._targets",
        ERRORS,
    ),
    VALIDATION: (
        f"{NOTEBOOK}.inspection",
        f"{NOTEBOOK}.ports",
        f"{NOTEBOOK}.records",
        f"{PAGES}.assets",
        PROCESSES,
        PROJECTIONS,
        f"{VIEWS}.project_inspection",
        f"{VIEWS}.revisions",
        WORKSPACE,
        f"{VIEW_PROVIDER_PACKAGE}._artifact_sites",
        ERRORS,
    ),
    WORKSPACE: (FILESYSTEM, PROCESSES, HOST, VIEW_PROVIDER_PACKAGE, ERRORS),
    ARTIFACTS: (
        FILESYSTEM,
        PROCESSES,
        HOST,
        WORKSPACE,
        VIEW_PROVIDER_PACKAGE,
        f"{PROVIDER_HOST}.identity",
        ERRORS,
    ),
    VIEW_PROVIDER_PACKAGE: (
        FILESYSTEM,
        f"{HOST}.grant",
        f"{HOST}.references",
        f"{NOTEBOOK}.records",
        PROCESSES,
        ERRORS,
    ),
    PROVIDER_RECORDS: (
        f"{FILESYSTEM}.paths",
        f"{HOST}.grant",
        f"{NOTEBOOK}.records",
        f"{PROCESSES}.operation",
    ),
    f"{VIEW_PROVIDER_PACKAGE}._artifact_sites": (
        PROVIDER_RECORDS,
        f"{HOST}.references",
        f"{HOST}.values",
    ),
    f"{VIEW_PROVIDER_PACKAGE}._targets": (f"{HOST}.references", f"{HOST}.values"),
    PROVIDER_HOST: (
        FILESYSTEM,
        PROCESSES,
        HOST,
        VIEW_PROVIDER_PACKAGE,
        f"{PROVIDERS}.regions",
        ERRORS,
    ),
    f"{PROVIDER_HOST}.identity": (),
    f"{PROVIDERS}.regions": (
        f"{HOST}.references",
        f"{VIEW_PROVIDER_PACKAGE}._artifact_sites",
        PROVIDER_RECORDS,
    ),
    PAGES: (
        f"{HOST}.grant",
        f"{HOST}.values",
        f"{PROTOCOL}.browser",
        f"{WORKSPACE}.metadata",
        VIEW_PROVIDER_PACKAGE,
        ERRORS,
    ),
    WORKSPACE_API: (
        PROTOCOL,
        f"{HOST}.notebooks",
        ARTIFACTS,
        FILESYSTEM,
        PROCESSES,
        VIEWS,
        WORKSPACE,
        ERRORS,
        VIEW_PROVIDER_PACKAGE,
        PROVIDER_HOST,
    ),
    RENDERS: (
        PROTOCOL,
        HOST,
        UPSTREAM,
        CAPABILITIES,
        ARTIFACTS,
        f"{FILESYSTEM}.files",
        PROCESSES,
        VIEWS,
        WORKSPACE,
        WORKSPACE_API,
        ERRORS,
        VIEW_PROVIDER_PACKAGE,
        PROVIDER_HOST,
    ),
    GATEWAY: (
        PROTOCOL,
        HOST,
        UPSTREAM,
        ARTIFACTS,
        PAGES,
        f"{DELIVERY}.published",
        VIEWS,
        WORKSPACE,
        WORKSPACE_API,
        RENDERS,
        ERRORS,
    ),
}
PORT_DEPENDENCIES = (PROTOCOL, HOST)
OWNED_LIBRARIES = {
    "starlette": (GATEWAY, MARIMO_SERVER),
    "uvicorn": (SERVING,),
    "httpx": (f"{UPSTREAM}.marimo", f"{DELIVERY}.view_host"),
    "marimo_export.host": (
        *COMPOSITION_ROOTS,
        f"{HOST}.adapter",
        f"{UPSTREAM}.connection",
        f"{UPSTREAM}.discovery",
        f"{UPSTREAM}.marimo",
        f"{CAPABILITIES}.lens.client",
        f"{CAPABILITIES}.media.client",
        f"{CAPABILITIES}.values.client",
        f"{CAPABILITIES}.widgets.client",
        f"{DELIVERY}.recording",
        f"{DELIVERY}.view_host",
    ),
}
READ_PROGRAM = "marimo_export.host.program"
UNOWNED_TASKS = frozenset({"asyncio.create_task", "asyncio.ensure_future"})


def _module(path: Path) -> str:
    parts = list(path.relative_to(PACKAGE).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(("marimo_studio", *parts))


def _import_base(current: str, path: Path, node: ast.ImportFrom) -> str:
    if node.level == 0:
        return node.module or ""
    package = current.split(".")
    if path.name != "__init__.py":
        package.pop()
    package = package[: len(package) - (node.level - 1)]
    if node.module:
        package.extend(node.module.split("."))
    return ".".join(package)


def _canonical(name: str, modules: set[str]) -> str | None:
    while name and name not in modules:
        name = name.rpartition(".")[0]
    return name if name in modules else None


def _source_imports(module: str, path: Path, tree: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = _import_base(module, path, node)
            names.update(f"{base}.{alias.name}" for alias in node.names)
    return names


def _direct_dependencies(module: str, names: set[str], modules: set[str]) -> set[str]:
    return {
        target
        for name in names
        if (target := _canonical(name, modules)) is not None and target != module
    }


def _initializers(module: str, dependencies: set[str], modules: set[str]) -> set[str]:
    initializers: set[str] = set()
    for target in dependencies:
        parts = target.split(".")
        for size in range(2, len(parts)):
            package = ".".join(parts[:size])
            if package in modules and not _under(module, package):
                initializers.add(package)
    return initializers


def _transparent_initializer(tree: ast.Module) -> bool:
    return not tree.body or (
        len(tree.body) == 1 and ast.get_docstring(tree) is not None
    )


def _components(graph: dict[str, set[str]]) -> tuple[tuple[str, ...], ...]:
    indices: dict[str, int] = {}
    lowlinks: dict[str, int] = {}
    stack: list[str] = []
    stacked: set[str] = set()
    found: list[tuple[str, ...]] = []

    def visit(module: str) -> None:
        indices[module] = lowlinks[module] = len(indices)
        stack.append(module)
        stacked.add(module)
        for dependency in graph[module]:
            if dependency not in indices:
                visit(dependency)
                lowlinks[module] = min(lowlinks[module], lowlinks[dependency])
            elif dependency in stacked:
                lowlinks[module] = min(lowlinks[module], indices[dependency])
        if lowlinks[module] != indices[module]:
            return
        component: list[str] = []
        while True:
            dependency = stack.pop()
            stacked.remove(dependency)
            component.append(dependency)
            if dependency == module:
                break
        found.append(tuple(sorted(component)))

    for module in sorted(graph):
        if module not in indices:
            visit(module)
    return tuple(found)


def _under(module: str, prefix: str) -> bool:
    return module == prefix or module.startswith(f"{prefix}.")


def _matches(module: str, prefixes: tuple[str, ...]) -> bool:
    return any(_under(module, prefix) for prefix in prefixes)


def _host_unit(module: str) -> str | None:
    if _under(module, UPSTREAM):
        return UPSTREAM
    if module.startswith(f"{CAPABILITIES}."):
        return ".".join(module.split(".")[:3])
    return None


def _owner_violation(module: str, dependency: str) -> str | None:
    owner = max(
        (
            owner
            for owner in OWNER_DEPENDENCIES
            if module == owner or (owner != ROOT and _under(module, owner))
        ),
        key=len,
        default=None,
    )
    if module == PROVIDER_TEST_KIT:
        owner = None
    unit = _host_unit(module)
    target_unit = _host_unit(dependency)
    allowed = OWNER_DEPENDENCIES[owner] if owner is not None else ()
    if unit and module == f"{unit}.port":
        allowed = PORT_DEPENDENCIES
    elif owner and owner != ROOT:
        allowed = (*allowed, owner)

    if _under(dependency, GATEWAY) and not _matches(
        module, (GATEWAY, *COMPOSITION_ROOTS)
    ):
        return "gateway import"
    if _under(dependency, CLI) and not _under(module, CLI):
        return "CLI import"
    if dependency == NOTEBOOK_RUNNER and module != COMPOSITION:
        return "notebook runner import"
    if (
        _under(dependency, VALIDATION)
        and _under(module, VIEWS)
        and not _under(module, VALIDATION)
    ):
        return "view validation import"
    if (
        unit
        and target_unit
        and target_unit != unit
        and _under(unit, CAPABILITIES)
        and _under(target_unit, CAPABILITIES)
    ):
        return "capability coupling"
    if (
        target_unit
        and target_unit != unit
        and not _matches(module, COMPOSITION_ROOTS)
        and dependency not in {target_unit, f"{target_unit}.port"}
    ):
        return "host unit private import"
    if owner and not _matches(dependency, allowed):
        return "owner dependency"
    if _under(dependency, AUTHORING) and not _matches(
        module, (AUTHORING, PROVIDER_TEST_KIT)
    ):
        return "public authoring import"
    if _under(dependency, PROVIDER_TEST_KIT) and not _under(module, PROVIDER_TEST_KIT):
        return "provider test kit import"
    if _under(dependency, BUILTIN_PROVIDERS) and not _under(module, BUILTIN_PROVIDERS):
        return "built-in provider import"
    return None


def _source_violations(module: str, imports: set[str], tree: ast.AST) -> list[str]:
    failures: list[str] = []
    marimo = sorted(name for name in imports if _under(name, "marimo"))
    if marimo:
        failures.append(f"marimo import: {module} imports " + ", ".join(marimo))
    for library, owners in OWNED_LIBRARIES.items():
        if not _matches(module, owners) and any(
            _under(name, library) and not _under(name, READ_PROGRAM) for name in imports
        ):
            failures.append(f"{library} outside its owners: {module}")
    if module in (
        CAPABILITIES,
        ARTIFACTS,
        NOTEBOOK,
        VIEWS,
        PROVIDERS,
        PROVIDER_HOST,
        _host_unit(module),
    ) and any(_under(name, "marimo_studio") for name in imports):
        failures.append(f"import in unit package: {module}")
    if _matches(
        module, (HOST, UPSTREAM, CAPABILITIES, GATEWAY, RENDERS, WORKSPACE_API)
    ):
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and ast.unparse(node.func) in UNOWNED_TASKS:
                failures.append(
                    f"unowned task: {module} calls {ast.unparse(node.func)}"
                )
    return failures


def violations() -> tuple[str, ...]:
    path_by_module = {_module(path): path for path in sorted(PACKAGE.rglob("*.py"))}
    modules = set(path_by_module)
    trees = {
        module: ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for module, path in path_by_module.items()
    }
    # The SDK initializer re-exports its records and helpers. Its own policy
    # keeps those imports inward when Studio loads a leaf of the SDK.
    transparent = {VIEW_PROVIDER_PACKAGE}
    transparent.update(
        module
        for module, path in path_by_module.items()
        if path.name == "__init__.py" and _transparent_initializer(trees[module])
    )
    graph: dict[str, set[str]] = {}
    public_sdk = _sdk_names()
    failures: list[str] = []
    for module, path in path_by_module.items():
        parts = module.split(".")
        if (
            len(parts) > 1
            and not parts[1].startswith("_")
            and parts[1] not in PUBLIC_MODULES
        ):
            failures.append(f"public-looking root module: {module}")
        tree = trees[module]
        imports = _source_imports(module, path, tree)
        explicit = _direct_dependencies(module, imports, modules)
        implicit = _initializers(module, explicit, modules)
        graph[module] = explicit | implicit
        failures.extend(_source_violations(module, imports, tree))
        for dependency in sorted(explicit | (implicit - transparent)):
            violation = _owner_violation(module, dependency)
            if violation:
                failures.append(f"{violation}: {module} -> {dependency}")
        if _under(module, BUILTIN_PROVIDERS):
            failures.extend(
                _builtin_provider_violations(module, graph[module], imports, public_sdk)
            )
    for component in _components(graph):
        if len(component) > 1:
            failures.append("dependency cycle: " + " -> ".join(component))
    failures.extend(_generated_protocol_violations())
    return tuple(failures)


def _generated_protocol_violations() -> list[str]:
    failures: list[str] = []
    for path in sorted((PACKAGE / "_protocol").rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        head = path.read_text(encoding="utf-8").splitlines()[:3]
        if PROTOCOL_MARKER not in head:
            failures.append(f"hand-written file in the generated protocol: {path}")
    return failures


def _sdk_names() -> frozenset[str]:
    tree = ast.parse((PACKAGE / "view_providers/__init__.py").read_text("utf-8"))
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == "__all__"
                for target in node.targets
            )
            and isinstance(node.value, ast.List)
        ):
            return frozenset(
                item.value
                for item in node.value.elts
                if isinstance(item, ast.Constant) and isinstance(item.value, str)
            )
    raise RuntimeError("marimo_studio.view_providers declares no __all__")


def _builtin_provider_violations(
    module: str,
    dependencies: set[str],
    imports: set[str],
    public_sdk: frozenset[str],
) -> list[str]:
    owner = module.removeprefix(f"{BUILTIN_PROVIDERS}.").split(".")[0]
    allowed = (
        f"{BUILTIN_PROVIDERS}.{owner}",
        *(
            f"{BUILTIN_PROVIDERS}.{library}"
            for library, users in BUILTIN_SHARED_LIBRARIES.items()
            if owner in users
        ),
        *CORE_BUILTIN_PROVIDERS.get(owner, ()),
    )
    failures = [
        f"built-in provider dependency: {module} -> {dependency}"
        for dependency in sorted(dependencies)
        if dependency not in {VIEW_PROVIDER_PACKAGE, PROVIDERS, BUILTIN_PROVIDERS}
        and not _matches(dependency, allowed)
    ]
    for name in sorted(imports):
        base, _, exported = name.rpartition(".")
        if name == VIEW_PROVIDER_PACKAGE or (
            base == VIEW_PROVIDER_PACKAGE and exported not in public_sdk
        ):
            failures.append(
                f"built-in provider uses a non-public SDK import: {module} -> {name}"
            )
    return failures


def _fresh_import(module: str, bytecode: str) -> str | None:
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            "import importlib, sys; importlib.import_module(sys.argv[1])",
            module,
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
        env={**os.environ, "PYTHONPYCACHEPREFIX": bytecode},
    )
    if completed.returncode == 0:
        return None
    detail = (completed.stderr or completed.stdout).strip().splitlines()
    message = detail[-1] if detail else f"exit {completed.returncode}"
    return f"fresh import failed: {module}: {message}"


def fresh_import_violations() -> tuple[str, ...]:
    """Import every regular module in an independent package state.

    The interpreters share compiled modules in a temporary directory, so each
    dependency compiles once and the source tree stays free of bytecode.
    """
    modules = tuple(sorted(_module(path) for path in PACKAGE.rglob("*.py")))
    with (
        tempfile.TemporaryDirectory(prefix="studio-bytecode-") as bytecode,
        ThreadPoolExecutor(max_workers=min(8, len(modules))) as executor,
    ):
        failures = tuple(
            executor.map(lambda module: _fresh_import(module, bytecode), modules)
        )
    return tuple(failure for failure in failures if failure is not None)


def main() -> int:
    failures = violations()
    if not failures:
        failures = fresh_import_violations()
    if failures:
        sys.stderr.write("\n".join(failures) + "\n")
        return 1
    print("Python architecture check passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
