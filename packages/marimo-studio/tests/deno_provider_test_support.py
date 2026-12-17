"""Shared project setup for built-in Deno provider tests."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Literal

from marimo_studio._views.project_inspection import inspection_request
from marimo_studio._workspace.project_manifest import (
    CatalogProject,
    encode_view_manifest,
)
from marimo_studio.view_providers import (
    BuildRequest,
    BuildResult,
    ProjectInspection,
    ViewProject,
    ViewProvider,
)

from .helpers import load_standalone_project
from .provider_test_support import provider_starter_context


def write_plan(
    root: Path,
    files: Mapping[PurePosixPath, bytes],
    provider_key: str,
) -> None:
    for relative, content in files.items():
        path = root.joinpath(*relative.parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    (root / "view.toml").write_text(
        encode_view_manifest(provider_key, ()),
        encoding="utf-8",
    )


def project(
    tmp_path: Path,
    provider: ViewProvider,
    provider_id: str,
    *,
    starter_key: str = "default",
) -> tuple[Path, CatalogProject]:
    starter = next(item for item in provider.starters() if item.key == starter_key)
    provider_name = provider_id.rsplit("/", 1)[-1]
    suffix = "" if starter_key == "default" else f"-{starter_key}"
    root = tmp_path / f"{provider_name}{suffix}"
    plan = provider.create(
        starter,
        provider_starter_context(
            tmp_path,
            view_name="research-view",
            notebook_name="analysis",
        ),
    )
    write_plan(root, plan.files, provider_id)
    return root, load_standalone_project(root)


def inspect_provider(
    provider: ViewProvider,
    project: ViewProject,
) -> ProjectInspection:
    return provider.inspect(inspection_request(project))


def projection_targets(
    tmp_path: Path,
    provider: ViewProvider,
    provider_id: str,
    document: str,
    source: str,
    extra: Mapping[str, str] | None = None,
) -> tuple[str, ...] | Literal["*"]:
    root, loaded = project(tmp_path, provider, provider_id)
    for relative, text in (extra or {}).items():
        path = root.joinpath(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    root.joinpath(document).write_text(source, encoding="utf-8")
    inspection = inspect_provider(provider, loaded)
    assert inspection.diagnostics == ()
    (site,) = inspection.sites
    return site.targets


RUNTIME_DECLARATION = (
    'declare module "marimo-studio" {\n  export function connect(): void;\n}\n'
)
"""Ambient types for the page runtime, which a page project declares itself."""


def import_runtime(entry: Path, declaration: Path) -> None:
    """Make the page module `entry` import and call the page runtime."""
    declaration.write_text(RUNTIME_DECLARATION, encoding="utf-8")
    entry.write_text(
        f'/// <reference types="./{declaration.name}" />\n'
        'import { connect } from "marimo-studio";\n\n'
        "connect();\n" + entry.read_text(encoding="utf-8"),
        encoding="utf-8",
    )


def runtime_imports(files: Path) -> list[str]:
    """The built JavaScript files that import the page runtime by its bare
    specifier, for the browser's import map to resolve."""
    return sorted(
        path.relative_to(files).as_posix()
        for path in files.rglob("*.js")
        if re.search(r'from\s*"marimo-studio"', path.read_text(encoding="utf-8"))
    )


def build_provider(
    provider: ViewProvider,
    request: BuildRequest,
) -> BuildResult:
    return provider.build(request)
