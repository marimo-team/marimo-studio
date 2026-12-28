"""Lay out an exported view and commit it in place of the previous one."""

from __future__ import annotations

from collections.abc import Iterator
from html import unescape
from pathlib import Path, PurePosixPath

import pytest
from marimo_export import open_recording

from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._delivery import workflow
from marimo_studio._delivery.export import (
    destination,
    recorded_files,
    recording_directory,
    write_export,
)
from marimo_studio._views.build import publish_view
from marimo_studio._workspace.config import load_studio
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio._workspace.project_manifest import encode_view_manifest
from marimo_studio.errors import ExportError

from ..helpers import empty_notebook_source

REPORT = Path(__file__).resolve().parents[4] / "tests/fixtures/recording/report"

DOCUMENT = (
    "<!doctype html><html><head><title>Report</title></head><body>"
    '<main id="app-shell"></main><script type="module" src="main.js"></script>'
    "</body></html>"
)


@pytest.fixture
def studio(tmp_path: Path) -> StudioWorkspace:
    notebook = tmp_path / "work" / "report.py"
    notebook.parent.mkdir()
    notebook.write_text(
        empty_notebook_source().replace(
            "import marimo",
            '# /// script\n# [tool.marimo-studio]\n# default = "report"\n# ///\n\n'
            "import marimo",
            1,
        ),
        encoding="utf-8",
    )
    view = notebook.parent / "studio" / "report" / "report"
    view.mkdir(parents=True)
    (view / "view.toml").write_text(
        encode_view_manifest("marimo-studio/vanilla", ("values",)), encoding="utf-8"
    )
    (view / "index.html").write_text(DOCUMENT, encoding="utf-8")
    (view / "main.js").write_text("export {};\n", encoding="utf-8")
    return load_studio(notebook)


@pytest.fixture
def lease(studio: StudioWorkspace) -> Iterator[ArtifactLease]:
    with publish_view(studio.view("report"), "production") as published:
        yield published


def files_of(
    studio: StudioWorkspace, lease: ArtifactLease
) -> dict[PurePosixPath, bytes]:
    """The files an export of the view holds beside its recording."""
    export = workflow.Export(studio, "report", {"report": lease}, {}, {})
    return dict(workflow.export_files(export, None))


def test_an_export_lays_out_the_view_and_the_runtime(
    studio: StudioWorkspace, lease: ArtifactLease
) -> None:
    files = files_of(studio, lease)

    assert files[PurePosixPath("main.js")] == b"export {};\n"
    assets = {
        path.relative_to("_marimo-studio/assets").as_posix()
        for path in files
        if path.is_relative_to("_marimo-studio/assets")
    }
    assert {"runtime.js", "renderer/renderer.js", "renderer/renderer.css"} <= assets
    assert "studio.js" not in assets


def test_the_entry_document_selects_the_snapshot_host_with_relative_urls(
    studio: StudioWorkspace, lease: ArtifactLease
) -> None:
    document = files_of(studio, lease)[PurePosixPath("index.html")]

    text = unescape(document.decode())
    assert 'data-marimo-studio-sources="{"":{"snapshot":"./","cells":[]}}"' in text
    assert f'data-marimo-studio-revision="{lease.artifact.artifact_revision}"' in text
    assert '"marimo-studio":"./_marimo-studio/assets/runtime.js"' in text
    assert 'http-equiv="content-security-policy"' in text
    assert "frame-ancestors" not in text
    assert "/_studio/" not in text


def test_each_file_the_states_reference_is_copied_once_to_its_path() -> None:
    recording = open_recording(REPORT)
    trend = recording.state("weekly").file("public/trend.svg")

    files = list(recorded_files(recording))

    assert files == [(PurePosixPath("public/trend.svg"), trend.bytes)]


def test_the_page_lands_beside_the_recording(
    studio: StudioWorkspace, tmp_path: Path
) -> None:
    output = tmp_path / "site"
    target = destination(output, studio, force=False)
    staging = recording_directory(output)
    (staging / "states").mkdir(parents=True)
    (staging / "recording.json").write_bytes(b"{}")
    (staging / "states" / "a.json").write_bytes(b"{}")

    count, size = write_export(
        target, [(PurePosixPath("index.html"), b"page")], staging=staging
    )

    assert (count, size) == (3, 8)
    assert sorted(
        path.relative_to(output).as_posix() for path in output.rglob("*")
    ) == ["index.html", "recording.json", "states", "states/a.json"]
    assert sorted(path.name for path in tmp_path.iterdir()) == ["site", "work"]


