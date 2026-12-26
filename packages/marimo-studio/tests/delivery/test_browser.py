"""Export a view whose notebook runs in the reader's browser."""

from __future__ import annotations

from functools import partial
from html import unescape
from pathlib import Path

import anyio
import msgspec
import pytest

from marimo_studio._composition import export_views
from marimo_studio._delivery.pages.assets import browser_assets_path
from marimo_studio._delivery.pages.browser import MAX_BYTES, BrowserWheel, configuration
from marimo_studio._host.grant import Grant
from marimo_studio._protocol import browser
from marimo_studio._providers.builtin import typst
from marimo_studio._upstream.port import Launch
from marimo_studio._views.create import prepare_view
from marimo_studio._workspace.project_manifest import encode_view_manifest
from marimo_studio.authoring import open_workspace
from marimo_studio.errors import (
    BrowserConfigurationTooLargeError,
    BrowserRequirementError,
    ExportError,
)

from ..helpers import empty_notebook_source

pytestmark = pytest.mark.anyio

DOCUMENT = (
    "<!doctype html><html><head><title>Report</title></head><body>"
    '<main id="app-shell"><strong mo-value="metrics.total"></strong></main>'
    "</body></html>"
)
TRANSFORMS = "def count(rows):\n    return len(rows)\n"
RULES = "def register(rules):\n    pass\n"
HEADER = (
    "# /// script\n"
    '# dependencies = ["polars>=1.33"]\n'
    "#\n"
    "# [tool.marimo-studio]\n"
    '# default = "report"\n'
    '# host = "browser"\n'
    "# ///\n\n"
)


@pytest.fixture
def notebook(tmp_path: Path) -> Path:
    notebook = tmp_path / "work" / "report.py"
    notebook.parent.mkdir()
    notebook.write_text(HEADER + empty_notebook_source(), encoding="utf-8")
    view = notebook.parent / "studio" / "report" / "report"
    view.mkdir(parents=True)
    (view / "view.toml").write_text(
        encode_view_manifest("marimo-studio/vanilla", ("values", "controls")),
        encoding="utf-8",
    )
    (view / "index.html").write_text(DOCUMENT, encoding="utf-8")
    return notebook


async def test_an_export_holds_the_notebook_source_grant_and_wheel(
    notebook: Path, tmp_path: Path
) -> None:
    # The command fails if it runs: the reader's browser runs the notebook.
    result = await export_views(
        notebook, tmp_path / "site", Launch(("false",)), view="report", force=False
    )

    folder = result.output
    loaded = msgspec.json.decode(
        (folder / "_marimo-studio" / "browser" / "configuration.json").read_bytes(),
        type=browser.BrowserConfiguration,
    )
    assert loaded.notebook.filename == "report.py"
    assert '"polars>=1.33"' in loaded.notebook.source
    assert "tool.marimo-studio" not in loaded.notebook.source
    assert {
        "studio.value.read",
        "studio.widget.send",
        "studio.widget.read",
    } <= set(loaded.grant.operations)
    assert loaded.grant.values == {
        "metrics.total": browser.BrowserValue(
            accept=("application/vnd.apache.arrow.stream", "application/json"),
            fixed_accept=False,
            pointer="/total",
            transform=None,
            variable="metrics",
        )
    }
    assert loaded.grant.rules == ()
    wheel = folder / "_marimo-studio" / "browser" / loaded.wheel
    assert wheel.resolve().is_file()
    assert wheel.name.endswith("-py3-none-any.whl")
    assert loaded.pyodide.startswith("https://")


