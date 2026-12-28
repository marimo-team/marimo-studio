"""A project with one notebook gains a second by name, and every command that
showed the first shows both."""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from html import unescape
from pathlib import Path
from typing import Any, ClassVar, cast

import httpx
import msgspec
import pytest
from marimo_export import RecordingPlan, open_recording

from marimo_studio import _composition
from marimo_studio._delivery import workflow
from marimo_studio._delivery.export import destination
from marimo_studio._delivery.recording import Recorded
from marimo_studio._protocol import browser, protocol
from marimo_studio._renders.recorded import RecordedReads
from marimo_studio._serving import serving
from marimo_studio._upstream.port import Launch
from marimo_studio._views.build import publish_view
from marimo_studio._views.create import create_view
from marimo_studio._workspace.config import load_studio
from marimo_studio.authoring import open_workspace

from .delivery.test_export import REPORT
from .gateway.asgi_support import redeem
from .gateway.test_serving import opening
from .helpers import replace_app_shell
from .live_support import MARIMO, SMALL, environment

pytestmark = pytest.mark.anyio

SHELL = (
    '<marimo-cell name="answer"></marimo-cell>'
    '<strong mo-value="value"></strong>'
    '<strong mo-value="rates:value"></strong>'
)

MAIN = 'if __name__ == "__main__":'
PRIVATE = """@app.cell
def private():
    unread = "PREVIEW"
    return (unread,)


@app.cell
def failing():
    raise ValueError("RAISED")
    return


@app.cell
def hidden():
    raise ValueError("HIDDEN")
    return
"""


@pytest.fixture
def notebook(tmp_path: Path) -> Path:
    """`analysis.py` with the view `report`, which also reads `rates.py`."""
    notebook = tmp_path / "work" / "analysis.py"
    notebook.parent.mkdir()
    notebook.write_text(SMALL, encoding="utf-8")
    create_view(notebook, "report")
    (notebook.parent / "rates.py").write_text(
        SMALL.replace("40 + 2", "5 + 2"), encoding="utf-8"
    )
    configure(notebook, "[tool.marimo-studio.sources.rates]", 'notebook = "rates.py"')
    view = load_studio(notebook).view("report")
    with view.manifest.open("a", encoding="utf-8") as manifest:
        manifest.write('\n[sources.rates]\ncapabilities = ["values"]\n')
    document = view.root / "index.html"
    document.write_text(
        replace_app_shell(document.read_text(encoding="utf-8"), SHELL),
        encoding="utf-8",
    )
    return notebook


def configure(notebook: Path, *lines: str) -> None:
    """Add lines to the end of the notebook's script header."""
    text = notebook.read_text(encoding="utf-8")
    added = "".join(f"# {line}\n" for line in lines)
    end = "# ///\n\n"
    assert end in text
    notebook.write_text(text.replace(end, f"#\n{added}{end}", 1), encoding="utf-8")


def run_in_the_page(notebook: Path) -> None:
    text = notebook.read_text(encoding="utf-8")
    table = "# [tool.marimo-studio]\n"
    notebook.write_text(
        text.replace(table, f'{table}# runtime = "browser"\n', 1), encoding="utf-8"
    )


def configuration(path: Path) -> browser.BrowserConfiguration:
    return msgspec.json.decode(path.read_bytes(), type=browser.BrowserConfiguration)


async def test_each_notebook_with_a_file_runs_in_the_page(
    notebook: Path, tmp_path: Path
) -> None:
    run_in_the_page(notebook)

    # The command fails if it runs: the reader's browser runs both notebooks.
    result = await _composition.export_views(
        notebook, tmp_path / "out", Launch(("false",)), view="report", force=False
    )

    below = "_marimo-studio/browser/configuration.json"
    own = configuration(result.output / below)
    rates = configuration(result.output / "sources/rates" / below)
    assert (own.notebook.filename, rates.notebook.filename) == (
        "analysis.py",
        "rates.py",
    )
    assert "studio.widget.send" in own.grant.operations
    assert "studio.widget.send" not in rates.grant.operations
    assert list(rates.grant.values) == ["value"]
    for config, folder in (
        (own, result.output / below),
        (rates, result.output / "sources/rates" / below),
    ):
        assert (folder.parent / config.wheel).resolve().is_file()