def test_a_view_file_at_a_recording_path_is_refused(
    studio: StudioWorkspace, tmp_path: Path
) -> None:
    output = tmp_path / "site"
    target = destination(output, studio, force=False)
    staging = recording_directory(output)
    staging.mkdir()
    (staging / "recording.json").write_bytes(b"{}")

    with pytest.raises(ExportError, match=r"recording\.json"):
        write_export(
            target, [(PurePosixPath("recording.json"), b"page")], staging=staging
        )

    assert not output.exists()
    assert not staging.exists()


def test_a_destination_that_is_not_empty_needs_force(
    studio: StudioWorkspace, tmp_path: Path
) -> None:
    output = tmp_path / "site"
    output.mkdir()
    (output / "old.html").write_text("old", encoding="utf-8")

    with pytest.raises(ExportError, match="not empty"):
        destination(output, studio, force=False)
    assert destination(output, studio, force=True).path == output.resolve()


@pytest.mark.parametrize("inside", ["work", "work/studio/report", "."])
def test_a_destination_that_holds_or_sits_in_an_export_source_is_refused(
    studio: StudioWorkspace, tmp_path: Path, inside: str
) -> None:
    with pytest.raises(ExportError):
        destination(tmp_path / inside, studio, force=True)


def test_a_committed_export_replaces_the_previous_folder(
    studio: StudioWorkspace, tmp_path: Path, filesystem_shape: str
) -> None:
    output = tmp_path / "site"
    output.mkdir()
    (output / "old.html").write_text("old", encoding="utf-8")

    count, size = write_export(
        destination(output, studio, force=True),
        [(PurePosixPath("index.html"), b"new"), (PurePosixPath("a/b.js"), b"b")],
    )

    assert (count, size) == (2, 4)
    assert sorted(
        path.relative_to(output).as_posix() for path in output.rglob("*")
    ) == [
        "a",
        "a/b.js",
        "index.html",
    ]
    assert sorted(path.name for path in tmp_path.iterdir()) == ["site", "work"]


def test_a_failed_export_leaves_the_previous_folder(
    studio: StudioWorkspace, tmp_path: Path
) -> None:
    output = tmp_path / "site"
    output.mkdir()
    (output / "old.html").write_text("old", encoding="utf-8")

    def files() -> Iterator[tuple[PurePosixPath, bytes]]:
        yield PurePosixPath("index.html"), b"new"
        raise ExportError("The recording failed")

    with pytest.raises(ExportError):
        write_export(destination(output, studio, force=True), files())

    assert [path.name for path in output.iterdir()] == ["old.html"]
    assert sorted(path.name for path in tmp_path.iterdir()) == ["site", "work"]


@pytest.mark.parametrize("replacement", ["file", "symlink"])
def test_force_preserves_a_destination_replaced_during_export(
    studio: StudioWorkspace, tmp_path: Path, replacement: str
) -> None:
    output = tmp_path / "site"
    previous = tmp_path / "previous"
    output.mkdir()
    (output / "old.html").write_bytes(b"Previous export")
    target = destination(output, studio, force=True)

    def files() -> Iterator[tuple[PurePosixPath, bytes]]:
        output.rename(previous)
        if replacement == "file":
            output.write_bytes(b"Other data")
        else:
            try:
                output.symlink_to(previous, target_is_directory=True)
            except OSError:
                pytest.skip("symlink creation is unavailable")
        yield PurePosixPath("index.html"), b"New export"

    with pytest.raises(ExportError, match="export destination"):
        write_export(target, files())

    assert (previous / "old.html").read_bytes() == b"Previous export"
    if replacement == "file":
        assert output.read_bytes() == b"Other data"
    else:
        assert output.readlink() == previous
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "previous",
        "site",
        "work",
    ]


@pytest.mark.parametrize("existing", [False, True])
def test_a_destination_populated_after_validation_is_preserved(
    studio: StudioWorkspace, tmp_path: Path, existing: bool
) -> None:
    output = tmp_path / "site"
    if existing:
        output.mkdir()
    target = destination(output, studio, force=False)
    output.mkdir(exist_ok=True)
    previous = output / "previous.html"
    previous.write_bytes(b"Other export")

    with pytest.raises(ExportError, match="destination changed during export"):
        write_export(target, [(PurePosixPath("index.html"), b"page")])

    assert list(output.iterdir()) == [previous]
    assert previous.read_bytes() == b"Other export"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["site", "work"]


def test_an_empty_destination_can_receive_an_export(
    studio: StudioWorkspace, tmp_path: Path
) -> None:
    output = tmp_path / "site"
    output.mkdir()

    write_export(
        destination(output, studio, force=False),
        [(PurePosixPath("index.html"), b"page")],
    )

    assert (output / "index.html").read_bytes() == b"page"
