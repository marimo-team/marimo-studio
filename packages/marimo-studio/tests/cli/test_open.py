"""`marimo-studio open` serves the Studio API for a notebook until interrupted."""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import sysconfig
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import parse_qs, urlsplit

import anyio
import httpx
import msgspec
import pytest
from anyio.abc import Process
from click.testing import CliRunner
from marimo_export.host import HostError

from marimo_studio._attach import attach_running
from marimo_studio._cli.main import cli, main
from marimo_studio._gateway.startup import OpenRun, Ran
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._protocol import protocol, workspace
from marimo_studio._upstream import connection
from marimo_studio._upstream.discovery import (
    Locator,
    read_records,
)
from marimo_studio._upstream.marimo import MarimoHost
from marimo_studio._upstream.port import (
    Frame,
    FrameReader,
    Launch,
)
from marimo_studio._workspace.project_manifest import encode_view_manifest

from ..live_support import (
    MARIMO,
    REPOSITORY,
    SMALL,
    VERSION,
    environment,
    processes_of,
    records_in,
)

posix = pytest.mark.skipif(os.name != "posix", reason="hosts are verified on POSIX")
STUDIO = (str(Path(sysconfig.get_path("scripts")) / "marimo-studio"),)
DEADLINE = 120.0


@pytest.mark.parametrize(
    ("options", "directory", "filename", "reopen"),
    [
        ([], "studio-demo", "analysis.py", "studio-demo/analysis.py"),
        (["--multi-notebook"], "studio-coin-lab", "lab.py", "studio-coin-lab"),
    ],
)
def test_demo_preserves_an_existing_project(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    options: list[str],
    directory: str,
    filename: str,
    reopen: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / directory
    folder.mkdir()
    notebook = folder / filename
    notebook.write_text("revenue = 130", encoding="utf-8")

    result = CliRunner().invoke(cli, ["demo", *options])

    assert result.exit_code != 0
    assert f"{directory} already exists" in result.output
    assert f"marimo-studio open {reopen}" in result.output
    assert notebook.read_text(encoding="utf-8") == "revenue = 130"
    assert list(folder.iterdir()) == [notebook]


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
async def test_demo_opens_an_editable_dashboard(tmp_path: Path) -> None:
    constraints = tmp_path / "constraints.txt"
    constraints.write_text(f"marimo=={VERSION}\n", encoding="utf-8")
    env = {**environment(tmp_path / "state"), "UV_CONSTRAINT": str(constraints)}
    with anyio.fail_after(DEADLINE):
        async with await anyio.open_process(
            [*STUDIO, "demo", "--json"], cwd=tmp_path, env=env
        ) as process:
            try:
                served = await result_of(process)
                (dashboard,) = served["views"]
                assert dashboard["view"] == "dashboard"
                assert served["controls"]
                async with httpx.AsyncClient(
                    timeout=DEADLINE, base_url=served["origins"]["studio"]
                ) as shell:
                    await redeem(shell, served["studio"])
                async with httpx.AsyncClient(
                    timeout=DEADLINE, base_url=dashboard["origin"]
                ) as view:
                    await redeem(view, dashboard["url"])
            finally:
                if process.returncode is None:
                    process.send_signal(signal.SIGINT)
                await process.wait()
    folder = tmp_path / "studio-demo"
    assert (folder / "analysis.py").is_file()
    assert (folder / "studio/analysis/dashboard/index.html").is_file()


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
async def test_multi_notebook_demo_runs_both_hosts_until_interrupted(
    tmp_path: Path,
) -> None:
    state = tmp_path / "state"
    folder = tmp_path.resolve() / "studio-coin-lab"
    constraints = tmp_path / "constraints.txt"
    constraints.write_text(f"marimo=={VERSION}\n", encoding="utf-8")
    env = {**environment(state), "UV_CONSTRAINT": str(constraints)}
    with anyio.fail_after(DEADLINE):
        async with await anyio.open_process(
            [*STUDIO, "demo", "--multi-notebook", "--json"], cwd=tmp_path, env=env
        ) as process:
            try:
                served = await result_of(process)
                pages = {page["view"]: page for page in served["views"]}
                assert set(pages) == {"compare", "lesson"}
                running = (await Locator(environment=env).listing()).targets
                assert {item.path for item in running} == {
                    folder / "theory.py",
                    folder / "lab.py",
                }
                assert len({item.host_id for item in running}) == 2
                result = await anyio.run_process(
                    [
                        *STUDIO,
                        *(
                            "results",
                            str(folder),
                            "--json",
                        ),
                    ],
                    env=env,
                )
                found = json.loads(result.stdout)["notebooks"]
                assert {item["name"]: item["status"] for item in found} == {
                    "lab": "connected",
                    "theory": "connected",
                }
                assert {
                    result["reference"] for item in found for result in item["results"]
                } >= {"lab:expected_heads", "theory:expected_heads"}
                assert b"access_token" not in result.stdout
                async with httpx.AsyncClient(
                    timeout=DEADLINE, base_url=pages["compare"]["origin"]
                ) as view:
                    await redeem(view, pages["compare"]["url"])
            finally:
                if process.returncode is None:
                    process.send_signal(signal.SIGINT)
                await process.wait()
    assert process.returncode == 0
    assert processes_of(state) == []
    assert records_in(state) == []
    assert (folder / "studio.toml").is_file()
    assert (folder / "views/compare/index.html").is_file()


def test_the_notebook_gets_its_arguments_after_everything_marimo_reads() -> None:
    launch = Launch(("uv", "run", "marimo"), ("--sandbox",), ("--region", "north"))

    argv = connection._Launcher(launch).command(Path("a.py"), port=1, secret="s").argv

    edit = argv.index("edit")
    assert argv[:edit] == ("uv", "run", "marimo")
    assert {"a.py", "--sandbox", "--headless"} <= set(argv[edit : argv.index("--")])
    assert argv[argv.index("--") :] == ("--", "--region", "north")


def notebook_in(root: Path) -> Path:
    notebook = root / "notebooks" / "small.py"
    notebook.parent.mkdir()
    notebook.write_text(SMALL, encoding="utf-8")
    return notebook


async def warning_of(process: Process, code: str) -> dict[str, Any]:
    """The warning with `code` among those the command writes as it starts."""
    assert process.stderr is not None
    lines = b""
    async for chunk in process.stderr:
        lines += chunk
        for line in lines.splitlines(keepends=True):
            if line.endswith(b"\n") and json.loads(line)["code"] == code:
                return json.loads(line)
    raise AssertionError(f"The command wrote no {code}: {lines!r}")


async def result_of(process: Process) -> dict[str, Any]:
    """The JSON object `open --json` prints once it serves."""
    assert process.stdout is not None
    output = b""
    async for chunk in process.stdout:
        output += chunk
        try:
            return json.loads(output)
        except json.JSONDecodeError:
            continue
    raise AssertionError(f"open exited before it served: {output!r}")


async def redeem(http: httpx.AsyncClient, link: str) -> httpx.Response:
    """Redeem a launch link as its launch page does: post the key in its
    fragment to its own path and query, from its own origin."""
    parts = urlsplit(link)
    target = f"{parts.path}?{parts.query}" if parts.query else parts.path
    page = {
        "Origin": f"{parts.scheme}://{parts.netloc}",
        "Sec-Fetch-Site": "same-origin",
    }
    key = parse_qs(parts.fragment)["key"][0]
    response = await http.post(target, json={"key": key}, headers=page)
    assert response.status_code == 204, response.text
    return response


@posix
@pytest.mark.native_process
def test_a_marimo_command_without_a_host_record_is_a_typed_error(
    tmp_path: Path,
) -> None:
    command = shlex.join([sys.executable, "-c", "pass"])

    completed = subprocess.run(
        [*STUDIO, "open", str(notebook_in(tmp_path)), "--marimo", command, "--json"],
        capture_output=True,
        text=True,
        env=environment(tmp_path / "state"),
        check=False,
        timeout=DEADLINE,
    )

    (diagnostic,) = [json.loads(line) for line in completed.stderr.splitlines()]
    assert completed.returncode == 3
    assert diagnostic["code"] == "no-host-record"
    assert diagnostic["details"]["command"] == command
    assert "host protocol" in diagnostic["details"]["hint"]
    assert "marimo 0.26" in diagnostic["details"]["hint"]


# A marimo stand-in that never publishes a host record, so `open` stays in
# startup. On SIGTERM it holds teardown open until the test releases it.
STARTING_MARIMO = """\
import os, pathlib, signal, sys, time

folder = pathlib.Path(sys.argv[1])


def stop(_number, _frame):
    (folder / "stopping").touch()
    while not (folder / "release").exists():
        time.sleep(0.01)
    sys.exit(0)


signal.signal(signal.SIGTERM, stop)
(folder / "started").write_text(str(os.getpid()))
while True:
    signal.pause()
"""


async def appears(path: Path, process: Process) -> None:
    while not path.exists():
        if process.returncode is not None:
            raise AssertionError(f"open exited ({process.returncode}) before {path}")
        await anyio.sleep(0.01)


@posix
@pytest.mark.anyio
@pytest.mark.native_process
@pytest.mark.parametrize("stop", [signal.SIGINT, signal.SIGTERM], ids=["int", "term"])
async def test_a_signal_during_startup_stops_the_marimo_open_started(
    tmp_path: Path, stop: signal.Signals
) -> None:
    state = tmp_path / "state"
    folder = tmp_path / "marimo"
    folder.mkdir()
    marimo = tmp_path / "marimo.py"
    marimo.write_text(STARTING_MARIMO, encoding="utf-8")
    command = shlex.join([sys.executable, str(marimo), str(folder)])
    arguments = [*STUDIO, "open", str(notebook_in(tmp_path)), "--marimo", command]

    try:
        with anyio.fail_after(DEADLINE):
            async with await anyio.open_process(
                arguments, env=environment(state)
            ) as process:
                await appears(folder / "started", process)
                process.send_signal(stop)
                await appears(folder / "stopping", process)
                # A second signal reaches `open` while it stops marimo.
                process.send_signal(stop)
                (folder / "release").touch()
                code = await process.wait()
    finally:
        started = folder / "started"
        if started.exists() and started.read_text():
            with contextlib.suppress(ProcessLookupError):
                os.kill(int(started.read_text()), signal.SIGKILL)

    assert code == 130
    assert processes_of(state) == []


def test_a_marimo_command_missing_from_path_is_a_configuration_error(
    tmp_path: Path,
) -> None:
    completed = subprocess.run(
        [
            *STUDIO,
            "open",
            str(notebook_in(tmp_path)),
            "--marimo",
            "no-such-marimo",
            "--json",
        ],
        capture_output=True,
        text=True,
        env=environment(tmp_path / "state"),
        check=False,
        timeout=DEADLINE,
    )

    (diagnostic,) = [json.loads(line) for line in completed.stderr.splitlines()]
    assert completed.returncode == 3
    assert diagnostic["code"] == "configuration-error"
    assert "'no-such-marimo' is not on PATH" in diagnostic["message"]


@pytest.mark.parametrize(
    ("host_error", "diagnostic_code", "has_version_hint"),
    [
        (
            HostError("no-host-record", "The child reached the discovery deadline."),
            "no-host-record",
            True,
        ),
        (
            HostError(
                "unsupported-protocol",
                "The host did not serve a v1 catalog.",
                status=404,
            ),
            "host-startup-error",
            True,
        ),
        (
            HostError("unauthorized", "The host returned HTTP 401.", status=401),
            "host-startup-error",
            False,
        ),
        (
            HostError("timeout", "The notebook catalog did not become ready."),
            "host-startup-error",
            False,
        ),
    ],
)
def test_open_reports_the_managed_host_startup_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    host_error: HostError,
    diagnostic_code: str,
    has_version_hint: bool,
) -> None:
    context = MagicMock()
    context.__aenter__ = AsyncMock(side_effect=host_error)
    monkeypatch.setattr(connection, "open_host", lambda *_args, **_kwargs: context)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(
        sys, "argv", [*STUDIO, "open", str(notebook_in(tmp_path)), "--json"]
    )
    with pytest.raises(SystemExit) as exited:
        main()

    captured = capsys.readouterr()
    assert exited.value.code == 3
    assert captured.out == ""
    diagnostic = json.loads(captured.err)
    assert diagnostic["code"] == diagnostic_code
    assert str(host_error) in diagnostic["message"]
    details = diagnostic["details"]
    assert details["command"] == "marimo"
    assert details["cause"] == str(host_error)
    if diagnostic_code == "host-startup-error":
        assert details["host_code"] == host_error.code
        assert details.get("host_status") == host_error.status
    if has_version_hint:
        assert "marimo 0.26" in details["hint"]
    else:
        assert "hint" not in details


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
async def test_open_serves_a_notebook_and_releases_everything_on_interrupt(
    tmp_path: Path,
) -> None:
    notebook = notebook_in(tmp_path)
    state = tmp_path / "state"
    arguments = [*STUDIO, "open", str(notebook), "--marimo", shlex.join(MARIMO)]

    with anyio.fail_after(DEADLINE):
        async with await anyio.open_process(
            [*arguments, "--json"], env=environment(state)
        ) as process:
            try:
                served = await result_of(process)
                record = Path(served["record"])
                ((_, studio),) = read_records(record.parent)
                # `marimo pair` lists the notebook once, as marimo's.
                ((_, marimo),) = read_records(state / "marimo" / "hosts-v1")
                async with MarimoHost.from_record(studio) as host:
                    catalog = await host.catalog()
                    served_id = await host.resolve(notebook)
            finally:
                process.send_signal(signal.SIGINT)
                code = await process.wait()

    assert record.parent == state / "marimo-studio" / "hosts-v1"
    assert (studio.name, studio.url) == ("Marimo Studio", served["api"])
    assert marimo.url != studio.url
    assert catalog.frames[0].event == "host"
    assert served_id is not None
    assert served["controls"] is True
    assert code == 0
    assert processes_of(state) == []
    assert records_in(state) == []


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
async def test_open_reports_and_exits_when_the_marimo_it_started_stops(
    tmp_path: Path,
) -> None:
    notebook = notebook_in(tmp_path)
    state = tmp_path / "state"
    records = state / "marimo" / "hosts-v1"
    arguments = [*STUDIO, "open", str(notebook), "--marimo", shlex.join(MARIMO)]

    with anyio.fail_after(DEADLINE):
        async with await anyio.open_process(
            [*arguments, "--json"], env=environment(state), stderr=subprocess.PIPE
        ) as process:
            try:
                served = await result_of(process)
                trusted = await anyio.to_thread.run_sync(read_records, records)
                (marimo,) = [
                    record for path, record in trusted if path != Path(served["record"])
                ]
                os.kill(marimo.pid, signal.SIGKILL)
                code = await process.wait()
            finally:
                if process.returncode is None:
                    process.send_signal(signal.SIGINT)
                    await process.wait()
            assert process.stderr is not None
            output = b"".join([chunk async for chunk in process.stderr])
            diagnostics = [json.loads(line) for line in output.decode().splitlines()]

    (stopped,) = [d for d in diagnostics if d["code"] == "host-stopped"]
    assert stopped["severity"] == "error"
    assert stopped["exit_code"] == code != 0
    assert processes_of(state) == []
    assert records_in(state) == []


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
async def test_open_links_the_notebook_editor_of_the_marimo_it_starts(
    tmp_path: Path,
) -> None:
    notebook = notebook_in(tmp_path)
    state = tmp_path / "state"
    arguments = [*STUDIO, "open", str(notebook), "--marimo", shlex.join(MARIMO)]

    with anyio.fail_after(DEADLINE):
        async with await anyio.open_process(
            [*arguments, "--json"], env=environment(state)
        ) as process:
            try:
                served = await result_of(process)
                async with httpx.AsyncClient(
                    timeout=DEADLINE, follow_redirects=True
                ) as http:
                    editor = await http.get(served["notebook"])
                async with httpx.AsyncClient(
                    timeout=DEADLINE, follow_redirects=True
                ) as http:
                    stranger = await http.get(served["notebook"].split("?")[0])
                launch = urlsplit(served["studio"])
                origin = f"{launch.scheme}://{launch.netloc}"
                page = {"Origin": origin, "Sec-Fetch-Site": "same-origin"}
                async with httpx.AsyncClient(
                    timeout=DEADLINE, base_url=origin, headers=page
                ) as http:
                    await redeem(http, served["studio"])
                    shell = msgspec.json.decode(
                        (await http.get("/api/workspace")).content,
                        type=workspace.Workspace,
                    )
            finally:
                process.send_signal(signal.SIGINT)
                await process.wait()

    # marimo trades the link's token for a session cookie, and sends a
    # browser without either to its sign-in page.
    assert urlsplit(served["notebook"]).hostname == "127.0.0.1"
    assert editor.status_code == 200
    assert editor.url.path == "/"
    assert stranger.url.path == "/auth/login"
    assert shell.editor == served["notebook"]


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
@pytest.mark.parametrize("as_json", [False, True])
async def test_open_reports_read_only_controls_when_attaching(
    tmp_path: Path, as_json: bool
) -> None:
    notebook = notebook_in(tmp_path)
    state = tmp_path / "state"
    env = environment(state)
    arguments = [*STUDIO, "open", str(notebook), "--marimo", shlex.join(MARIMO)]
    arguments.append("--json" if as_json else "--headless")
    limits = (
        "Controls are read-only and linked files are missing, because this marimo "
        "was started outside Studio. To use them, stop it and reopen Studio."
    )

    with anyio.fail_after(DEADLINE):
        async with (
            connection.start_upstream(notebook, Launch(MARIMO, environment=env)),
            await anyio.open_process(
                arguments, env=env, stderr=subprocess.PIPE
            ) as process,
        ):
            try:
                if as_json:
                    served = await result_of(process)
                    assert served["controls"] is False
                    warning = await warning_of(process, "notebook-limited")
                    assert warning["severity"] == "warning"
                    assert warning["message"] == limits
                else:
                    assert process.stderr is not None
                    output = b""
                    async for chunk in process.stderr:
                        output += chunk
                        if b"Controls are read-only" in output and output.endswith(
                            b"\n"
                        ):
                            break
                    assert limits in output.decode().splitlines()
            finally:
                process.send_signal(signal.SIGINT)
                await process.wait()


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
async def test_a_second_open_leads_to_the_studio_that_started_marimo(
    tmp_path: Path,
) -> None:
    notebook = notebook_in(tmp_path)
    env = environment(tmp_path / "state")
    arguments = [*STUDIO, "open", str(notebook), "--json"]
    first = [*arguments, "--marimo", shlex.join(MARIMO)]

    with anyio.fail_after(DEADLINE):
        async with await anyio.open_process(first, env=env) as studio:
            try:
                await result_of(studio)
                async with await anyio.open_process(
                    arguments, env=env, stderr=subprocess.PIPE
                ) as process:
                    try:
                        await result_of(process)
                        warning = await warning_of(process, "notebook-limited")
                    finally:
                        process.send_signal(signal.SIGINT)
                        await process.wait()
            finally:
                studio.send_signal(signal.SIGINT)
                await studio.wait()

    assert warning["message"] == (
        "Controls are read-only and linked files are missing, because another "
        "Studio started this marimo. To use them, work in that Studio's window."
    )


