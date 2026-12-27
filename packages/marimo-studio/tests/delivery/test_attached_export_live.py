"""An export of a running notebook records the state it has, as its page
shows it, and changes nothing on its host."""

from __future__ import annotations

import json
import os
import shutil
import sysconfig
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import anyio
import httpx
import pytest
from marimo_export import open_recording
from marimo_export.wire import canonical_json_bytes

from marimo_studio._composition import compose_host
from marimo_studio._gateway.startup import OpenRun, Ran
from marimo_studio._protocol import protocol
from marimo_studio._providers.builtin.typst import provider as typst
from marimo_studio._serving import serving
from marimo_studio._upstream.connection import start_upstream
from marimo_studio._upstream.discovery import read_records
from marimo_studio._upstream.marimo import MarimoHost
from marimo_studio._upstream.port import FrameReader, Launch, NotebookRef
from marimo_studio._workspace.project_manifest import encode_view_manifest
from marimo_studio.authoring import open_workspace
from marimo_studio.errors import ExportError

from ..cli.test_export import (
    notebook_in,
    notebook_with_public_file,
    states_notebook_in,
)
from ..gateway.asgi_support import page_headers, redeem
from ..live_support import KERNEL_MARIMO, environment, processes_of
from ..provider_test_support import provider_starter_context

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.marimo_host,
    pytest.mark.xdist_group("marimo-host"),
    pytest.mark.skipif(os.name != "posix", reason="live hosts are verified on POSIX"),
]
STUDIO = str(Path(sysconfig.get_path("scripts")) / "marimo-studio")


@dataclass(frozen=True)
class Running:
    """A notebook an author has open in marimo."""

    host: MarimoHost
    notebook: Path
    reference: NotebookRef
    environment: dict[str, str]

    @property
    def id(self) -> protocol.NotebookId:
        return protocol.NotebookId(self.reference.notebook_id)

    async def run(self) -> None:
        assert isinstance(await OpenRun(self.host, self.id).run(), Ran)

    async def records(self) -> dict[tuple[str, str], object]:
        """Every record of the notebook but scratch work, which value reads
        leave behind, and marimo's analysis, which it adds in its own time."""
        snapshot = await self.host.notebook(self.id)
        scratch = {
            message.execution.id
            for message in snapshot.messages("execution", protocol.ExecutionMessage)
            if message.execution.cell_id is None
        }
        kept: dict[tuple[str, str], object] = {}
        for frame in snapshot.frames:
            record = json.loads(frame.data).get(frame.event, {})
            if (
                frame.event in {"attachment", "analysis"}
                or record.get("origin", {}).get("kind") == "code"
                or record.get("id") in scratch
                or record.get("execution_id") in scratch
            ):
                continue
            kept[frame.event, record.get("id", "")] = record
        return kept


@asynccontextmanager
async def running(
    root: Path, notebook_in: Callable[[Path], Path], *, ran: bool = True
) -> AsyncGenerator[Running]:
    notebook = notebook_in(root)
    state = root / "state"
    async with start_upstream(
        notebook, Launch(KERNEL_MARIMO, environment=environment(state))
    ) as (host, (notebook_id,)):
        assert isinstance(host, MarimoHost)
        ((record, _),) = read_records(state / "marimo" / "hosts-v1")
        book = Running(
            host,
            notebook,
            NotebookRef(record.stem, notebook_id),
            environment(state),
        )
        if ran:
            await book.run()
        yield book
    assert processes_of(state) == []


async def exported(book: Running, view: str, output: Path) -> dict[str, Any]:
    """Export `view` with `--attach` through the command."""
    completed = await anyio.run_process(
        [
            STUDIO,
            *("view", "export", view, "--target", str(book.notebook)),
            *("--output", str(output), "--json", "--attach"),
            str(book.reference),
        ],
        env=book.environment,
        check=False,
    )
    if completed.returncode == 0:
        return json.loads(completed.stdout)
    (failure,) = [
        event
        for line in completed.stderr.splitlines()
        if (event := json.loads(line)).get("severity") == "error"
    ]
    assert not output.exists()
    return failure


