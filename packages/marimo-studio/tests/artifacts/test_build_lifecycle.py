"""Exercise provider builds, cache hits, cancellation, and publication state."""

from __future__ import annotations

import re
import shutil
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path, PurePosixPath
from threading import Event
from typing import Any

import pytest

import marimo_studio._artifacts.inputs as inputs_module
import marimo_studio._artifacts.publication as publication_module
import marimo_studio._artifacts.repository as repository_module
import marimo_studio._views.build as build_module
from marimo_studio._artifacts.codec import MAX_RECEIPT_DIAGNOSTICS
from marimo_studio._artifacts.inputs import project_revision
from marimo_studio._artifacts.paths import artifact_root
from marimo_studio._artifacts.repository import (
    read_artifact_state,
    read_build_state,
    read_published_artifact,
)
from marimo_studio._artifacts.retention import ArtifactLease, lease_published_artifact
from marimo_studio._filesystem.errors import ConcurrentChangeError
from marimo_studio._filesystem.files import FileTree, Version
from marimo_studio._processes.cancellation import ProviderOperationControl
from marimo_studio._providers.host.registry import provider_registry
from marimo_studio._views.build import publish_view as publish_artifact_lease
from marimo_studio._views.project_inspection import inspection_request
from marimo_studio._workspace.generation import view_generation
from marimo_studio._workspace.project_manifest import CatalogProject
from marimo_studio._workspace.view_owners import (
    encode_view_owner,
    reconcile_view_owners,
    view_owner_path,
)
from marimo_studio.errors import (
    ConfigurationError,
    ViewGenerationConflictError,
    ViewProjectError,
)
from marimo_studio.view_providers import (
    BuildInput,
    BuildRequest,
    BuildResult,
    ProjectDiagnostic,
    ProviderAvailability,
    SourceLocation,
)

from ..artifact_test_support import (
    change_document as _change_document,
)
from ..artifact_test_support import (
    profile_path as _profile_path,
)
from ..artifact_test_support import (
    project as _project,
)
from ..artifact_test_support import (
    publish_artifact,
)
from ..artifact_test_support import (
    read_json as _read_json,
)
from ..artifact_test_support import (
    write_json as _write_json,
)
from ..helpers import load_standalone_project


def test_cache_hit_preserves_successful_build_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = _project(tmp_path)
    provider = provider_registry().get(project.provider)
    build = provider.build
    calls = 0
    warning = ProjectDiagnostic(
        code="provider-build-warning",
        severity="warning",
        message="Provider retained a build warning.",
        hint="Review the generated page.",
    )

    def build_with_warning(request: BuildRequest) -> BuildResult:
        nonlocal calls
        calls += 1
        report = build(request)
        return replace(report, diagnostics=(warning,))

    monkeypatch.setattr(provider, "build", build_with_warning)
    first_lease = publish_artifact_lease(project, "development")
    first = first_lease.artifact
    first_lease.close()
    first_build = read_build_state(project, "development")
    receipt = _read_json(_profile_path(project))
    assert receipt["published"]["diagnostics"] == [warning.to_dict()]
    assert receipt["published"]["duration_ms"] == first_build.duration_ms
    receipt["build"].update(
        phase="failed",
        diagnostics=[
            {
                "code": "later-build-failure",
                "severity": "error",
                "message": "A later attempt failed.",
                "hint": "Retry the build.",
                "source": None,
            }
        ],
        duration_ms=1,
    )
    _write_json(_profile_path(project), receipt)

    cached_lease = publish_artifact_lease(project, "development")
    cached = cached_lease.artifact
    cached_lease.close()
    cached_build = read_build_state(project, "development")

    assert calls == 1
    assert cached.artifact_revision == first.artifact_revision
    assert first_build.diagnostics == (warning,)
    assert first_build.duration_ms is not None
    assert cached_build == first_build
    assert cached_build.project_revision == cached.project_revision
    assert cached_build.artifact_revision == cached.artifact_revision


