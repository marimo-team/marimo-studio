"""Protect the durable view manifest grammar."""

import os
from pathlib import Path

import pytest
import tomlkit

import marimo_studio._workspace.project_manifest as manifest_module
from marimo_studio._views.project_inspection import inspection_request
from marimo_studio.errors import ConfigurationError

from ..helpers import load_standalone_project

pytestmark = pytest.mark.supported_python


def _manifest(tmp_path: Path, source: str) -> Path:
    root = tmp_path / "dashboard"
    root.mkdir()
    (root / "view.toml").write_text(source, encoding="utf-8")
    return root


def test_manifest_load_preserves_an_unavailable_provider_identity(
    tmp_path: Path,
) -> None:
    root = _manifest(
        tmp_path,
        """schema = 2
provider = "third-party/missing"
capabilities = []

[options]
settings = [true, 7, 1.25, "label"]

[options.nested]
enabled = false
thresholds = [0, 0.5]
""",
    )

    project = load_standalone_project(root)

    assert project.provider == "third-party/missing"
    assert project.options == {
        "settings": [True, 7, 1.25, "label"],
        "nested": {"enabled": False, "thresholds": [0, 0.5]},
    }


@pytest.mark.skipif(
    os.name == "nt", reason="symlink creation needs elevated Windows access"
)
def test_manifest_load_keeps_lexical_identity_after_a_root_swap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _manifest(
        tmp_path,
        'schema = 2\nprovider = "marimo-studio/vanilla"\ncapabilities = []\n',
    )
    retired = root.with_name("dashboard-retired")
    external = tmp_path / "external"
    external.mkdir()
    read_toml = manifest_module.read_toml

    def read_then_swap(path: Path) -> dict[str, object]:
        data = read_toml(path)
        root.rename(retired)
        root.symlink_to(external, target_is_directory=True)
        return data

    monkeypatch.setattr(manifest_module, "read_toml", read_then_swap)

    project = load_standalone_project(root)
    request = inspection_request(project)

    assert project.root == root.absolute()
    assert project.manifest == (root / "view.toml").absolute()
    assert root.absolute() not in request.cache_root.parents
    assert not (external / ".artifacts").exists()


def test_manifest_load_reads_the_view_capabilities_in_order(tmp_path: Path) -> None:
    root = _manifest(
        tmp_path,
        'schema = 2\nprovider = "marimo-studio/vanilla"\n'
        'capabilities = ["values", "run"]\n',
    )

    project = load_standalone_project(root)

    assert project.sources[None].capabilities == ("values", "run")


def test_an_empty_capability_list_makes_a_read_only_view(tmp_path: Path) -> None:
    root = _manifest(
        tmp_path, 'schema = 2\nprovider = "marimo-studio/vanilla"\ncapabilities = []\n'
    )

    assert load_standalone_project(root).sources[None].capabilities == ()


@pytest.mark.parametrize(
    ("declaration", "cells"),
    [
        (
            'capabilities = []\ncells = ["chart", "summary"]\n',
            {None: ("chart", "summary")},
        ),
        ("capabilities = []\n", {None: ()}),
        (
            '[sources.lab]\ncapabilities = []\ncells = ["chart"]\n'
            "[sources.theory]\ncapabilities = []\n",
            {"lab": ("chart",), "theory": ()},
        ),
        (
            'capabilities = []\ncells = ["chart"]\n'
            '[sources.lab]\ncapabilities = []\ncells = ["bias"]\n',
            {None: ("chart",), "lab": ("bias",)},
        ),
    ],
    ids=["one notebook", "no cells", "named notebooks", "both"],
)
def test_a_manifest_names_the_cells_its_scripts_read(
    declaration: str, cells: dict[str | None, tuple[str, ...]]
) -> None:
    source = 'schema = 2\nprovider = "marimo-studio/vanilla"\n' + declaration

    manifest = manifest_module.decode_view_manifest(
        tomlkit.parse(source).unwrap(), Path("view.toml")
    )

    assert {name: item.cells for name, item in manifest.sources.items()} == cells


