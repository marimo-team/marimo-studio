"""`--record-timeout` bounds each recorded state, not the whole recording."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import anyio
import pytest

from marimo_studio._delivery import workflow
from marimo_studio._workspace.project_manifest import encode_view_manifest
from marimo_studio.errors import ExportError

from ..helpers import empty_notebook_source

pytestmark = pytest.mark.anyio

LIMIT = 1.0
DOCUMENT = (
    "<!doctype html><html><head><title>Report</title></head>"
    '<body><main id="app-shell"></main></body></html>'
)
HEADER = '# /// script\n# [tool.marimo-studio]\n# default = "report"\n# ///\n\n'


class Recorded(Exception):
    """Stands in for a finished recording, which the test does not need."""


@pytest.fixture
def notebook(tmp_path: Path) -> Path:
    notebook = tmp_path / "work" / "report.py"
    notebook.parent.mkdir()
    notebook.write_text(HEADER + empty_notebook_source(), encoding="utf-8")
    view = notebook.parent / "studio" / "report" / "report"
    view.mkdir(parents=True)
    (view / "view.toml").write_text(
        encode_view_manifest("marimo-studio/vanilla", ()), encoding="utf-8"
    )
    (view / "index.html").write_text(DOCUMENT, encoding="utf-8")
    return notebook


@asynccontextmanager
async def snapshot(*_args: object) -> AsyncGenerator[SimpleNamespace]:
    yield SimpleNamespace(host=None, http=None, renders=None)


def recorder(durations: Sequence[float]):
    """A `record_view` that records one state per duration, in order."""

    async def record_view(*_args: object, progress, **_kwargs: object) -> None:
        for done, duration in enumerate(durations, start=1):
            await anyio.sleep(duration)
            progress(done, f"state {done}", duration)
        raise Recorded

    return record_view


async def export(notebook: Path, output: Path) -> None:
    await workflow.export_view(
        notebook,
        "report",
        output,
        force=False,
        open_snapshot=cast(workflow.OpenSnapshot, snapshot),
        record_timeout=LIMIT,
    )


async def test_many_states_together_may_take_longer_than_the_limit(
    notebook: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(workflow, "record_view", recorder([LIMIT / 5] * 8))

    with pytest.raises(Recorded):
        await export(notebook, tmp_path / "site")


async def test_one_state_beyond_the_limit_fails_the_export(
    notebook: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(workflow, "record_view", recorder([LIMIT / 5, LIMIT * 3]))

    with pytest.raises(ExportError) as raised:
        await export(notebook, tmp_path / "site")

    assert raised.value.details == {"code": "record-timeout"}
    assert not (tmp_path / "site").exists()
