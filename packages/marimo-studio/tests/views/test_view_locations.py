"""Where Studio keeps authored view projects and their generated build state."""

from __future__ import annotations

import json
import logging
import os
import shutil
import stat
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from marimo_studio._artifacts.lock import build_lock
from marimo_studio._artifacts.repository import read_artifact_state
from marimo_studio._artifacts.retention import lease_published_artifact
from marimo_studio._artifacts.store import move_artifact_state, remove_artifact_state
from marimo_studio._cli.main import cli
from marimo_studio._filesystem.files import FileTree
from marimo_studio._providers.host.registry import provider_registry
from marimo_studio._views.build import build_view_project_sync
from marimo_studio._views.create import prepare_view
from marimo_studio._views.remove import delete_view
from marimo_studio._views.rename import rename_view
from marimo_studio._workspace.config import load_studio
from marimo_studio._workspace.project_manifest import CatalogProject
from marimo_studio._workspace.view_owners import view_owner_path
from marimo_studio.errors import (
    ConfigurationError,
    ViewDeletionError,
)
from marimo_studio.view_providers import BuildRequest, BuildResult

from ..app_helpers import created_one_view
from ..helpers import update_notebook_config

requires_git = pytest.mark.skipif(
    shutil.which("git") is None, reason="needs the git command"
)


def _build(project: CatalogProject) -> str:
    with build_view_project_sync(project) as lease:
        return lease.artifact.artifact_revision


def _count_provider_builds(
    monkeypatch: pytest.MonkeyPatch,
    project: CatalogProject,
) -> list[str]:
    provider = provider_registry().get(project.provider)
    build = provider.build
    calls: list[str] = []

    def counted(request: BuildRequest) -> BuildResult:
        calls.append(request.project.name)
        return build(request)

    monkeypatch.setattr(provider, "build", counted)
    return calls


def _configure(notebook: Path, view_root: str) -> None:
    notebook.parent.joinpath("pyproject.toml").write_text(
        "[tool.marimo-studio]\n"
        f'notebook = "{notebook.name}"\n'
        f'view_root = "{view_root}"\n'
        'default = "dashboard"\n',
        encoding="utf-8",
    )


def _default_state_root(notebook: Path) -> Path:
    return notebook.parent / "__marimo__" / "studio" / notebook.stem


def _remove_configuration(notebook: Path) -> None:
    source = notebook.read_text(encoding="utf-8")
    notebook.write_text(source[source.index("import marimo") :], encoding="utf-8")


