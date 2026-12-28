"""Export every view of a workspace, with what each notebook was as it was recorded."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import AsyncGenerator, Iterator, Mapping
from contextlib import ExitStack, asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from marimo_export import RecordingPlan, open_recording

from marimo_studio import _composition
from marimo_studio._artifacts.records import ViewArtifact
from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._delivery import workflow
from marimo_studio._delivery.export import destination
from marimo_studio._delivery.recording import Recorded
from marimo_studio._renders.recorded import RecordedReads
from marimo_studio._upstream.port import Launch
from marimo_studio._views.build import publish_view
from marimo_studio._workspace.config import load_studio
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio.errors import ExportError

from ..live_support import MARIMO, REPOSITORY, environment
from .test_export import REPORT

PLANS: workflow.Plans = {
    page: {"lab": RecordingPlan(), "theory": RecordingPlan()}
    for page in ("compare", "lesson")
}


@pytest.fixture
def course_path(tmp_path: Path) -> Path:
    root = tmp_path / "course"
    shutil.copytree(REPOSITORY / "examples/multi-notebook", root)
    return root


@pytest.fixture
def course(
    course_path: Path,
) -> Iterator[tuple[StudioWorkspace, dict[str, ArtifactLease]]]:
    studio = load_studio(course_path / "studio.toml")
    with ExitStack() as stack:
        yield (
            studio,
            {
                name: stack.enter_context(publish_view(project, "production"))
                for name, project in studio.views.items()
            },
        )


def files(studio: StudioWorkspace) -> dict[str | None, Path]:
    return {
        alias: source.notebook
        for alias, source in studio.sources.items()
        if source.notebook is not None
    }


@asynccontextmanager
async def opened(_page: str, _alias: str | None) -> AsyncGenerator[Any]:
    yield None


async def export(
    studio: StudioWorkspace,
    leases: dict[str, ArtifactLease],
    output: Path,
    *,
    force: bool = False,
) -> None:
    await workflow.export_views(
        workflow.Export(studio, None, leases, PLANS, files(studio)),
        destination(output, studio, force=force),
        open_source=opened,
        record_timeout=30,
        progress=lambda _event: None,
    )


async def stage_recording(
    _artifact: ViewArtifact,
    _page: str,
    _alias: str,
    _source: object,
    destination: Path,
    **_options: object,
) -> Recorded:
    shutil.copytree(REPORT, destination)
    return Recorded(
        open_recording(destination), (), (), RecordedReads("default", {"default": {}})
    )


@pytest.mark.anyio
async def test_an_export_publishes_scoped_recordings_and_provenance(
    course: tuple[StudioWorkspace, dict[str, ArtifactLease]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio, leases = course
    output = tmp_path / "lessons" / "coins"
    monkeypatch.setattr(workflow, "record_source", stage_recording)

    await export(studio, leases, output)

    assert "url=./compare/" in (output / "index.html").read_text()
    assert (output / "_marimo-studio/assets/runtime.js").is_file()
    assert "./sources/lab/" in (output / "compare/index.html").read_text()
    assert "./sources/theory/" in (output / "lesson/index.html").read_text()
    provenance = json.loads((output / "_marimo-studio/provenance.json").read_text())
    assert provenance["sources"]["lab"] == {
        "document_etag": "document-1",
        "notebook": {
            "path": "lab.py",
            "sha256": hashlib.sha256((studio.root / "lab.py").read_bytes()).hexdigest(),
        },
    }
    assert provenance["views"]["compare"]["artifact_revision"] == (
        leases["compare"].artifact.artifact_revision
    )
    root = output / "compare/sources/lab"
    recording = open_recording(root)
    recording.verify()
    chart = recording.state().file("public/trend.svg").bytes
    assert (root / "public/trend.svg").read_bytes() == chart
    assert provenance["views"]["compare"]["recordings"]["lab"] == {
        "path": "compare/sources/lab/",
        "states": 2,
        "plan": {
            "path": "states.lab.yaml",
            "sha256": hashlib.sha256(
                (studio.views["compare"].root / "states.lab.yaml").read_bytes()
            ).hexdigest(),
        },
    }
    theory = provenance["views"]["compare"]["recordings"]["theory"]
    assert theory["plan"] is None


@pytest.mark.anyio
@pytest.mark.parametrize("changed", ["lab.py", "states.lab.yaml", "notebook document"])
async def test_an_export_preserves_previous_publication_if_a_source_changes(
    course: tuple[StudioWorkspace, dict[str, ArtifactLease]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    changed: str,
) -> None:
    studio, leases = course
    output = tmp_path / "published"
    output.mkdir()
    previous = output / "index.html"
    previous.write_text("previous export")

    async def record_source(
        artifact: ViewArtifact,
        page: str,
        alias: str,
        source: object,
        destination: Path,
        **_options: object,
    ) -> Recorded:
        recorded = await stage_recording(artifact, page, alias, source, destination)
        if (page, alias) != ("lesson", "lab"):
            return recorded
        if changed == "notebook document":
            manifest = destination / "recording.json"
            document = json.loads(manifest.read_text())
            document["provenance"]["document_etag"] = "changed-document"
            manifest.write_text(json.dumps(document))
            return replace(recorded, recording=open_recording(destination))
        root = studio.root if changed == "lab.py" else studio.views["lesson"].root
        with (root / changed).open("a") as source:
            source.write("\n# changed during export\n")
        return recorded

    monkeypatch.setattr(workflow, "record_source", record_source)
    with pytest.raises(
        ExportError, match="Notebook 'lab' changed during the export"
    ) as error:
        await export(studio, leases, output, force=True)

    assert changed in str(error.value)
    assert list(output.iterdir()) == [previous]
    assert previous.read_text() == "previous export"
    assert not list(tmp_path.glob(".published.*"))


@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
@pytest.mark.skipif(os.name != "posix", reason="live hosts are verified on POSIX")
async def test_an_export_publishes_results_scoped_to_each_page(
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

    result = await _composition.export_views(
        course_path / "studio.toml",
        output,
        Launch(MARIMO, environment=environment(tmp_path / "state")),
        force=False,
    )

    # Both pages read the notebook, and the author hears once.
    (failure,) = result.failures
    assert (failure.source, failure.view) == ("theory", None)
    assert failure.message == (
        "Cell 'private_failure' raised ValueError: PRIVATE_ERROR_MESSAGE"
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
async def test_an_export_holds_the_widgets_a_page_shows_and_no_others(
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
        label = traitlets.Unicode("").tag(sync=True)

    hidden = mo.ui.anywidget(Counter(label="HIDDEN_WIDGET"))
    placed = mo.ui.anywidget(Counter(label="PLACED_WIDGET"))
    hidden
    return Counter, hidden, placed


@app.cell
def shown_widget(Counter, mo):
    shown = mo.ui.anywidget(Counter(label="SHOWN_WIDGET"))
    shown
    return (shown,)


if __name__ == "__main__":""",
        )
    )
    output = tmp_path / "published"
    command = (*MARIMO[:-1], "--with", "anywidget", "marimo")
    launch = Launch(command, environment=environment(tmp_path / "state"))
    page = course_path / "views/lesson/index.html"
    page.write_text(
        page.read_text().replace(
            "</main>",
            '<marimo-cell name="lab:shown_widget"></marimo-cell>'
            '<marimo-output value="lab:placed"></marimo-output></main>',
        )
    )

    await _composition.export_views(
        course_path / "studio.toml", output, launch, force=False
    )

    labels = {
        page: {
            label
            for label in ("HIDDEN_WIDGET", "PLACED_WIDGET", "SHOWN_WIDGET")
            for path in (output / page).rglob("*")
            if path.is_file() and label.encode() in path.read_bytes()
        }
        for page in ("compare", "lesson")
    }
    assert labels == {
        "compare": set(),
        "lesson": {"PLACED_WIDGET", "SHOWN_WIDGET"},
    }
    recording = open_recording(output / "lesson/sources/lab")
    for state in recording.states:
        widgets = recording.state(state.names[0]).snapshot().widgets
        # Each of the two widgets comes with the model of its layout.
        assert widgets is not None and len(widgets.models) == 4
