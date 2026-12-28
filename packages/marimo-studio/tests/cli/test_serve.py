"""`marimo-studio serve` serves a notebook's views to readers, each on a
marimo process of their own, until interrupted."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import sysconfig
import tempfile
import threading
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

import anyio
import anyio.lowlevel
import httpx
import psutil
import pytest
from anyio.abc import Process
from click import unstyle
from click.testing import CliRunner
from marimo_export.host import CopyLimitError

from marimo_studio import _attach, _composition
from marimo_studio._cli.commands import serve as serve_command
from marimo_studio._cli.main import cli, main
from marimo_studio._protocol import protocol
from marimo_studio._providers.host.registry import provider_registry
from marimo_studio._upstream.discovery import read_records
from marimo_studio._upstream.port import Frame, FrameReader, Launch
from marimo_studio.errors import ConfigurationError
from marimo_studio.view_providers import BuildRequest, BuildResult

from ..live_support import MARIMO, environment, records_in

posix = pytest.mark.skipif(os.name != "posix", reason="hosts are verified on POSIX")
STUDIO = (str(Path(sysconfig.get_path("scripts")) / "marimo-studio"),)
DEADLINE = 180.0
PASSWORD = "correct horse battery staple"
IDLE = 3
NOTEBOOK = """# /// script
# requires-python = ">=3.10"
#
# [tool.marimo-studio]
# default = "controls"
# ///

import marimo

app = marimo.App()


@app.cell
def setup():
    import marimo as mo

    return (mo,)


@app.cell
def threshold(mo):
    threshold = mo.ui.slider(0, 100, value=10, label="Threshold")
    threshold
    return (threshold,)


@app.cell
def threshold_out(mo, threshold):
    mo.md(f"<p id='out'>Threshold {threshold.value}</p>")
    return


@app.cell
def note(mo, threshold):
    from pathlib import Path

    note = Path("data") / "note.txt"
    before = note.read_text().strip()
    if threshold.value != 10:
        note.write_text(f"{threshold.value}\\n")
    mo.md(f"<p id='note'>Note {before} then {note.read_text().strip()}</p>")
    return


if __name__ == "__main__":
    app.run()
"""
CONTROLS = """<!doctype html>
<html lang="en">
  <head><title>Controls</title></head>
  <body>
    <main id="app-shell">
      <marimo-cell name="threshold"></marimo-cell>
      <marimo-cell name="threshold_out"></marimo-cell>
      <marimo-cell name="note"></marimo-cell>
    </main>
  </body>
