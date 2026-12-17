"""Check a base installation of marimo-studio in an isolated environment."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from importlib.metadata import distribution, version
from pathlib import Path

import agent_plugins
import tomlkit

import marimo_studio.authoring as studio_authoring

_REPOSITORY = Path(__file__).resolve().parents[4]
_DISTRIBUTION = "marimo-studio"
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
_STARTERS = {
    "marimo-studio/latex:default",
    "marimo-studio/notebook-kit:default",
    "marimo-studio/quarto:default",
    "marimo-studio/react:default",
    "marimo-studio/react:reveal",
    "marimo-studio/svelte:default",
    "marimo-studio/typst:default",
    "marimo-studio/vanilla:default",
}


def test_installed_version_is_the_expected_version(expected_version: str) -> None:
    assert version(_DISTRIBUTION) == expected_version


def test_marimo_export_provides_the_host_client() -> None:
    assert importlib.util.find_spec("marimo_export.host") is not None


def test_external_authoring_consumer_type_checks_against_the_installed_wheel(
    tmp_path: Path,
) -> None:
    source = tmp_path / "typing_authoring.py"
    shutil.copyfile(Path(__file__).with_name(source.name), source)
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "basedpyright",
            "--pythonpath",
            sys.executable,
            "--warnings",
            source.name,
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr


def test_entry_points_match_the_pyproject_and_load() -> None:
    pyproject = _REPOSITORY / "packages" / "marimo-studio" / "pyproject.toml"
    project = tomlkit.parse(pyproject.read_text(encoding="utf-8"))["project"].unwrap()
    declared = {("console_scripts", name) for name in project["scripts"]} | {
        (group, name)
        for group, points in project["entry-points"].items()
        for name in points
    }
    points = distribution(_DISTRIBUTION).entry_points
    assert {(point.group, point.name) for point in points} == declared
    for point in points:
        point.load()


def test_installed_agent_plugin_matches_the_checkout() -> None:
    installed = distribution(_DISTRIBUTION)
    selected = [item for item in installed.files or () if ".agent-plugin/" in str(item)]
    packaged = {
        str(item).split(".agent-plugin/", 1)[1]: Path(
            str(installed.locate_file(item))
        ).read_bytes()
        for item in selected
    }
    sources = [
        _REPOSITORY / "plugin.json",
        *(
            path
            for path in sorted((_REPOSITORY / "skills" / "marimo-studio").rglob("*"))
            if path.is_file()
        ),
    ]
    expected = {
        source.relative_to(_REPOSITORY).as_posix(): source.read_bytes()
        for source in sources
    }
    assert len(packaged) == len(selected)
    assert packaged == expected


def test_agent_plugin_discovery_finds_the_studio_skill() -> None:
    plugin = agent_plugins.locate(_DISTRIBUTION)
    assert plugin.manifest.name == _DISTRIBUTION
    assert {item.path.name for item in plugin.skills} == {"marimo-studio"}
    skill = plugin.skill("marimo-studio")
    assert skill.source in agent_plugins.read(_DISTRIBUTION)
    references = set(re.findall(r"\]\((references/[\w-]+\.md)", skill.source))
    assert references
    for reference in references:
        assert skill.file(reference).read_text(encoding="utf-8").strip(), reference


def test_base_installation_leaves_out_the_deno_runtime() -> None:
    assert importlib.util.find_spec("deno") is None


def test_vanilla_view_builds_and_validates(tmp_path: Path) -> None:
    notebook = tmp_path / "installed_check.py"
    notebook.write_text(_NOTEBOOK, encoding="utf-8")

    async def create_and_build() -> str:
        workspace = studio_authoring.open_workspace(notebook)
        catalog = {item.id: item for item in await workspace.starters()}
        assert set(catalog) == _STARTERS
        starter = catalog["marimo-studio/vanilla:default"]
        assert starter.availability.available
        view = await workspace.create_view("dashboard", starter=starter)
        await view.build()
        assert (await view.inspect()).build is not None
        return (await view.read("view.toml")).content

    manifest = tomlkit.parse(asyncio.run(create_and_build())).unwrap()
    assert manifest == {
        "schema": 2,
        "provider": "marimo-studio/vanilla",
        "capabilities": ["run", "controls", "values"],
    }
    completed = subprocess.run(
        ["marimo-studio", "validate", "dashboard", "--target", str(notebook), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)["ok"] is True
