"""The gateway in front of a marimo host is a host clients can use.

A `MarimoHost` connected through the gateway's own record passes the
upstream contract kit.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import signal
from collections.abc import AsyncGenerator, AsyncIterator, MutableMapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import anyio
import httpx
import msgspec
import psutil
import pyarrow
import pytest

from marimo_studio import _composition
from marimo_studio._attach import attach, attach_host
from marimo_studio._composition import Assembly, compose_host
from marimo_studio._gateway.listeners import loopback_socket
from marimo_studio._gateway.record import HostRecordFile, records_directory
from marimo_studio._gateway.startup import Ran
from marimo_studio._host.keys import RequestKey, new_key
from marimo_studio._protocol import protocol
from marimo_studio._serving import serving
from marimo_studio._upstream.connection import start_upstream
from marimo_studio._upstream.marimo import MarimoHost
from marimo_studio._upstream.port import (
    Forward,
    Frame,
    FrameReader,
    Launch,
    UpstreamHost,
)
from marimo_studio._workspace.project_manifest import encode_view_manifest

from ..asgi_client import client_for
from ..capabilities.values_support import kit_notebook
from ..helpers import update_notebook_config
from ..live_support import (
    KERNEL_MARIMO,
    MARIMO,
    REPOSITORY,
    SMALL,
    VALUE_CELLS,
    environment,
    processes_of,
    records_in,
)
from ..upstream import support
from ..upstream.support import UpstreamHostContract
from .asgi_support import page_headers, published, redeem

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.marimo_host,
    pytest.mark.xdist_group("marimo-host"),
    pytest.mark.skipif(os.name != "posix", reason="live hosts are verified on POSIX"),
]


@asynccontextmanager
async def served(
    notebook: Path,
    state: Path,
    command: tuple[str, ...] = MARIMO,
    options: tuple[str, ...] = (),
) -> AsyncGenerator[Assembly]:
    """Studio for one notebook file, on free loopback ports, with its
    record. `options` go to `marimo edit`."""
    async with compose_host(
        notebook,
        Launch(command, options, environment=environment(state)),
        serve=serving,
    ) as assembly:
        published(assembly).write()
        yield assembly


@asynccontextmanager
async def relayed(
    directory: Path, state: Path, command: tuple[str, ...] = MARIMO
) -> AsyncGenerator[HostRecordFile]:
    """The gateway in front of a marimo that serves a whole folder, as the
    contract kit needs, and its record."""
    launch = Launch(command, environment=environment(state))
    async with AsyncExitStack() as stack:
        listener = stack.enter_context(loopback_socket())
        record = HostRecordFile(
            records_directory(state / "marimo" / "hosts-v1"),
            name="Marimo Studio",
            url=f"http://127.0.0.1:{listener.getsockname()[1]}/api/marimo/v1",
            token=uuid4().hex,
        )
        stack.callback(record.remove)
        attachment = await stack.enter_async_context(
            attach(directory, launch, lens=True)
        )
        gateway = _composition._gateway(attachment, record.record.token, listener, None)
        await _composition._served(stack, serving, gateway, listener)
        record.write()
        yield record


def workspace(root: Path) -> Path:
    directory = root / "notebooks"
    directory.mkdir()
    (directory / "small.py").write_text(SMALL, encoding="utf-8")
    return directory


async def test_widget_emulation_requires_a_notebook_file(tmp_path: Path) -> None:
    state = tmp_path / "state"
    async with AsyncExitStack() as stack:
        host, _ = await stack.enter_async_context(
            start_upstream(
                workspace(tmp_path),
                Launch(MARIMO, environment=environment(state)),
            )
        )
        assert isinstance(host, MarimoHost)
        editor = await stack.enter_async_context(
            host.client.response(
                "GET",
                "/sse",
                params={"file": "__new__", "session_id": uuid4().hex},
                editor=True,
            )
        )
        with anyio.fail_after(30):
            assert (await anext(stream_frames(editor))).event != "close"

        token = uuid4().hex
        headers = {"Authorization": f"Bearer {token}"}
        attachment = await stack.enter_async_context(attach_host(host, None))
        listener = stack.enter_context(loopback_socket())
        gateway = _composition._gateway(attachment, token, listener, None)
        stack.push_async_callback(gateway.aclose)
        async with client_for(gateway, port=gateway.origin.port) as (http, _):
            async with http.stream(
                "GET",
                "/api/marimo/v1/events",
                headers=headers,
                params={"kinds": "notebook"},
            ) as response:
                with anyio.fail_after(30):
                    frames = await support.until_ready(stream_frames(response))
            notebooks = {
                book.path: book
                for frame in frames
                if frame.event == "notebook"
                for book in [frame.decode(protocol.NotebookMessage).notebook]
            }
            saved, untitled = notebooks["small.py"], notebooks[None]
            assert "studio.widget.read" in saved.operations
            assert "studio.widget.read" not in untitled.operations
            assert "studio.value.read" in untitled.operations
            denied = await http.get(
                f"/api/marimo/v1/notebooks/{untitled.id}/runtime/studio/widgets",
                headers=headers,
            )

    assert isinstance(
        msgspec.json.decode(denied.content, type=protocol.Problem),
        protocol.ForbiddenProblem,
    )


async def test_the_host_api_answers_after_its_host_restarts(tmp_path: Path) -> None:
    state = tmp_path / "state"
    notebook = workspace(tmp_path) / "small.py"
    async with served(notebook, state) as assembly:
        gateway = published(assembly).record
        async with httpx.AsyncClient(
            headers={"Authorization": f"Bearer {gateway.token}"},
            trust_env=False,
            timeout=60,
        ) as http:

            async def names() -> list[str]:
                async with http.stream("GET", f"{gateway.url}/events") as response:
                    assert response.status_code == 200, await response.aread()
                    frames = await support.until_ready(stream_frames(response))
                return [
                    frame.decode(protocol.NotebookMessage).notebook.name
                    for frame in frames
                    if frame.event == "notebook"
                ]

            assert await names() == ["small"]
            (host,) = [
                record
                for path in records_in(state)
                if (record := json.loads(path.read_text()))["url"] != gateway.url
            ]
            os.kill(host["process"]["pid"], signal.SIGKILL)

            with anyio.fail_after(60):
                while psutil.pid_exists(host["process"]["pid"]):
                    await anyio.sleep(0.1)
                assert await names() == ["small"]


@dataclass(frozen=True)
class GatewayHost:
    directory: Path
    record: protocol.HostRecord


@pytest.fixture(scope="module")
async def gateway_host(
    tmp_path_factory: pytest.TempPathFactory,
) -> AsyncIterator[GatewayHost]:
    root = tmp_path_factory.mktemp("gateway-kit")
    state = root / "state"
    directory = workspace(root)
    async with relayed(directory, state) as published_record:
        yield GatewayHost(directory, published_record.record)
    assert processes_of(state) == []
    assert records_in(state) == []


class TestGatewayAsHost(UpstreamHostContract):
    @pytest.fixture(autouse=True)
    def client_keys(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # The kit runs in the gateway's process, where `new_key` mints keys
        # the gateway treats as its own and filters. A client's keys never
        # carry that prefix.
        monkeypatch.setattr(support, "new_key", lambda: RequestKey(uuid4().hex))

    @pytest.fixture
    def notebook(self, gateway_host: GatewayHost) -> Path:
        path = gateway_host.directory / f"kit_{uuid4().hex[:8]}.py"
        path.write_text(SMALL, encoding="utf-8")
        return path

    @pytest.fixture
    async def upstream(
        self, gateway_host: GatewayHost, notebook: Path
    ) -> AsyncIterator[UpstreamHost]:
        async with MarimoHost.from_record(gateway_host.record) as host:
            yield host
        async with MarimoHost.from_record(gateway_host.record) as host:
            notebook_id = await host.resolve(notebook)
            stop = Forward(
                "DELETE",
                f"/notebooks/{notebook_id}/runtime",
                headers=(("Idempotency-Key", new_key()),),
            )
            async with host.forward(stop):
                pass


# Results on open


async def test_opening_a_notebook_without_a_runtime_gives_it_results(
    tmp_path: Path,
) -> None:
    notebook = workspace(tmp_path) / "small.py"
    state = tmp_path / "state"
    async with served(notebook, state) as assembly:
        with anyio.fail_after(60):
            outcome = await assembly.opened[None].wait()
        async with MarimoHost.from_record(published(assembly).record) as client:
            notebook_id = await client.resolve(notebook)
            assert notebook_id is not None
            snapshot = await client.notebook(notebook_id)

    assert isinstance(outcome, Ran)
    outputs = snapshot.messages("output", protocol.OutputMessage)
    assert snapshot.messages("execution", protocol.ExecutionMessage)
    assert [message.output.media for message in outputs] == [
        protocol.Media(data="<pre class='text-xs'>42</pre>", mimetype="text/html")
    ]


async def test_a_sandboxed_notebook_runs_once_its_environment_is_installed(
    tmp_path: Path,
) -> None:
    notebook = workspace(tmp_path) / "small.py"
    notebook.write_text(f"# /// script\n# dependencies = []\n# ///\n{SMALL}")
    state = tmp_path / "state"
    async with served(notebook, state, options=("--sandbox",)) as assembly:
        with anyio.fail_after(300):
            outcome = await assembly.opened[None].wait()
        async with MarimoHost.from_record(published(assembly).record) as client:
            notebook_id = await client.resolve(notebook)
            assert notebook_id is not None
            snapshot = await client.notebook(notebook_id)

    assert isinstance(outcome, Ran)
    outputs = snapshot.messages("output", protocol.OutputMessage)
    assert [message.output.media for message in outputs] == [
        protocol.Media(data="<pre class='text-xs'>42</pre>", mimetype="text/html")
    ]


async def test_a_notebook_whose_views_run_in_the_browser_runs_no_cells(
    tmp_path: Path,
) -> None:
    examples = REPOSITORY / "examples"
    notebook = tmp_path / "athletes.py"
    shutil.copy(examples / "athletes.py", notebook)
    shutil.copytree(
        examples / "studio/athletes/overview",
        tmp_path / "studio/athletes/overview",
    )

    def in_browser(config: MutableMapping[str, object]) -> None:
        config["default"] = "overview"
        config["runtime"] = "browser"

    update_notebook_config(notebook, in_browser)
    async with (
        served(notebook, tmp_path / "state") as assembly,
        MarimoHost.from_record(published(assembly).record) as client,
    ):
        notebook_id = await client.resolve(notebook)
        assert notebook_id is not None
        snapshot = await client.notebook(notebook_id)

    assert assembly.opened == {}
    assert snapshot.messages("runtime", protocol.RuntimeMessage) == ()


# Values

ORDERS_NOTEBOOK = """# /// script
# [tool.marimo-studio]
# default = "report"
# ///

