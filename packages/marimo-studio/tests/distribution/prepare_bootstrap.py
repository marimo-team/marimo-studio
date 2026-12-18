"""Save React and external-provider views for the provider bootstrap tests.

`test_provider_bootstrap.py` runs this module with the Deno extra and the
external provider installed:

    python prepare_bootstrap.py ROOT PROVIDER_WHEEL

It writes `ROOT/analysis.py` with both views and a source for the provider wheel.
"""

from __future__ import annotations

import asyncio
import sys
from importlib.metadata import version
from pathlib import Path

import tomlkit
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

import marimo_studio.authoring as studio_authoring
from marimo_studio._workspace.metadata import _replace_metadata, read_notebook_metadata

EXTERNAL = "marimo-studio-e2e-provider"
NOTEBOOK = """import marimo

app = marimo.App()

@app.cell
def values():
    title = "Provider bootstrap"
    metric = 42
    title
    return metric, title

if __name__ == "__main__":
    app.run()
"""


def requirements(notebook: Path) -> dict[str, Requirement]:
    """The saved dependencies of `notebook`, by canonical name."""
    metadata = read_notebook_metadata(notebook) or {}
    return {
        canonicalize_name(requirement.name): requirement
        for requirement in map(Requirement, metadata.get("dependencies", ()))
    }


async def _create_views(notebook: Path) -> None:
    for view_name, starter_id in (
        ("dashboard", "marimo-studio/react:default"),
        ("web", f"{EXTERNAL}/web:default"),
    ):
        workspace = studio_authoring.open_workspace(notebook)
        starters = {starter.id: starter for starter in await workspace.starters()}
        assert starters[starter_id].availability.available, starter_id
        await workspace.create_view(view_name, starter=starters[starter_id])


def prepare(root: Path, provider_wheel: Path) -> None:
    root.mkdir(parents=True)
    notebook = root / "analysis.py"
    notebook.write_text(NOTEBOOK, encoding="utf-8")
    asyncio.run(_create_views(notebook))

    saved = requirements(notebook)
    studio = saved[canonicalize_name("marimo-studio")]
    external = saved[canonicalize_name(EXTERNAL)]
    # Studio installed from a wheel file saves that wheel, so the notebook
    # declares the build that wrote it.
    assert studio.url is not None and studio.url.endswith(".whl"), studio
    assert studio.extras == {"deno"}, studio
    assert str(external.specifier) == f"=={version(EXTERNAL)}", external

    document = read_notebook_metadata(notebook)
    assert document is not None
    source = tomlkit.inline_table()
    source["path"] = str(provider_wheel.resolve())
    document["tool"]["uv"] = {"sources": {EXTERNAL: source}}
    notebook.write_text(
        _replace_metadata(notebook.read_text(encoding="utf-8"), notebook, document),
        encoding="utf-8",
    )


if __name__ == "__main__":
    root, provider_wheel = map(Path, sys.argv[1:])
    prepare(root, provider_wheel)
