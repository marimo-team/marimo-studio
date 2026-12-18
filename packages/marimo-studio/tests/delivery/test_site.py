"""Publish site files and verify source revisions at the export boundary."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import AsyncGenerator, Iterator, Mapping
from contextlib import ExitStack, asynccontextmanager
from pathlib import Path

import httpx
import pytest
from marimo_export import open_recording
from marimo_export.host import HostClient

from marimo_studio import _composition
from marimo_studio._artifacts.records import ViewArtifact
from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._delivery import site as publication
from marimo_studio._delivery.recording import Recorded, Snapshot
from marimo_studio._views.build import publish_view
from marimo_studio._workspace.site import Site, load_site
from marimo_studio.errors import ExportError

from ..live_support import MARIMO, REPOSITORY, environment
from .test_export import REPORT


@pytest.fixture
def course_path(tmp_path: Path) -> Path:
    root = tmp_path / "course"
    shutil.copytree(REPOSITORY / "examples/multi-notebook", root)
    return root


@pytest.fixture
def course(course_path: Path) -> Iterator[tuple[Site, dict[str, ArtifactLease]]]:
    site = load_site(course_path)
    with ExitStack() as stack:
        yield (
            site,
            {
                name: stack.enter_context(publish_view(project, "production"))
                for name, project in site.views.items()
            },
        )


@asynccontextmanager
async def snapshot(_page: str, _alias: str) -> AsyncGenerator[Snapshot]:
    async with (
        HostClient("http://localhost/api/marimo/v1", "unused") as host,
        httpx.AsyncClient() as http,
    ):
        yield Snapshot(host, http, None)


async def stage_recording(
    _artifact: ViewArtifact,
    _page: str,
    _alias: str,
    _snapshot: Snapshot,
    destination: Path,
) -> Recorded:
    shutil.copytree(REPORT, destination)
    return Recorded(open_recording(destination), ())


@pytest.mark.anyio
async def test_site_export_publishes_scoped_recordings_and_provenance(
    course: tuple[Site, dict[str, ArtifactLease]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    site, leases = course
    output = tmp_path / "lessons" / "coins"
    monkeypatch.setattr(publication, "record_source", stage_recording)

    await publication.export_site(
        site, leases, output, force=False, open_snapshot=snapshot
    )

    assert "url=./compare/" in (output / "index.html").read_text()
    assert (output / "_studio/assets/runtime.js").is_file()
    assert "./sources/lab/" in (output / "compare/index.html").read_text()
    assert "./sources/theory/" in (output / "lesson/index.html").read_text()
    provenance = json.loads((output / "_studio/provenance.json").read_text())
    assert provenance["sources"]["lab"] == {
        "document_etag": "document-1",
        "notebook": {
            "path": "lab.py",
            "sha256": hashlib.sha256((site.root / "lab.py").read_bytes()).hexdigest(),
        },
        "plan": {
            "path": "states.lab.yaml",
            "sha256": hashlib.sha256(
                (site.root / "states.lab.yaml").read_bytes()
            ).hexdigest(),
        },
    }
    assert provenance["sources"]["theory"]["plan"] is None
    assert provenance["pages"]["compare"]["artifact_revision"] == (
        leases["compare"].artifact.artifact_revision
    )
    root = output / "compare/sources/lab"
    recording = open_recording(root)
    recording.verify()
    chart = recording.state().file("public/trend.svg").bytes
    assert (root / "public/trend.svg").read_bytes() == chart
    assert provenance["pages"]["compare"]["recordings"]["lab"] == {
        "path": "compare/sources/lab/",
        "states": 2,
    }


@pytest.mark.anyio
@pytest.mark.parametrize("changed", ["lab.py", "states.lab.yaml", "notebook document"])
async def test_site_export_preserves_previous_publication_if_a_source_changes(
    course: tuple[Site, dict[str, ArtifactLease]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    changed: str,
) -> None:
    site, leases = course
    output = tmp_path / "published"
    output.mkdir()
    previous = output / "index.html"
    previous.write_text("previous export")

    async def record_source(
        artifact: ViewArtifact,
        page: str,
        alias: str,
        opened: Snapshot,
        destination: Path,
    ) -> Recorded:
        recorded = await stage_recording(artifact, page, alias, opened, destination)
        if (page, alias) != ("lesson", "lab"):
            return recorded
        if changed == "notebook document":
            manifest = destination / "recording.json"
            document = json.loads(manifest.read_text())
            document["provenance"]["document_etag"] = "changed-document"
            manifest.write_text(json.dumps(document))
            return Recorded(open_recording(destination), ())
        with (site.root / changed).open("a") as source:
            source.write("\n# changed during export\n")
        return recorded

    monkeypatch.setattr(publication, "record_source", record_source)
    with pytest.raises(
        ExportError, match="Source 'lab' changed during site export"
    ) as error:
        await publication.export_site(
            site, leases, output, force=True, open_snapshot=snapshot
        )

    assert changed in str(error.value)
    assert list(output.iterdir()) == [previous]
    assert previous.read_text() == "previous export"
    assert not list(tmp_path.glob(".published.*"))


@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
@pytest.mark.skipif(os.name != "posix", reason="live hosts are verified on POSIX")
async def test_site_export_publishes_results_scoped_to_each_page(
    course_path: Path, tmp_path: Path
) -> None:
    theory = course_path / "theory.py"
    theory.write_text(
        theory.read_text()
        .replace("marimo.App()", 'marimo.App(app_title="PRIVATE_APP_CONFIG")')
        .replace(
            'if __name__ == "__main__":',
            """\
