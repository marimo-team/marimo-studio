"""Studio inside an unmodified `marimo edit` of the pinned release.

marimo runs from this repository's environment, where marimo-studio is
installed, so marimo's server loads Studio's entry points, under `marimo run`
as under `marimo edit`. The tests read what a browser reads: the editor
page, the editor's session stream, the dock's exchange, the Studio shell the
dock frames, and a view the shell frames.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import signal
import subprocess
import sysconfig
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import anyio
import httpx
import msgspec
import pytest
from anyio.abc import Process

from marimo_studio._protocol import protocol, workspace
from marimo_studio._upstream.discovery import read_records
from marimo_studio._upstream.marimo import MarimoHost
from marimo_studio._upstream.port import UpstreamHost
from marimo_studio._views.create import prepare_view

from ..live_support import (
    REPOSITORY,
    SMALL,
    VERSION,
    environment,
    processes_of,
    records_in,
)
from .support import redeem

posix = pytest.mark.skipif(os.name != "posix", reason="hosts are verified on POSIX")
DEADLINE = 180.0
RUN_DEADLINE = 60.0
"""Seconds a run of the small notebook may take once Studio opened."""
# marimo with this repository's environment, where marimo-studio is installed.
MARIMO_WITH_STUDIO = (
    "uv",
    "run",
    "--project",
    str(REPOSITORY),
    "--with",
    f"marimo=={VERSION}",
    "marimo",
)
_URL = re.compile(rb"(http://localhost:[0-9]+)\?access_token=([A-Za-z0-9_-]+)")
_APP_URL = re.compile(rb"(http://localhost:[0-9]+)")


def editor_command(notebook: Path, port: int) -> list[str]:
    # Concurrent editors can announce the same default port before either binds it.
    return [
        *MARIMO_WITH_STUDIO,
        "edit",
        str(notebook),
        "--headless",
        "--port",
        str(port),
        "--skip-update-check",
    ]


async def printed(process: Process, url: re.Pattern[bytes]) -> re.Match[bytes]:
    """The first match of `url` in what marimo prints."""
    assert process.stdout is not None
    output = b""
    async for chunk in process.stdout:
        output += chunk
        found = url.search(output)
        if found is not None:
            return found
    raise AssertionError(f"marimo exited before it served: {output!r}")


async def editor_link(process: Process) -> tuple[str, str]:
    """The editor's origin and access token, from the URL marimo prints."""
    found = await printed(process, _URL)
    return found[1].decode(), found[2].decode()


async def editor_page(
    http: httpx.AsyncClient, params: dict[str, str] | None = None
) -> httpx.Response:
    """The page at `/`, once marimo answers. marimo prints its URL just
    before its server accepts connections."""
    while True:
        try:
            return await http.get("/", params=params)
        except httpx.ConnectError:
            await anyio.sleep(0.1)


async def dock_answer(http: httpx.AsyncClient, key: str) -> dict[str, str]:
    """What the dock learns once Studio left `starting`."""
    while True:
        response = await http.get(
            "/_studio/dock",
            params={"wait": "25"},
            headers={"Marimo-Studio-Dock": key, "Sec-Fetch-Site": "same-origin"},
        )
        assert response.status_code == 200, response.text
        answer = response.json()
        if answer["state"] != "starting":
            return answer


async def open_panel(http: httpx.AsyncClient, key: str) -> dict[str, str]:
    """Open Studio's panel as the dock does: exchange the page key, then
    load the shell link it answers in the panel's frame."""
    answer = await dock_answer(http, key)
    assert answer["state"] == "ready", answer
    shell = urlsplit(answer["shell"])
    async with httpx.AsyncClient(base_url=f"{shell.scheme}://{shell.netloc}") as studio:
        await redeem(studio, answer["shell"])
    return answer


@asynccontextmanager
async def editor_session(http: httpx.AsyncClient) -> AsyncGenerator[bool]:
    """Connect to marimo's editor session as the editor page does, over
    marimo's server-sent event transport, and yield whether marimo resumed
    an existing session for it. The session stays connected until the
    context exits."""
    async with http.stream(
        "GET", "/sse", params={"session_id": "s_live"}, timeout=None
    ) as stream:
        async for line in stream.aiter_lines():
            if not line.startswith("data: "):
                continue
            message = json.loads(line.removeprefix("data: ")).get("marimo", {})
            if message.get("op") == "kernel-ready":
                yield message["resumed"]
                return
    raise AssertionError("marimo closed the editor session before it was ready")


async def completed_run(
    host: UpstreamHost, notebook_id: protocol.NotebookId
) -> protocol.Run:
    """The notebook's first run that completes, from its stream."""
    async with host.events(notebook_id, kinds=("run",)) as frames:
        async for frame in frames:
            if frame.event == "run":
                run = frame.decode(protocol.RunMessage).run
                if isinstance(run.state, protocol.RunCompleted):
                    return run
    raise AssertionError("the notebook's stream ended")