@pytest.mark.parametrize("value", ["", "host/", "/notebook"])
def test_attach_takes_the_id_of_a_notebook(tmp_path: Path, value: str) -> None:
    notebook = notebook_in(tmp_path)

    result = CliRunner().invoke(cli, ["open", str(notebook), "--attach", value])

    assert result.exit_code == 2
    assert "Expected NOTEBOOK_ID or HOST/NOTEBOOK_ID" in result.output


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
async def test_open_leads_to_marimo_for_a_notebook_whose_runtime_ended(
    tmp_path: Path,
) -> None:
    notebook = notebook_in(tmp_path)
    env = environment(tmp_path / "state")
    async with connection.start_upstream(notebook, Launch(MARIMO, environment=env)) as (
        host,
        (notebook_id,),
    ):
        assert isinstance(host, MarimoHost)
        assert isinstance(await OpenRun(host, notebook_id).run(), Ran)
        await host.client.stop(notebook_id)
        with anyio.fail_after(DEADLINE):
            async with await anyio.open_process(
                [*STUDIO, "open", str(notebook), "--json"],
                env=env,
                stderr=subprocess.PIPE,
            ) as process:
                try:
                    await result_of(process)
                    warning = await warning_of(process, "notebook-without-runtime")
                finally:
                    process.send_signal(signal.SIGINT)
                    await process.wait()

    assert warning["code"] == "notebook-without-runtime"
    assert "saved cell outputs" in warning["message"]
    assert warning["message"].endswith("Run it in marimo.")


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
async def test_open_runs_nothing_in_a_notebook_marimo_already_serves(
    tmp_path: Path,
) -> None:
    notebook = notebook_in(tmp_path)
    state = tmp_path / "state"
    env = environment(state)
    async with connection.start_upstream(notebook, Launch(MARIMO, environment=env)) as (
        host,
        (notebook_id,),
    ):
        with anyio.fail_after(DEADLINE):
            async with await anyio.open_process(
                [*STUDIO, "open", str(notebook), "--json"],
                env=env,
                stderr=subprocess.PIPE,
            ) as process:
                try:
                    served = await result_of(process)
                    warning = await warning_of(process, "notebook-without-results")
                    snapshot = await host.notebook(notebook_id)
                finally:
                    process.send_signal(signal.SIGINT)
                    await process.wait()

    assert served["attach"] == notebook_id
    assert warning["code"] == "notebook-without-results"
    assert warning["message"] == "This notebook has no results yet. Run it in marimo."
    assert not snapshot.has_results
    assert snapshot.messages("runtime", protocol.RuntimeMessage) == ()
    assert processes_of(state) == []


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
async def test_the_ids_open_prints_name_the_notebook_of_the_marimo_it_starts(
    tmp_path: Path,
) -> None:
    notebook = notebook_in(tmp_path)
    env = environment(tmp_path / "state")
    command = [*STUDIO, "open", str(notebook), "--marimo", shlex.join(MARIMO)]

    with anyio.fail_after(DEADLINE):
        async with await anyio.open_process([*command, "--json"], env=env) as process:
            try:
                attach = NotebookRef.parse((await result_of(process))["attach"])
                launch = Launch((), environment=env)
                async with attach_running(attach, launch, file=notebook) as attachment:
                    assert attachment is not None
                    assert attachment.reference is not None
                    assert attachment.reference.notebook_id == attach.notebook_id
                    served = await attachment.host.resolve(notebook)
            finally:
                process.send_signal(signal.SIGINT)
                await process.wait()

    assert served == attach.notebook_id


