"""Check a view provider through the same paths Studio uses.

``check_provider`` creates a view from each of the provider's starters in a
temporary workspace, then inspects, builds, and publishes it, and runs every
render the view declares with ``values``, ``outputs``, and ``cells``. Any
problem raises ``ProviderCheckError`` with the message Studio would show.

```python
from marimo_studio.view_providers.testing import check_provider

for view in check_provider("acme-views/report"):
    assert "index.html" in {path.as_posix() for path in view.published}
```

Pass an installed provider key to run the provider the way Studio loads it,
in a separate process for installed packages. Pass a provider object to check
it in this process before it is packaged.
"""

from __future__ import annotations

import ast
import asyncio
import contextvars
import hashlib
import sys
import tempfile
from collections.abc import Collection, Coroutine, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass, field
from importlib.metadata import EntryPoint
from importlib.util import find_spec
from pathlib import Path, PurePosixPath
from typing import TypeVar, cast

from packaging.utils import canonicalize_name

from marimo_studio._artifacts.retention import ArtifactLease, lease_published_artifact
from marimo_studio._processes.operation import ProviderCancellation
from marimo_studio._providers.host.identity import (
    BUILTIN_PROVIDER_DISTRIBUTION,
)
from marimo_studio._providers.host.registry import (
    ProviderCandidate,
    ProviderRegistry,
    provider_registry,
    selected_registry,
)
from marimo_studio._views.records import (
    DiagnosticsError,
    StudioDiagnostic,
    ViewInspection,
)
from marimo_studio._views.renders import (
    RenderInputError,
    admit_render_inputs,
    canonical_values,
    run_render,
)
from marimo_studio._workspace.config import load_studio
from marimo_studio._workspace.metadata import updated_notebook_config_source
from marimo_studio._workspace.project_manifest import (
    ViewSource,
    encode_view_manifest,
)
from marimo_studio.authoring import View, open_workspace
from marimo_studio.errors import MarimoStudioError
from marimo_studio.view_providers import (
    JsonValue,
    ProjectDiagnostic,
    ProjectionKind,
    RenderRegion,
    Representation,
    ViewProvider,
)
from marimo_studio.view_providers import __all__ as sdk
from marimo_studio.view_providers._artifact_sites import literal_targets, read_sites

_Input = TypeVar("_Input")

SAMPLE_NOTEBOOK = """import marimo

app = marimo.App()


@app.cell
def summary():
    metric = 42
    report = {"total": 42, "rows": [{"name": "north", "total": 42}]}
    metric
    return metric, report


if __name__ == "__main__":
    app.run()
"""


class ProviderCheckError(AssertionError):
    """A provider check found a problem that Studio would report."""


@dataclass(frozen=True)
class CheckedRender:
    """The files one render produced from the check's notebook results.

    ``regions`` holds the regions Studio admitted, and ``warnings`` describes
    the render's warnings, including regions Studio left out.
    """

    main: PurePosixPath
    preview: PurePosixPath | None
    files: Mapping[PurePosixPath, bytes]
    media_types: Mapping[PurePosixPath, str]
    regions: tuple[RenderRegion, ...] = ()
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class CheckedView:
    """One starter that Studio created, inspected, built, published, and rendered."""

    starter: str
    documents: tuple[PurePosixPath, ...]
    published: Mapping[PurePosixPath, bytes]
    warnings: tuple[str, ...]
    renders: Mapping[PurePosixPath, CheckedRender] = field(default_factory=dict)


def _describe(item: StudioDiagnostic | ProjectDiagnostic) -> str:
    if isinstance(item, ProjectDiagnostic):
        source = item.source
        location = (
            f"{source.path.as_posix()}:{source.line}:{source.column}: "
            if source is not None
            else ""
        )
    else:
        location = (
            f"{item.path}:{item.line or 1}:{item.column or 1}: "
            if item.path is not None
            else ""
        )
    return f"{location}{item.message}" + (f" Hint: {item.hint}" if item.hint else "")


class _LoadedEntryPoint:
    def __init__(self, provider: ViewProvider) -> None:
        self._provider = provider
        self.module = type(provider).__module__
        self.value = f"{self.module}:provider"

    def load(self) -> ViewProvider:
        return self._provider


def _registry(provider: ViewProvider, key: str) -> ProviderRegistry:
    distribution, _, registration = key.partition("/")
    return ProviderRegistry(
        (
            ProviderCandidate(
                registration=registration,
                distribution=distribution,
                version="0",
                entry_point=cast(EntryPoint, cast(object, _LoadedEntryPoint(provider))),
            ),
        )
    )


def _provider_module(provider: ViewProvider | str) -> str:
    if not isinstance(provider, str):
        return type(provider).__module__
    module = provider_registry().entry_module(provider)
    if module is None:
        raise ProviderCheckError(f"{provider} is not installed.")
    return module