async def test_a_running_notebook_exports_as_its_page_shows_it(tmp_path: Path) -> None:
    async with running(tmp_path, notebook_in) as book:
        before = await book.records()
        result = await exported(book, "report", tmp_path / "site")
        after = await book.records()

        frames = []
        async with (
            compose_host(
                book.notebook, Launch((), environment=book.environment), serve=serving
            ) as assembly,
            httpx.AsyncClient(
                base_url=assembly.views[0].origin, trust_env=False, timeout=60
            ) as http,
        ):
            link = assembly.views[0].url
            assert (await redeem(http, link)).status_code == 204
            async with http.stream(
                "GET",
                f"/report/api/marimo/v1/notebooks/{book.id}/events",
                headers=page_headers(link),
            ) as response:
                reader = FrameReader()
                async for chunk in response.aiter_raw():
                    frames += reader.feed(chunk)
                    if any(frame.event == "ready" for frame in frames):
                        break

    assert after == before
    assert result["warnings"]
    received = {}
    for frame in frames:
        if frame.event != "ready":
            record = json.loads(frame.data).get(frame.event, {})
            # A page shows neither, so a recording leaves them out.
            if frame.event == "variable":
                record["preview"] = None
            if frame.event == "document":
                record["app_config"] = {}
            received[frame.event, record.get("id", "")] = record
    state = open_recording(tmp_path / "site").state()
    recorded = {}
    for event in state.snapshot().events:
        if event.kind not in {"ready", "notebook", "cell"}:
            record = json.loads(canonical_json_bytes(event.data))[event.kind]
            recorded[event.kind, record.get("id", "")] = record
    assert {"document", "runtime", "run", "execution", "variable", "output"} <= {
        kind for kind, _id in recorded
    }
    assert recorded.items() <= received.items()
    assert state.read("total").bytes == b"42"
    # marimo's discovery record grants no widget access.
    assert state.snapshot().widgets is None


async def edit(book: Running, name: str, old: str, new: str) -> None:
    """Edit a cell as an author does, and run nothing."""
    client = book.host.client
    (cell,) = (
        event.data["cell"]
        for event in await client.snapshot(book.id, kinds=("cell",))
        if event.kind == "cell" and event.data["cell"]["name"] == name
    )
    change = {
        "kind": "replace_cell",
        "base_etag": cell["etag"],
        "cell": {
            **{key: cell[key] for key in ("id", "name", "config")},
            "code": cell["code"].replace(old, new),
        },
    }
    await client.edit(book.id, [change])


async def outdated(book: Running) -> None:
    await edit(book, "level", "Level", "Edited")


async def run_only(book: Running, *names: str) -> None:
    """Run only the cells `names`, as an author does cell by cell."""
    client = book.host.client
    await client.start(book.id)
    cells = [
        event.data["cell"]
        for event in await client.snapshot(book.id, kinds=("cell",))
        if event.kind == "cell"
    ]
    run = await client.run(
        book.id, [{"id": cell["id"]} for cell in cells if cell["name"] in names]
    )
    await client.follow_run(book.id, run["id"])


async def without_the_shown_cell(book: Running) -> None:
    await run_only(book, "setup", "numbers")


async def busy(book: Running) -> None:
    """Keep the kernel at work for as long as the test needs."""
    await book.host.client.execute(book.id, "import time; time.sleep(60)")


async def unchanged(_book: Running) -> None: ...


@pytest.mark.parametrize(
    ("notebook", "view", "ran", "change", "reason"),
    [
        (notebook_in, "report", False, unchanged, "has no results"),
        (notebook_in, "report", False, without_the_shown_cell, "cell 'level'"),
        (notebook_in, "report", True, outdated, "has outdated results"),
        (notebook_in, "report", True, busy, "unfinished work"),
        (notebook_with_public_file, "report", True, unchanged, "level.css"),
        (states_notebook_in, "states", True, unchanged, "set controls"),
    ],
    ids=[
        "no-results",
        "shown-cell-never-ran",
        "outdated",
        "running",
        "unserved-file",
        "controls",
    ],
)
async def test_a_running_notebook_that_cannot_be_recorded_as_it_is_says_why(
    tmp_path: Path,
    notebook: Callable[[Path], Path],
    view: str,
    ran: bool,
    change: Callable[[Running], Any],
    reason: str,
) -> None:
    async with running(tmp_path, notebook, ran=ran) as book:
        await change(book)
        before = await book.records()
        failure = await exported(book, view, tmp_path / "site")
        after = await book.records()

    assert failure["code"] == "export-error"
    assert reason in failure["message"]
    assert "without --attach" in failure["details"]["hint"]
    assert after == before


