from __future__ import annotations

from pathlib import Path

import msgspec
import pytest

from marimo_studio._host.keys import new_key
from marimo_studio._protocol import protocol
from marimo_studio._upstream.inventory import inventory
from marimo_studio._upstream.port import Frame, Snapshot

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
    rows = inventory(Snapshot((*snapshot.frames, analysis), snapshot.cursor), notebook)
    assert [row for row in rows if row["kind"] == "cell"] == [
        {"kind": "cell", "name": "chart", "status": "unrun", "preview": ""}
    ]
    assert [row["name"] for row in rows if row["kind"] == "variable"] == (
        ["heads"] if current == "matching" else []
    )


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
    rows = inventory(Snapshot(tuple(frames), snapshot.cursor), notebook)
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
        (row,) = inventory(await host.notebook(notebook), notebook)
    assert row["preview"].startswith("heads x")
    assert row["preview"].isprintable()
    assert len(row["preview"]) <= 160
    assert row["status"] == "unknown"


def _execution(
    execution_id: str,
    cell_id: str | None,
    fingerprint: str,
    *,
    created_at: str | None,
    completed: bool = True,
) -> Frame:
    state: dict[str, object] = (
        {
            "status": "completed",
            "outcome": {"kind": "succeeded"},
            "depends_on": {},
            "started_at": None,
            "completed_at": None,
        }
        if completed
        else {"status": "queued"}
    )
    return _frame(
        "execution",
        id=execution_id,
        cell_id=cell_id,
        code_fingerprint=fingerprint,
        caused_by_id=None,
        created_at=created_at,
        run_id=None,
        runtime_id=None,
        state=state,
    )


def _variable(execution_id: str, name: str, preview: str) -> Frame:
    return _frame(
        "variable",
        id=f"{execution_id}:{name}",
        execution_id=execution_id,
        name=name,
        preview=preview,
        type=None,
        revision={"execution_id": execution_id, "update": 0},
    )


@pytest.mark.anyio
async def test_a_name_previews_the_binding_of_the_cell_that_defines_it(
    tmp_path: Path,
) -> None:
    async with FakeHost(tmp_path) as fake:
        notebook = fake.add_notebook("lab.py", ("_", "other"))
        snapshot = await fake.notebook(notebook)
    document = snapshot.messages("document", protocol.DocumentMessage)[0].document
    source, other = snapshot.messages("cell", protocol.CellMessage)
    frames = [
        *snapshot.frames,
        _frame(
            "analysis",
            notebook_id=notebook,
            document_etag=document.etag,
            cells={source.cell.id: {"defs": ["heads"]}, other.cell.id: {"defs": []}},
        ),
        _execution(
            "source", source.cell.id, source.cell.code_fingerprint, created_at=None
        ),
        _execution("scratch", None, "scratch", created_at=None),
        _execution(
            "other", other.cell.id, other.cell.code_fingerprint, created_at=None
        ),
        _variable("source", "heads", "5"),
        _variable("scratch", "heads", "99"),
        _variable("other", "heads", "42"),
    ]
    rows = inventory(Snapshot(tuple(frames), snapshot.cursor), notebook)

    assert {
        "kind": "variable",
        "name": "heads",
        "status": "ready",
        "preview": "5",
    } in rows


@pytest.mark.anyio
async def test_a_cell_queued_after_its_completed_execution_is_running(
    tmp_path: Path,
) -> None:
    async with FakeHost(tmp_path) as fake:
        notebook = fake.add_notebook("lab.py", ("chart",))
        snapshot = await fake.notebook(notebook)
    (chart,) = snapshot.messages("cell", protocol.CellMessage)
    fingerprint = chart.cell.code_fingerprint
    frames = [
        *snapshot.frames,
        _execution(
            "rerun",
            chart.cell.id,
            fingerprint,
            created_at="2026-12-17T10:00:02Z",
            completed=False,
        ),
        _execution("first", chart.cell.id, fingerprint, created_at=None),
        _frame(
            "output",
            id="o",
            execution_id="first",
            media={"mimetype": "text/plain", "data": "old"},
        ),
    ]
    rows = inventory(Snapshot(tuple(frames), snapshot.cursor), notebook)

    assert rows == [
        {"kind": "cell", "name": "chart", "status": "running", "preview": ""}
    ]