def example_with_a_view(root: Path) -> Path:
    """A copy of the athletes example with its `overview` view, which may run
    cells and read values but not edit the notebook."""
    examples = REPOSITORY / "examples"
    notebook = root / "athletes.py"
    shutil.copy(examples / "athletes.py", notebook)
    views = root / "studio" / "athletes"
    shutil.copytree(examples / "studio/athletes/overview", views / "overview")
    return notebook


async def until_ready(response: httpx.Response) -> list[Frame]:
    reader = FrameReader()
    seen: list[Frame] = []
    async for chunk in response.aiter_raw():
        for frame in reader.feed(chunk):
            seen.append(frame)
            if frame.event == "ready":
                return seen
    raise AssertionError("The stream ended before `ready`")


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
async def test_a_view_link_opens_the_view_and_its_narrowed_api(
    tmp_path: Path,
) -> None:
    notebook = example_with_a_view(tmp_path)
    state = tmp_path / "state"
    arguments = [*STUDIO, "open", str(notebook), "--marimo", shlex.join(MARIMO)]

    with anyio.fail_after(DEADLINE):
        async with await anyio.open_process(
            [*arguments, "--json"], env=environment(state)
        ) as process:
            try:
                served = await result_of(process)
                (link,) = served["views"]
                launch = urlsplit(link["url"])
                origin = f"{launch.scheme}://{launch.netloc}"
                page = {"Origin": origin, "Sec-Fetch-Site": "same-origin"}
                async with httpx.AsyncClient(timeout=DEADLINE, base_url=origin) as http:
                    opened = await http.get(f"{launch.path}?{launch.query}")
                    key = parse_qs(launch.fragment)["key"][0]
                    session = await http.post(
                        f"{launch.path}?{launch.query}", json={"key": key}, headers=page
                    )
                    document = await http.get("/overview/")
                    api = "/overview/api/marimo/v1"
                    async with http.stream("GET", f"{api}/events") as catalog:
                        listed = [
                            frame.decode(protocol.NotebookMessage).notebook
                            for frame in await until_ready(catalog)
                            if frame.event == "notebook"
                        ]
                    (served_notebook,) = listed
                    notebook_api = f"{api}/notebooks/{served_notebook.id}"
                    async with http.stream("GET", f"{notebook_api}/events") as stream:
                        frames = await until_ready(stream)
                    cell = next(
                        frame.decode(protocol.CellMessage).cell
                        for frame in frames
                        if frame.event == "cell"
                    )
                    started = await http.put(
                        f"{notebook_api}/runtime",
                        content=b"{}",
                        headers={**page, "Idempotency-Key": "start-1"},
                    )
                    ran = await http.post(
                        f"{notebook_api}/runtime/runs",
                        content=msgspec.json.encode(
                            protocol.RunRequest(
                                cells=(protocol.RequestedCell(id=cell.id),)
                            )
                        ),
                        headers={**page, "Idempotency-Key": "run-1"},
                    )
                    edited = await http.post(
                        f"{notebook_api}/edits",
                        content=b"{}",
                        headers={**page, "Idempotency-Key": "edit-1"},
                    )
            finally:
                process.send_signal(signal.SIGINT)
                code = await process.wait()

    assert (link["view"], opened.status_code) == ("overview", 200)
    assert session.status_code == 204
    assert document.status_code == 200
    assert "/_studio/assets/runtime.js" in document.text
    assert served_notebook.name == "athletes"
    assert "runtime.run" in served_notebook.operations
    assert "notebook.edit" not in served_notebook.operations
    assert started.is_success
    assert ran.status_code == 202
    assert edited.status_code == 403
    assert code == 0
    assert processes_of(state) == []
    assert records_in(state) == []