def test_copied_artifact_rebuilds_for_its_new_view_name(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = _project(tmp_path)
    reconcile_view_owners(project.root.parent, {project.name})
    original_generation = view_generation(project)
    provider = provider_registry().get(project.provider)
    built_names: list[str] = []

    def emit_view_name(request: BuildRequest) -> BuildResult:
        built_names.append(request.project.name)
        (request.staging_root / "index.html").write_text(
            "<!doctype html><html><head></head><body>"
            f'<main id="app-shell"><h1>{request.project.name}</h1></main>'
            "</body></html>",
            encoding="utf-8",
        )
        return BuildResult(PurePosixPath("index.html"), ())

    monkeypatch.setattr(provider, "build", emit_view_name)
    with publish_artifact_lease(
        project,
        "development",
        expected_generation=original_generation,
    ) as original:
        assert "<h1>view</h1>" in original.read_text(original.artifact.document)

    renamed_root = project.root.with_name("renamed")
    shutil.copytree(project.root, renamed_root)
    reconcile_view_owners(project.root.parent, {project.name, "renamed"})
    renamed = load_standalone_project(renamed_root)
    renamed_generation = view_generation(renamed)
    assert renamed_generation != original_generation
    copied = read_published_artifact(renamed, "development")
    assert copied is not None
    assert "<h1>view</h1>" in (copied.root / copied.document).read_text(
        encoding="utf-8"
    )

    with publish_artifact_lease(
        renamed,
        "development",
        expected_generation=renamed_generation,
    ) as rebuilt:
        assert "<h1>renamed</h1>" in rebuilt.read_text(rebuilt.artifact.document)
        assert rebuilt.artifact.project_revision != copied.project_revision

    assert built_names == ["view", "renamed"]
    assert not copied.root.parent.exists()


def test_build_content_hashing_finishes_before_the_mutation_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = _project(tmp_path)
    inside_lock = False
    mutation_lock = build_module.view_mutation_lock
    capture_entry = inputs_module._capture_entry
    publication_files = publication_module.ingest_publication_files
    repository_files = repository_module.artifact_files

    @contextmanager
    def observed_lock(view_root: Path, view_name: str) -> Generator[None]:
        nonlocal inside_lock
        with mutation_lock(view_root, view_name):
            inside_lock = True
            try:
                yield
            finally:
                inside_lock = False

    def observed_capture(*args: Any, **kwargs: Any):
        assert not inside_lock
        return capture_entry(*args, **kwargs)

    def observed_publication_files(*args: Any, **kwargs: Any):
        assert not inside_lock
        return publication_files(*args, **kwargs)

    def observed_repository_files(*args: Any, **kwargs: Any):
        assert not inside_lock
        return repository_files(*args, **kwargs)

    monkeypatch.setattr(build_module, "view_mutation_lock", observed_lock)
    monkeypatch.setattr(inputs_module, "_capture_entry", observed_capture)
    monkeypatch.setattr(
        publication_module,
        "ingest_publication_files",
        observed_publication_files,
    )
    monkeypatch.setattr(
        repository_module,
        "artifact_files",
        observed_repository_files,
    )

    publish_artifact_lease(project, "development").close()
    publish_artifact_lease(project, "development").close()
    _change_document(project, "next revision")
    publish_artifact_lease(project, "development").close()


def test_cached_restore_rebuilds_a_corrupt_retained_artifact(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = _project(tmp_path)
    provider = provider_registry().get(project.provider)
    build = provider.build
    restore = build_module.restore_cached_artifact
    builds = 0
    with publish_artifact_lease(project, "development") as first:
        document = first.artifact.root / first.artifact.document
        expected = document.read_bytes()

    def corrupt_before_restore(*args: Any, **kwargs: Any) -> ArtifactLease | None:
        document.write_bytes(b"x" * len(expected))
        return restore(*args, **kwargs)

    def observed_build(request: BuildRequest) -> BuildResult:
        nonlocal builds
        builds += 1
        return build(request)

    monkeypatch.setattr(provider, "build", observed_build)
    monkeypatch.setattr(
        build_module,
        "restore_cached_artifact",
        corrupt_before_restore,
    )

    with publish_artifact_lease(project, "development") as rebuilt:
        restored = rebuilt.read_bytes(rebuilt.artifact.document)

    assert builds == 1
    assert restored == expected


@pytest.mark.parametrize(
    "corrupt_receipt",
    (False, True),
    ids=("published-receipt", "corrupt-receipt"),
)
def test_prepared_inspection_errors_block_provider_build_and_cached_reuse(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    corrupt_receipt: bool,
) -> None:
    project = _project(tmp_path)
    provider = provider_registry().get(project.provider)
    with publish_artifact_lease(project, "development") as lease:
        published = lease.artifact
    inspection = provider.inspect(inspection_request(project))
    failure = ProjectDiagnostic(
        code="provider-analysis-failed",
        severity="error",
        message="Provider analysis failed.",
        hint="Repair the projection source.",
    )
    failed_inspection = replace(inspection, diagnostics=(failure,))
    input_id = project_revision(
        project,
        failed_inspection,
        provider.provenance(),
    )
    if corrupt_receipt:
        _profile_path(project).write_text("{", encoding="utf-8")
    builds = 0

    def build(_request: BuildRequest) -> BuildResult:
        nonlocal builds
        builds += 1
        return BuildResult(PurePosixPath("index.html"), ())

    monkeypatch.setattr(provider, "build", build)

    with pytest.raises(ViewProjectError, match="Provider analysis failed") as captured:
        publish_artifact_lease(
            project,
            "development",
            inspection=failed_inspection,
            input_id=input_id,
        )

    assert captured.value.public_hint == "Repair the projection source."
    state = read_build_state(project, "development")
    assert builds == 0
    assert input_id == published.project_revision
    assert state.phase == "failed"
    if not corrupt_receipt:
        assert state.artifact_revision == published.artifact_revision
    assert state.project_revision == input_id
    assert state.diagnostics == (failure,)


def test_last_good_artifact_leasing_stays_available_during_provider_build(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = _project(tmp_path)
    first_lease = publish_artifact_lease(project, "development")
    first = first_lease.artifact
    first_lease.close()
    _change_document(project, "next generation")
    provider = provider_registry().get(project.provider)
    build = provider.build
    entered = Event()
    release = Event()

    def wait_during_build(request: BuildRequest) -> BuildResult:
        entered.set()
        if not release.wait(timeout=5):
            raise RuntimeError("test build was not released")
        return build(request)

    monkeypatch.setattr(provider, "build", wait_during_build)
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(
            publish_artifact_lease,
            project,
            "development",
        )
        assert entered.wait(timeout=2)
        retained = lease_published_artifact(project, "development")
        state = read_artifact_state(project, "development")
        assert not future.done()
        release.set()
        built = future.result(timeout=5)

    assert retained is not None
    assert state.artifact is not None
    assert state.state is not None and state.state.published is not None
    assert state.artifact.artifact_revision == first.artifact_revision
    assert state.state.published.artifact_revision == first.artifact_revision
    assert state.build.phase == "building"
    assert state.build.artifact_revision == first.artifact_revision
    retained.close()
    built.close()


def test_manifest_write_failure_records_a_failed_attempt_and_keeps_last_good(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = _project(tmp_path)
    first = publish_artifact(project, "development")
    _change_document(project, "next generation")
    write = FileTree.write

    def fail_manifest(
        tree: FileTree, path: Path, content: bytes, **options: Any
    ) -> Version:
        if path.name == "artifact.json":
            raise OSError("artifact manifest write failed")
        return write(tree, path, content, **options)

    monkeypatch.setattr(FileTree, "write", fail_manifest)

    with pytest.raises(ViewProjectError, match="artifact manifest write failed"):
        publish_artifact(project, "development")

    state = read_artifact_state(project, "development")
    assert state.artifact is not None
    assert state.artifact.artifact_revision == first.artifact_revision
    assert state.build.phase == "failed"
    assert [item.code for item in state.build.diagnostics] == [
        "artifact-publication-failed"
    ]


@pytest.mark.parametrize(
    "cache_hit",
    (False, True),
    ids=("new-publication", "cached-publication"),
)
def test_prune_failure_does_not_leave_an_unreturned_artifact_pin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cache_hit: bool,
) -> None:
    project = _project(tmp_path)
    if cache_hit:
        publish_artifact_lease(project, "development").close()

    def fail_prune(_project: CatalogProject) -> None:
        raise RuntimeError("forced prune failure")

    monkeypatch.setattr(publication_module, "prune_artifacts_locked", fail_prune)

    with pytest.raises(
        (RuntimeError, ViewProjectError),
        match="forced prune failure",
    ):
        publish_artifact_lease(project, "development")

    pins = artifact_root(project) / ".pins"
    assert not pins.exists() or not tuple(pins.glob("*/*"))


def test_base_exception_after_pin_acquisition_releases_the_pin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = _project(tmp_path)

    def interrupt_prune(_project: CatalogProject) -> None:
        raise KeyboardInterrupt("publication interrupted")

    monkeypatch.setattr(
        publication_module,
        "prune_artifacts_locked",
        interrupt_prune,
    )

    with pytest.raises(KeyboardInterrupt, match="publication interrupted"):
        publish_artifact_lease(project, "development")

    pins = artifact_root(project) / ".pins"
    assert not pins.exists() or not tuple(pins.glob("*/*"))


def test_receipt_commit_failure_discards_its_staged_receipt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = _project(tmp_path)
    publish_artifact(project, "development")
    state = repository_module.read_profile_state(project, "development")
    assert state is not None
    control = ProviderOperationControl()

    def fail_commit(_commit: object) -> bool:
        raise OSError("receipt pointer unavailable")

    monkeypatch.setattr(control, "commit_if_active", fail_commit)

    with pytest.raises(OSError, match="receipt pointer unavailable"):
        repository_module.write_profile_state_if_active(
            project,
            state,
            control,
        )

    staging = artifact_root(project) / ".staging"
    assert not tuple(staging.glob("receipt-*.json"))


def _published_text(lease: ArtifactLease) -> str:
    return (lease.artifact.root / "index.html").read_text(encoding="utf-8")


@pytest.mark.parametrize("relative", ("index.html", "view.toml"))
def test_a_change_during_a_build_publishes_the_snapshot_and_then_the_change(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    relative: str,
) -> None:
    project = _project(tmp_path)
    _change_document(project, "before the build")
    live_document = project.root / relative
    provider = provider_registry().get(project.provider)
    before = project_revision(
        project, provider.inspect(inspection_request(project)), provider.provenance()
    )
    build = provider.build
    changes = 0

    def change_live_input(request: BuildRequest) -> BuildResult:
        nonlocal changes
        report = build(request)
        if changes == 0:
            changes += 1
            content = live_document.read_text(encoding="utf-8")
            live_document.write_text(
                content.replace("before the build", "during the build")
                if relative == "index.html"
                else f"{content}# changed during build\n",
                encoding="utf-8",
            )
        return report

    monkeypatch.setattr(provider, "build", change_live_input)

    with publish_artifact_lease(project, "development") as first:
        assert first.artifact.project_revision == before
        assert "before the build" in _published_text(first)
        assert read_build_state(project, "development").phase == "published"
    with publish_artifact_lease(project, "development") as second:
        assert second.artifact.project_revision != before
        text = _published_text(second)
    assert ("during the build" in text) == (relative == "index.html")


def test_a_capture_that_overlaps_a_write_captures_again(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = _project(tmp_path)
    snapshot = inputs_module.snapshot_project
    attempts = 0

    def write_during_first_capture(*args: Any, **kwargs: Any):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            _change_document(project, "written during capture")
            raise ConcurrentChangeError("index.html changed")
        return snapshot(*args, **kwargs)

    monkeypatch.setattr(
        publication_module, "snapshot_project", write_during_first_capture
    )

    with publish_artifact_lease(project, "development") as lease:
        assert "written during capture" in _published_text(lease)
    assert attempts == 2


def test_a_project_that_changes_at_every_capture_names_the_cause(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = _project(tmp_path)
    with publish_artifact_lease(project, "development") as lease:
        published = lease.artifact
    _change_document(project, "changing")

    def always_changing(*_args: Any, **_kwargs: Any):
        raise ConcurrentChangeError("index.html changed")

    monkeypatch.setattr(publication_module, "snapshot_project", always_changing)

    with pytest.raises(ViewProjectError, match="kept changing"):
        publish_artifact_lease(project, "development")

    [diagnostic] = read_build_state(project, "development").diagnostics
    assert diagnostic.code == "project-changing"
    retained = read_published_artifact(project, "development")
    assert retained is not None
    assert retained.artifact_revision == published.artifact_revision


def test_prepared_cache_rechecks_source_before_reporting_success(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    with publish_artifact_lease(project, "development") as lease:
        published = lease.artifact
    provider = provider_registry().get(project.provider)
    inspection = provider.inspect(inspection_request(project))
    input_id = project_revision(
        project,
        inspection,
        provider.provenance(),
    )
    _change_document(project, "changed before prepared cache reuse")

    with pytest.raises(
        ViewProjectError, match="changed before the prepared build started"
    ):
        publish_artifact_lease(
            project,
            "development",
            inspection=inspection,
            input_id=input_id,
        )

    retained = read_published_artifact(project, "development")
    assert retained is not None
    assert retained.artifact_revision == published.artifact_revision
    state = read_build_state(project, "development")
    assert state.phase == "published"
    assert state.project_revision == published.project_revision
    assert state.diagnostics == ()


def test_prepared_build_reports_an_unavailable_provider_before_building(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = _project(tmp_path)
    provider = provider_registry().get(project.provider)
    inspection = provider.inspect(inspection_request(project))
    input_id = project_revision(project, inspection, provider.provenance())
    builds = 0

    def build(_request: BuildRequest) -> BuildResult:
        nonlocal builds
        builds += 1
        return BuildResult(PurePosixPath("index.html"), ())

    monkeypatch.setattr(
        provider,
        "availability",
        lambda: ProviderAvailability(
            False,
            reason="The deno Python package is not installed.",
            action="Install marimo-studio[deno].",
        ),
    )
    monkeypatch.setattr(provider, "build", build)

    with pytest.raises(ViewProjectError, match="is unavailable") as captured:
        publish_artifact_lease(
            project, "development", inspection=inspection, input_id=input_id
        )

    assert builds == 0
    assert captured.value.public_hint == "Install marimo-studio[deno]."
    assert [
        item.code for item in read_build_state(project, "development").diagnostics
    ] == ["provider-unavailable"]


def test_prepared_build_serves_a_current_artifact_without_its_provider(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = _project(tmp_path)
    provider = provider_registry().get(project.provider)
    with publish_artifact_lease(project, "development") as lease:
        published = lease.artifact
    inspection = provider.inspect(inspection_request(project))
    input_id = project_revision(project, inspection, provider.provenance())
    monkeypatch.setattr(
        provider, "availability", lambda: ProviderAvailability(False, reason="Gone.")
    )

    with publish_artifact_lease(
        project, "development", inspection=inspection, input_id=input_id
    ) as lease:
        assert lease.artifact.artifact_revision == published.artifact_revision


def test_prepared_build_uses_snapshot_mount_declarations(tmp_path: Path) -> None:
    project = _project(tmp_path)
    provider = provider_registry().get(project.provider)
    inspection = provider.inspect(inspection_request(project))
    input_id = project_revision(project, inspection, provider.provenance())

    with publish_artifact_lease(
        project,
        "development",
        inspection=replace(inspection, sites=()),
        input_id=input_id,
    ) as lease:
        assert [(site.kind, site.targets) for site in lease.artifact.sites] == [
            ("value", ("summary",)),
        ]


def test_a_change_before_a_cached_restore_restores_the_snapshot_it_matched(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = _project(tmp_path)
    with publish_artifact_lease(project, "development") as lease:
        published = lease.artifact
    restore = build_module.restore_cached_artifact

    def change_before_restore(*args: Any, **kwargs: Any) -> ArtifactLease | None:
        _change_document(project, "changed at cached restore")
        return restore(*args, **kwargs)

    monkeypatch.setattr(build_module, "restore_cached_artifact", change_before_restore)

    with publish_artifact_lease(project, "development") as lease:
        assert lease.artifact.artifact_revision == published.artifact_revision
    monkeypatch.setattr(build_module, "restore_cached_artifact", restore)
    with publish_artifact_lease(project, "development") as lease:
        assert "changed at cached restore" in _published_text(lease)


def test_a_change_before_the_publication_commit_publishes_the_built_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = _project(tmp_path)
    with publish_artifact_lease(project, "development"):
        pass
    _change_document(project, "candidate generation")
    commit = build_module.publish_artifact_candidate

    def change_before_commit(*args: Any, **kwargs: Any) -> ArtifactLease:
        _change_document(project, "changed at publication commit")
        return commit(*args, **kwargs)

    monkeypatch.setattr(
        build_module, "publish_artifact_candidate", change_before_commit
    )

    with publish_artifact_lease(project, "development") as lease:
        text = _published_text(lease)
    assert "candidate generation" in text
    assert "changed at publication commit" not in text
    assert read_build_state(project, "development").phase == "published"


@pytest.mark.parametrize(
    ("cached", "added"),
    (
        (False, "public/nested/new.css"),
        (True, "public/new.css"),
        (False, "optional.css"),
        (False, "missing/new.css"),
    ),
)
def test_an_input_added_during_a_build_reaches_the_next_build(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cached: bool,
    added: str,
) -> None:
    project = _project(tmp_path)
    (project.root / "public" / "nested").mkdir(parents=True)
    provider = provider_registry().get(project.provider)
    inspect = provider.inspect

    def inspect_public_inputs(request: Any):
        inspection = inspect(request)
        return replace(
            inspection,
            inputs=(
                *inspection.inputs,
                BuildInput(PurePosixPath("public"), "directory"),
                BuildInput(PurePosixPath("missing"), "directory"),
                BuildInput(PurePosixPath("optional.css"), "file"),
            ),
        )

    monkeypatch.setattr(provider, "inspect", inspect_public_inputs)
    with publish_artifact_lease(project, "development") as lease:
        published = lease.artifact
    if not cached:
        _change_document(project, "candidate generation")
    operation_name = (
        "restore_cached_artifact" if cached else "publish_artifact_candidate"
    )
    commit = getattr(build_module, operation_name)

    def add_before_commit(*args: Any, **kwargs: Any):
        path = project.root / added
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("body { color: blue; }", encoding="utf-8")
        return commit(*args, **kwargs)

    monkeypatch.setattr(build_module, operation_name, add_before_commit)

    with publish_artifact_lease(project, "development") as lease:
        built = lease.artifact
    assert read_build_state(project, "development").phase == "published"
    if cached:
        assert built.artifact_revision == published.artifact_revision
    assert PurePosixPath(added) not in {file.path for file in built.files}

    monkeypatch.setattr(build_module, operation_name, commit)
    with publish_artifact_lease(project, "development") as lease:
        assert lease.artifact.project_revision != built.project_revision


def test_publication_rechecks_the_view_owner_inside_its_receipt_transaction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = _project(tmp_path)
    with publish_artifact_lease(project, "development") as lease:
        published = lease.artifact
    owner = view_owner_path(project.root.parent, project.name)
    owner.parent.mkdir()
    owner.write_text(encode_view_owner(present=True), encoding="utf-8")
    expected_generation = view_generation(project)
    _change_document(project, "candidate generation")
    commit = build_module.publish_artifact_candidate

    def replace_owner_before_commit(*args: Any, **kwargs: Any) -> ArtifactLease:
        owner.write_text(encode_view_owner(present=True), encoding="utf-8")
        return commit(*args, **kwargs)

    monkeypatch.setattr(
        build_module,
        "publish_artifact_candidate",
        replace_owner_before_commit,
    )

    with pytest.raises(ViewGenerationConflictError):
        publish_artifact_lease(
            project,
            "development",
            expected_generation=expected_generation,
        )

    retained = read_published_artifact(project, "development")
    assert retained is not None
    assert retained.artifact_revision == published.artifact_revision


def test_publication_acquires_its_lease_before_replacing_the_profile_pointer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = _project(tmp_path)
    first = publish_artifact(project, "development")
    _change_document(project, "next generation")

    def fail_lease(*_args: object, **_kwargs: object) -> ArtifactLease:
        raise ConfigurationError("artifact pin unavailable")

    monkeypatch.setattr(
        publication_module,
        "lease_artifact_locked",
        fail_lease,
    )

    with pytest.raises(ViewProjectError, match="artifact pin unavailable"):
        publish_artifact_lease(project, "development")

    retained = read_published_artifact(project, "development")
    assert retained is not None
    assert retained.artifact_revision == first.artifact_revision
    revisions = artifact_root(project) / "revisions"
    assert {path.name for path in revisions.iterdir()} == {
        first.artifact_revision.removeprefix("sha256:")
    }


@pytest.mark.parametrize(
    "case",
    ("count", "long-text", "embedded-control"),
)
def test_publication_receipt_bounds_diagnostics(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    project = _project(tmp_path)
    if case == "count":
        publish_artifact(project, "development")
        _change_document(project, "warned generation")
    provider = provider_registry().get(project.provider)
    build = provider.build
    payload = "x" * 65536 if case == "long-text" else "x\x01" * 32768

    def wrapped(request: BuildRequest) -> BuildResult:
        result = build(request)
        if case == "count":
            document_path = result.document
            assert document_path is not None
            document = request.staging_root / document_path
            document.write_text(
                re.sub(r' data-marimo-studio-site="[^"]*"', "", document.read_text())
            )
        return replace(
            result,
            diagnostics=tuple(
                ProjectDiagnostic(
                    "compiler-warning",
                    "warning",
                    f"Warning {index}" if case == "count" else payload,
                )
                for index in range(MAX_RECEIPT_DIAGNOSTICS if case == "count" else 256)
            ),
        )

    monkeypatch.setattr(provider, "build", wrapped)
    published = publish_artifact(project, "development")

    retained = read_published_artifact(project, "development")
    assert retained is not None
    assert retained.artifact_revision == published.artifact_revision
    diagnostics = read_build_state(project, "development").diagnostics
    assert diagnostics[-1].code == "build-diagnostics-truncated"
    if case == "count":
        assert len(diagnostics) == MAX_RECEIPT_DIAGNOSTICS
        return
    assert _profile_path(project).stat().st_size < 16 * 1024 * 1024
    assert diagnostics[0].message == payload
    assert len(diagnostics) < 256


def test_corrupt_sibling_profile_does_not_fail_a_completed_publication(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    production = publish_artifact(project, "production")
    _profile_path(project, "production").write_text("{", encoding="utf-8")
    _change_document(project, "next development generation")

    development = publish_artifact(project, "development")

    assert development.artifact_revision != production.artifact_revision
    retained = read_published_artifact(project, "development")
    assert retained is not None
    assert retained.artifact_revision == development.artifact_revision
    assert production.root.parent.is_dir()


def test_publication_revalidates_prehashed_artifact_identity_at_commit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = _project(tmp_path)
    commit = build_module.publish_artifact_candidate

    def corrupt_before_commit(*args: Any, **kwargs: Any) -> ArtifactLease:
        prepared = args[2]
        document = prepared.publication_root / "files" / prepared.manifest.document
        document.write_bytes(b"x" * document.stat().st_size)
        return commit(*args, **kwargs)

    monkeypatch.setattr(
        build_module,
        "publish_artifact_candidate",
        corrupt_before_commit,
    )

    with pytest.raises(ViewProjectError, match="changed during commit"):
        publish_artifact_lease(project, "development")

    assert read_published_artifact(project, "development") is None
    state = read_build_state(project, "development")
    assert state.phase == "failed"
    assert [item.code for item in state.diagnostics] == ["artifact-publication-failed"]


@pytest.mark.parametrize("missing", ("inspection", "input_id"))
def test_prepared_build_identity_requires_inspection_and_input_id(
    tmp_path: Path,
    missing: str,
) -> None:
    project = _project(tmp_path)
    provider = provider_registry().get(project.provider)
    inspection = provider.inspect(inspection_request(project))
    input_id = project_revision(
        project,
        inspection,
        provider.provenance(),
    )

    with pytest.raises(ConfigurationError, match="require both"):
        publish_artifact_lease(
            project,
            "development",
            inspection=None if missing == "inspection" else inspection,
            input_id=None if missing == "input_id" else input_id,
        )


def test_failed_build_preserves_the_latest_profile_publication(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = _project(tmp_path)
    first_pin = publish_artifact_lease(project, "development")
    pointer = _profile_path(project)
    first_state = _read_json(pointer)

    document = project.root / "index.html"
    document.write_text(
        document.read_text(encoding="utf-8").replace("</main>", "<p>second</p></main>"),
        encoding="utf-8",
    )
    second = publish_artifact(project, "development")
    second_state = _read_json(pointer)

    _write_json(pointer, first_state)
    document.write_text(
        document.read_text(encoding="utf-8").replace("</main>", "<p>third</p></main>"),
        encoding="utf-8",
    )
    provider = provider_registry().get(project.provider)

    def fail_after_newer_publication(_request: object) -> None:
        _write_json(pointer, second_state)
        raise RuntimeError("stale build failed")

    monkeypatch.setattr(provider, "build", fail_after_newer_publication)
    with pytest.raises(ViewProjectError, match="stale build failed"):
        publish_artifact(project, "development")

    retained = read_published_artifact(project, "development")
    assert retained is not None
    assert retained.artifact_revision == second.artifact_revision
    assert read_build_state(project, "development").phase == "failed"
    first_pin.close()


def test_failed_build_reports_its_first_location_and_remaining_count(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    provider = provider_registry().get(project.provider)
    inspection = provider.inspect(inspection_request(project))
    failed = replace(
        inspection,
        diagnostics=tuple(
            ProjectDiagnostic(
                code="provider-analysis-failed",
                severity="error",
                message=message,
                source=SourceLocation(PurePosixPath("index.html"), line, 5),
            )
            for message, line in (("Unknown export.", 3), ("Unknown type.", 9))
        ),
    )
    input_id = project_revision(project, failed, provider.provenance())

    with pytest.raises(ViewProjectError) as captured:
        publish_artifact_lease(
            project, "development", inspection=failed, input_id=input_id
        )

    message = str(captured.value)
    assert message.startswith(f"{project.root / 'index.html'}:3:5: Unknown export.")
    assert "1 more error" in message
    assert read_build_state(project, "development").diagnostics == failed.diagnostics


@pytest.mark.parametrize("old_inspection_failed", [False, True])
def test_stale_prepared_build_preserves_newer_publication_receipt(
    tmp_path: Path, old_inspection_failed: bool
) -> None:
    project = _project(tmp_path)
    provider = provider_registry().get(project.provider)
    inspection = provider.inspect(inspection_request(project))
    input_id = project_revision(project, inspection, provider.provenance())
    if old_inspection_failed:
        inspection = replace(
            inspection,
            diagnostics=(
                ProjectDiagnostic(
                    code="provider-analysis-failed",
                    severity="error",
                    message="The previous source could not be analyzed.",
                ),
            ),
        )
    _change_document(project, "newer successfully published source")
    with publish_artifact_lease(project, "development") as current:
        current_revision = current.artifact.project_revision
        assert current_revision != input_id
    accepted = _profile_path(project).read_bytes()
    with pytest.raises(
        ViewProjectError, match="changed before the prepared build started"
    ):
        publish_artifact_lease(
            project, "development", inspection=inspection, input_id=input_id
        )
    state = read_build_state(project, "development")
    assert state.phase == "published"
    assert state.project_revision == current_revision
    assert _profile_path(project).read_bytes() == accepted


def test_an_entry_document_that_starts_with_a_byte_order_mark_builds(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    document = project.root / "index.html"
    document.write_bytes(b"\xef\xbb\xbf" + document.read_bytes())

    with publish_artifact_lease(project, "development") as lease:
        published = (lease.artifact.root / "index.html").read_bytes()
        sites = [(site.kind, site.targets) for site in lease.artifact.sites]

    assert published.startswith(b"\xef\xbb\xbf<!doctype html>")
    assert sites == [("value", ("summary",))]