</html>
"""


def notebook_with_controls(root: Path) -> Path:
    notebook = root / "analysis" / "analysis.py"
    view = notebook.parent / "studio" / "analysis" / "controls"
    view.mkdir(parents=True)
    (notebook.parent / "data").mkdir()
    (notebook.parent / "data" / "note.txt").write_text("author\n", encoding="utf-8")
    notebook.write_text(NOTEBOOK, encoding="utf-8")
    (view / "view.toml").write_text(
        'schema = 2\nprovider = "marimo-studio/vanilla"\ncapabilities = ["controls"]\n',
        encoding="utf-8",
    )
    (view / "index.html").write_text(CONTROLS, encoding="utf-8")
    return notebook


class _Composed(Exception):
    """Raised in place of serving, once `serve` has read its options."""


@pytest.fixture
def composed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., dict[str, Any]]:
    """Run `serve` with options and return what it would compose."""
    notebook = notebook_with_controls(tmp_path)

    def run(*options: str, typed: str | None = None) -> dict[str, Any]:
        seen: dict[str, Any] = {}

        def compose(target: Path, launch: Launch, **settings: Any) -> None:
            seen.update(settings, target=target, launch=launch)
            raise _Composed

        monkeypatch.setattr(serve_command, "compose_readers", compose)
        result = CliRunner().invoke(
            cli, ["serve", str(notebook), *options], input=typed
        )
        if not isinstance(result.exception, _Composed):
            seen["refusal"] = result.output
        return seen

    return run


def test_serve_asks_readers_for_a_random_password(
    composed: Callable[..., dict[str, Any]],
) -> None:
    first, second = (composed()["password"] for _ in range(2))

    assert len(first) >= 16
    assert first != second


def test_serve_takes_the_password_marimo_run_takes(
    composed: Callable[..., dict[str, Any]], tmp_path: Path
) -> None:
    file = tmp_path / "password"
    file.write_text("from a file\n", encoding="utf-8")

    assert composed("--token-password", "typed")["password"] == "typed"
    assert composed("--token-password-file", str(file))["password"] == "from a file"
    piped = composed("--token-password-file", "-", typed="piped\n")
    assert piped["password"] == "piped"
    assert composed("--no-token")["password"] is None


@pytest.mark.parametrize(
    ("options", "refusal"),
    [
        (("--token-password", ""), "The password is empty."),
        (("--no-token", "--token-password", "a"), "--no-token takes no password."),
        (
            ("--token-password", "a", "--token-password-file", "-"),
            "Pass --token-password or --token-password-file, not both.",
        ),
        (("--token-password-file", "no-such-file"), "Could not read no-such-file"),
        (("--session-ttl", "0"), "--session-ttl"),
        (("--proxy", "not a url"), "'--proxy': http://not a url is not an http"),
        (("--proxy", "ftp://a.example"), "is not an http or https origin"),
        (("--proxy", "https://a.example/views"), "with --base-url"),
    ],
)
def test_serve_refuses_options_it_cannot_keep(
    composed: Callable[..., dict[str, Any]], options: tuple[str, ...], refusal: str
) -> None:
    assert refusal in composed(*options)["refusal"]


def test_serve_reads_its_address_as_marimo_does(
    composed: Callable[..., dict[str, Any]],
) -> None:
    served = composed("-p", "8080", "--host", "0.0.0.0", "--proxy", "example.com:8443")

    assert (served["host"], served["port"]) == ("0.0.0.0", 8080)
    assert served["origin"] == "http://example.com:8443"
    assert served["idle"] == 120
    secure = composed("--proxy", "https://example.com")
    assert secure["origin"] == "https://example.com"


def test_serve_starts_marimo_with_its_options_and_the_notebook_with_the_rest(
    composed: Callable[..., dict[str, Any]],
) -> None:
    served = composed("--sandbox", "--marimo", "uv run marimo", "--", "--region", "eu")

    assert served["launch"] == Launch(
        ("uv", "run", "marimo"), ("--sandbox",), ("--region", "eu")
    )


@pytest.mark.parametrize(
    ("options", "shown", "printed"),
    [
        ((), True, True),
        (("--headless",), False, True),
        (("--token-password", "own"), True, False),
        (("--no-token",), True, False),
    ],
    ids=["default", "headless", "own-password", "open-to-all"],
)
def test_serve_opens_the_browser_and_prints_a_password_it_made(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    options: tuple[str, ...],
    shown: bool,
    printed: bool,
) -> None:
    url = "http://127.0.0.1:4321/"
    opened: list[str] = []

    @asynccontextmanager
    async def compose_readers(
        *_args: object, **settings: Any
    ) -> AsyncGenerator[object]:
        passwords.append(settings["password"])
        yield SimpleNamespace(
            listener=SimpleNamespace(
                app=object(),
                sock=SimpleNamespace(
                    getsockname=lambda: ("127.0.0.1", 4321),
                    family=SimpleNamespace(name="AF_INET"),
                ),
            ),
            gateway=SimpleNamespace(aclose=anyio.lowlevel.checkpoint),
            url=url,
            views=(),
        )

    class Server:
        def __init__(self, _app: object) -> None:
            self.listening = anyio.Event()
            self.should_exit = False

        async def serve(self, _sockets: object) -> None:
            self.listening.set()

    @asynccontextmanager
    async def until_signal() -> AsyncGenerator[object]:
        yield SimpleNamespace(wait=anyio.lowlevel.checkpoint)

    passwords: list[str | None] = []
    monkeypatch.setattr(serve_command, "compose_readers", compose_readers)
    monkeypatch.setattr(serve_command, "Server", Server)
    monkeypatch.setattr(serve_command, "until_signal", until_signal)
    monkeypatch.setattr(serve_command, "show", opened.append)

    result = CliRunner().invoke(
        cli, ["serve", str(notebook_with_controls(tmp_path)), *options]
    )

    assert result.exit_code == 0, result.output
    assert opened == ([url] if shown else [])
    output = unstyle(result.stdout)
    assert "        Serving analysis.py\n" in output
    assert f"URL: {url}\n" in output
    assert ("Password: " in output) is printed
    if printed:
        assert f"Password: {passwords[0]}\n" in output


def test_serve_on_every_interface_needs_an_address(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        cli,
        ["serve", str(notebook_with_controls(tmp_path)), "--host", "0.0.0.0"],
    )

    assert isinstance(result.exception, ConfigurationError)
    assert "--proxy" in str(result.exception)


def test_serve_refuses_a_notebook_whose_views_run_in_the_browser(
    tmp_path: Path,
) -> None:
    notebook = notebook_with_controls(tmp_path)
    notebook.write_text(
        NOTEBOOK.replace(
            '# default = "controls"\n',
            '# default = "controls"\n# runtime = "browser"\n',
        ),
        encoding="utf-8",
    )

    completed = subprocess.run(
        [*STUDIO, "serve", str(notebook), "--no-token", "--json"],
        capture_output=True,
        text=True,
        check=False,
        timeout=DEADLINE,
    )

    diagnostic = json.loads(completed.stderr)
    assert completed.returncode == 3
    assert diagnostic["code"] == "configuration-error"
    assert 'sets runtime = "browser"' in diagnostic["message"]
    assert "marimo-studio export" in diagnostic["message"]


def test_serve_refuses_a_marimo_command_missing_from_path(tmp_path: Path) -> None:
    completed = subprocess.run(
        [
            *STUDIO,
            "serve",
            str(notebook_with_controls(tmp_path)),
            "--no-token",
            "--marimo",
            "no-such-marimo",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=DEADLINE,
    )

    diagnostic = json.loads(completed.stderr)
    assert completed.returncode == 3
    assert diagnostic["code"] == "configuration-error"
    assert "'no-such-marimo' is not on PATH" in diagnostic["message"]


def test_serve_checks_the_default_copy_budget_before_listening(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    notebook = notebook_with_controls(tmp_path)
    size = 1_400_000_000

    def measure(path: Path, *, exclude: tuple[str, ...], limit: int) -> int:
        assert path == notebook.resolve()
        raise CopyLimitError(path.parent, size=size, limit=limit)

    def listen(*_args: object, **_kwargs: object) -> None:
        pytest.fail("serve listened before checking the copy budget")

    monkeypatch.setattr(_attach, "measure_copy", measure)
    monkeypatch.setattr(socket, "create_server", listen)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            *STUDIO,
            "serve",
            str(notebook),
            "--no-token",
            "--marimo",
            sys.executable,
            "--json",
        ],
    )
    with pytest.raises(SystemExit) as exited:
        main()

    captured = capsys.readouterr()
    assert captured.out == ""
    assert exited.value.code == 3
    diagnostic = json.loads(captured.err)
    assert diagnostic["code"] == "configuration-error"
    assert diagnostic["details"]["limit"] == 1_000_000_000
    assert diagnostic["details"]["size"] == size


@pytest.mark.anyio
@pytest.mark.parametrize("pause_at", ["listen", "state", "cleanup"])
async def test_cancelled_serve_releases_reader_resources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pause_at: str
) -> None:
    notebook = notebook_with_controls(tmp_path)
    loop = asyncio.get_running_loop()
    event_loop_thread = threading.get_ident()
    started = asyncio.Event()
    release = threading.Event()
    listeners: list[socket.socket] = []
    states: list[Path] = []
    create_server = socket.create_server
    mkdtemp = tempfile.mkdtemp
    # Forwarded arguments would select rmtree's deprecated `onerror` overload.
    rmtree = cast("Callable[..., None]", shutil.rmtree)

    def pause(stage: str) -> None:
        if stage == pause_at:
            assert threading.get_ident() != event_loop_thread
            loop.call_soon_threadsafe(started.set)
            assert release.wait(timeout=30)

    def listen(*args: Any, **kwargs: Any) -> socket.socket:
        listener = create_server(*args, **kwargs)
        listeners.append(listener)
        pause("listen")
        return listener

    def make_state(*args: Any, **kwargs: Any) -> str:
        path = mkdtemp(*args, **kwargs)
        if kwargs.get("prefix") == "marimo-studio-state-":
            states.append(Path(path))
            pause("state")
        return path

    def remove_state(path: Any, *args: Any, **kwargs: Any) -> None:
        if states and path == str(states[0]):
            pause("cleanup")
        rmtree(path, *args, **kwargs)

    monkeypatch.setattr(socket, "create_server", listen)
    monkeypatch.setattr(tempfile, "mkdtemp", make_state)
    monkeypatch.setattr(shutil, "rmtree", remove_state)

    async def serve() -> None:
        async with _composition.compose_readers(
            notebook,
            Launch((sys.executable,)),
            host="127.0.0.1",
            port=0,
            origin=None,
            base="",
            password=None,
            limit=1,
            idle=10,
            copy_limit=1_000_000,
        ):
            assert pause_at == "cleanup"

    serving = asyncio.create_task(serve())
    try:
        with anyio.fail_after(30):
            await started.wait()
        serving.cancel()
        await anyio.wait_all_tasks_blocked()
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await serving

    assert len(listeners) == 1
    assert listeners[0].fileno() == -1
    if pause_at != "listen":
        assert len(states) == 1
        assert not states[0].exists()


@pytest.mark.anyio
async def test_serve_starts_while_the_project_changes_during_its_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notebook = notebook_with_controls(tmp_path)
    index = notebook.parent / "studio" / "analysis" / "controls" / "index.html"
    provider = provider_registry().get("marimo-studio/vanilla")
    build = provider.build

    def edit_while_building(request: BuildRequest) -> BuildResult:
        report = build(request)
        index.write_text(
            index.read_text(encoding="utf-8").replace(
                "</main>", "<p>edited</p></main>"
            ),
            encoding="utf-8",
        )
        return report

    monkeypatch.setattr(provider, "build", edit_while_building)

    async with _composition.compose_readers(
        notebook,
        Launch((sys.executable,)),
        host="127.0.0.1",
        port=0,
        origin=None,
        base="",
        password=None,
        limit=1,
        idle=10,
        copy_limit=1_000_000,
    ) as assembly:
        assert [link.view for link in assembly.views] == ["controls"]
    assert "edited" in index.read_text(encoding="utf-8")


@pytest.mark.anyio
async def test_serve_starts_while_the_notebook_folder_changes_as_it_is_measured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notebook = notebook_with_controls(tmp_path)
    measure = _attach.measure_copy
    measured: list[Path] = []

    def changing_once(path: Path, **kwargs: Any) -> Any:
        measured.append(path)
        if len(measured) == 1:
            raise OSError(f"Notebook folder changed while copying: {path.parent}")
        return measure(path, **kwargs)

    monkeypatch.setattr(_attach, "measure_copy", changing_once)

    async with _composition.compose_readers(
        notebook,
        Launch((sys.executable,)),
        host="127.0.0.1",
        port=0,
        origin=None,
        base="",
        password=None,
        limit=1,
        idle=10,
        copy_limit=1_000_000,
    ) as assembly:
        assert [link.view for link in assembly.views] == ["controls"]
    assert measured == [notebook, notebook]


async def result_of(process: Process) -> dict[str, Any]:
    assert process.stdout is not None
    output = b""
    async for chunk in process.stdout:
        output += chunk
        try:
            return json.loads(output)
        except json.JSONDecodeError:
            continue
    raise AssertionError(f"serve exited before it served: {output!r}")


class Reader:
    """One reader's browser: a cookie jar of its own."""

    def __init__(self, http: httpx.AsyncClient, origin: str) -> None:
        self.http = http
        self.page = {"Origin": origin, "Sec-Fetch-Site": "same-origin"}

    async def sign_in(self) -> None:
        response = await self.http.post(
            "/_studio/login", json={"password": PASSWORD}, headers=self.page
        )
        assert response.status_code == 204, response.text

    async def open(self, view: str) -> httpx.Response:
        return await self.http.get(f"/{view}/", headers={"Sec-Fetch-Site": "none"})

    async def notebook(self) -> protocol.NotebookId:
        async with self.http.stream(
            "GET", "/controls/api/marimo/v1/events", headers=self.page
        ) as response:
            for frame in await until_ready(response):
                if frame.event == "notebook":
                    return frame.decode(protocol.NotebookMessage).notebook.id
        raise AssertionError("The catalog names no notebook")

    async def set_threshold(self, element: str, value: int) -> None:
        notebook = await self.notebook()
        response = await self.http.post(
            f"/controls/api/marimo/v1/notebooks/{notebook}/runtime/studio/widgets/send",
            json={"kind": "set_values", "values": {element: value}},
            headers={**self.page, "Idempotency-Key": uuid4().hex},
        )
        assert response.status_code == 202, response.text


