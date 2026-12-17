from __future__ import annotations

from collections.abc import Mapping, MutableMapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from marimo_studio._filesystem import settle
from marimo_studio._views.create import prepare_view
from marimo_studio._workspace import config as workspace_config
from marimo_studio._workspace.config import (
    discover_studio,
    load_studio,
    load_studio_definition,
)
from marimo_studio.errors import ConfigurationError

from ..helpers import update_notebook_config


def test_notebooks_with_the_same_parent_have_independent_presentations(
    notebook_path: Path,
) -> None:
    second = notebook_path.with_name("forecast.py")
    second.write_text(notebook_path.read_text(encoding="utf-8"), encoding="utf-8")

    prepare_view(notebook_path, "dashboard")
    prepare_view(second, "forecast")

    first_studio = load_studio(notebook_path)
    second_studio = load_studio(second)
    assert first_studio.view_root != second_studio.view_root
    assert set(first_studio.views) == {"dashboard"}
    assert set(second_studio.views) == {"forecast"}


def test_discovery_reads_the_configuration_a_notebook_save_completes(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepare_view(notebook_path, "dashboard")
    saved = notebook_path.read_bytes()
    notebook_config = workspace_config.notebook_config
    reads = 0

    def config_during_save(path: Path) -> Mapping[str, Any] | None:
        nonlocal reads
        reads += 1
        if reads > 1:
            return notebook_config(path)
        # Marimo saves by truncating the notebook, then writing it again.
        path.write_bytes(b"")
        try:
            return notebook_config(path)
        finally:
            path.write_bytes(saved + b"\n")

    monkeypatch.setattr(workspace_config, "notebook_config", config_during_save)

    studio = discover_studio(notebook_path)

    assert studio is not None
    assert set(studio.views) == {"dashboard"}


def test_discovery_waits_for_a_save_paused_after_truncating_the_notebook(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepare_view(notebook_path, "dashboard")
    saved = notebook_path.read_bytes()
    notebook_path.write_bytes(b"")

    def finish_save(_seconds: float) -> None:
        notebook_path.write_bytes(saved)

    monkeypatch.setattr(settle, "time", SimpleNamespace(sleep=finish_save))

    studio = discover_studio(notebook_path)

    assert studio is not None
    assert set(studio.views) == {"dashboard"}


def test_directory_discovery_requires_an_explicit_notebook_on_conflict(
    notebook_path: Path,
) -> None:
    inline = notebook_path.with_name("inline.py")
    inline.write_text(notebook_path.read_text(encoding="utf-8"), encoding="utf-8")
    setup = prepare_view(inline)
    (notebook_path.parent / "pyproject.toml").write_text(
        f"""\
[tool.marimo-studio]
notebook = "{notebook_path.name}"
default = "dashboard"
""",
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match="Pass a notebook path"):
        load_studio_definition(notebook_path.parent)
    with pytest.raises(ConfigurationError, match="Pass a notebook path"):
        load_studio_definition(setup.root)

    assert load_studio_definition(inline).notebook == inline


def test_directory_discovery_finds_a_notebook_configured_in_a_parent(
    notebook_path: Path,
) -> None:
    setup = prepare_view(notebook_path, "dashboard")

    assert load_studio_definition(setup.root).notebook == notebook_path.resolve()


def test_one_notebook_cannot_use_inline_and_project_configuration(
    notebook_path: Path,
) -> None:
    prepare_view(notebook_path)
    pyproject = notebook_path.parent / "pyproject.toml"
    pyproject.write_text(
        f'''\
[tool.marimo-studio]
notebook = "{notebook_path.name}"
default = "dashboard"
''',
        encoding="utf-8",
    )

    for target in (notebook_path, pyproject, notebook_path.parent):
        with pytest.raises(ConfigurationError, match="Keep one configuration source"):
            load_studio_definition(target)


def test_notebook_configuration_selects_the_delivery_hosts(
    notebook_path: Path,
) -> None:
    prepare_view(notebook_path)

    def configure(config: MutableMapping[str, object]) -> None:
        config["host"] = "server"
        config["hosts"] = ["server", "browser"]

    update_notebook_config(notebook_path, configure)
    studio = load_studio(notebook_path)
    assert studio.default_host == "server"
    assert studio.hosts == ("server", "browser")

    def enable_snapshot(config: MutableMapping[str, object]) -> None:
        config["host"] = "browser"
        config["hosts"] = ["server", "browser", "snapshot"]

    update_notebook_config(notebook_path, enable_snapshot)
    exported = load_studio(notebook_path)
    assert exported.default_host == "browser"
    assert exported.hosts == ("server", "browser", "snapshot")

    def default_to_snapshot(config: MutableMapping[str, object]) -> None:
        config["host"] = "snapshot"

    update_notebook_config(notebook_path, default_to_snapshot)
    with pytest.raises(
        ConfigurationError, match="host must be one of: browser, server"
    ):
        load_studio(notebook_path)

    def remove_default(config: MutableMapping[str, object]) -> None:
        config["host"] = "browser"
        config["hosts"] = ["server"]

    update_notebook_config(notebook_path, remove_default)
    with pytest.raises(ConfigurationError, match="host must be present"):
        load_studio(notebook_path)


def test_notebook_configuration_rejects_unknown_fields(
    notebook_path: Path,
) -> None:
    prepare_view(notebook_path)

    def add_unknown(config: MutableMapping[str, object]) -> None:
        config["hots"] = "server"

    update_notebook_config(notebook_path, add_unknown)

    with pytest.raises(ConfigurationError, match=r"Unsupported.*hots"):
        load_studio_definition(notebook_path)


def test_project_configuration_rejects_unknown_fields(
    notebook_path: Path,
) -> None:
    pyproject = notebook_path.parent / "pyproject.toml"
    pyproject.write_text(
        f'''\
[tool.marimo-studio]
default = "dashboard"
notebok = "{notebook_path.name}"
''',
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match=r"Unsupported.*notebok"):
        load_studio_definition(pyproject)


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("host", "session"),
        ("hosts", ["server", "wasm"]),
    ),
)
def test_configuration_rejects_unsupported_hosts(
    notebook_path: Path,
    field: str,
    value: object,
) -> None:
    prepare_view(notebook_path)

    def configure(config: MutableMapping[str, object]) -> None:
        config[field] = value

    update_notebook_config(notebook_path, configure)

    with pytest.raises(ConfigurationError, match="browser, server"):
        load_studio_definition(notebook_path)


def test_project_configuration_requires_an_owned_notebook(
    notebook_path: Path,
) -> None:
    project = notebook_path.parent / "project"
    project.mkdir()
    pyproject = project / "pyproject.toml"
    pyproject.write_text(
        f"""\
[tool.marimo-studio]
notebook = "../{notebook_path.name}"
default = "dashboard"
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigurationError, match="inside the project directory"):
        load_studio_definition(pyproject)
