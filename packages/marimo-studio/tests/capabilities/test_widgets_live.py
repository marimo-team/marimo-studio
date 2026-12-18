"""`ClientWidgets` on a marimo host started from the pinned checkout.

One host serves a directory with the widgets kit's notebook, whose cells ran,
and a notebook without a runtime. Its kernel has anywidget and pandas.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from dataclasses import dataclass

import anyio
import pytest

from marimo_studio._capabilities.widgets.client import ClientWidgets
from marimo_studio._host.keys import new_key
from marimo_studio._protocol import protocol
from marimo_studio._upstream.connection import start_upstream
from marimo_studio._upstream.marimo import MarimoHost
from marimo_studio._upstream.port import Snapshot

from ..capabilities.widgets_support import (
    KIT_NOTEBOOK,
    WidgetChannelContract,
    WidgetKit,
)
from ..live_support import (
    SMALL,
    WIDGET_MARIMO,
    environment,
    processes_of,
    records_in,
    widget_ids,
)

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.marimo_host,
    pytest.mark.xdist_group("marimo-host"),
    pytest.mark.skipif(os.name != "posix", reason="live hosts are verified on POSIX"),
]

DEADLINE = 120.0


def outputs_by_cell(snapshot: Snapshot) -> dict[str, str]:
    """The data of each cell's output, by cell name."""
    names: dict[str | None, str | None] = {
        message.cell.id: message.cell.name
        for message in snapshot.messages("cell", protocol.CellMessage)
    }
    cells = {
        message.execution.id: names.get(message.execution.cell_id)
        for message in snapshot.messages("execution", protocol.ExecutionMessage)
    }
    return {
        name: message.output.media.data
        for message in snapshot.messages("output", protocol.OutputMessage)
        if message.output.media is not None
        and (name := cells.get(message.output.execution_id)) is not None
    }


@dataclass(frozen=True)
class Served:
    host: MarimoHost
    kit: WidgetKit


@pytest.fixture(scope="module")
async def served(tmp_path_factory: pytest.TempPathFactory) -> AsyncIterator[Served]:
    root = tmp_path_factory.mktemp("widgets")
    directory = root / "notebooks"
    directory.mkdir()
    (directory / "widgets.py").write_text(KIT_NOTEBOOK, encoding="utf-8")
    (directory / "idle.py").write_text(SMALL, encoding="utf-8")
    state = root / "state"
    async with (
        start_upstream(
            directory, command=WIDGET_MARIMO, environment=environment(state), copy=False
        ) as (host, _ids),
    ):
        assert isinstance(host, MarimoHost)
        notebook_id = await host.resolve(directory / "widgets.py")
        idle_id = await host.resolve(directory / "idle.py")
        assert notebook_id is not None and idle_id is not None
        await host.start_runtime(notebook_id, protocol.StartRuntimeRequest(), new_key())
        cells = (await host.notebook(notebook_id)).messages(
            "cell", protocol.CellMessage
        )
        run = await host.run(
            notebook_id,
            protocol.RunRequest(
                cells=tuple(protocol.RequestedCell(id=cell.cell.id) for cell in cells)
            ),
            new_key(),
        )
        with anyio.fail_after(DEADLINE):
            await host.follow_run(notebook_id, run.id)
        outputs = outputs_by_cell(await host.notebook(notebook_id))
        slider, model_id, table = widget_ids(outputs)
        kit = WidgetKit(
            notebook_id,
            idle_id,
            protocol.NotebookId("nb-unknown"),
            slider,
            model_id,
            table,
        )
        yield Served(host, kit)
    assert processes_of(state) == []
    assert records_in(state) == []


class TestLiveClientWidgets(WidgetChannelContract):
    @pytest.fixture
    def kit(self, served: Served) -> WidgetKit:
        return served.kit

    @pytest.fixture
    def channel(self, served: Served) -> ClientWidgets:
        return ClientWidgets(served.host.client)