def _private_imports(module: str) -> tuple[str, ...]:
    """Return Studio imports outside the SDK in the package that defines ``module``."""
    package = module.partition(".")[0]
    if package == "marimo_studio":
        return ()
    if package == "__main__":
        origin = getattr(sys.modules.get("__main__"), "__file__", None)
        files: Iterable[Path] = (Path(origin),) if origin else ()
    else:
        spec = find_spec(package)
        if spec is None:
            return ()
        if spec.origin is not None:
            root = Path(spec.origin)
            files = root.parent.rglob("*.py") if root.name == "__init__.py" else (root,)
        else:
            # A namespace package has no __init__.py, only search locations.
            files = (
                path
                for location in spec.submodule_search_locations or ()
                for path in Path(location).rglob("*.py")
            )
    found: set[str] = set()
    for path in files:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                found.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                if node.module == _SDK:
                    found.update(
                        f"{_SDK}.{alias.name}"
                        for alias in node.names
                        if alias.name != "*" and alias.name not in sdk
                    )
                elif node.module == "marimo_studio":
                    found.update(f"marimo_studio.{alias.name}" for alias in node.names)
                else:
                    found.add(node.module)
    return tuple(
        sorted(
            name
            for name in found
            if name.partition(".")[0] == "marimo_studio" and name not in _PUBLIC
        )
    )


_SDK = "marimo_studio.view_providers"
_PUBLIC = frozenset({"marimo_studio", _SDK, f"{_SDK}.testing"})


