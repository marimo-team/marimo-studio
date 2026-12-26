"""The scratch program `ClientLens` runs in the notebook's kernel, and the
scratch run each read owns.

A scratch run shows the value of its last expression, as marimo shows a
cell's. `shown` runs the program the same way in this process, where a test
installs the `marimo_lens` module the kernel would import, or makes the
import fail as `cannot_import_marimo_lens` does.
"""

from __future__ import annotations

import ast
import sys
from collections.abc import AsyncIterator, Sequence
from datetime import datetime, timezone
from importlib.abc import MetaPathFinder
from importlib.machinery import ModuleSpec
from types import ModuleType

import anyio
import httpx
import msgspec
import pytest
from anyio.streams.memory import MemoryObjectReceiveStream
from marimo_export.host import HostClient

from marimo_studio._capabilities.lens.client import PROGRAM, ClientLens
from marimo_studio._host.errors import Forbidden, Unreachable
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import Frame


def shown(program: str) -> object:
    """The value a scratch run of `program` shows."""
    tree = ast.parse(program)
    last = tree.body.pop()
    assert isinstance(last, ast.Expr)
    namespace: dict[str, object] = {}
    exec(compile(tree, "<scratch>", "exec"), namespace)
    return eval(compile(ast.Expression(last.value), "<scratch>", "eval"), namespace)


class _Broken(MetaPathFinder):
    """Imports `marimo_lens` as an installation missing one dependency does."""

    def find_spec(
        self,
        fullname: str,
        path: Sequence[str] | None,
        target: ModuleType | None = None,
    ) -> ModuleSpec | None:
        if fullname == "marimo_lens":
            raise ModuleNotFoundError("No module named 'anywidget'", name="anywidget")
        return None


def cannot_import_marimo_lens(monkeypatch: pytest.MonkeyPatch, *, broken: bool) -> None:
    """Make `import marimo_lens` fail as it fails in a kernel whose
    environment lacks marimo-lens, or, when `broken`, holds an installation
    missing one of its dependencies."""
    if broken:
        monkeypatch.delitem(sys.modules, "marimo_lens", raising=False)
        monkeypatch.setattr(sys, "meta_path", [_Broken(), *sys.meta_path])
    else:
        monkeypatch.setitem(sys.modules, "marimo_lens", None)


def raised(program: str) -> Exception:
    """The exception a scratch run of `program` raises."""
    with pytest.raises(Exception) as caught:
        shown(program)
    return caught.value


def test_a_kernel_with_marimo_lens_shows_its_notebook_lens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lens = object()
    module = ModuleType("marimo_lens")
    module.__dict__["notebook_lens"] = lambda: lens
    monkeypatch.setitem(sys.modules, "marimo_lens", module)

    assert shown(PROGRAM) is lens


@pytest.mark.parametrize("broken", [False, True], ids=["missing", "broken"])
def test_a_kernel_that_cannot_import_marimo_lens_raises_no_import_error(
    monkeypatch: pytest.MonkeyPatch, broken: bool
) -> None:
    # marimo answers an ImportError that a run raises by asking every editor
    # of the notebook's session to install the missing package.
    cannot_import_marimo_lens(monkeypatch, broken=broken)

    assert not isinstance(raised(PROGRAM), ImportError)


NOTEBOOK = protocol.NotebookId("nb-lens")
RUN = protocol.Run(
    created_at=datetime.now(timezone.utc),
    id=protocol.RunId("run-lens"),
    notebook_id=NOTEBOOK,
    origin=protocol.RunCodeOrigin(code=PROGRAM),
    runtime_id=protocol.RuntimeId("rt-lens"),
    state=protocol.RunQueued(),
)


class _Events(httpx.AsyncByteStream):
    def __init__(self, frames: MemoryObjectReceiveStream[bytes]) -> None:
        self._frames = frames

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b"event: ready\ndata: {}\n\n"
        async for frame in self._frames:
            yield frame