def test_a_written_manifest_loads_back(tmp_path: Path) -> None:
    root = _manifest(
        tmp_path,
        manifest_module.encode_view_manifest(
            "marimo-studio/vanilla", ("run", "controls"), {"entrypoint": "a.html"}
        ),
    )

    project = load_standalone_project(root)

    assert (project.provider, project.sources[None].capabilities, project.options) == (
        "marimo-studio/vanilla",
        ("run", "controls"),
        {"entrypoint": "a.html"},
    )


@pytest.mark.parametrize(
    ("source", "message"),
    (
        (
            'schema = 2\ngeneration = "legacy"\nprovider = "third-party/json"\n'
            "capabilities = []\n",
            "Unsupported view manifest field 'generation'",
        ),
        (
            tomlkit.dumps(
                {"schema": 1, "provider": "third-party/json", "capabilities": []}
            ),
            "schema must be 2",
        ),
        (
            'schema = true\nprovider = "third-party/json"\ncapabilities = []\n',
            "schema must be 2",
        ),
        (
            "schema = 2\nprovider = 42\ncapabilities = []\n",
            "provider must be a non-empty string",
        ),
        ('schema = 2\nprovider = "third-party/json"\n', "capabilities is required"),
        (
            'schema = 2\nprovider = "third-party/json"\ncapabilities = ["fly"]\n',
            "'fly', which is not one of",
        ),
        (
            'schema = 2\nprovider = "third-party/json"\ncapabilities = "run"\n',
            "must be a list",
        ),
        (
            'schema = 2\nprovider = "third-party/json"\n'
            'capabilities = ["run", "run"]\n',
            "more than once",
        ),
        (
            'schema = 2\nprovider = "third-party/json"\ncapabilities = []\n'
            'cells = "chart"\n',
            "cells must be a list of cell names",
        ),
        (
            'schema = 2\nprovider = "third-party/json"\ncapabilities = []\n'
            'cells = ["_"]\n',
            "'_', which is not the name of a cell",
        ),
        (
            'schema = 2\nprovider = "third-party/json"\ncapabilities = []\n'
            'cells = ["chart", "chart"]\n',
            "'chart' more than once",
        ),
        (
            """schema = 2
provider = "third-party/json"
capabilities = []
[options]
settings = [1.0, nan]
""",
            "finite",
        ),
    ),
    ids=[
        "unknown-field",
        "schema-1",
        "schema-type",
        "provider-type",
        "capabilities-missing",
        "unknown-word",
        "capabilities-type",
        "repeated-word",
        "cells-type",
        "unnamed-cell",
        "repeated-cell",
        "non-finite-option",
    ],
)
def test_manifest_rejects_invalid_shapes(
    tmp_path: Path,
    source: str,
    message: str,
) -> None:
    root = _manifest(tmp_path, source)

    with pytest.raises(ConfigurationError, match=message):
        load_standalone_project(root)


@pytest.mark.parametrize(
    ("declaration", "message"),
    [
        ("[sources]\n", "non-empty TOML table"),
        ('[sources."Lab_A"]\ncapabilities = []\n', "Invalid notebook source"),
        ("[sources.lab]\n", r"sources\.lab\.capabilities is required"),
        (
            '[values.total]\nvariable = "total"\n[sources.lab]\ncapabilities = []\n',
            "declares cells, values, or rules without capabilities",
        ),
        (
            'cells = ["chart"]\n[sources.lab]\ncapabilities = []\n',
            "declares cells, values, or rules without capabilities",
        ),
        (
            "[sources.lab]\ncapabilities = []\ncells = [1]\n",
            r"sources\.lab\.cells: cells lists 1, which is not the name of a cell",
        ),
    ],
)
def test_named_source_tables_are_unambiguous(
    tmp_path: Path, declaration: str, message: str
) -> None:
    root = _manifest(
        tmp_path,
        'schema = 2\nprovider = "marimo-studio/vanilla"\n' + declaration,
    )

    with pytest.raises(ConfigurationError, match=message):
        load_standalone_project(root)
