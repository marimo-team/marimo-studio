from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import msgspec
import pytest

from marimo_studio._protocol import protocol
from marimo_studio._upstream.inventory import inventory
from marimo_studio._upstream.port import Frame, Snapshot, UpstreamHost

from .support import FakeHost


def _frame(event: str, **fields: object) -> Frame:
    return Frame.of(event, msgspec.json.encode({event: fields}))


@pytest.mark.anyio
@pytest.mark.parametrize("current", ["matching", "stale", "other"])
async def test_unrun_definitions_follow_the_document(
    tmp_path: Path, current: str
) -> None:
    async with FakeHost(tmp_path) as fake:
        notebook = fake.add_notebook("lab.py", ("_", "chart"))
        snapshot = await fake.notebook(notebook)
    document = snapshot.messages("document", protocol.DocumentMessage)[0].document
    analysis = _frame(
        "analysis",
        notebook_id="other" if current == "other" else notebook,
        document_etag="previous" if current == "stale" else document.etag,
        cells={document.order[0]: {"defs": ["heads"]}, document.order[1]: {"defs": []}},
    )
    host = AsyncMock(spec=UpstreamHost)
    host.notebook.return_value = Snapshot((*snapshot.frames, analysis), snapshot.cursor)
    rows = await inventory(host, notebook)
    assert [row for row in rows if row["kind"] == "cell"] == [
        {"kind": "cell", "name": "chart", "status": "unrun", "preview": ""}
    ]
    assert [row["name"] for row in rows if row["kind"] == "variable"] == (
        ["heads"] if current == "matching" else []
    )
    host.notebook.assert_awaited_once_with(notebook)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("edited", "updated", "status"),
    [(False, False, "ready"), (True, False, "stale"), (False, True, "stale")],
)
async def test_chart_tracks_its_input_revision(
    tmp_path: Path, edited: bool, updated: bool, status: str
) -> None:
    async with FakeHost(tmp_path) as fake:
        notebook = fake.add_notebook("lab.py", ("_", "chart"))
        snapshot = await fake.notebook(notebook)
    frames = list(snapshot.frames)
    revision = {"execution_id": "source", "update": 0}
    for message in snapshot.messages("cell", protocol.CellMessage):
        cell = message.cell
        source = cell.name == "_"
        frames.append(
            _frame(
                "execution",
                id="source" if source else "plot",
                cell_id=cell.id,
                code_fingerprint="before"
                if edited and source
                else cell.code_fingerprint,
                caused_by_id=None,
                created_at=None,
                run_id=None,
                runtime_id=None,
                state={
                    "status": "completed",
                    "outcome": {"kind": "succeeded"},
                    "depends_on": {} if source else {"heads": revision},
                    "started_at": None,
                    "completed_at": None,
                },
            )
        )
    frames.append(
        _frame(
            "variable",
            id="v",
            execution_id="source",
            name="heads",
            preview="5\n  heads",
            type=None,
            revision={**revision, "update": int(updated)},
        )
    )
    frames.append(
        _frame(
            "output",
            id="o",
            execution_id="plot",
            media={"mimetype": "text/html", "data": "<b>5</b>"},
        )
    )
    host = AsyncMock(spec=UpstreamHost)
    host.notebook.return_value = Snapshot(tuple(frames), snapshot.cursor)
    rows = await inventory(host, notebook)
    assert {"kind": "cell", "name": "chart", "status": status, "preview": "5"} in rows
    assert {
        "kind": "variable",
        "name": "heads",
        "status": "stale" if edited else "ready",
        "preview": "5 heads",
    } in rows


@pytest.mark.anyio
async def test_variable_preview_is_bounded_printable_text(tmp_path: Path) -> None:
    async with FakeHost(tmp_path) as host:
        notebook = host.add_notebook("lab.py", ("_",))
        execution = protocol.ExecutionId("source")
        host.bind(
            notebook,
            protocol.Variable(
                execution_id=execution,
                id=protocol.ItemId("value"),
                name="samples",
                preview="heads\x1b\n" + "x" * 1000,
                revision=protocol.Revision(execution_id=execution, update=0),
                type="str",
            ),
        )
        (row,) = await inventory(host, notebook)
    assert row["preview"].startswith("heads x")
    assert row["preview"].isprintable()
    assert len(row["preview"]) <= 160
    assert row["status"] == "unknown"