def frame_ancestors(response: httpx.Response) -> str:
    policy = response.headers["content-security-policy"]
    return next(
        part.strip().removeprefix("frame-ancestors ")
        for part in policy.split(";")
        if part.strip().startswith("frame-ancestors ")
    )


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
async def test_marimos_editor_opens_studio_for_its_notebook(
    tmp_path: Path, free_tcp_port: int
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(SMALL, encoding="utf-8")
    prepare_view(notebook, "dashboard")
    state = tmp_path / "state"

    with anyio.fail_after(DEADLINE):
        async with await anyio.open_process(
            editor_command(notebook, free_tcp_port),
            env=environment(state),
            cwd=tmp_path,
            stdin=subprocess.DEVNULL,
        ) as process:
            try:
                origin, token = await editor_link(process)
                async with httpx.AsyncClient(
                    base_url=origin, follow_redirects=True
                ) as marimo:
                    editor = await editor_page(marimo, {"access_token": token})
                    key = re.search(r'data-key="([^"]+)"', editor.text)
                    assert key is not None, editor.text
                    answer = await dock_answer(marimo, key[1])
                    spent = await marimo.get(
                        "/_studio/dock",
                        headers={
                            "Marimo-Studio-Dock": key[1],
                            "Sec-Fetch-Site": "same-origin",
                        },
                    )
                shell = urlsplit(answer["shell"])
                studio_origin = f"{shell.scheme}://{shell.netloc}"
                page = {"Origin": studio_origin, "Sec-Fetch-Site": "same-origin"}
                async with httpx.AsyncClient(base_url=studio_origin) as studio:
                    launch_page = await redeem(studio, answer["shell"])
                    record = msgspec.json.decode(
                        (await studio.get("/api/workspace", headers=page)).content,
                        type=workspace.Workspace,
                    )
                    dashboard = (
                        await studio.get("/api/views/dashboard", headers=page)
                    ).json()
                    launched = await studio.post(
                        "/api/views/dashboard/launches",
                        headers={
                            **page,
                            "Idempotency-Key": "live-1",
                            "If-Match": dashboard["etag"],
                        },
                    )
                view_link = urlsplit(launched.json()["url"])
                view_origin = f"{view_link.scheme}://{view_link.netloc}"
                async with httpx.AsyncClient(base_url=view_origin) as viewer:
                    await redeem(viewer, launched.json()["url"])
                    view_page = await viewer.get(
                        "/dashboard/", headers={"Sec-Fetch-Site": "same-origin"}
                    )
                # No editor page connected, so a runtime would be Studio's.
                ((_, host_record),) = read_records(state / "marimo" / "hosts-v1")
                async with MarimoHost.from_record(host_record) as host:
                    notebook_id = await host.resolve(notebook)
                    assert notebook_id is not None
                    snapshot = await host.notebook(notebook_id)
            finally:
                process.send_signal(signal.SIGINT)
                await process.wait()

    assert editor.text.count("data-marimo-studio-dock=") == 1
    assert answer["state"] == "ready", answer
    assert spent.status_code == 404
    assert shell.hostname == "localhost"
    assert frame_ancestors(launch_page) == origin
    assert record.editor is None
    assert view_link.hostname == "localhost"
    assert view_page.status_code == 200
    assert frame_ancestors(view_page).split() == ["'self'", studio_origin, origin]
    assert snapshot.messages("runtime", protocol.RuntimeMessage) == ()
    assert snapshot.messages("run", protocol.RunMessage) == ()
    assert processes_of(state) == []
    assert records_in(state) == []


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
@pytest.mark.parametrize("panel_first", [False, True], ids=["editor", "panel"])
async def test_opening_the_panel_runs_the_cells_the_editor_has_not_run(
    tmp_path: Path, panel_first: bool, free_tcp_port: int
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(SMALL, encoding="utf-8")
    state = tmp_path / "state"

    with anyio.fail_after(DEADLINE):
        async with await anyio.open_process(
            editor_command(notebook, free_tcp_port),
            env=environment(state),
            cwd=tmp_path,
            stdin=subprocess.DEVNULL,
        ) as process:
            try:
                origin, token = await editor_link(process)
                async with (
                    httpx.AsyncClient(base_url=origin, follow_redirects=True) as marimo,
                    AsyncExitStack() as connected,
                ):
                    page = await editor_page(marimo, {"access_token": token})
                    key = re.search(r'data-key="([^"]+)"', page.text)
                    assert key is not None, page.text
                    if panel_first:
                        answer = await open_panel(marimo, key[1])
                        resumed = await connected.enter_async_context(
                            editor_session(marimo)
                        )
                    else:
                        resumed = await connected.enter_async_context(
                            editor_session(marimo)
                        )
                        answer = await open_panel(marimo, key[1])
                    ((_, host_record),) = read_records(state / "marimo" / "hosts-v1")
                    async with MarimoHost.from_record(host_record) as host:
                        notebook_id = await host.resolve(notebook)
                        assert notebook_id is not None
                        with anyio.fail_after(RUN_DEADLINE):
                            run = await completed_run(host, notebook_id)
                        snapshot = await host.notebook(notebook_id)
                        catalog = await host.catalog()
            finally:
                process.send_signal(signal.SIGINT)
                await process.wait()

    cells = {
        message.cell.id for message in snapshot.messages("cell", protocol.CellMessage)
    }
    runtimes = [
        message.runtime.id
        for message in catalog.messages("runtime", protocol.RuntimeMessage)
        if message.runtime.notebook_id == notebook_id
    ]
    runs = [message.run.id for message in snapshot.messages("run", protocol.RunMessage)]
    assert answer["state"] == "ready", answer
    assert resumed is False
    assert isinstance(run.origin, protocol.RunCellsOrigin)
    assert set(run.origin.cell_ids) == cells
    assert isinstance(run.state, protocol.RunCompleted)
    assert isinstance(run.state.outcome, protocol.SucceededOutcome)
    assert runtimes == [run.runtime_id]
    assert runs == [run.id]
    assert processes_of(state) == []
    assert records_in(state) == []


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
async def test_opening_the_panel_leaves_a_notebook_the_editor_ran_alone(
    tmp_path: Path,
    free_tcp_port: int,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(SMALL, encoding="utf-8")
    # marimo's editor runs the notebook when its session starts.
    (tmp_path / "pyproject.toml").write_text(
        "[tool.marimo.runtime]\nauto_instantiate = true\n", encoding="utf-8"
    )
    state = tmp_path / "state"

    with anyio.fail_after(DEADLINE):
        async with await anyio.open_process(
            editor_command(notebook, free_tcp_port),
            env=environment(state),
            cwd=tmp_path,
            stdin=subprocess.DEVNULL,
        ) as process:
            try:
                origin, token = await editor_link(process)
                async with httpx.AsyncClient(
                    base_url=origin, follow_redirects=True
                ) as marimo:
                    page = await editor_page(marimo, {"access_token": token})
                    key = re.search(r'data-key="([^"]+)"', page.text)
                    assert key is not None, page.text
                    async with (
                        editor_session(marimo),
                        MarimoHost.from_record(
                            read_records(state / "marimo" / "hosts-v1")[0][1]
                        ) as host,
                    ):
                        notebook_id = await host.resolve(notebook)
                        assert notebook_id is not None
                        ran = await completed_run(host, notebook_id)
                        answer = await open_panel(marimo, key[1])
                        snapshot = await host.notebook(notebook_id)
            finally:
                process.send_signal(signal.SIGINT)
                await process.wait()

    runs = [message.run.id for message in snapshot.messages("run", protocol.RunMessage)]
    assert answer["state"] == "ready", answer
    assert runs == [ran.id]
    assert processes_of(state) == []
    assert records_in(state) == []


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
async def test_marimo_run_serves_its_app_without_studio(
    tmp_path: Path, free_tcp_port: int
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(SMALL, encoding="utf-8")
    prepare_view(notebook, "dashboard")
    state = tmp_path / "state"
    command = [
        *MARIMO_WITH_STUDIO,
        "run",
        str(notebook),
        "--headless",
        "--port",
        str(free_tcp_port),
    ]

    with anyio.fail_after(DEADLINE):
        async with await anyio.open_process(
            command,
            env=environment(state),
            cwd=tmp_path,
            stdin=subprocess.DEVNULL,
        ) as process:
            try:
                origin = (await printed(process, _APP_URL))[1].decode()
                async with httpx.AsyncClient(base_url=origin) as marimo:
                    app = await editor_page(marimo)
                    script = await marimo.get("/_studio/dock.js")
            finally:
                process.send_signal(signal.SIGINT)
                await process.wait()

    assert app.status_code == 200
    assert "</body>" in app.text
    assert "data-marimo-studio-dock" not in app.text
    assert script.status_code == 404
    assert processes_of(state) == []


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
async def test_the_editor_of_a_host_studio_starts_carries_no_dock(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(SMALL, encoding="utf-8")
    state = tmp_path / "state"
    studio = str(Path(sysconfig.get_path("scripts")) / "marimo-studio")
    command = [
        studio,
        "open",
        str(notebook),
        "--marimo",
        shlex.join(MARIMO_WITH_STUDIO),
    ]

    with anyio.fail_after(DEADLINE):
        async with await anyio.open_process(
            [*command, "--json"], env=environment(state), stdin=subprocess.DEVNULL
        ) as process:
            try:
                assert process.stdout is not None
                output = b""
                async for chunk in process.stdout:
                    output += chunk
                    if output.rstrip().endswith(b"}"):
                        break
                served = json.loads(output)
                async with httpx.AsyncClient(follow_redirects=True) as http:
                    editor = await http.get(served["notebook"])
            finally:
                process.send_signal(signal.SIGINT)
                await process.wait()

    assert editor.status_code == 200
    assert "</body>" in editor.text
    assert "data-marimo-studio-dock" not in editor.text
    assert processes_of(state) == []
    assert records_in(state) == []
