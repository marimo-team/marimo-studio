from __future__ import annotations

import shutil
from collections.abc import MutableMapping
from dataclasses import replace
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any, cast

import pytest

from marimo_studio._artifacts.paths import artifact_root, project_artifacts
from marimo_studio._processes.supervisor import ProcessCleanupError
from marimo_studio._providers.host.registry import provider_registry
from marimo_studio._views.project_inspection import inspection_request
from marimo_studio._views.publication_hold import (
    acquire_publication_hold,
    publication_hold_path,
    release_publication_hold,
)
from marimo_studio._workspace_api import changes as source_changes
from marimo_studio._workspace_api.changes import SourceChange, SourceChangeProducer
from marimo_studio.errors import ConfigurationError
from marimo_studio.view_providers import BuildInput, InspectionRequest

from ..app_helpers import created_one_view
from ..helpers import update_notebook_config
from ..source_change_test_support import counting_registry as _counting_registry


def _watch_only_registry(
    monkeypatch: pytest.MonkeyPatch,
    provider_id: str,
    watch_root: PurePosixPath,
) -> Any:
    registered = provider_registry().get(provider_id)

    class Provider:
        inspections = 0

        def inspect(self, request: InspectionRequest) -> object:
            self.inspections += 1
            inspection = registered.inspect(request)
            return replace(
                inspection,
                documents=(),
                inputs=(BuildInput(watch_root, "directory"),),
                sites=(),
            )

        source: tuple[Path, ...] = ()

        def provenance(self) -> Any:
            return registered.provenance()

    provider = Provider()
    registry = SimpleNamespace(
        get=lambda _selected: provider,
        validate_project=lambda project: project,
    )
    monkeypatch.setattr(source_changes, "provider_registry", lambda: registry)
    return provider