def _tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if relative.parts[0] == ".artifacts" or not path.is_file():
            continue
        digest.update(relative.as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


async def _check(
    key: str,
    notebook: Path,
    values: Mapping[str, JsonValue],
    outputs: Mapping[str, Representation],
    cells: Mapping[str, Representation],
    options: Mapping[str, JsonValue],
    sources: Collection[str],
    files: Mapping[str, str],
) -> tuple[CheckedView, ...]:
    workspace = open_workspace(notebook)
    starters = [item for item in await workspace.starters() if item.provider == key]
    if not starters:
        raise ProviderCheckError(f"{key} offers no starters.")
    checked: list[CheckedView] = []
    for index, starter in enumerate(starters):
        availability = starter.availability
        if not availability.available:
            action = f" {availability.action}" if availability.action else ""
            raise ProviderCheckError(
                f"{key} is unavailable: {availability.reason}{action}"
            )
        view = await workspace.create_view(f"check-{index}", starter=starter)
        if sources:
            # The workspace names the other notebooks before a view reads them.
            notebook.write_text(
                updated_notebook_config_source(
                    notebook,
                    notebook.read_text("utf-8"),
                    lambda config: config.update(
                        sources={name: {} for name in sources}
                    ),
                ),
                encoding="utf-8",
            )
            workspace = open_workspace(notebook)
            view = workspace.view(view.name)
        project = load_studio(notebook).view(view.name)
        root = project.root
        if options or sources:
            (root / "view.toml").write_text(
                encode_view_manifest(
                    key,
                    project.sources[None].capabilities,
                    dict(options),
                    sources={name: ViewSource(()) for name in sources},
                ),
                encoding="utf-8",
            )
        for path, text in files.items():
            (root / path).write_text(text, encoding="utf-8")
        before = _tree_digest(root)
        first = await _inspection(view, starter.id)
        second = await _inspection(view, starter.id)
        if _tree_digest(root) != before:
            raise ProviderCheckError(f"{starter.id}: inspect() changed the project.")
        if second != first:
            raise ProviderCheckError(f"{starter.id}: inspect() is not repeatable.")
        documents = tuple(item.path for item in second.documents)
        build = await view.build()
        project = load_studio(notebook).view(view.name)
        lease = lease_published_artifact(project, "development")
        if lease is None:
            raise ProviderCheckError(f"{starter.id}: the build published nothing.")
        with lease:
            published = {
                item.path: lease.read_bytes(item.path) for item in lease.artifact.files
            }
            template = lease.artifact.template
            renders = {
                source: _render(key, lease, source, values, outputs, cells)
                for source in (template.renders if template is not None else ())
            }
        checked.append(
            CheckedView(
                starter=starter.id,
                documents=documents,
                published=published,
                warnings=tuple(
                    _describe(item)
                    for item in build.issues
                    if item.severity == "warning"
                ),
                renders=renders,
            )
        )
    return tuple(checked)


async def _inspection(view: View, starter: str) -> ViewInspection:
    inspection = await view.inspect()
    errors = [item for item in inspection.diagnostics if item.severity == "error"]
    if errors:
        raise ProviderCheckError(
            f"{starter}: " + "\n".join(_describe(item) for item in errors)
        )
    return inspection


def _run(
    check: Coroutine[object, object, tuple[CheckedView, ...]],
) -> tuple[CheckedView, ...]:
    """Run ``check`` to completion and block until it finishes.

    A caller that already runs an event loop, such as an async test or a
    notebook cell, gets the check on a worker thread with the caller's context.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        running = False
    else:
        running = True
    # Outside the except block, so a failed check has no chained loop error.
    if not running:
        return asyncio.run(check)
    context = contextvars.copy_context()

    def run() -> tuple[CheckedView, ...]:
        return context.run(lambda: asyncio.run(check))

    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(run).result()


def _render(
    key: str,
    lease: ArtifactLease,
    source: PurePosixPath,
    values: Mapping[str, JsonValue],
    outputs: Mapping[str, Representation],
    cells: Mapping[str, Representation],
) -> CheckedRender:
    sites = read_sites(lease.artifact.sites, source)

    # The check's sample notebook supplies more values than one render reads.
    def read(supplied: Mapping[str, _Input], kind: ProjectionKind) -> dict[str, _Input]:
        targets = {
            target
            for site in sites
            if site.kind == kind
            for target in literal_targets(site)
        }
        return {target: item for target, item in supplied.items() if target in targets}

    read_values = read(values, "value")
    read_outputs = read(outputs, "output")
    read_cells = read(cells, "cell")
    with tempfile.TemporaryDirectory(prefix="marimo-studio-check-render-") as scratch:
        try:
            admit_render_inputs(sites, read_values, read_outputs, read_cells)
            bundle = run_render(
                provider_registry().get(key),
                lease.copy_template,
                source,
                sites,
                canonical_values(read_values)[0],
                read_outputs,
                read_cells,
                ProviderCancellation(),
                Path(scratch, "bundle"),
            )
        except RenderInputError as error:
            raise ProviderCheckError(str(error)) from error
        except DiagnosticsError as error:
            raise ProviderCheckError(
                "\n".join(_describe(item) for item in error.diagnostics)
            ) from error
        return CheckedRender(
            bundle.main,
            bundle.preview,
            {
                item.path: bundle.root.joinpath(*item.path.parts).read_bytes()
                for item in bundle.files
            },
            {item.path: item.media_type for item in bundle.files},
            bundle.regions,
            tuple(_describe(item) for item in bundle.warnings),
        )


def check_provider(
    provider: ViewProvider | str,
    *,
    key: str = "local-provider/provider",
    notebook: str | Path | None = None,
    values: Mapping[str, JsonValue] | None = None,
    outputs: Mapping[str, Representation] | None = None,
    cells: Mapping[str, Representation] | None = None,
    options: Mapping[str, JsonValue] | None = None,
    sources: Collection[str] = (),
    files: Mapping[str, str] | None = None,
) -> tuple[CheckedView, ...]:
    """Create, inspect, build, and publish every starter of ``provider``.

    ``provider`` is an installed provider key, or a provider object checked under
    ``key``. ``notebook`` defaults to a small notebook that defines ``metric`` and
    ``report``. ``options`` become the ``[options]`` table of each view's
    ``view.toml``. ``values``, plus ``outputs`` and ``cells`` as
    ``Representation`` records in an accepted media type, feed every render the
    view declares, and ``CheckedView.renders`` holds the files each produced.
    ``files`` replace files of each view by path, such as ``main.typ``, before
    it is inspected.

    ``sources`` names other notebooks the view reads beside its own. A file
    reads their results with the name in front, as in ``lab:report``, and
    ``values``, ``outputs``, and ``cells`` supply them under the same
    references:

    ```python
    check_provider(
        "acme-views/report",
        sources=["lab"],
        files={"main.typ": template},
        values={"report": {"total": 1}, "lab:report": {"total": 2}},
    )
    ```

    Raises ``ProviderCheckError`` for the first problem found.
    """
    if (
        not isinstance(provider, str)
        and canonicalize_name(key.partition("/")[0]) == BUILTIN_PROVIDER_DISTRIBUTION
    ):
        raise ProviderCheckError(
            f"Provider key {key!r} belongs to Studio's built-in providers. Pass "
            "key= with the distribution that ships the provider, such as "
            "key='acme-views/report'."
        )
    private = _private_imports(_provider_module(provider))
    if private:
        raise ProviderCheckError(
            "The provider imports Studio outside marimo_studio.view_providers: "
            + ", ".join(private)
        )
    with tempfile.TemporaryDirectory(prefix="marimo-studio-check-") as directory:
        target = Path(directory, "notebook.py")
        source = Path(notebook).read_text("utf-8") if notebook else SAMPLE_NOTEBOOK
        target.write_text(source, encoding="utf-8")
        selected = (
            nullcontext()
            if isinstance(provider, str)
            else selected_registry(_registry(provider, key))
        )
        with selected:
            try:
                return _run(
                    _check(
                        provider if isinstance(provider, str) else key,
                        target,
                        values or {},
                        outputs or {},
                        cells or {},
                        options or {},
                        sources,
                        files or {},
                    )
                )
            except MarimoStudioError as error:
                hint = f" Hint: {error.public_hint}" if error.public_hint else ""
                raise ProviderCheckError(f"{error}{hint}") from error


__all__ = ["CheckedRender", "CheckedView", "ProviderCheckError", "check_provider"]