@asynccontextmanager
async def reader(origin: str) -> AsyncGenerator[Reader]:
    async with httpx.AsyncClient(base_url=origin, timeout=DEADLINE) as http:
        yield Reader(http, origin)


async def until_ready(response: httpx.Response) -> list[Frame]:
    frames = FrameReader()
    seen: list[Frame] = []
    async for chunk in response.aiter_raw():
        for frame in frames.feed(chunk):
            seen.append(frame)
            if frame.event == "ready":
                return seen
    raise AssertionError("The stream ended before `ready`")


@asynccontextmanager
async def following(person: Reader) -> AsyncGenerator[AsyncIterator[Frame]]:
    """The reader's notebook stream, from its snapshot on."""
    notebook = await person.notebook()
    async with person.http.stream(
        "GET",
        f"/controls/api/marimo/v1/notebooks/{notebook}/events",
        headers=person.page,
    ) as response:
        assert response.status_code == 200

        async def frames() -> AsyncIterator[Frame]:
            reader = FrameReader()
            async for chunk in response.aiter_raw():
                for frame in reader.feed(chunk):
                    yield frame

        yield frames()


async def until_output(frames: AsyncIterator[Frame], pattern: str) -> re.Match[str]:
    async for frame in frames:
        if frame.event == "output":
            found = re.search(pattern, frame.data.decode())
            if found is not None:
                return found
    raise AssertionError(f"The stream ended before an output matched {pattern}")


