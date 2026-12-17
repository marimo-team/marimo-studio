"""Check that the `deno` extra builds every Deno starter in an isolated environment."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

import marimo_studio.authoring as studio_authoring

_NOTEBOOK = """import marimo

app = marimo.App()

@app.cell
def result():
    result = "ready"
    result
    return (result,)

if __name__ == "__main__":
    app.run()
"""


@pytest.mark.parametrize(
    ("view_name", "starter_id"),
    (
        ("notebook", "marimo-studio/notebook-kit:default"),
        ("react", "marimo-studio/react:default"),
        ("slides", "marimo-studio/react:reveal"),
        ("svelte", "marimo-studio/svelte:default"),
    ),
)
def test_deno_starter_builds_a_page(
    tmp_path: Path, view_name: str, starter_id: str
) -> None:
    notebook = tmp_path / "installed_check.py"
    notebook.write_text(_NOTEBOOK, encoding="utf-8")

    async def create_and_build() -> None:
        workspace = studio_authoring.open_workspace(notebook)
        catalog = {item.id: item for item in await workspace.starters()}
        availability = catalog[starter_id].availability
        assert availability.available, availability.reason
        view = await workspace.create_view(view_name, starter=catalog[starter_id])
        await view.build()
        assert (await view.inspect()).build is not None

    asyncio.run(create_and_build())