@pytest.mark.anyio
async def test_a_cell_shows_its_latest_completed_execution(tmp_path: Path) -> None:
    async with FakeHost(tmp_path) as fake:
        notebook = fake.add_notebook("lab.py", ("chart",))
        snapshot = await fake.notebook(notebook)
    (chart,) = snapshot.messages("cell", protocol.CellMessage)
    fingerprint = chart.cell.code_fingerprint
    frames = [
        *snapshot.frames,
        _execution(
            "new", chart.cell.id, fingerprint, created_at="2026-12-17T10:00:02Z"
        ),
        _execution(
            "old", chart.cell.id, fingerprint, created_at="2026-12-17T10:00:01Z"
        ),
        *(
            _frame(
                "output",
                id=f"{execution}:output",
                execution_id=execution,
                media={"mimetype": "text/plain", "data": execution},
            )
            for execution in ("new", "old")
        ),
    ]
    rows = inventory(Snapshot(tuple(frames), snapshot.cursor), notebook)

    assert rows == [
        {"kind": "cell", "name": "chart", "status": "ready", "preview": "new"}
    ]


@pytest.mark.anyio
async def test_code_a_page_cannot_show_is_left_out(tmp_path: Path) -> None:
    async with FakeHost(tmp_path) as fake:
        notebook = fake.add_notebook("lab.py", ("_",))
        snapshot = await fake.notebook(notebook)
    document = snapshot.messages("document", protocol.DocumentMessage)[0].document
    kinds = {"total": "int", "mo": "module", "solve": "function", "Model": "type"}
    frames = [
        _frame(
            "analysis",
            notebook_id=notebook,
            document_etag=document.etag,
            cells={document.order[0]: {"defs": list(kinds)}},
        ),
        *(
            _frame(
                "variable",
                id=name,
                name=name,
                execution_id="run",
                preview="1",
                revision={"execution_id": "run", "update": 0},
                type=kind,
            )
            for name, kind in kinds.items()
        ),
    ]
    rows = inventory(Snapshot((*snapshot.frames, *frames), snapshot.cursor), notebook)
    assert [row["name"] for row in rows] == ["total"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("ran", "has_results"),
    [((), False), (("title",), False), (("imports",), True), (("load",), True)],
)
async def test_markdown_marimo_renders_on_opening_is_no_run(
    tmp_path: Path, ran: tuple[str, ...], has_results: bool
) -> None:
    async with FakeHost(tmp_path) as fake:
        notebook = fake.add_notebook("lab.py", ("imports", "title", "load"))
        await fake.start_runtime(notebook, protocol.StartRuntimeRequest(), new_key())
        for name in ran:
            fake.script_cell(notebook, name)
            await fake.run(
                notebook,
                protocol.RunRequest(
                    cells=(protocol.RequestedCell(id=protocol.CellId(f"cell-{name}")),)
                ),
                new_key(),
            )
        snapshot = await fake.notebook(notebook)
    document = snapshot.messages("document", protocol.DocumentMessage)[0].document
    analysis = _frame(
        "analysis",
        notebook_id=notebook,
        document_etag=document.etag,
        cells={
            "cell-imports": {"defs": ["mo"], "parents": []},
            "cell-title": {"defs": [], "parents": ["cell-imports"]},
            "cell-load": {"defs": ["frame"], "parents": []},
        },
    )

    opened = Snapshot((*snapshot.frames, analysis), snapshot.cursor)

    assert opened.has_results is has_results
    assert opened.has_live_results is has_results