class _Events:
    """The frames of one workspace stream, read across calls."""

    def __init__(self, response: httpx.Response) -> None:
        self._chunks = response.aiter_raw()
        self._reader = FrameReader()
        self._pending: list[Frame] = []

    async def until(self, done: Callable[[Frame], bool]) -> list[Frame]:
        seen: list[Frame] = []
        while True:
            while self._pending:
                frame = self._pending.pop(0)
                seen.append(frame)
                if done(frame):
                    return seen
            self._pending.extend(self._reader.feed(await anext(self._chunks)))


@dataclass(frozen=True)
class Launched:
    """A link `view.launch` answered, and the origin it opens."""

    url: str

    @property
    def origin(self) -> str:
        parts = urlsplit(self.url)
        return f"{parts.scheme}://{parts.netloc}"


async def launched(shell: httpx.AsyncClient, name: str) -> Launched:
    """Launch view `name` as the shell does for a preview frame."""
    view = (await shell.get(f"/api/views/{name}")).json()
    response = await shell.post(
        f"/api/views/{name}/launches",
        headers={"Idempotency-Key": f"launch-{name}", "If-Match": view["etag"]},
    )
    assert response.status_code == 200, response.text
    return Launched(
        msgspec.json.decode(response.content, type=workspace.ViewLaunch).url
    )