def _status(notebook: Path) -> dict[str, object]:
    result = CliRunner().invoke(cli, ["status", "--target", str(notebook), "--json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def _git(repository: Path, *args: str) -> str:
    # The developer's own ignore rules and repository variables would decide
    # which files git reports.
    environment = {
        name: value for name, value in os.environ.items() if not name.startswith("GIT_")
    }
    return subprocess.run(
        ["git", *args],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
        env={
            **environment,
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
        },
    ).stdout


def _git_paths(repository: Path) -> set[str]:
    output = _git(repository, "status", "--porcelain", "--untracked-files=all")
    return {line[3:] for line in output.splitlines()}


def test_first_view_is_created_in_the_studio_folder_beside_the_notebook(
    notebook_path: Path,
) -> None:
    studio = created_one_view(notebook_path)
    project = studio.view("dashboard")

    assert project.root == notebook_path.parent / "studio" / "analysis" / "dashboard"
    assert project.artifacts == (
        notebook_path.parent
        / "__marimo__"
        / "studio"
        / "analysis"
        / "dashboard"
        / ".artifacts"
    )
    assert "view_root" not in notebook_path.read_text(encoding="utf-8")


@requires_git
@pytest.mark.parametrize("ignored", ("", "__marimo__/\n"), ids=("bare", "ignored"))
def test_git_sees_view_sources_and_skips_build_state(
    notebook_path: Path,
    ignored: str,
) -> None:
    repository = notebook_path.parent
    _git(repository, "init", "-q")
    if ignored:
        repository.joinpath(".gitignore").write_text(ignored, encoding="utf-8")
    studio = created_one_view(notebook_path)
    project = studio.view("dashboard")

    _build(project)

    assert (project.artifacts / "development.json").is_file()
    paths = _git_paths(repository)
    assert "studio/analysis/dashboard/view.toml" in paths
    assert not any(
        part in {"__marimo__", ".artifacts", ".locks", ".owners"}
        for path in paths
        for part in path.split("/")
    )


@requires_git
def test_loading_views_keeps_owner_records_out_of_git(notebook_path: Path) -> None:
    repository = notebook_path.parent
    _git(repository, "init", "-q")
    studio = created_one_view(notebook_path)
    owners = view_owner_path(studio.view_root, "dashboard").parent
    owners.joinpath(".gitignore").unlink()

    load_studio(notebook_path)

    paths = _git_paths(repository)
    assert "studio/analysis/dashboard/view.toml" in paths
    assert not any(".owners" in path.split("/") for path in paths)


def test_build_state_moves_with_the_python_cache_prefix(
    notebook_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prefix = tmp_path / "output"
    monkeypatch.setattr(sys, "pycache_prefix", str(prefix))
    studio = created_one_view(notebook_path)
    project = studio.view("dashboard")

    _build(project)

    assert project.artifacts.is_relative_to(prefix)
    assert (project.artifacts / "development.json").is_file()
    assert not notebook_path.parent.joinpath("__marimo__").exists()


def test_a_configured_view_root_keeps_build_state_in_the_output_directory(
    notebook_path: Path,
) -> None:
    _configure(notebook_path, "views")
    prepare_view(notebook_path)
    project = load_studio(notebook_path).view("dashboard")

    _build(project)

    assert project.root == notebook_path.parent / "views" / "dashboard"
    assert project.artifacts.is_relative_to(_default_state_root(notebook_path))
    assert (project.artifacts / "development.json").is_file()
    assert not project.root.joinpath(".artifacts").exists()


def test_status_reports_the_view_root_and_build_state_root(
    notebook_path: Path,
) -> None:
    unconfigured = _status(notebook_path)
    created_one_view(notebook_path)
    configured = _status(notebook_path)

    expected = {
        "view_root": str(notebook_path.parent / "studio" / "analysis"),
        "state_root": str(_default_state_root(notebook_path)),
    }
    assert {key: unconfigured[key] for key in expected} == expected
    assert {key: configured[key] for key in expected} == expected


def test_removing_a_view_removes_its_build_state(notebook_path: Path) -> None:
    created_one_view(notebook_path)
    prepare_view(notebook_path, "report")
    project = load_studio(notebook_path).view("report")
    _build(project)

    delete_view(load_studio(notebook_path), "report")

    assert not project.root.exists()
    assert not project.artifacts.parent.exists()


def test_renaming_a_view_carries_its_build_state(notebook_path: Path) -> None:
    created_one_view(notebook_path)
    prepare_view(notebook_path, "report")
    project = load_studio(notebook_path).view("report")
    _build(project)
    receipt = (project.artifacts / "development.json").read_bytes()
    stale = project.artifacts.parent.with_name("summary") / ".artifacts"
    stale.mkdir(parents=True)
    stale.joinpath("development.json").write_text("{}", encoding="utf-8")

    renamed = rename_view(load_studio(notebook_path), "report", "summary")

    moved = renamed.view("summary").artifacts / "development.json"
    assert moved.read_bytes() == receipt
    assert not project.artifacts.parent.exists()


def test_a_new_view_discards_state_left_under_its_name(notebook_path: Path) -> None:
    studio = created_one_view(notebook_path)
    leftover = studio.locations.artifacts("report") / "development.json"
    leftover.parent.mkdir(parents=True)
    leftover.write_text("{}", encoding="utf-8")

    prepare_view(notebook_path, "report")
    project = load_studio(notebook_path).view("report")

    assert not leftover.exists()
    assert read_artifact_state(project, "development").state is None


def test_a_lease_reports_a_view_removed_outside_studio(notebook_path: Path) -> None:
    project = created_one_view(notebook_path).view("dashboard")
    _build(project)
    lease = lease_published_artifact(project, "development")
    assert lease is not None
    shutil.rmtree(project.root)

    with pytest.raises(ConfigurationError, match="removed"):
        lease.share()
    lease.close()


def test_a_view_root_inside_the_build_state_is_rejected(notebook_path: Path) -> None:
    _configure(notebook_path, "__marimo__/studio/analysis/views")

    with pytest.raises(ConfigurationError, match="inside Studio's view build state"):
        prepare_view(notebook_path)


def test_a_view_that_would_contain_build_state_is_rejected(
    notebook_path: Path,
) -> None:
    _configure(notebook_path, "__marimo__/studio")
    view = _default_state_root(notebook_path)
    view.mkdir(parents=True)
    view.joinpath("view.toml").write_text(
        'schema = 2\nprovider = "marimo-studio/vanilla"\ncapabilities = []\n',
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match="contains Studio's view build state"):
        load_studio(notebook_path)


@pytest.mark.skipif(
    sys.platform == "win32", reason="symlink creation needs elevated Windows access"
)
def test_a_linked_build_state_path_is_rejected_before_any_write(
    notebook_path: Path,
    tmp_path: Path,
) -> None:
    created_one_view(notebook_path)
    outside = tmp_path / "outside"
    outside.joinpath("analysis", "dashboard").mkdir(parents=True)
    output = notebook_path.parent / "__marimo__"
    output.mkdir()
    output.joinpath("studio").symlink_to(outside, target_is_directory=True)

    with pytest.raises(ConfigurationError, match="cannot keep view build state"):
        load_studio(notebook_path)

    assert sorted(path.relative_to(outside) for path in outside.rglob("*")) == [
        Path("analysis"),
        Path("analysis/dashboard"),
    ]


def test_state_cleanup_keeps_a_directory_that_holds_a_view(
    notebook_path: Path,
) -> None:
    studio = created_one_view(notebook_path)
    # A state path that spells an authored view, as a case-insensitive file
    # system can make two different spellings name one directory.
    authored = studio.locations.artifacts("report").parent
    authored.joinpath(".artifacts").mkdir(parents=True)
    authored.joinpath("view.toml").write_text("schema = 2\n", encoding="utf-8")
    receipt = authored / ".artifacts" / "development.json"
    receipt.write_text("{}", encoding="utf-8")
    elsewhere = studio.view("dashboard")
    misplaced = replace(elsewhere, name="report")

    remove_artifact_state(misplaced)
    move_artifact_state(misplaced, replace(elsewhere, name="x"))

    assert authored.joinpath("view.toml").is_file()
    assert receipt.read_text(encoding="utf-8") == "{}"


def test_a_late_writer_cannot_recreate_state_for_a_removed_view(
    notebook_path: Path,
) -> None:
    created_one_view(notebook_path)
    prepare_view(notebook_path, "report")
    project = load_studio(notebook_path).view("report")
    _build(project)
    delete_view(load_studio(notebook_path), "report")

    with pytest.raises(FileNotFoundError), build_lock(project):
        pass

    assert not project.artifacts.parent.exists()


def test_a_view_recreated_outside_studio_starts_unbuilt(notebook_path: Path) -> None:
    created_one_view(notebook_path)
    prepare_view(notebook_path, "report")
    old = load_studio(notebook_path).view("report")
    revision = _build(old)
    shutil.rmtree(old.root)
    load_studio(notebook_path)
    shutil.copytree(old.root.with_name("dashboard"), old.root)

    recreated = load_studio(notebook_path).view("report")

    assert read_artifact_state(recreated, "development").state is None
    assert lease_published_artifact(recreated, "development") is None
    assert _build(recreated) != revision


def test_removing_a_view_keeps_other_files_beside_its_build_state(
    notebook_path: Path,
) -> None:
    created_one_view(notebook_path)
    prepare_view(notebook_path, "report")
    project = load_studio(notebook_path).view("report")
    _build(project)
    notes = project.artifacts.parent / "notes.md"
    notes.write_text("kept", encoding="utf-8")

    delete_view(load_studio(notebook_path), "report")

    assert not project.artifacts.exists()
    assert notes.read_text(encoding="utf-8") == "kept"


@pytest.mark.skipif(
    sys.platform == "win32", reason="symlink creation needs elevated Windows access"
)
def test_build_state_follows_a_linked_marimo_output_directory(
    notebook_path: Path,
    tmp_path: Path,
) -> None:
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    notebook_path.parent.joinpath("__marimo__").symlink_to(
        scratch, target_is_directory=True
    )
    project = created_one_view(notebook_path).view("dashboard")

    _build(project)

    assert (scratch / "studio" / "analysis" / "dashboard" / ".artifacts").is_dir()


@pytest.mark.skipif(
    sys.platform == "win32", reason="symlink creation needs elevated Windows access"
)
def test_a_relative_linked_cache_prefix_gives_a_resolved_state_root(
    notebook_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "target"
    target.mkdir()
    tmp_path.joinpath("linked").symlink_to(target, target_is_directory=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "pycache_prefix", "linked")
    project = created_one_view(notebook_path).view("dashboard")

    _build(project)

    assert project.artifacts.is_relative_to(target.resolve())
    assert (project.artifacts / "development.json").is_file()


@pytest.mark.parametrize("occupied", ("studio", "studio/analysis"))
def test_a_file_on_the_build_state_path_is_reported(
    notebook_path: Path, occupied: str
) -> None:
    created_one_view(notebook_path)
    file = notebook_path.parent / "__marimo__" / occupied
    file.parent.mkdir(parents=True)
    file.write_text("", encoding="utf-8")

    with pytest.raises(ConfigurationError, match="cannot keep view build state"):
        load_studio(notebook_path)


@pytest.mark.skipif(
    sys.platform == "win32", reason="symlink creation needs elevated Windows access"
)
def test_build_state_follows_a_linked_output_directory_under_the_cache_prefix(
    notebook_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prefix = (tmp_path / "prefix").resolve()
    folder = notebook_path.parent.resolve()
    mirrored = Path(prefix, *folder.parts[1:], "__marimo__")
    mirrored.parent.mkdir(parents=True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    mirrored.symlink_to(elsewhere, target_is_directory=True)
    monkeypatch.setattr(sys, "pycache_prefix", str(prefix))
    project = created_one_view(notebook_path).view("dashboard")

    _build(project)

    receipt = elsewhere / "studio" / "analysis" / "dashboard" / ".artifacts"
    assert (receipt / "development.json").is_file()


def test_a_new_view_leaves_state_that_a_running_build_still_owns(
    notebook_path: Path,
) -> None:
    studio = created_one_view(notebook_path)
    leftover = studio.locations.artifacts("report") / "development.json"
    leftover.parent.mkdir(parents=True)
    leftover.write_text("{}", encoding="utf-8")
    build_lock_file = studio.view_root / ".locks" / "report.build.lock"

    # Another process is still building the earlier view named report.
    with FileTree(studio.view_root).lock(build_lock_file):
        prepare_view(notebook_path, "report")

    assert leftover.read_text(encoding="utf-8") == "{}"
    report = load_studio(notebook_path).view("report")
    assert read_artifact_state(report, "development").state is None


def _second_notebook(notebook: Path, name: str) -> Path:
    second = notebook.with_name(name)
    shutil.copy(notebook, second)
    return second


def test_the_host_state_directory_holds_build_state_outside_the_project(
    notebook_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = tmp_path / "host-state"
    monkeypatch.setenv("MARIMO_STUDIO_STATE_DIR", str(host))
    project = created_one_view(notebook_path).view("dashboard")

    _build(project)

    assert project.artifacts.is_relative_to(host.resolve())
    assert (project.artifacts / "development.json").is_file()
    assert not notebook_path.parent.joinpath("__marimo__", "studio").exists()


def test_each_notebook_gets_its_own_folder_in_the_host_state_directory(
    notebook_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = tmp_path / "host-state"
    monkeypatch.setenv("MARIMO_STUDIO_STATE_DIR", str(host))
    notebooks = (tmp_path / "a" / "analysis.py", tmp_path / "b" / "analysis.py")
    for notebook in notebooks:
        notebook.parent.mkdir()
        shutil.copy(notebook_path, notebook)

    first, second = (Path(str(_status(path)["state_root"])) for path in notebooks)

    assert first.parent == second.parent == host.resolve()
    assert first != second


def test_the_host_state_directory_overrides_the_configured_state_directory(
    notebook_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created_one_view(notebook_path)
    update_notebook_config(
        notebook_path, lambda config: config.update(state_dir="state")
    )
    host = tmp_path / "host-state"
    monkeypatch.setenv("MARIMO_STUDIO_STATE_DIR", str(host))

    assert Path(str(_status(notebook_path)["state_root"])).parent == host.resolve()


def test_an_empty_host_state_directory_keeps_the_default(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created_one_view(notebook_path)
    monkeypatch.setenv("MARIMO_STUDIO_STATE_DIR", "")

    default = notebook_path.parent / "__marimo__" / "studio" / "analysis"
    assert _status(notebook_path)["state_root"] == str(default)


def test_the_host_state_directory_must_be_an_absolute_path(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created_one_view(notebook_path)
    monkeypatch.setenv("MARIMO_STUDIO_STATE_DIR", "relative/state")

    with pytest.raises(ConfigurationError, match="must be an absolute path"):
        load_studio(notebook_path)


def test_a_configured_state_directory_holds_build_state(
    notebook_path: Path,
    tmp_path: Path,
) -> None:
    created_one_view(notebook_path)
    update_notebook_config(
        notebook_path, lambda config: config.update(state_dir=".cache/studio")
    )
    project = load_studio(notebook_path).view("dashboard")

    _build(project)

    directory = (tmp_path / ".cache" / "studio").resolve()
    assert project.artifacts.parent.parent.parent == directory
    assert (project.artifacts / "development.json").is_file()


def test_a_project_state_directory_resolves_from_its_configuration_file(
    notebook_path: Path,
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "notebooks" / "analysis.py"
    notebook.parent.mkdir()
    shutil.copy(notebook_path, notebook)
    tmp_path.joinpath("pyproject.toml").write_text(
        "[tool.marimo-studio]\n"
        'notebook = "notebooks/analysis.py"\n'
        'state_dir = "state"\n'
        'default = "dashboard"\n',
        encoding="utf-8",
    )
    prepare_view(notebook)

    state_root = Path(str(_status(notebook)["state_root"]))

    assert state_root.parent == (tmp_path / "state").resolve()


def test_notebooks_that_share_a_state_directory_keep_separate_state(
    notebook_path: Path,
) -> None:
    created_one_view(notebook_path)
    update_notebook_config(
        notebook_path, lambda config: config.update(state_dir="shared")
    )
    second = _second_notebook(notebook_path, "second.py")
    prepare_view(second)
    first_project = load_studio(notebook_path).view("dashboard")
    second_project = load_studio(second).view("dashboard")

    _build(first_project)
    _build(second_project)

    assert first_project.artifacts.parent.parent.parent == (
        second_project.artifacts.parent.parent.parent
    )
    assert first_project.artifacts != second_project.artifacts
    assert read_artifact_state(first_project, "development").state is not None


@pytest.mark.parametrize(
    ("value", "message"),
    (
        ("", "must be a non-empty relative path"),
        (3, "must be a non-empty relative path"),
        (".", "must be a non-empty relative path"),
        ("/var/cache/studio", "must be a non-empty relative path"),
        ("~/studio-state", "names a home directory"),
        ("../state", "one portable path component"),
        ("state\0dir", "control characters"),
    ),
)
def test_an_invalid_state_directory_is_a_configuration_error(
    notebook_path: Path,
    value: object,
    message: str,
) -> None:
    created_one_view(notebook_path)
    update_notebook_config(notebook_path, lambda config: config.update(state_dir=value))

    with pytest.raises(ConfigurationError, match=message):
        load_studio(notebook_path)


def test_a_file_at_the_configured_state_directory_is_reported(
    notebook_path: Path,
) -> None:
    created_one_view(notebook_path)
    notebook_path.with_name("state").write_text("", encoding="utf-8")
    update_notebook_config(
        notebook_path, lambda config: config.update(state_dir="state")
    )

    with pytest.raises(ConfigurationError, match="cannot keep view build state"):
        load_studio(notebook_path)


@pytest.mark.skipif(
    sys.platform == "win32", reason="symlink creation needs elevated Windows access"
)
def test_a_linked_notebook_folder_in_the_host_state_directory_is_rejected(
    notebook_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created_one_view(notebook_path)
    monkeypatch.setenv("MARIMO_STUDIO_STATE_DIR", str(tmp_path / "host-state"))
    folder = Path(str(_status(notebook_path)["state_root"]))
    folder.parent.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    folder.symlink_to(outside, target_is_directory=True)

    with pytest.raises(ConfigurationError, match="cannot keep view build state"):
        load_studio(notebook_path)

    assert list(outside.iterdir()) == []


def test_a_configured_catalog_rebuilds_state_left_inside_its_views(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure(notebook_path, "views")
    prepare_view(notebook_path)
    project = load_studio(notebook_path).view("dashboard")
    _build(project)
    # Studio 0.3 kept this state inside each view of a configured catalog.
    earlier = project.root / ".artifacts"
    shutil.move(project.artifacts, earlier)
    builds = _count_provider_builds(monkeypatch, project)

    _build(project)

    assert builds == ["dashboard"]
    assert (project.artifacts / "development.json").is_file()
    assert (earlier / "development.json").is_file()


def test_build_state_without_its_owner_stamp_is_rebuilt(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = created_one_view(notebook_path).view("dashboard")
    _build(project)
    # State that another tool copied in carries no record of this view.
    project.artifacts.joinpath("owner").unlink()
    builds = _count_provider_builds(monkeypatch, project)

    assert read_artifact_state(project, "development").state is None
    _build(project)
    assert builds == ["dashboard"]


def test_renaming_a_recreated_view_leaves_the_earlier_build_behind(
    notebook_path: Path,
) -> None:
    created_one_view(notebook_path)
    prepare_view(notebook_path, "report")
    old = load_studio(notebook_path).view("report")
    _build(old)
    shutil.rmtree(old.root)
    load_studio(notebook_path)
    shutil.copytree(old.root.with_name("dashboard"), old.root)

    renamed = rename_view(load_studio(notebook_path), "report", "summary")

    summary = renamed.view("summary")
    assert read_artifact_state(summary, "development").state is None
    assert lease_published_artifact(summary, "development") is None


def test_a_deletion_with_incomplete_cleanup_still_removes_build_state(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created_one_view(notebook_path)
    prepare_view(notebook_path, "report")
    project = load_studio(notebook_path).view("report")
    _build(project)
    remove = FileTree.remove

    def fail_staged_cleanup(tree: FileTree, path: Path, **options: Any) -> None:
        if path.name == "report" and path.joinpath("view.toml").exists():
            raise PermissionError("simulated Windows handle")
        remove(tree, path, **options)

    monkeypatch.setattr(FileTree, "remove", fail_staged_cleanup)

    with pytest.raises(ViewDeletionError):
        delete_view(load_studio(notebook_path), "report")

    assert not project.artifacts.exists()


def test_the_catalog_generation_follows_configuration_not_environment(
    notebook_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created_one_view(notebook_path)
    default = _status(notebook_path)["generation"]
    monkeypatch.setenv("MARIMO_STUDIO_STATE_DIR", str(tmp_path / "host-state"))
    hosted = _status(notebook_path)["generation"]
    update_notebook_config(
        notebook_path, lambda config: config.update(state_dir="state")
    )

    assert hosted == default
    assert _status(notebook_path)["generation"] != default


@pytest.mark.skipif(
    sys.platform == "win32", reason="symlink creation needs elevated Windows access"
)
def test_the_next_build_replaces_a_linked_owner_stamp(
    notebook_path: Path,
    tmp_path: Path,
) -> None:
    project = created_one_view(notebook_path).view("dashboard")
    _build(project)
    target = tmp_path / "elsewhere"
    target.write_text("kept", encoding="utf-8")
    stamp = project.artifacts / "owner"
    stamp.unlink()
    stamp.symlink_to(target)

    assert read_artifact_state(project, "development").state is None
    _build(project)
    assert read_artifact_state(project, "development").state is not None
    assert target.read_text(encoding="utf-8") == "kept"


def test_a_copied_project_reuses_its_builds(
    notebook_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    revision = _build(created_one_view(notebook_path).view("dashboard"))
    copy = tmp_path / "copy"
    copy.mkdir()
    shutil.copy(notebook_path, copy / notebook_path.name)
    for folder in ("studio", "__marimo__"):
        shutil.copytree(tmp_path / folder, copy / folder)
    project = load_studio(copy / notebook_path.name).view("dashboard")
    builds = _count_provider_builds(monkeypatch, project)

    assert _build(project) == revision
    assert builds == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_other_accounts_cannot_read_a_notebook_state_folder(
    notebook_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MARIMO_STUDIO_STATE_DIR", str(tmp_path / "host-state"))
    project = created_one_view(notebook_path).view("dashboard")

    _build(project)

    folder = project.locations.state_root
    assert stat.S_IMODE(folder.stat().st_mode) & 0o077 == 0


def test_a_new_view_keeps_state_that_a_reader_still_holds(
    notebook_path: Path,
) -> None:
    created_one_view(notebook_path)
    prepare_view(notebook_path, "report")
    old = load_studio(notebook_path).view("report")
    _build(old)
    receipt = old.artifacts / "development.json"
    lease = lease_published_artifact(old, "development")
    assert lease is not None
    try:
        shutil.rmtree(old.root)
        load_studio(notebook_path)

        prepare_view(notebook_path, "report")

        assert receipt.is_file()
        report = load_studio(notebook_path).view("report")
        assert read_artifact_state(report, "development").state is None
    finally:
        lease.close()


_CACHE_TAG_SIGNATURE = b"Signature: 8a477f597d28d172789f06886806bc55"


def _restore(source: Path, target: Path, *, honor_cache_tags: bool = False) -> None:
    """Copy a notebook folder the way a backup restore does.

    Every file and folder gets a new inode and later timestamps.
    ``honor_cache_tags`` keeps each ``CACHEDIR.TAG`` and skips the rest of its
    folder, as backup tools that follow the specification do.
    """

    def skip(_directory: str, names: list[str]) -> list[str]:
        if honor_cache_tags and "CACHEDIR.TAG" in names:
            return [name for name in names if name != "CACHEDIR.TAG"]
        return []

    target.mkdir(exist_ok=True)
    shutil.copy(source / "analysis.py", target / "analysis.py")
    for folder in ("studio", "__marimo__"):
        shutil.copytree(
            source / folder, target / folder, copy_function=shutil.copy, ignore=skip
        )
    later = time.time() + 3600
    for path in (target, *target.rglob("*")):
        os.utime(path, (later, later))


def _restore_in_place(folder: Path, *, honor_cache_tags: bool = False) -> None:
    backup = folder / "backup"
    backup.mkdir()
    for name in ("analysis.py", "studio", "__marimo__"):
        shutil.move(folder / name, backup / name)
    _restore(backup, folder, honor_cache_tags=honor_cache_tags)


def _published_document(project: CatalogProject) -> str | None:
    lease = lease_published_artifact(project, "development")
    if lease is None:
        return None
    with lease:
        return lease.read_text(lease.artifact.document)


def test_building_a_view_tags_its_build_state_folder_as_a_cache(
    notebook_path: Path,
) -> None:
    _build(created_one_view(notebook_path).view("dashboard"))

    output = notebook_path.parent / "__marimo__"
    tag = output / "studio" / "CACHEDIR.TAG"
    assert tag.read_bytes().startswith(_CACHE_TAG_SIGNATURE)
    assert not (output / "CACHEDIR.TAG").exists()


def test_a_host_state_directory_tags_each_notebook_folder(
    notebook_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = tmp_path / "host-state"
    monkeypatch.setenv("MARIMO_STUDIO_STATE_DIR", str(host))
    project = created_one_view(notebook_path).view("dashboard")

    _build(project)

    tag = project.locations.state_root / "CACHEDIR.TAG"
    assert tag.read_bytes().startswith(_CACHE_TAG_SIGNATURE)
    assert not (host / "CACHEDIR.TAG").exists()


@pytest.mark.skipif(
    sys.platform == "win32", reason="symlink creation needs elevated Windows access"
)
def test_a_build_state_folder_that_cannot_be_tagged_still_builds(
    notebook_path: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger="marimo.studio")
    project = created_one_view(notebook_path).view("dashboard")
    folder = notebook_path.parent / "__marimo__" / "studio"
    folder.mkdir(parents=True)
    folder.joinpath("CACHEDIR.TAG").symlink_to(tmp_path / "elsewhere")

    _build(project)

    assert _published_document(project) is not None
    assert not (tmp_path / "elsewhere").exists()
    assert any(
        "Could not tag" in record.getMessage() and str(folder) in record.getMessage()
        for record in caplog.records
    )


@pytest.mark.parametrize("place", ("new path", "same path"))
def test_a_restored_notebook_folder_reuses_builds_and_rebuilds_edits(
    notebook_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    place: str,
) -> None:
    revision = _build(created_one_view(notebook_path).view("dashboard"))
    if place == "new path":
        _restore(tmp_path, tmp_path / "restored")
        notebook = tmp_path / "restored" / "analysis.py"
    else:
        _restore_in_place(tmp_path)
        notebook = notebook_path
    project = load_studio(notebook).view("dashboard")
    builds = _count_provider_builds(monkeypatch, project)

    assert _status(notebook)["views"]
    assert _build(project) == revision
    assert builds == []

    document = project.root / "index.html"
    document.write_text(
        document.read_text(encoding="utf-8").replace(
            "<body>", "<body><p>after restore</p>", 1
        ),
        encoding="utf-8",
    )
    assert _build(project) != revision
    assert builds == ["dashboard"]
    published = _published_document(project)
    assert published is not None
    assert "after restore" in published


def test_views_can_be_created_renamed_and_removed_after_a_restore(
    notebook_path: Path,
    tmp_path: Path,
) -> None:
    created_one_view(notebook_path)
    prepare_view(notebook_path, "report")
    _build(load_studio(notebook_path).view("report"))
    _restore(tmp_path, tmp_path / "restored")
    notebook = tmp_path / "restored" / "analysis.py"

    prepare_view(notebook, "extra")
    renamed = rename_view(load_studio(notebook), "report", "summary")
    _build(renamed.view("summary"))
    remaining = delete_view(load_studio(notebook), "extra")

    assert set(remaining.views) == {"dashboard", "summary"}
    assert _published_document(remaining.view("summary")) is not None


def test_a_backup_that_honors_cache_tags_keeps_views_and_drops_build_state(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = created_one_view(notebook_path).view("dashboard")
    _build(project)

    _restore_in_place(notebook_path.parent, honor_cache_tags=True)

    project = load_studio(notebook_path).view("dashboard")
    assert project.manifest.is_file()
    assert not project.artifacts.exists()
    assert _published_document(project) is None
    builds = _count_provider_builds(monkeypatch, project)
    _build(project)
    assert builds == ["dashboard"]
    assert _published_document(project) is not None
