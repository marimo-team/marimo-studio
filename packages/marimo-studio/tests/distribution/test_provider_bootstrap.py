"""Check that saved views bootstrap their provider environment from a base install."""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
from importlib.metadata import PackageNotFoundError, distribution, version
from pathlib import Path
from typing import Any

import pytest
import tomlkit
from packaging.utils import canonicalize_name
from prepare_bootstrap import EXTERNAL, requirements

from marimo_studio._cli.environment import environment_command
from marimo_studio._cli.targets import NotebookTarget


@pytest.fixture(scope="module")
def notebook(
    tmp_path_factory: pytest.TempPathFactory,
    studio_wheel: Path,
    provider_wheel: Path,
    export_wheel: Path,
) -> Path:
    """A notebook with views saved under the Deno extra and the external provider."""
    root = tmp_path_factory.mktemp("bootstrap") / "workspace"
    subprocess.run(
        [
            "uv",
            "run",
            "--no-project",
            "--isolated",
            "--no-sources-package",
            "marimo-studio",
            "--no-sources-package",
            EXTERNAL,
            "--with",
            f"marimo-studio[deno] @ {studio_wheel.resolve().as_uri()}",
            "--with",
            str(provider_wheel),
            "--with",
            str(export_wheel),
            "python",
            str(Path(__file__).with_name("prepare_bootstrap.py")),
            str(root),
            str(provider_wheel),
        ],
        check=True,
    )
    return root / "analysis.py"


def _studio(*arguments: str, stdin: str | None = None) -> Any:
    # A text-mode pipe on Windows turns each newline into CRLF, so the source
    # text goes to the command as bytes.
    completed = subprocess.run(
        ["marimo-studio", *arguments, "--json"],
        capture_output=True,
        input=None if stdin is None else stdin.encode(),
        timeout=180,
        check=False,
    )
    output = completed.stdout.decode()
    assert completed.returncode == 0, output + completed.stderr.decode(errors="replace")
    return json.loads(output)


def _assert_optional_providers_absent() -> None:
    assert importlib.util.find_spec("deno") is None
    with pytest.raises(PackageNotFoundError):
        version(EXTERNAL)


def _provider_export_metadata(notebook: Path) -> dict[str, Any]:
    target = NotebookTarget(root=notebook.parent, notebook=notebook)
    command = environment_command(
        target,
        [
            "python",
            "-c",
            "from importlib.metadata import distribution; import deno; "
            "metadata = distribution('marimo-export').read_text('direct_url.json'); "
            "print(metadata or 'null')",
        ],
    )
    child = subprocess.run(
        command,
        cwd=target.root,
        text=True,
        capture_output=True,
        timeout=180,
        check=True,
    )
    metadata = json.loads(child.stdout)
    assert isinstance(metadata, dict), child.stdout
    return metadata


def test_provider_reentry_preserves_the_invoking_export_wheel(notebook: Path) -> None:
    direct_url = distribution("marimo-export").read_text("direct_url.json")
    assert direct_url is not None
    assert _provider_export_metadata(notebook) == json.loads(direct_url)


def test_provider_reentry_preserves_the_projects_export_wheel(
    notebook: Path, export_wheel: Path, tmp_path: Path
) -> None:
    root = tmp_path / "workspace"
    shutil.copytree(notebook.parent, root)
    wheel = Path(shutil.copy2(export_wheel, root)).resolve()
    project = root / "pyproject.toml"
    project.write_text(
        tomlkit.dumps(
            {
                "project": {
                    "name": "bootstrap-check",
                    "version": "0.1.0",
                    "dependencies": ["marimo-export"],
                },
                "tool": {"uv": {"sources": {"marimo-export": {"path": wheel.name}}}},
            }
        ),
        encoding="utf-8",
    )

    assert _provider_export_metadata(root / notebook.name)["url"] == wheel.as_uri()


def test_view_creation_reports_the_saved_launch_requirements(notebook: Path) -> None:
    _assert_optional_providers_absent()
    external = requirements(notebook)[canonicalize_name(EXTERNAL)]
    expected = {f"marimo-studio[deno]=={version('marimo-studio')}", str(external)}
    target = ("--target", str(notebook))

    created = _studio(
        "view",
        "create",
        "appendix",
        "--starter",
        "marimo-studio/vanilla:default",
        *target,
    )
    assert created["view"] == "appendix"
    assert created["provider"] == "marimo-studio/vanilla"
    assert set(created["launch_requirements"]) == expected

    status = _studio("status", *target)
    assert set(status["launch_requirements"]) == expected
    assert {view["name"]: view["provider"] for view in status["views"]} == {
        "appendix": "marimo-studio/vanilla",
        "dashboard": "marimo-studio/react",
        "web": f"{EXTERNAL}/web",
    }


def test_saved_view_sources_are_inspected_read_and_written(notebook: Path) -> None:
    target = ("--target", str(notebook))
    inspection = _studio("view", "inspect", "dashboard", *target)
    assert inspection["provider"] == "marimo-studio/react"
    assert inspection["diagnostics"] == []
    assert "src/App.tsx" in {item["path"] for item in inspection["documents"]}

    document = _studio("view", "read", "web", "src/app.css", *target)
    assert document["access"] == "edit"
    assert document["content"]
    updated = document["content"] + "\n"
    written = _studio(
        "view",
        "write",
        "web",
        "src/app.css",
        "--expected-revision",
        document["revision"],
        "--catalog-generation",
        document["catalog_generation"],
        "--view-generation",
        document["view_generation"],
        "--from",
        "-",
        *target,
        stdin=updated,
    )
    assert written["content"] == updated
    assert written["revision"] != document["revision"]
    reread = _studio("view", "read", "web", "src/app.css", *target)
    assert (reread["content"], reread["revision"]) == (updated, written["revision"])


def test_saved_views_validate_and_build_for_production(notebook: Path) -> None:
    target = ("--target", str(notebook))
    assert _studio("validate", *target)["ok"] is True
    for view in ("dashboard", "web"):
        build = _studio("view", "build", view, *target, "--profile", "production")
        assert (build["view"], build["profile"]) == (view, "production")
        assert isinstance(build["revision"], str)
    _assert_optional_providers_absent()