def test_catalog_reuses_unchanged_inspection_and_detects_direct_edits(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = created_one_view(notebook_path)
    project = studio.views["dashboard"]
    provider = _counting_registry(monkeypatch, project.provider)

    producer = SourceChangeProducer(studio, project.name)
    for _ in range(2):
        assert producer.poll() is None

    assert provider.inspections == 1
    assert producer.catalog_current()

    source = project.root / "index.html"
    source.write_text(source.read_text(encoding="utf-8") + "\n", encoding="utf-8")

    assert not producer.catalog_current()
    change = producer.poll()
    assert change is not None
    assert change.files[0]["path"] == "index.html"
    assert cast(str, change.files[0]["revision"]).startswith("sha256:")
    assert producer.catalog_current()
    assert provider.inspections == 2


def test_an_edit_during_inspection_triggers_reinspection(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = created_one_view(notebook_path)
    project = studio.views["dashboard"]
    provider = _counting_registry(monkeypatch, project.provider)
    source = project.root / "index.html"
    inspect = provider.inspect

    def inspect_then_edit(request: Any) -> Any:
        inspection = inspect(request)
        if provider.inspections == 1:
            source.write_text(
                source.read_text(encoding="utf-8") + "\n<p>edited</p>\n",
                encoding="utf-8",
            )
        return inspection

    monkeypatch.setattr(provider, "inspect", inspect_then_edit)

    producer = SourceChangeProducer(studio, project.name)

    assert not producer.catalog_current()
    change = producer.poll()
    assert change is not None
    assert change.kind == "project"
    assert provider.inspections == 2
    assert producer.catalog_current()
    assert producer.poll() is None


def test_a_file_created_in_a_watched_folder_during_inspection_triggers_reinspection(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = created_one_view(notebook_path)
    project = studio.views["dashboard"]
    (project.root / "src").mkdir()
    (project.root / "src" / "app.js").write_text("export {};\n", encoding="utf-8")
    provider = _watch_only_registry(monkeypatch, project.provider, PurePosixPath("src"))
    inspect = provider.inspect

    def inspect_then_create(request: InspectionRequest) -> object:
        inspection = inspect(request)
        if provider.inspections == 2:
            (project.root / "src" / "chart.js").write_text(
                "export {};\n", encoding="utf-8"
            )
        return inspection

    monkeypatch.setattr(provider, "inspect", inspect_then_create)
    producer = SourceChangeProducer(studio, project.name)
    (project.root / "src" / "app.js").write_text(
        "export const a = 1;\n", encoding="utf-8"
    )

    assert producer.poll() is not None
    assert provider.inspections == 2
    assert not producer.catalog_current()
    assert producer.poll() is not None
    assert provider.inspections == 3


def test_publication_hold_release_and_expiry_trigger_reconciliation(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import marimo_studio._views.publication_hold as hold_module

    studio = created_one_view(notebook_path)
    project = studio.views["dashboard"]
    now = 1_000.0
    monkeypatch.setattr(hold_module, "time", SimpleNamespace(time=lambda: now))
    producer = SourceChangeProducer(studio, project.name)
    project_revision = producer.catalog()[2]
    assert publication_hold_path(project.root) in producer.watch_plan.files

    hold = acquire_publication_hold(project.root, owner="agent", ttl=10)
    assert not producer.catalog_current()
    assert producer.poll() == SourceChange("project", ())
    assert producer.catalog_current()
    release_publication_hold(project.root, hold.token)
    assert not producer.catalog_current()
    assert producer.poll() == SourceChange("project", ())

    acquire_publication_hold(project.root, owner="agent", ttl=10)
    assert producer.poll() == SourceChange("project", ())
    now = 1_010.0
    assert not producer.catalog_current()
    assert producer.poll() == SourceChange("project", ())
    assert producer.catalog_current()
    assert producer.catalog()[2] == project_revision


def test_catalog_watches_source_documents_outside_build_inputs(
    notebook_path: Path,
) -> None:
    studio = created_one_view(notebook_path)
    project = studio.views["dashboard"]
    producer = SourceChangeProducer(studio, project.name)
    initial_input_id = producer.catalog()[2]
    instructions = project.root / "AGENTS.md"

    instructions.write_text(
        instructions.read_text(encoding="utf-8") + "\nPrefer focused modules.\n",
        encoding="utf-8",
    )

    change = producer.poll()
    assert change is not None
    assert change.kind == "project"
    assert change.files[0]["path"] == "AGENTS.md"
    assert cast(str, change.files[0]["revision"]).startswith("sha256:")
    assert producer.catalog()[2] == initial_input_id


def test_source_monitor_surfaces_provider_process_cleanup_failure(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = created_one_view(notebook_path)

    class Provider:
        source: tuple[Path, ...] = ()

        def inspect(self, _request: object) -> object:
            try:
                raise ProcessCleanupError("source monitor process survived")
            except ProcessCleanupError as cleanup:
                raise RuntimeError("provider inspection failed") from cleanup

    registry = SimpleNamespace(
        get=lambda _selected: Provider(),
        validate_project=lambda project: project,
    )
    monkeypatch.setattr(source_changes, "provider_registry", lambda: registry)

    with pytest.raises(
        ProcessCleanupError,
        match="source monitor process survived",
    ):
        SourceChangeProducer(studio, "dashboard")


def test_catalog_detects_a_file_added_to_an_empty_directory_and_its_removal(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = created_one_view(notebook_path)
    project = studio.views["dashboard"]
    _watch_only_registry(
        monkeypatch,
        project.provider,
        PurePosixPath("."),
    )
    empty = project.root / "empty"
    empty.mkdir()
    producer = SourceChangeProducer(studio, project.name)
    added = empty / "interaction.js"

    added.write_text("export const active = true;\n", encoding="utf-8")
    assert not producer.catalog_current()
    created = producer.poll()
    added.unlink()
    removed = producer.poll()

    assert created is not None
    assert created.kind == "project"
    assert created.files == ()
    assert removed == SourceChange(kind="project", files=())


def test_watch_plan_stays_bounded_by_declared_roots(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = created_one_view(notebook_path)
    project = studio.views["dashboard"]
    sources = tuple(
        project.root / f"source-{index}.txt" for index in range(len(studio.views) + 5)
    )
    for index, source in enumerate(sources):
        source.write_text(
            str(index),
            encoding="utf-8",
        )
    _watch_only_registry(monkeypatch, project.provider, PurePosixPath("."))

    plan = SourceChangeProducer(studio, project.name).watch_plan

    assert plan.roots == (project.root.absolute(),)
    assert plan.excluded == (project_artifacts(project).absolute(),)
    assert len(plan.files) <= len(studio.views) + 4
    assert set(plan.files).isdisjoint(source.absolute() for source in sources)


def test_source_scan_counts_directories_toward_its_entry_limit(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = created_one_view(notebook_path)
    project = studio.views["dashboard"]
    watched = project.root / "watched"
    watched.mkdir()
    _watch_only_registry(monkeypatch, project.provider, PurePosixPath("watched"))
    producer = SourceChangeProducer(studio, project.name)
    for index in range(3):
        (watched / f"empty-{index}").mkdir()
    budget = SimpleNamespace(
        max_file_bytes=source_changes.BUILD_INPUT_BUDGET.max_file_bytes,
        max_files=3,
    )
    monkeypatch.setattr(source_changes, "BUILD_INPUT_BUDGET", budget)

    with pytest.raises(ConfigurationError, match="more than 3 entries"):
        producer.poll()


def test_source_scan_stops_when_its_owner_is_cancelled_mid_scan(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = created_one_view(notebook_path)
    project = studio.views["dashboard"]
    watched = project.root / "watched"
    watched.mkdir()
    _watch_only_registry(monkeypatch, project.provider, PurePosixPath("watched"))
    producer = SourceChangeProducer(studio, project.name)
    for index in range(5):
        (watched / f"source-{index}.txt").write_text("source", encoding="utf-8")

    class Cancellation:
        checks = 0

        @property
        def cancelled(self) -> bool:
            self.checks += 1
            return self.checks >= 4

    cancellation = Cancellation()
    monkeypatch.setattr(
        source_changes,
        "current_provider_cancellation",
        lambda: cancellation,
    )

    with pytest.raises(ConfigurationError, match="scan was cancelled"):
        producer.poll()


@pytest.mark.supported_python
def test_windows_stamp_hashes_a_bounded_descriptor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "source.txt"
    source.write_bytes(b"first")
    copy = tmp_path / "copy.txt"
    copy.write_bytes(b"first")
    other = tmp_path / "other.txt"
    other.write_bytes(b"other")

    def reject_read_bytes(_path: Path) -> bytes:
        pytest.fail("Windows stamps must not allocate the complete file")

    monkeypatch.setattr(Path, "read_bytes", reject_read_bytes)

    def stamp(path: Path) -> object:
        return source_changes._path_stamp(path, content_hashing=True)

    assert stamp(source) == stamp(copy)
    assert stamp(source) != stamp(other)


@pytest.mark.supported_python
def test_windows_stamp_uses_metadata_for_an_oversized_sparse_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "large.bin"
    size = source_changes.BUILD_INPUT_BUDGET.max_file_bytes + 1
    with source.open("wb") as stream:
        stream.truncate(size)

    monkeypatch.setattr(
        source_changes,
        "digest_secure_file",
        lambda *_args, **_kwargs: pytest.fail("Oversized files must not be hashed"),
    )

    before = source_changes._path_stamp(source, content_hashing=True)
    with source.open("r+b") as stream:
        stream.truncate(size + 1)

    assert source_changes._path_stamp(source, content_hashing=True) != before


def test_changed_file_details_ignore_unadvertised_watch_root_files(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = created_one_view(notebook_path)
    project = studio.views["dashboard"]
    inspection = (
        provider_registry().get(project.provider).inspect(inspection_request(project))
    )
    opaque = project.root / "opaque.bin"
    with opaque.open("wb") as stream:
        stream.truncate(source_changes.BUILD_INPUT_BUDGET.max_file_bytes + 1)
    monkeypatch.setattr(
        source_changes,
        "digest_secure_file",
        lambda *_args, **_kwargs: pytest.fail("Unadvertised files must not be hashed"),
    )

    assert (
        source_changes._changed_files(
            project,
            inspection,
            {("view", opaque)},
        )
        == []
    )


def test_changed_file_details_fall_back_to_full_reconciliation_when_one_is_unstable(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = created_one_view(notebook_path)
    project = studio.views["dashboard"]
    inspection = (
        provider_registry().get(project.provider).inspect(inspection_request(project))
    )
    source = project.root / "index.html"
    stable = project.root / "app.css"
    digest = source_changes.digest_secure_file

    def fail_one_digest(root: Path, path: Path, label: str, *, max_bytes: int) -> str:
        if path == source:
            raise ConfigurationError("source changed during hashing")
        return digest(root, path, label, max_bytes=max_bytes)

    monkeypatch.setattr(
        source_changes,
        "digest_secure_file",
        fail_one_digest,
    )

    assert (
        source_changes._changed_files(
            project,
            inspection,
            {("view", stable), ("view", source)},
        )
        == []
    )


def test_sibling_view_lifecycle_refreshes_inventory_without_project_changes(
    notebook_path: Path,
) -> None:
    studio = created_one_view(notebook_path)
    project = studio.views["dashboard"]
    producer = SourceChangeProducer(studio, project.name)
    added = studio.view_root / "comparison"

    shutil.copytree(project.root, added)
    assert producer.poll() == SourceChange(kind="views", files=())
    assert "comparison" in producer.studio.views
    assert producer.poll() is None

    sibling = producer.studio.views["comparison"]
    sibling.manifest.write_text(
        sibling.manifest.read_text(encoding="utf-8") + "\n",
        encoding="utf-8",
    )
    assert producer.poll() == SourceChange(kind="views", files=())
    assert producer.poll() is None

    shutil.rmtree(added)
    assert producer.poll() == SourceChange(kind="views", files=())
    assert "comparison" not in producer.studio.views
    assert producer.poll() is None


def test_selected_manifest_change_reloads_provider_options(
    notebook_path: Path,
) -> None:
    studio = created_one_view(notebook_path)
    project = studio.views["dashboard"]
    producer = SourceChangeProducer(studio, project.name)
    replacement = project.root / "alternate.html"
    replacement.write_text(
        (project.root / "index.html").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    project.manifest.write_text(
        project.manifest.read_text(encoding="utf-8")
        + '\n[options]\nentrypoint = "alternate.html"\n',
        encoding="utf-8",
    )

    inventory = producer.poll()
    project_change = producer.poll()

    assert inventory == SourceChange(kind="views", files=())
    assert project_change == SourceChange(kind="project", files=())
    assert producer.studio.views["dashboard"].options["entrypoint"] == (
        "alternate.html"
    )


def test_config_change_refreshes_inventory_then_selected_project(
    notebook_path: Path,
) -> None:
    studio = created_one_view(notebook_path)
    producer = SourceChangeProducer(studio, "dashboard")

    def update(config: MutableMapping[str, object]) -> None:
        config["hosts"] = ["server", "snapshot"]

    update_notebook_config(studio.notebook, update)

    assert producer.poll() == SourceChange("views", ())
    assert producer.poll() == SourceChange("project", ())


def test_selected_manifest_missing_and_recovery_each_refresh_project(
    notebook_path: Path,
) -> None:
    studio = created_one_view(notebook_path)
    producer = SourceChangeProducer(studio, "dashboard")
    manifest = studio.views["dashboard"].manifest
    source = manifest.read_text(encoding="utf-8")

    manifest.unlink()

    assert producer.poll() == SourceChange("views", ())
    assert producer.poll() == SourceChange("project", ())
    assert producer.poll() is None

    manifest.write_text(source, encoding="utf-8")

    assert producer.poll() == SourceChange("views", ())
    assert producer.poll() == SourceChange("project", ())


def test_inspection_failure_keeps_a_repair_watch(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = created_one_view(notebook_path)
    project = studio.views["dashboard"]
    registered = provider_registry().get(project.provider)
    source = project.root / "index.html"
    original = source.read_text(encoding="utf-8")
    source.write_text("broken", encoding="utf-8")

    class Provider:
        def inspect(self, selected: object) -> object:
            if source.read_text(encoding="utf-8") == "broken":
                raise ValueError("source is temporarily invalid")
            return registered.inspect(cast(Any, selected))

        source: tuple[Path, ...] = ()

        def provenance(self) -> Any:
            return registered.provenance()

    registry = SimpleNamespace(
        get=lambda _selected: Provider(),
        validate_project=lambda project: project,
    )
    monkeypatch.setattr(source_changes, "provider_registry", lambda: registry)
    producer = SourceChangeProducer(studio, project.name)
    cache_probe = artifact_root(project) / ".cache" / "watch-probe"
    cache_probe.parent.mkdir(parents=True, exist_ok=True)
    cache_probe.write_text("cache", encoding="utf-8")

    assert producer.poll() is None

    source.write_text(original, encoding="utf-8")
    repaired = producer.poll()

    assert repaired is not None
    assert repaired.kind == "project"


def test_failed_reinspection_invalidates_the_previous_catalog(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = created_one_view(notebook_path)
    project = studio.views["dashboard"]
    registered = provider_registry().get(project.provider)
    source = project.root / "index.html"
    fail = False

    class Provider:
        def inspect(self, selected: object) -> object:
            if fail:
                raise ValueError("source is temporarily invalid")
            return registered.inspect(cast(Any, selected))

        source: tuple[Path, ...] = ()

        def provenance(self) -> Any:
            return registered.provenance()

    registry = SimpleNamespace(
        get=lambda _selected: Provider(),
        validate_project=lambda project: project,
    )
    monkeypatch.setattr(source_changes, "provider_registry", lambda: registry)
    producer = SourceChangeProducer(studio, project.name)
    assert producer.catalog()[1].documents

    fail = True
    source.write_text(
        source.read_text(encoding="utf-8") + "\n",
        encoding="utf-8",
    )
    assert producer.poll() is not None
    with pytest.raises(ConfigurationError, match="inspection is unavailable"):
        producer.catalog()

    fail = False
    source.write_text(
        source.read_text(encoding="utf-8") + "\n",
        encoding="utf-8",
    )
    assert producer.poll() is not None
    assert producer.catalog()[1].documents


@pytest.mark.parametrize("inspection_number", [1, 2])
def test_file_inputs_detect_an_addition_during_inspection(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    inspection_number: int,
) -> None:
    studio = created_one_view(notebook_path)
    project = studio.views["dashboard"]
    source_root = project.root / "src"
    source_root.mkdir()
    source = source_root / "app.js"
    source.write_text("export const value = 1;\n", encoding="utf-8")
    provider = _counting_registry(monkeypatch, project.provider)
    inspect = provider.inspect

    def inspect_then_create(request: InspectionRequest) -> object:
        inspection = inspect(request)
        inputs = tuple(
            BuildInput(PurePosixPath(path.relative_to(project.root).as_posix()), "file")
            for path in sorted(source_root.glob("*.js"))
        )
        if provider.inspections == inspection_number:
            (source_root / "chart.js").write_text("export {};\n", encoding="utf-8")
        return replace(inspection, documents=(), inputs=inputs, sites=())

    monkeypatch.setattr(provider, "inspect", inspect_then_create)
    producer = SourceChangeProducer(studio, project.name)
    if inspection_number == 2:
        source.write_text("export const value = 2;\n", encoding="utf-8")
        assert producer.poll() is not None

    assert not producer.catalog_current()
    assert producer.poll() is not None
    assert producer.catalog_current()
    assert tuple(item.path.as_posix() for item in producer.catalog()[1].inputs) == (
        "src/app.js",
        "src/chart.js",
    )
    assert provider.inspections == inspection_number + 1
    assert producer.poll() is None


def test_a_cancelled_root_scan_skips_provider_inspection(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio = created_one_view(notebook_path)
    project = studio.views["dashboard"]
    provider = _counting_registry(monkeypatch, project.provider)
    monkeypatch.setattr(
        source_changes,
        "current_provider_cancellation",
        lambda: SimpleNamespace(cancelled=True),
    )

    with pytest.raises(ConfigurationError, match="scan was cancelled"):
        SourceChangeProducer(studio, project.name)

    assert provider.inspections == 0
