"""`ClientValueReader` on a marimo host started from the pinned checkout.

One host serves a notebook with the kit's cells, a matplotlib figure, a
1,000,000-row pandas DataFrame, and a cell the tests run again. Its kernel
has matplotlib, pandas, and pyarrow.
"""

from __future__ import annotations

import io
import json
import os
import sys
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import anyio
import pyarrow
import pytest
from marimo_export import ReadSpec
from marimo_export.recording import MediaValue

from marimo_studio._capabilities.values.client import ClientValueReader
from marimo_studio._capabilities.values.port import (
    ReadInfo,
    ValueReader,
    ValueUnavailable,
)
from marimo_studio._host.errors import NoRuntime, Rejected, ValueProblem
from marimo_studio._host.keys import new_key
from marimo_studio._protocol import protocol
from marimo_studio._upstream.connection import start_upstream
from marimo_studio._upstream.marimo import MarimoHost
from marimo_studio._upstream.port import Forward

from ..capabilities.values_support import (
    Kit,
    TransformContract,
    kit_notebook,
)
from ..live_support import (
    KERNEL_MARIMO,
    VALUE_CELLS,
    environment,
    processes_of,
    records_in,
)

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.marimo_host,
    pytest.mark.xdist_group("marimo-host"),
    pytest.mark.skipif(os.name != "posix", reason="live hosts are verified on POSIX"),
]

DEADLINE = 120.0


@dataclass(frozen=True)
class Served:
    host: MarimoHost
    notebook_id: protocol.NotebookId

    async def snapshot(self) -> dict[str, protocol.Variable]:
        snapshot = await self.host.notebook(self.notebook_id)
        return {
            message.variable.name: message.variable
            for message in snapshot.messages("variable", protocol.VariableMessage)
        }

    async def run(self, *codes: str) -> None:
        snapshot = await self.host.notebook(self.notebook_id)
        cells = [
            message.cell
            for message in snapshot.messages("cell", protocol.CellMessage)
            if not codes or any(code in (message.cell.code or "") for code in codes)
        ]
        run = await self.host.run(
            self.notebook_id,
            protocol.RunRequest(
                cells=tuple(protocol.RequestedCell(id=cell.id) for cell in cells)
            ),
            new_key(),
        )
        with anyio.fail_after(DEADLINE):
            await self.host.follow_run(self.notebook_id, run.id)


@pytest.fixture(scope="module")
async def served(tmp_path_factory: pytest.TempPathFactory) -> AsyncIterator[Served]:
    root = tmp_path_factory.mktemp("values")
    directory = root / "notebooks"
    directory.mkdir()
    notebook = directory / "values.py"
    notebook.write_text(kit_notebook(VALUE_CELLS), encoding="utf-8")
    state = root / "state"
    async with (
        start_upstream(
            directory, command=KERNEL_MARIMO, environment=environment(state), copy=False
        ) as (host, _ids),
    ):
        assert isinstance(host, MarimoHost)
        notebook_id = await host.resolve(notebook)
        assert notebook_id is not None
        await host.start_runtime(notebook_id, protocol.StartRuntimeRequest(), new_key())
        served = Served(host, notebook_id)
        await served.run()
        yield served
    assert processes_of(state) == []
    assert records_in(state) == []


@pytest.fixture
async def reader(served: Served) -> ClientValueReader:
    return ClientValueReader(served.host.client)


class TestLiveClientValueReader(TransformContract):
    @pytest.fixture
    async def kit(self, served: Served) -> Kit:
        return Kit(served.notebook_id, await served.snapshot())

    @pytest.fixture
    async def reader(self, served: Served) -> AsyncIterator[ValueReader]:
        yield ClientValueReader(served.host.client)


async def read(
    reader: ValueReader,
    served: Served,
    name: str,
    pointer: str = "",
    accept: tuple[str, ...] = (),
) -> tuple[ReadInfo, MediaValue]:
    with anyio.fail_after(DEADLINE):
        return await reader.read(
            served.notebook_id, ReadSpec(name, pointer, accept=accept)
        )


async def test_a_value_reads_as_the_runtime_renders_it(
    reader: ClientValueReader, served: Served
) -> None:
    info, rendered = await read(reader, served, "figure")

    assert info.accepted == "*/*"
    assert rendered.mimetype in {"application/vnd.marimo+mimebundle", "image/png"}
    assert b"image/png" in rendered.bytes or rendered.mimetype == "image/png"


async def test_a_figure_reads_as_svg(reader: ClientValueReader, served: Served) -> None:
    _info, svg = await read(reader, served, "figure", accept=("image/svg+xml",))

    assert svg.mimetype == "image/svg+xml"
    assert b"<svg" in svg.bytes