def _built(view: str) -> Callable[[Frame], bool]:
    def done(frame: Frame) -> bool:
        if frame.event != "build":
            return False
        build = msgspec.json.decode(frame.data, type=workspace.BuildMessage).build
        return build.view == view and isinstance(build.state, workspace.BuildCompleted)

    return done


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
async def test_the_studio_link_authors_views_while_studio_serves(
    tmp_path: Path,
) -> None:
    notebook = example_with_a_view(tmp_path)
    state = tmp_path / "state"
    arguments = [*STUDIO, "open", str(notebook), "--marimo", shlex.join(MARIMO)]
    api = "/api"
    source = f"{api}/views/overview/documents/index.html"
    starter = "marimo-studio/vanilla:default"

    with anyio.fail_after(DEADLINE):
        async with await anyio.open_process(
            [*arguments, "--json"], env=environment(state)
        ) as process:
            try:
                served = await result_of(process)
                launch = urlsplit(served["studio"])
                origin = f"{launch.scheme}://{launch.netloc}"
                page = {"Origin": origin, "Sec-Fetch-Site": "same-origin"}
                async with httpx.AsyncClient(
                    timeout=DEADLINE, base_url=origin, headers=page
                ) as http:
                    key = parse_qs(launch.fragment)["key"][0]
                    await http.post(launch.path, json={"key": key})
                    shell = await http.get("/")
                    async with http.stream("GET", f"{api}/events") as response:
                        events = _Events(response)
                        await events.until(lambda frame: frame.event == "ready")
                        listed = (await http.get(f"{api}/views")).json()["views"]
                        document = msgspec.json.decode(
                            (await http.get(source)).content,
                            type=workspace.DocumentContent,
                        )
                        written = await http.put(
                            source,
                            headers={
                                "Idempotency-Key": "w1",
                                "If-Match": document.revision,
                            },
                            json={"content": document.content + "<!-- one -->\n"},
                        )
                        after_write = await events.until(_built("overview"))
                        stale = await http.put(
                            source,
                            headers={
                                "Idempotency-Key": "w2",
                                "If-Match": document.revision,
                            },
                            json={"content": "stale"},
                        )
                        page_file = (
                            notebook.parent / "studio/athletes/overview/index.html"
                        )
                        await anyio.to_thread.run_sync(
                            page_file.write_text,
                            page_file.read_text(encoding="utf-8") + "<!-- two -->\n",
                        )
                        after_disk = await events.until(_built("overview"))
                        etag = (await http.get(f"{api}/workspace")).json()["etag"]
                        created = await http.post(
                            f"{api}/views",
                            headers={"Idempotency-Key": "c1", "If-Match": etag},
                            json={"name": "summary", "starter": starter},
                        )
                        await events.until(_built("summary"))
                        summary_link = await launched(http, "summary")
                        async with httpx.AsyncClient(
                            timeout=DEADLINE, base_url=summary_link.origin
                        ) as viewer:
                            await redeem(viewer, summary_link.url)
                            summary_page = await viewer.get("/summary/")
                        renamed = await http.patch(
                            f"{api}/views/summary",
                            headers={
                                "Idempotency-Key": "r1",
                                "If-Match": created.json()["etag"],
                            },
                            json={"name": "digest"},
                        )
                        await events.until(_built("digest"))
                        defaulted = await http.patch(
                            f"{api}/views/digest",
                            headers={
                                "Idempotency-Key": "d1",
                                "If-Match": renamed.json()["etag"],
                            },
                            json={"default": True},
                        )
                        removed = await http.delete(
                            f"{api}/views/digest",
                            headers={
                                "Idempotency-Key": "x1",
                                "If-Match": defaulted.json()["etag"],
                            },
                        )
                        remaining = (await http.get(f"{api}/views")).json()["views"]
            finally:
                process.send_signal(signal.SIGINT)
                code = await process.wait()

    revisions = [
        msgspec.json.decode(frame.data, type=workspace.ViewMessage).view.revision
        for frame in [*after_write, *after_disk]
        if frame.event == "view"
    ]
    assert served["origins"]["studio"] == origin
    assert shell.status_code == 200
    assert [view["name"] for view in listed] == ["overview"]
    assert written.status_code == 200
    assert after_write[0].event == "document"
    assert len(set(revisions)) == 2
    assert stale.status_code == 412
    assert stale.json()["document"]["revision"] == written.json()["revision"]
    assert after_disk[0].event == "document"
    assert created.status_code == 201
    assert summary_page.status_code == 200
    assert renamed.json()["name"] == "digest"
    assert defaulted.json()["default"] is True
    assert removed.status_code == 204
    assert [view["name"] for view in remaining] == ["overview"]
    assert code == 0
    assert processes_of(state) == []
    assert records_in(state) == []


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
async def test_the_shell_opens_a_view_in_a_frame_with_a_view_session_alone(
    tmp_path: Path,
) -> None:
    notebook = example_with_a_view(tmp_path)
    state = tmp_path / "state"
    arguments = [*STUDIO, "open", str(notebook), "--marimo", shlex.join(MARIMO)]

    with anyio.fail_after(DEADLINE):
        async with await anyio.open_process(
            [*arguments, "--json"], env=environment(state)
        ) as process:
            try:
                served = await result_of(process)
                studio_origin = served["origins"]["studio"]
                (served_view,) = served["views"]
                view_origin = served_view["origin"]
                shell_page = {"Origin": studio_origin, "Sec-Fetch-Site": "same-origin"}
                async with httpx.AsyncClient(
                    timeout=DEADLINE, base_url=studio_origin, headers=shell_page
                ) as shell:
                    await redeem(shell, served["studio"])
                    (view,) = (await shell.get("/api/views")).json()["views"]
                    issued = await shell.post(
                        f"/api/views/{view['name']}/launches",
                        headers={
                            "Idempotency-Key": "frame-1",
                            "If-Match": view["etag"],
                        },
                    )
                    launched = msgspec.json.decode(
                        issued.content, type=workspace.ViewLaunch
                    )
                async with httpx.AsyncClient(
                    timeout=DEADLINE, base_url=view_origin
                ) as frame:
                    launch_page = await frame.get(
                        launched.url.partition("#")[0].removeprefix(view_origin),
                        headers={"Sec-Fetch-Site": "same-site"},
                    )
                    await redeem(frame, launched.url)
                    document = await frame.get(f"/{view['name']}/")
                    api = f"/{view['name']}/api/marimo/v1"
                    async with frame.stream("GET", f"{api}/events") as catalog:
                        listed = [
                            event.decode(protocol.NotebookMessage).notebook
                            for event in await until_ready(catalog)
                            if event.event == "notebook"
                        ]
                    view_cookie = "; ".join(
                        f"{name}={value}" for name, value in frame.cookies.items()
                    )
                async with httpx.AsyncClient(
                    timeout=DEADLINE,
                    base_url=studio_origin,
                    headers={"Cookie": view_cookie},
                ) as script:
                    from_page = {"Origin": view_origin, "Sec-Fetch-Site": "same-site"}
                    read_from_page = await script.get("/api/views", headers=from_page)
                    write_from_page = await script.delete(
                        f"/api/views/{view['name']}",
                        headers={
                            **from_page,
                            "Idempotency-Key": "x1",
                            "If-Match": view["etag"],
                        },
                    )
                    read = await script.get("/api/views", headers=shell_page)
                    write = await script.delete(
                        f"/api/views/{view['name']}",
                        headers={
                            **shell_page,
                            "Idempotency-Key": "x2",
                            "If-Match": view["etag"],
                        },
                    )
            finally:
                process.send_signal(signal.SIGINT)
                code = await process.wait()

    assert urlsplit(served["studio"]).netloc == urlsplit(studio_origin).netloc
    assert urlsplit(served["api"]).netloc not in {
        urlsplit(studio_origin).netloc,
        urlsplit(view_origin).netloc,
    }
    assert studio_origin != view_origin
    assert issued.status_code == 200
    assert launched.url.startswith(f"{view_origin}/_studio/open?view=overview#key=")
    assert launch_page.status_code == 200
    assert document.status_code == 200
    assert 'data-marimo-studio-revision="' in document.text
    assert [item.name for item in listed] == ["athletes"]
    assert (read_from_page.status_code, write_from_page.status_code) == (403, 403)
    assert (read.status_code, write.status_code) == (401, 401)
    assert (notebook.parent / "studio/athletes/overview/view.toml").exists()
    assert code == 0
    assert processes_of(state) == []
    assert records_in(state) == []