async def test_a_browser_export_carries_the_sources_of_its_transforms_and_rules(
    notebook: Path, tmp_path: Path
) -> None:
    view = notebook.parent / "studio" / "report" / "report"
    (view / "view.toml").write_text(
        encode_view_manifest("marimo-studio/vanilla", ("values",))
        + 'rules = ["rules.py"]\n\n[values.order-counts]\nvariable = "orders"\n'
        'transform = "transforms.py:count"\naccept = ["application/json"]\n',
        encoding="utf-8",
    )
    (view / "transforms.py").write_text(TRANSFORMS, encoding="utf-8")
    (view / "rules.py").write_text(RULES, encoding="utf-8")

    result = await export_views(
        notebook, tmp_path / "site", Launch(("false",)), view="report", force=False
    )

    loaded = msgspec.json.decode(
        (
            result.output / "_marimo-studio" / "browser" / "configuration.json"
        ).read_bytes(),
        type=browser.BrowserConfiguration,
    )
    assert loaded.grant.values["order-counts"] == browser.BrowserValue(
        accept=("application/json",),
        fixed_accept=True,
        pointer="",
        transform=browser.BrowserTransform(
            call="count", filename="transforms.py", language="python", source=TRANSFORMS
        ),
        variable="orders",
    )
    assert loaded.grant.rules == (
        browser.BrowserSource(filename="rules.py", language="python", source=RULES),
    )


async def test_the_entry_document_selects_the_browser_host(
    notebook: Path, tmp_path: Path
) -> None:
    result = await export_views(
        notebook, tmp_path / "site", Launch(("false",)), view="report", force=False
    )

    text = unescape(result.entrypoint.read_text(encoding="utf-8"))
    assert '{"":{"browser":"_marimo-studio/browser/configuration.json"' in text
    assert '"marimo-studio":"./_marimo-studio/assets/runtime.js"' in text


@pytest.mark.skipif(
    not typst.provider.availability().available,
    reason="marimo-studio[typst] is unavailable",
)
async def test_an_export_says_which_document_its_page_cannot_show(
    notebook: Path, tmp_path: Path
) -> None:
    await anyio.to_thread.run_sync(
        partial(prepare_view, notebook, "paper", starter="marimo-studio/typst:default")
    )

    result = await export_views(
        notebook, tmp_path / "site", Launch(("false",)), force=False
    )

    (warning,) = result.warnings
    assert (warning.code, warning.view) == ("render-results-unavailable", "paper")
    assert "no file for main.typ, because the notebook runs in" in warning.message


def test_a_configuration_above_its_limit_is_refused(notebook: Path) -> None:
    notebook.write_text(
        notebook.read_text(encoding="utf-8") + "#" * (MAX_BYTES + 1),
        encoding="utf-8",
    )

    with pytest.raises(BrowserConfigurationTooLargeError) as raised:
        configuration(
            "report",
            "sha256:0",
            Grant(frozenset()),
            notebook,
            BrowserWheel.read(browser_assets_path()),
            "wheel.whl",
        )

    assert raised.value.code == "browser-configuration-too-large"


@pytest.mark.anyio
async def test_a_browser_export_refuses_a_running_notebook(
    notebook: Path, tmp_path: Path
) -> None:
    view = open_workspace(notebook).view("report")

    with pytest.raises(ExportError, match='sets host = "browser"') as raised:
        await view.export(tmp_path / "site", attach="host/notebook")

    assert "Export without --attach" in raised.value.public_hint
    assert not (tmp_path / "site").exists()


async def test_a_pin_the_browser_runtime_cannot_install_fails_the_export(
    notebook: Path, tmp_path: Path
) -> None:
    notebook.write_text(
        notebook.read_text(encoding="utf-8").replace(
            '"polars>=1.33"', '"numpy==0.0.1", "polars>=1.33"'
        ),
        encoding="utf-8",
    )

    with pytest.raises(BrowserRequirementError) as raised:
        await export_views(
            notebook, tmp_path / "site", Launch(("false",)), view="report", force=False
        )

    error = raised.value
    [(requirement, provided)] = error.conflicts
    assert requirement == "numpy==0.0.1"
    assert provided != "0.0.1"
    assert error.runtime.startswith("Pyodide ")
    assert f'"numpy=={provided}"' in error.public_hint
    assert not (tmp_path / "site").exists()


async def test_a_range_that_admits_the_browser_runtime_version_exports(
    notebook: Path, tmp_path: Path
) -> None:
    notebook.write_text(
        notebook.read_text(encoding="utf-8").replace(
            '"polars>=1.33"', '"numpy>=1", "polars>=1.33"'
        ),
        encoding="utf-8",
    )

    await export_views(
        notebook, tmp_path / "site", Launch(("false",)), view="report", force=False
    )

    assert (tmp_path / "site" / "index.html").is_file()