async def test_axes_read_as_png_at_twice_the_pixels(
    reader: ClientValueReader, served: Served
) -> None:
    _info, png = await read(
        reader, served, "axes", accept=("image/png", "image/svg+xml")
    )

    assert png.mimetype == "image/png"
    assert png.bytes[:8] == b"\x89PNG\r\n\x1a\n"
    # The figure is 6.4 inches wide at 100 dpi, drawn at twice that density
    # and cropped to its ink.
    assert int.from_bytes(png.bytes[16:20], "big") > 900


async def test_a_png_displays_at_the_size_marimo_shows_the_figure(
    reader: ClientValueReader, served: Served
) -> None:
    _info, native = await read(reader, served, "figure")
    _info, png = await read(reader, served, "figure", accept=("image/png",))

    assert native.mimetype == "application/vnd.marimo+mimebundle"
    shown = json.loads(native.bytes)["__metadata__"]["image/png"]
    assert (png.width, png.height) == (shown["width"], shown["height"])


async def test_a_dataframe_reads_as_arrow_bytes(
    reader: ClientValueReader, served: Served
) -> None:
    started = time.monotonic()
    _info, found = await read(
        reader, served, "big", accept=("application/vnd.apache.arrow.stream",)
    )
    seconds = time.monotonic() - started

    table = pyarrow.ipc.open_stream(io.BytesIO(found.bytes)).read_all()
    assert (table.num_rows, table.column_names) == (1_000_000, ["a", "b", "c"])
    assert table.column("a")[999_999].as_py() == 999_999
    sys.stdout.write(f"Arrow read of {found.size:,} bytes: {seconds:.2f} s\n")


async def test_a_json_read_is_quick(reader: ClientValueReader, served: Served) -> None:
    started = time.monotonic()
    _info, found = await read(
        reader, served, "metrics", "/total", ("application/json",)
    )
    seconds = time.monotonic() - started

    assert found.bytes == b"42"
    sys.stdout.write(f"JSON read: {seconds * 1000:.0f} ms\n")


async def test_a_table_past_the_json_limit_is_too_large_as_json(
    reader: ClientValueReader, served: Served
) -> None:
    with pytest.raises(Rejected) as raised:
        await read(reader, served, "big", accept=("application/json",))

    problem = raised.value.problem
    assert isinstance(problem, ValueProblem)
    assert (problem.type, problem.status) == (
        "urn:marimo-studio:problem:too-large",
        413,
    )


async def test_a_rerun_gives_a_new_revision(
    reader: ClientValueReader, served: Served
) -> None:
    before = (await served.snapshot())["produced"]
    first, _value = await read(reader, served, "produced", accept=("application/json",))

    await served.run("produced =")

    after = (await served.snapshot())["produced"]
    second, _value = await read(
        reader, served, "produced", accept=("application/json",)
    )
    assert (first.variable_id, second.variable_id) == (before.id, after.id)
    assert (second.revision.execution_id, second.revision.update) == (
        after.revision.execution_id,
        after.revision.update,
    )
    assert after.revision != before.revision
    with pytest.raises(ValueUnavailable):
        await reader.read(
            served.notebook_id, ReadSpec("produced"), revision=before.revision
        )


async def test_a_read_without_a_runtime_has_no_runtime(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "notebooks"
    directory.mkdir()
    notebook = directory / "values.py"
    notebook.write_text(kit_notebook(), encoding="utf-8")
    state = tmp_path / "state"
    async with (
        start_upstream(
            directory, command=KERNEL_MARIMO, environment=environment(state), copy=False
        ) as (host, _ids),
    ):
        assert isinstance(host, MarimoHost)
        notebook_id = await host.resolve(notebook)
        assert notebook_id is not None
        await host.start_runtime(notebook_id, protocol.StartRuntimeRequest(), new_key())
        served = Served(host, notebook_id)
        await served.run()
        stop = Forward(
            "DELETE",
            f"/notebooks/{notebook_id}/runtime",
            headers=(("Idempotency-Key", new_key()),),
        )
        with anyio.fail_after(DEADLINE):
            async with host.events(notebook_id, kinds=("runtime",)) as frames:
                async with host.forward(stop):
                    pass
                async for frame in frames:
                    if frame.event != "runtime":
                        continue
                    runtime = frame.decode(protocol.RuntimeMessage).runtime
                    if isinstance(runtime.state, protocol.RuntimeEnded):
                        break
        with pytest.raises(NoRuntime):
            await ClientValueReader(host.client).read(notebook_id, ReadSpec("metrics"))