def catalog(offered: list[str], permitted: list[str]) -> httpx.Response:
    return httpx.Response(
        200,
        headers={"Content-Type": "text/event-stream"},
        content=b"".join(
            [
                Frame.of(
                    "host", msgspec.json.encode({"host": {"operations": offered}})
                ).raw,
                Frame.of(
                    "notebook",
                    msgspec.json.encode(
                        {"notebook": {"id": NOTEBOOK, "operations": permitted}}
                    ),
                ).raw,
                Frame.of("ready", b"{}", "opaque").raw,
            ]
        ),
    )


class AcceptingHost:
    """A marimo host API that accepts a read's scratch run and publishes it
    on the notebook's stream, then holds its answer when `held`, or answers
    with a body that is not a run. `cancelled` lists each run cancelled."""

    def __init__(self, *, held: bool) -> None:
        self.held = held
        self.send, self.receive = anyio.create_memory_object_stream[bytes](8)
        self.accepted = anyio.Event()
        self.cancelled: list[str] = []

    async def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path == "/api/marimo/v1/events":
            return catalog(["runtime.execute"], ["runtime.execute"])
        if request.method == "GET" and path.endswith("/events"):
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                stream=_Events(self.receive),
            )
        if request.method == "POST" and path.endswith("/runtime/execute"):
            message = protocol.RunMessage(
                run=RUN, request_id=request.headers["Idempotency-Key"]
            )
            data = msgspec.json.encode(message)
            await self.send.send(b"event: run\ndata: " + data + b"\n\n")
            self.accepted.set()
            if self.held:
                await anyio.sleep_forever()
            return httpx.Response(202, json={"accepted": True})
        if request.method == "DELETE" and "/runtime/runs/" in path:
            self.cancelled.append(path.rsplit("/", 1)[-1])
            return httpx.Response(202, json={})
        return httpx.Response(404)


def lens_over(host: AcceptingHost) -> HostClient:
    return HostClient(
        "http://127.0.0.1:9/api/marimo/v1",
        "token",
        transport=httpx.MockTransport(host.handle),
        name="marimo",
    )


@pytest.mark.anyio
async def test_a_read_cancelled_before_the_host_answers_cancels_its_run() -> None:
    host = AcceptingHost(held=True)
    async with lens_over(host) as client, anyio.create_task_group() as tasks:
        tasks.start_soon(ClientLens(client).read, NOTEBOOK)
        await host.accepted.wait()
        tasks.cancel_scope.cancel()

    assert host.cancelled == [RUN.id]


@pytest.mark.anyio
async def test_a_read_whose_run_answer_is_not_a_run_cancels_its_run() -> None:
    host = AcceptingHost(held=False)
    async with lens_over(host) as client:
        with pytest.raises(Unreachable):
            await ClientLens(client).read(NOTEBOOK)

    assert host.cancelled == [RUN.id]


@pytest.mark.anyio
@pytest.mark.parametrize("permitted", [True, False])
async def test_a_native_lens_read_uses_its_own_permission(permitted: bool) -> None:
    overlay = "studio.lens.read"
    dock = protocol.LensDock(installed=True, media=None, runtime_id=RUN.runtime_id)
    requests: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/marimo/v1")
        requests.append(path)
        if path == "/events":
            return catalog(
                ["runtime.execute", overlay],
                [overlay] if permitted else ["runtime.execute"],
            )
        assert (request.method, path) == ("GET", f"/notebooks/{NOTEBOOK}/studio/lens")
        return httpx.Response(200, content=msgspec.json.encode(dock))

    async with HostClient(
        "http://127.0.0.1:9/api/marimo/v1",
        "token",
        transport=httpx.MockTransport(handle),
    ) as client:
        reader = ClientLens(client)
        if permitted:
            assert await reader.read(NOTEBOOK) == dock
            assert requests == ["/events", f"/notebooks/{NOTEBOOK}/studio/lens"]
        else:
            with pytest.raises(Forbidden):
                await reader.read(NOTEBOOK)
            assert requests == ["/events"]