import marimo

app = marimo.App()


@app.cell
def sales():
    from fractions import Fraction

    orders = [
        {"region": "north", "total": Fraction(1, 2)},
        {"region": "south", "total": Fraction(2, 1)},
        {"region": "north", "total": Fraction(3, 2)},
    ]
    summary = {"orders": 3}
    return Fraction, orders, summary


if __name__ == "__main__":
    app.run()
"""
ORDER_VALUES = """
rules = ["rules.py"]

[values.order-counts]
variable = "orders"
transform = "transforms.py:count_by_region"
accept = ["application/json"]

[values.order-rows]
variable = "orders"
"""


async def test_a_view_reads_its_declared_values_by_name_and_nothing_else(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "report.py"
    notebook.write_text(ORDERS_NOTEBOOK, encoding="utf-8")
    view = tmp_path / "studio" / "report" / "report"
    view.mkdir(parents=True)
    (view / "view.toml").write_text(
        encode_view_manifest("marimo-studio/vanilla", ("values",)) + ORDER_VALUES,
        encoding="utf-8",
    )
    (view / "transforms.py").write_text(
        "def count_by_region(orders):\n"
        "    counts = {}\n"
        "    for order in orders:\n"
        '        counts[order["region"]] = counts.get(order["region"], 0) + 1\n'
        "    return counts\n",
        encoding="utf-8",
    )
    (view / "rules.py").write_text(
        'def register(rules):\n    rules.data("fractions:Fraction", float)\n',
        encoding="utf-8",
    )
    (view / "index.html").write_text(
        "<!doctype html><html><head><title>Report</title></head><body>"
        '<main id="app-shell"><span mo-value="order-counts"></span>'
        '<span mo-value="summary"></span>'
        '<marimo-output value="summary"></marimo-output></main>'
        "</body></html>",
        encoding="utf-8",
    )
    async with served(notebook, tmp_path / "state", KERNEL_MARIMO) as assembly:
        with anyio.fail_after(120):
            assert isinstance(await assembly.opened[None].wait(), Ran)
        async with MarimoHost.from_record(published(assembly).record) as client:
            notebook_id = await client.resolve(notebook)
        (link,) = assembly.views
        base = f"/report/api/marimo/v1/notebooks/{notebook_id}/studio/values"
        async with httpx.AsyncClient(
            base_url=link.origin, trust_env=False, timeout=60
        ) as http:
            assert (await redeem(http, link.url)).status_code == 204

            async def get(
                name: str, accept: str = "application/json"
            ) -> httpx.Response:
                return await http.get(
                    f"{base}/{name}",
                    params={"accept": accept},
                    headers=page_headers(link.url),
                )

            counts = await get("order-counts")
            rows = await get("order-rows")
            raw = await get("orders")
            undeclared = await get("order-totals")
            refused = await get("order-counts", "image/png")
            data = await get(
                "summary", "application/vnd.apache.arrow.stream,application/json"
            )
            display = await get("summary@display", "*/*")

    answer = msgspec.json.decode(counts.content, type=protocol.ValueAnswer)
    assert isinstance(answer.value, protocol.ValueMedia)
    assert msgspec.json.decode(answer.value.media.data) == {"north": 2, "south": 1}
    assert answer.accepted == "application/json"
    listed = msgspec.json.decode(rows.content, type=protocol.ValueAnswer)
    assert isinstance(listed.value, protocol.ValueMedia)
    assert [row["total"] for row in msgspec.json.decode(listed.value.media.data)] == [
        0.5,
        2.0,
        1.5,
    ]
    assert (raw.status_code, undeclared.status_code) == (403, 403)
    assert refused.status_code == 406
    assert refused.json()["available"] == ["application/json"]
    summary = msgspec.json.decode(data.content, type=protocol.ValueAnswer)
    assert isinstance(summary.value, protocol.ValueMedia)
    assert summary.accepted == "application/json"
    assert msgspec.json.decode(summary.value.media.data) == {"orders": 3}
    shown = msgspec.json.decode(display.content, type=protocol.ValueAnswer)
    assert shown.accepted == "*/*"
    assert shown.variable_id == summary.variable_id


async def stream_frames(response: httpx.Response) -> AsyncIterator[Frame]:
    reader = FrameReader()
    async for chunk in response.aiter_raw():
        for frame in reader.feed(chunk):
            yield frame


async def test_values_and_their_media_read_through_the_gateway_unseen(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "notebooks"
    directory.mkdir()
    notebook = directory / "values.py"
    notebook.write_text(kit_notebook(VALUE_CELLS), encoding="utf-8")
    async with served(notebook, tmp_path / "state", KERNEL_MARIMO) as assembly:
        with anyio.fail_after(120):
            assert isinstance(await assembly.opened[None].wait(), Ran)
        record = published(assembly).record
        bearer = {"Authorization": f"Bearer {record.token}"}
        async with MarimoHost.from_record(record) as client:
            notebook_id = await client.resolve(notebook)
            assert notebook_id is not None
            snapshot = await client.notebook(notebook_id)
            variables = {
                message.variable.name: message.variable
                for message in snapshot.messages("variable", protocol.VariableMessage)
            }
        base = f"{record.url}/notebooks/{notebook_id}"
        async with (
            httpx.AsyncClient(trust_env=False, headers=bearer, timeout=60) as http,
            http.stream("GET", f"{base}/events") as observed,
        ):
            observer = stream_frames(observed)
            async for frame in observer:
                if frame.event == "ready":
                    break
            scalar = await http.get(
                f"{base}/studio/values/metrics.total",
                params={"accept": "application/json"},
            )
            table = await http.get(
                f"{base}/studio/values/big",
                params={"accept": "application/vnd.apache.arrow.stream"},
            )
            handle = msgspec.json.decode(table.content, type=protocol.ValueAnswer)
            assert isinstance(handle.value, protocol.ValueHandle)
            fetched = await http.get(f"{base}/studio/media/{handle.value.media_id}")
            # A run of the client's own comes after the reads on its stream.
            (cell,) = (
                message.cell
                for message in snapshot.messages("cell", protocol.CellMessage)
                if "produced =" in (message.cell.code or "")
            )
            key = uuid4().hex
            runs = await http.post(
                f"{base}/runtime/runs",
                json={"cells": [{"id": cell.id}]},
                headers={"Idempotency-Key": key},
            )
            seen: list[Frame] = []
            with anyio.fail_after(60):
                async for frame in observer:
                    seen.append(frame)
                    if frame.event == "run" and b'"completed"' in frame.data:
                        break

    assert scalar.status_code == 200
    assert msgspec.json.decode(scalar.content)["value"] == {
        "kind": "media",
        "media": {"mimetype": "application/json", "data": "42"},
    }
    assert handle.revision == variables["big"].revision
    assert fetched.headers["content-type"] == "application/vnd.apache.arrow.stream"
    table_bytes = pyarrow.ipc.open_stream(io.BytesIO(fetched.content)).read_all()
    assert table_bytes.num_rows == 1_000_000
    assert runs.status_code == 202
    client_run = msgspec.json.decode(runs.content, type=protocol.Run).id
    runs_seen = {
        frame.decode(protocol.RunMessage).run.id
        for frame in seen
        if frame.event == "run"
    }
    executions_seen = {
        frame.decode(protocol.ExecutionMessage).execution.run_id
        for frame in seen
        if frame.event == "execution"
    }
    assert runs_seen == {client_run}
    assert executions_seen == {client_run}