async def until_gone(serve: psutil.Process, scratch: Path, notebook: Path) -> None:
    """Wait until the serve process runs no reader process and holds no
    reader copy. The reaper runs on the event loop's clock, so the test
    polls the operating system's view of it."""
    while serve.children(recursive=True) or any(scratch.glob(f"*/*/{notebook.name}")):
        await anyio.sleep(0.2)


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
async def test_readers_hold_their_own_controls_and_leave_nothing_behind(
    tmp_path: Path,
) -> None:
    notebook = notebook_with_controls(tmp_path)
    source = notebook.read_bytes()
    view_root = Path("studio/analysis")
    generated = (
        view_root / "controls" / ".artifacts",
        view_root / ".locks",
        view_root / ".owners",
    )
    for relative in generated:
        (notebook.parent / relative).mkdir()
    state = tmp_path / "state"
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    password = tmp_path / "password"
    password.write_text(f"{PASSWORD}\n", encoding="utf-8")
    arguments = [
        *STUDIO,
        "serve",
        str(notebook),
        "--token-password-file",
        str(password),
        "--max-readers",
        "2",
        "--session-ttl",
        str(IDLE),
        "--marimo",
        shlex.join(MARIMO),
        "--json",
    ]

    with anyio.fail_after(DEADLINE):
        async with await anyio.open_process(
            arguments, env={**environment(state), "TMPDIR": str(scratch)}
        ) as process:
            serve = psutil.Process(process.pid)
            try:
                served = await result_of(process)
                origin = served["url"].rstrip("/")
                async with reader(origin) as ada, reader(origin) as grace:
                    await ada.sign_in()
                    await grace.sign_in()
                    assert (await ada.open("controls")).status_code == 200
                    assert (await grace.open("controls")).status_code == 200
                    async with (
                        following(ada) as ada_frames,
                        following(grace) as grace_frames,
                    ):
                        element = (
                            await until_output(
                                ada_frames, r"object-id='([^']+)'[^>]*><marimo-slider"
                            )
                        )[1]
                        await until_output(ada_frames, "Threshold 10")
                        await until_output(grace_frames, "Threshold 10")
                        await ada.set_threshold(element, 55)
                        await grace.set_threshold(element, 77)
                        await until_output(ada_frames, "Threshold 55")
                        await until_output(grace_frames, "Threshold 77")

                        async with reader(origin) as linus:
                            await linus.sign_in()
                            full = await linus.open("controls")
                    copies = sorted(
                        path.parent for path in scratch.glob(f"*/*/{notebook.name}")
                    )
                    for copy in copies:
                        assert (copy / view_root / "controls" / "view.toml").is_file()
                        assert not any(
                            (copy / relative).exists() for relative in generated
                        )
                        assert not (copy / "__marimo__" / "cache").is_symlink()
                    await until_gone(serve, scratch, notebook)
                health = httpx.get(served["health"])
            finally:
                process.send_signal(signal.SIGINT)
                code = await process.wait()

    assert full.status_code == 503
    assert 'data-marimo-studio-state="full"' in full.text
    assert len(copies) == 2
    assert all(not copy.exists() for copy in copies)
    assert health.json() == {"status": "healthy"}
    assert code == 0
    assert list(scratch.iterdir()) == []
    assert records_in(state) == []
    assert notebook.read_bytes() == source
    assert not (notebook.parent / "__marimo__" / "session").exists()


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
async def test_a_file_one_reader_writes_stays_in_their_copy(tmp_path: Path) -> None:
    notebook = notebook_with_controls(tmp_path)
    state = tmp_path / "state"
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    arguments = [
        *STUDIO,
        "serve",
        str(notebook),
        "--no-token",
        "--marimo",
        shlex.join(MARIMO),
        "--json",
    ]

    with anyio.fail_after(DEADLINE):
        async with await anyio.open_process(
            arguments, env={**environment(state), "TMPDIR": str(scratch)}
        ) as process:
            try:
                served = await result_of(process)
                origin = served["url"].rstrip("/")
                async with reader(origin) as ada, reader(origin) as grace:
                    assert (await ada.open("controls")).status_code == 200
                    assert (await grace.open("controls")).status_code == 200
                    async with (
                        following(ada) as ada_frames,
                        following(grace) as grace_frames,
                    ):
                        element = (
                            await until_output(
                                ada_frames, r"object-id='([^']+)'[^>]*><marimo-slider"
                            )
                        )[1]
                        await until_output(ada_frames, "Note author then author")
                        await until_output(grace_frames, "Note author then author")
                        await ada.set_threshold(element, 55)
                        ada_note = await until_output(ada_frames, r"Note (\w+) then 55")
                        await grace.set_threshold(element, 77)
                        grace_note = await until_output(
                            grace_frames, r"Note (\w+) then 77"
                        )
            finally:
                process.send_signal(signal.SIGINT)
                await process.wait()

    assert ada_note[1] == "author"
    assert grace_note[1] == "author"
    assert (notebook.parent / "data" / "note.txt").read_text() == "author\n"


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
async def test_interrupt_stops_every_reader_process(tmp_path: Path) -> None:
    notebook = notebook_with_controls(tmp_path)
    state = tmp_path / "state"
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    arguments = [
        *STUDIO,
        "serve",
        str(notebook),
        "--no-token",
        "--marimo",
        shlex.join(MARIMO),
        "--json",
    ]

    with anyio.fail_after(DEADLINE):
        async with await anyio.open_process(
            arguments, env={**environment(state), "TMPDIR": str(scratch)}
        ) as process:
            serve = psutil.Process(process.pid)
            try:
                served = await result_of(process)
                origin = served["url"].rstrip("/")
                async with reader(origin) as ada:
                    assert (await ada.open("controls")).status_code == 200
                    async with following(ada) as frames:
                        await until_output(frames, "Threshold 10")
                        running = serve.children(recursive=True)
                        process.send_signal(signal.SIGINT)
                        code = await process.wait()
            finally:
                if process.returncode is None:
                    process.send_signal(signal.SIGINT)
                    await process.wait()

    assert running
    assert code == 0
    assert not any(child.is_running() for child in running)
    assert list(scratch.iterdir()) == []
    assert records_in(state) == []


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
@pytest.mark.parametrize("wait_for_cleanup", [False, True], ids=["on-claim", "idle"])
async def test_a_reader_gets_a_new_host_after_its_process_exits(
    tmp_path: Path, wait_for_cleanup: bool
) -> None:
    notebook = notebook_with_controls(tmp_path)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    arguments = [
        *STUDIO,
        "serve",
        str(notebook),
        "--no-token",
        "--marimo",
        shlex.join(MARIMO),
        "--json",
    ]

    with anyio.fail_after(DEADLINE):
        async with await anyio.open_process(
            arguments, env={**environment(tmp_path / "state"), "TMPDIR": str(scratch)}
        ) as process:
            try:
                served = await result_of(process)
                async with reader(served["url"].rstrip("/")) as ada:
                    assert (await ada.open("controls")).status_code == 200
                    await ada.notebook()
                    (state,) = scratch.glob("marimo-studio-state-*")
                    records = state / "marimo" / "hosts-v1"
                    ((record_file, record),) = await anyio.to_thread.run_sync(
                        read_records, records
                    )
                    child = psutil.Process(record.pid)
                    child.kill()
                    with anyio.fail_after(10), suppress(psutil.NoSuchProcess):
                        while (
                            child.is_running()
                            and child.status() != psutil.STATUS_ZOMBIE
                        ):
                            await anyio.sleep(0.01)
                    if wait_for_cleanup:
                        with anyio.fail_after(10):
                            while record_file.exists():
                                await anyio.sleep(0.01)
                    await ada.notebook()
                    ((_, replacement),) = await anyio.to_thread.run_sync(
                        read_records, records
                    )
                    assert replacement.pid != record.pid
            finally:
                process.send_signal(signal.SIGINT)
                await process.wait()

    assert list(scratch.iterdir()) == []