PAPER = """#import "marimo.typ": marimo_cell, marimo_value
Doubled: #marimo_value("doubled", default: 0)
#marimo_cell("level", width: 60%)
"""


def notebook_with_paper(root: Path) -> Path:
    """A notebook with a Typst view that reads `doubled`, computed from
    `total`, and shows the cell `level`."""
    notebook = notebook_in(root)
    notebook.write_text(
        notebook.read_text(encoding="utf-8").replace(
            "@app.cell\ndef level(mo):",
            "@app.cell\ndef twice(total):\n    doubled = 2 * total\n"
            "    return (doubled,)\n\n\n@app.cell\ndef level(mo):",
        ),
        encoding="utf-8",
    )
    view = root / "studio" / "report" / "paper"
    starter = typst.starters()[0]
    context = root / "context"
    context.mkdir()
    plan = typst.create(
        starter, provider_starter_context(context, view_name="paper", starter=starter)
    )
    for relative, content in plan.files.items():
        path = view.joinpath(*relative.parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    (view / "view.toml").write_text(
        encode_view_manifest("marimo-studio/typst", ("values",)), encoding="utf-8"
    )
    (view / "main.typ").write_text(PAPER, encoding="utf-8")
    return notebook


needs_typst = pytest.mark.skipif(
    not typst.availability().available, reason="marimo-studio[typst] is unavailable"
)


@needs_typst
@pytest.mark.parametrize(
    ("cell", "old", "new"),
    [("twice", "2 *", "3 *"), ("numbers", "40 + 2", "40 + 3"), ("level", "10", "9")],
    ids=["value", "value-behind-it", "cell"],
)
async def test_a_render_of_outdated_results_is_refused_as_a_page_is(
    tmp_path: Path, cell: str, old: str, new: str
) -> None:
    async with running(tmp_path, notebook_with_paper) as book:
        current = await exported(book, "paper", tmp_path / "current")
        await edit(book, cell, old, new)
        failure = await exported(book, "paper", tmp_path / "site")

    assert (current["view"], current["warnings"]) == ("paper", [])
    assert failure["code"] == "export-error"
    assert f"Cell '{cell}' has outdated results" in failure["message"]
    assert "without --attach" in failure["details"]["hint"]


@needs_typst
async def test_a_render_of_cells_that_have_not_run_is_refused_or_warned_about(
    tmp_path: Path,
) -> None:
    async with running(tmp_path, notebook_with_paper, ran=False) as book:
        await run_only(book, "setup", "numbers", "twice")
        refused = await exported(book, "paper", tmp_path / "site")
        await run_only(book, "level")
        paper = book.notebook.parent / "studio" / "report" / "paper" / "main.typ"
        paper.write_text(PAPER.replace('"doubled"', '"unbound"'), encoding="utf-8")
        warned = await exported(book, "paper", tmp_path / "site")

    assert "Cell 'level' has not run" in refused["message"]
    assert [warning["code"] for warning in warned["warnings"]] == ["value-missing"]
    assert "unbound" in warned["warnings"][0]["message"]


async def test_results_an_ended_runtime_left_export_and_its_values_do_not(
    tmp_path: Path,
) -> None:
    async with running(tmp_path, notebook_in) as book:
        shown = book.notebook.parent / "studio" / "report" / "shown"
        shutil.copytree(shown.with_name("report"), shown)
        (shown / "index.html").write_text(
            "<!doctype html><html><head><title>Shown</title></head><body>"
            '<main id="app-shell"><marimo-cell name="level"></marimo-cell></main>'
            "</body></html>",
            encoding="utf-8",
        )
        await book.host.client.stop(book.id)
        studio = open_workspace(book.notebook)
        launch = {"XDG_STATE_HOME": book.environment["XDG_STATE_HOME"]}
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("XDG_STATE_HOME", launch["XDG_STATE_HOME"])
            attach = str(book.reference)
            await studio.view("shown").export(tmp_path / "shown", attach=attach)
            with pytest.raises(ExportError) as refused:
                await studio.view("report").export(tmp_path / "site", attach=attach)

    outputs = [
        event
        for event in open_recording(tmp_path / "shown").state().snapshot().events
        if event.kind == "output"
    ]
    assert len(outputs) == 1
    assert "without --attach" in refused.value.public_hint