def cookies_of(http: httpx.AsyncClient) -> str:
    """The `Cookie` header of the cookies `http` holds."""
    return "; ".join(f"{name}={value}" for name, value in http.cookies.items())


async def refused(origin: str) -> bool:
    """Whether nothing accepts a connection at `origin` any more."""
    async with httpx.AsyncClient(timeout=DEADLINE, base_url=origin) as http:
        try:
            await http.get("/")
        except httpx.ConnectError:
            return True
        except (httpx.ReadError, httpx.RemoteProtocolError):
            # A server that is closing accepted the connection, then reset it.
            return False
    return False


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
async def test_each_view_answers_on_an_origin_of_its_own(tmp_path: Path) -> None:
    notebook = example_with_a_view(tmp_path)
    views = notebook.parent / "studio" / "athletes"
    shutil.copytree(views / "overview", views / "reader")
    (views / "reader" / "view.toml").write_text(
        encode_view_manifest("marimo-studio/vanilla", ("values",)), encoding="utf-8"
    )
    state = tmp_path / "state"
    arguments = [*STUDIO, "open", str(notebook), "--marimo", shlex.join(MARIMO)]

    with anyio.fail_after(DEADLINE):
        async with await anyio.open_process(
            [*arguments, "--json"], env=environment(state)
        ) as process:
            try:
                served = await result_of(process)
                links = {link["view"]: link for link in served["views"]}
                reader, overview = links["reader"], links["overview"]
                from_reader = {
                    "Origin": reader["origin"],
                    "Sec-Fetch-Site": "same-origin",
                }
                async with httpx.AsyncClient(
                    timeout=DEADLINE, base_url=reader["origin"]
                ) as page:
                    await redeem(page, reader["url"])
                    async with page.stream(
                        "GET", "/reader/api/marimo/v1/events"
                    ) as catalog:
                        (notebook_id,) = [
                            frame.decode(protocol.NotebookMessage).notebook.id
                            for frame in await until_ready(catalog)
                            if frame.event == "notebook"
                        ]
                    runs = f"api/marimo/v1/notebooks/{notebook_id}/runtime/runs"
                    beside = await page.post(
                        f"/overview/{runs}",
                        content=b"{}",
                        headers={**from_reader, "Idempotency-Key": "beside"},
                    )
                    beside_page = await page.get("/overview/")
                    reader_cookie = cookies_of(page)
                async with httpx.AsyncClient(
                    timeout=DEADLINE, base_url=overview["origin"]
                ) as other:
                    across = await other.post(
                        f"/overview/{runs}",
                        content=b"{}",
                        headers={
                            "Cookie": reader_cookie,
                            "Origin": reader["origin"],
                            "Sec-Fetch-Site": "same-site",
                            "Idempotency-Key": "across",
                        },
                    )
                    across_read = await other.get(
                        "/overview/api/marimo/v1/events",
                        headers={
                            "Cookie": reader_cookie,
                            "Sec-Fetch-Site": "same-origin",
                        },
                    )
                studio_origin = served["origins"]["studio"]
                async with httpx.AsyncClient(
                    timeout=DEADLINE,
                    base_url=studio_origin,
                    headers={"Origin": studio_origin, "Sec-Fetch-Site": "same-origin"},
                ) as shell:
                    await redeem(shell, served["studio"])
                    async with shell.stream("GET", "/api/events") as response:
                        events = _Events(response)
                        await events.until(lambda frame: frame.event == "ready")
                        etag = (await shell.get("/api/workspace")).json()["etag"]
                        created = await shell.post(
                            "/api/views",
                            headers={"Idempotency-Key": "c1", "If-Match": etag},
                            json={
                                "name": "summary",
                                "starter": "marimo-studio/vanilla:default",
                            },
                        )
                        await events.until(_built("summary"))
                    summary = await launched(shell, "summary")
                    async with httpx.AsyncClient(
                        base_url=summary.origin, timeout=None
                    ) as viewer:
                        await redeem(viewer, summary.url)
                        summary_page = await viewer.get("/summary/")
                        async with viewer.stream(
                            "GET", "/summary/_studio/events"
                        ) as stream:
                            removed = await shell.delete(
                                "/api/views/summary",
                                headers={
                                    "Idempotency-Key": "x1",
                                    "If-Match": created.json()["etag"],
                                },
                            )
                            # The stream ends when the view's origin closes.
                            async for _chunk in stream.aiter_raw():
                                pass
                    while not await refused(summary.origin):
                        await anyio.sleep(0.05)
            finally:
                process.send_signal(signal.SIGINT)
                code = await process.wait()

    assert len({reader["origin"], overview["origin"], studio_origin}) == 3
    assert beside.status_code == 404
    assert beside_page.status_code == 404
    assert across.status_code == 403
    assert across_read.status_code == 401
    assert created.status_code == 201
    assert summary.origin not in {reader["origin"], overview["origin"]}
    assert summary_page.status_code == 200
    assert removed.status_code == 204
    assert code == 0
    assert processes_of(state) == []
    assert records_in(state) == []
