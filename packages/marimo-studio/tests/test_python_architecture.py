import os
import subprocess
import sys
from pathlib import Path

import pytest

CHECKER = Path(__file__).resolve().parents[1] / "scripts/check_architecture.py"


def _check(tmp_path: Path, sources: dict[str, str]) -> subprocess.CompletedProcess[str]:
    source_root = tmp_path / "packages/marimo-studio/src"
    package = source_root / "marimo_studio"
    files = {
        "__init__.py": "",
        "view_providers/__init__.py": "__all__ = []",
        **sources,
    }
    for relative, source in files.items():
        path = package / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(CHECKER)],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(source_root)},
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def test_projection_resolution_accepts_saved_notebook_records(tmp_path: Path):
    result = _check(
        tmp_path,
        {
            "_notebook/__init__.py": '"""Read saved notebook source."""',
            "_notebook/records.py": "class NotebookSpec: pass",
            "_views/projections/resolution.py": (
                "from marimo_studio._notebook.records import NotebookSpec\n"
            ),
            "_views/validation/static.py": (
                "from marimo_studio._views.projections import resolution\n"
            ),
        },
    )

    assert result.returncode == 0, result.stderr


def test_leaf_import_checks_nonempty_package_initializer(tmp_path: Path):
    result = _check(
        tmp_path,
        {
            "_notebook/__init__.py": "adapter_ready = True",
            "_notebook/records.py": "class NotebookSpec: pass",
            "_views/projections/resolution.py": (
                "from marimo_studio._notebook.records import NotebookSpec\n"
            ),
        },
    )

    assert result.returncode == 1
    assert (
        "marimo_studio._views.projections.resolution -> marimo_studio._notebook"
        in result.stderr
    )


def test_projection_resolution_cannot_import_public_provider_tools(tmp_path: Path):
    result = _check(
        tmp_path,
        {
            "view_providers/__init__.py": (
                "__all__ = ['find_tool']\n"
                "from marimo_studio.view_providers._toolkit import find_tool\n"
            ),
            "view_providers/_toolkit.py": "def find_tool(): pass",
            "_views/projections/resolution.py": (
                "from marimo_studio.view_providers import find_tool\n"
            ),
        },
    )

    assert result.returncode == 1
    assert (
        "marimo_studio._views.projections.resolution -> marimo_studio.view_providers"
        in result.stderr
    )


@pytest.mark.parametrize(
    ("module", "dependency"),
    [
        ("_views/build.py", "marimo_studio._views.build"),
        ("_notebook/inspection.py", "marimo_studio._notebook.inspection"),
        (
            "_providers/host/identity.py",
            "marimo_studio._providers.host.identity",
        ),
    ],
)
def test_projection_resolution_rejects_outer_dependencies(
    tmp_path: Path, module: str, dependency: str
):
    result = _check(
        tmp_path,
        {
            module: "",
            "_views/projections/resolution.py": f"import {dependency}",
        },
    )

    assert result.returncode == 1
    assert (
        f"marimo_studio._views.projections.resolution -> {dependency}" in result.stderr
    )


def test_gateway_uses_the_upstream_port(tmp_path: Path):
    result = _check(
        tmp_path,
        {
            "_gateway/protocol/api.py": (
                "from marimo_studio._upstream import connection\n"
            ),
            "_upstream/connection.py": "",
        },
    )

    assert result.returncode == 1
    assert (
        "marimo_studio._gateway.protocol.api -> marimo_studio._upstream.connection"
        in result.stderr
    )


def test_provider_sdk_cannot_load_the_runtime_registry(tmp_path: Path):
    result = _check(
        tmp_path,
        {
            "_providers/host/registry.py": "",
            "view_providers/_records.py": "from .._providers.host import registry",
        },
    )

    assert result.returncode == 1
    assert (
        "marimo_studio.view_providers._records -> "
        "marimo_studio._providers.host.registry" in result.stderr
    )


def test_marimos_server_extension_names_adapters_as_a_composition_root(
    tmp_path: Path,
):
    result = _check(
        tmp_path,
        {
            "_gateway/origin.py": "",
            "_upstream/marimo.py": "",
            "_marimo_server/compose.py": (
                "import starlette\n"
                "from marimo_studio._gateway import origin\n"
                "from marimo_studio._upstream import marimo\n"
            ),
        },
    )

    assert result.returncode == 0, result.stderr


def test_a_module_beside_the_extension_reaches_the_upstream_by_its_port(
    tmp_path: Path,
):
    result = _check(
        tmp_path,
        {
            "_upstream/marimo.py": "",
            "_workspace_api/editor.py": "from marimo_studio._upstream import marimo\n",
        },
    )

    assert result.returncode == 1
    assert (
        "marimo_studio._workspace_api.editor -> marimo_studio._upstream.marimo"
        in result.stderr
    )