@app.cell
def private_result():
    private_value = "PRIVATE_VARIABLE_PREVIEW"
    print("PRIVATE_CONSOLE_OUTPUT")
    "PRIVATE_DISPLAY_OUTPUT"
    return (private_value,)


@app.cell
def private_failure():
    raise ValueError("PRIVATE_ERROR_MESSAGE")
    return


if __name__ == "__main__":""",
        )
    )
    output = tmp_path / "published"

    await _composition.export_site(
        course_path,
        output,
        force=False,
        command=MARIMO,
        environment=environment(tmp_path / "state"),
    )

    for page, read in (
        ("compare", "expected_heads"),
        ("lesson", "probability_of_five"),
    ):
        root = output / page / "sources/theory"
        recording = open_recording(root)
        state = recording.state()
        assert state.read_names == (read,)
        for data in root.rglob("*"):
            if data.is_file():
                assert b"PRIVATE_" not in data.read_bytes()
        for event in state.snapshot().events:
            if event.kind == "cell":
                cell = event.data["cell"]
                assert isinstance(cell, Mapping)
                assert cell["code"] is None


@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
@pytest.mark.skipif(os.name != "posix", reason="live hosts are verified on POSIX")
async def test_site_export_refuses_unscoped_widget_models(
    course_path: Path, tmp_path: Path
) -> None:
    lab = course_path / "lab.py"
    lab.write_text(
        lab.read_text().replace(
            'if __name__ == "__main__":',
            """\
@app.cell
def widget_model(mo):
    import anywidget
    import traitlets

    class Counter(anywidget.AnyWidget):
        _esm = "export default { render() {} };"
        secret = traitlets.Unicode("WIDGET_TRAIT").tag(sync=True)

    unrelated_widget = mo.ui.anywidget(Counter())
    unrelated_widget
    return (unrelated_widget,)


if __name__ == "__main__":""",
        )
    )
    output = tmp_path / "published"
    command = (*MARIMO[:-1], "--with", "anywidget", "marimo")
    env = environment(tmp_path / "state")
    with pytest.raises(ExportError, match="cannot record widget models") as error:
        await _composition.export_site(
            course_path,
            output,
            force=False,
            command=command,
            environment=env,
        )

    assert "widgets: false in states.lab.yaml" in error.value.public_hint
    assert not output.exists()

    plan = course_path / "states.lab.yaml"
    plan.write_text(f"widgets: false\n{plan.read_text()}")
    await _composition.export_site(
        course_path, output, force=False, command=command, environment=env
    )

    for page in ("compare", "lesson"):
        recording = open_recording(output / page / "sources/lab")
        assert len(recording.states) == 13
        assert recording.state().snapshot().widgets is None