async def test_a_page_runs_one_notebook_and_plays_the_recording_of_another(
    notebook: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_in_the_page(notebook)
    text = notebook.read_text(encoding="utf-8")
    notebook.write_text(text.replace('# notebook = "rates.py"\n', ""), "utf-8")
    studio = load_studio(notebook)

    @asynccontextmanager
    async def opened(_view: str, _source: str | None) -> AsyncGenerator[Any]:
        yield None

    async def record_source(*arguments: Any, **_options: object) -> Recorded:
        shutil.copytree(REPORT, arguments[4])
        return Recorded(
            open_recording(arguments[4]),
            (),
            (),
            RecordedReads("default", {"default": {}}),
        )

    monkeypatch.setattr(workflow, "record_source", record_source)
    with publish_view(studio.view("report"), "production") as lease:
        result = await workflow.export_views(
            workflow.Export(
                studio,
                "report",
                {"report": lease},
                {"report": {"rates": RecordingPlan()}},
                {None: notebook},
            ),
            destination(tmp_path / "out", studio, force=False),
            open_source=opened,
            record_timeout=30,
            progress=lambda _event: None,
        )

    page = unescape(result.entrypoint.read_text(encoding="utf-8"))
    assert '"":{"browser":"_marimo-studio/browser/configuration.json"' in page
    assert '"rates":{"snapshot":"./sources/rates/"' in page
    assert (result.output / "sources/rates/recording.json").is_file()
    assert not (result.output / "recording.json").exists()


class TestLive:
    pytestmark: ClassVar = [
        pytest.mark.marimo_host,
        pytest.mark.xdist_group("marimo-host"),
        pytest.mark.skipif(os.name != "posix", reason="hosts are verified on POSIX"),
    ]

    async def test_open_serves_both_notebooks_on_one_page(
        self, notebook: Path, tmp_path: Path
    ) -> None:
        launch = Launch(MARIMO, environment=environment(tmp_path / "state"))
        async with _composition.compose_host(
            notebook, launch, serve=serving
        ) as assembly:
            assert list(assembly.attached) == [None, "rates"]
            assert list(assembly.editors) == [None, "rates"]
            async with page_of(assembly) as http:
                names = [
                    await _notebook(http, f"/report/{below}")
                    for below in ("", "sources/rates/")
                ]

        assert names == ["analysis", "rates"]

    async def test_open_gives_the_page_each_notebook_it_runs(
        self, notebook: Path, tmp_path: Path
    ) -> None:
        run_in_the_page(notebook)
        launch = Launch(MARIMO, environment=environment(tmp_path / "state"))
        async with _composition.compose_host(
            notebook, launch, serve=serving
        ) as assembly:
            # The editor opens the default notebook, and nothing opens `rates`.
            assert list(assembly.attached) == [None]
            async with page_of(assembly) as http:
                names = [
                    msgspec.json.decode(
                        (
                            await http.get(
                                f"/report/{below}_studio/browser/configuration.json"
                            )
                        ).content,
                        type=browser.BrowserConfiguration,
                    ).notebook.filename
                    for below in ("", "sources/rates/")
                ]

        assert names == ["analysis.py", "rates.py"]

    async def test_an_export_records_both_notebooks(
        self, notebook: Path, tmp_path: Path
    ) -> None:
        launch = Launch(MARIMO, environment=environment(tmp_path / "state"))

        result = await _composition.export_views(
            notebook, tmp_path / "out", launch, view="report", force=False
        )

        assert result.warnings == ()
        read = {
            below: json.loads(
                open_recording(result.output / below)
                .state()
                .read("value", accept=["application/json"])
                .bytes
            )
            for below in (".", "sources/rates")
        }
        assert read == {".": 42, "sources/rates": 7}

    async def test_a_recording_leaves_out_what_no_page_shows(
        self, notebook: Path, tmp_path: Path
    ) -> None:
        for file in (notebook, notebook.with_name("rates.py")):
            text = file.read_text(encoding="utf-8")
            text = text.replace("marimo.App()", 'marimo.App(app_title="CONFIG")')
            file.write_text(
                text.replace(MAIN, f"{PRIVATE}\n\n{MAIN}"),
                encoding="utf-8",
            )
        document = load_studio(notebook).view("report").root / "index.html"
        text = document.read_text(encoding="utf-8")
        failing = "".join(
            f'<marimo-cell name="{name}"></marimo-cell>'
            for name in ("failing", "rates:failing")
        )
        document.write_text(text.replace(SHELL, SHELL + failing), encoding="utf-8")
        launch = Launch(MARIMO, environment=environment(tmp_path / "state"))

        result = await _composition.export_views(
            notebook, tmp_path / "out", launch, view="report", force=False
        )

        held = {
            below: {
                word
                for path in (result.output / below / "states").iterdir()
                for word in ("CONFIG", "PREVIEW", "RAISED", "HIDDEN", "Traceback")
                if word in path.read_text(encoding="utf-8")
            }
            for below in (".", "sources/rates")
        }
        # Each page shows the message of the failed cell it places.
        assert held == {".": {"RAISED"}, "sources/rates": {"RAISED"}}

    async def test_validation_runs_each_notebook(
        self, notebook: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for name, value in environment(tmp_path / "state").items():
            monkeypatch.setenv(name, value)

        report = await open_workspace(notebook).check(runtime=True, marimo=list(MARIMO))

        assert report.ok
        checks = cast("Any", report.to_dict())["evidence"]["runtime"]["checks"]
        assert [(check.get("notebook"), check["name"]) for check in checks] == [
            (None, "runtime-cell:answer"),
            (None, "runtime-value:value"),
            ("rates", "runtime-value:value"),
        ]


@asynccontextmanager
async def page_of(assembly: _composition.Assembly) -> AsyncGenerator[httpx.AsyncClient]:
    """A signed-in page of the first view."""
    (view, *_) = assembly.views
    async with httpx.AsyncClient(
        base_url=view.origin,
        trust_env=False,
        headers={"Origin": view.origin, "Sec-Fetch-Site": "same-origin"},
    ) as http:
        await redeem(http, view.url)
        yield http


async def _notebook(http: httpx.AsyncClient, page: str) -> str:
    async with http.stream("GET", f"{page}api/marimo/v1/events") as response:
        assert response.status_code == 200, await response.aread()
        frames = await opening(response)
    (named,) = [
        frame.decode(protocol.NotebookMessage).notebook
        for frame in frames
        if frame.event == "notebook"
    ]
    return named.name
