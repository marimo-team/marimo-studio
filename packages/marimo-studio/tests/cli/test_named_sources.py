"""Commands on a `studio.toml`, whose views read notebooks by name."""

from __future__ import annotations

import json
import re
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import anyio
import pytest
from click import unstyle
from click.testing import CliRunner

from marimo_studio._cli.commands import export as export_command
from marimo_studio._cli.commands import open as open_command
from marimo_studio._cli.commands import serve as serve_command
from marimo_studio._cli.main import cli
from marimo_studio._composition import Assembly, ViewLink
from marimo_studio._delivery.export import ExportResult
from marimo_studio._delivery.progress import StaticExportProgress
from marimo_studio._delivery.recording import ExportWarning
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._upstream.port import Launch
from marimo_studio._views.create import prepare_view
from marimo_studio.errors import ConfigurationError


class Interrupt:
    async def wait(self) -> None:
        return None


@asynccontextmanager
async def interrupted() -> AsyncGenerator[Interrupt]:
    yield Interrupt()


class Gateway:
    async def aclose(self) -> None:
        return None


class Server:
    def __init__(self, app: object) -> None:
        self.app = app
        self.listening = anyio.Event()
        self.should_exit = False

    async def serve(self, _sockets: object) -> None:
        self.listening.set()
        while not self.should_exit:
            await anyio.sleep(0)


def course_at(tmp_path: Path) -> Path:
    folder = tmp_path / "course"
    folder.mkdir()
    (folder / "studio.toml").write_text(
        'default = "compare"\n[sources.lab]\n[sources.theory]\n', encoding="utf-8"
    )
    return folder


@pytest.mark.parametrize("as_file", [False, True], ids=["directory", "file"])
def test_open_serves_the_views_of_a_studio_toml(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, as_file: bool
) -> None:
    folder = course_at(tmp_path)
    target = folder / "studio.toml" if as_file else folder
    seen: dict[str, Any] = {}

    @asynccontextmanager
    async def compose_host(
        path: Path, launch: Launch, **options: object
    ) -> AsyncGenerator[Assembly]:
        seen.update(path=path, launch=launch, attach=options["attach"])
        yield Assembly(
            cast("Any", None),
            None,
            {"theory": NotebookRef("notebook-1")},
            "http://127.0.0.1:1000",
            lambda: "http://127.0.0.1:1000/launch",
            (ViewLink("lesson", "http://127.0.0.1:1002", "http://127.0.0.1:1002/"),),
            lacking={"theory": "runtime", "survey": "results"},
            editors={"theory": "http://127.0.0.1:1003/"},
        )

    monkeypatch.setattr(open_command, "until_signal", interrupted)
    monkeypatch.setattr(open_command, "compose_host", compose_host)

    result = CliRunner().invoke(
        cli,
        [
            *("open", str(target), "--attach", "theory=notebook-1"),
            *("--marimo", "uv run marimo", "--json", "--", "--region", "north"),
        ],
    )

    assert result.exit_code == 0, result.output
    assert seen == {
        "path": (folder / "studio.toml").resolve(),
        "launch": Launch(("uv", "run", "marimo"), (), ("--region", "north")),
        "attach": {"theory": NotebookRef.parse("notebook-1")},
    }
    assert json.loads(result.stdout) == {
        "api": None,
        "record": None,
        "origins": {"studio": "http://127.0.0.1:1000"},
        "studio": "http://127.0.0.1:1000/launch",
        "notebook": None,
        "attach": None,
        "sources": {
            "theory": {
                "attach": "notebook-1",
                "notebook": "http://127.0.0.1:1003/",
            }
        },
        "controls": False,
        "views": [
            {
                "view": "lesson",
                "origin": "http://127.0.0.1:1002",
                "url": "http://127.0.0.1:1002/",
            }
        ],
    }
    theory, survey = (json.loads(line) for line in result.stderr.splitlines())
    assert theory["code"] == "notebook-without-runtime"
    assert theory["details"] == {"source": "theory"}
    assert theory["message"].startswith("theory: This notebook has stopped")
    assert theory["message"].endswith("Run it in marimo.")
    assert survey["details"] == {"source": "survey"}
    assert survey["message"] == (
        "survey: This notebook has no results yet. Run it in marimo."
    )


@pytest.mark.parametrize("options", [(), ("--headless",)], ids=["shown", "headless"])
def test_open_shows_the_browser_a_link_of_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, options: tuple[str, ...]
) -> None:
    course_at(tmp_path)
    monkeypatch.chdir(tmp_path / "course")
    links = iter("http://127.0.0.1:1000/#key=" + key for key in ("a", "b"))
    launches: list[Launch] = []
    shown: list[str] = []

    @asynccontextmanager
    async def compose_host(
        _path: Path, launch: Launch, **_options: object
    ) -> AsyncGenerator[Assembly]:
        launches.append(launch)
        yield Assembly(
            cast("Any", None), None, {}, "http://127.0.0.1:1000", lambda: next(links)
        )

    monkeypatch.setattr(open_command, "until_signal", interrupted)
    monkeypatch.setattr(open_command, "compose_host", compose_host)
    monkeypatch.setattr(open_command, "show", shown.append)

    result = CliRunner().invoke(cli, ["open", "--sandbox", "--watch", *options])

    assert result.exit_code == 0, result.output
    assert launches == [Launch(("marimo",), ("--sandbox", "--watch"))]
    lines = unstyle(result.output).splitlines()
    assert lines[1] == "        Open course in Studio"
    assert lines[3].endswith("  URL: http://127.0.0.1:1000/#key=a")
    # Each link opens Studio once, so the printed one still works.
    assert shown == ([] if options else ["http://127.0.0.1:1000/#key=b"])


@pytest.mark.parametrize("started", [False, True], ids=["open", "started"])
def test_open_says_which_options_an_open_notebook_ignores(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, started: bool
) -> None:
    course_at(tmp_path)
    monkeypatch.chdir(tmp_path / "course")

    @asynccontextmanager
    async def compose_host(
        _path: Path, _launch: Launch, **_options: object
    ) -> AsyncGenerator[Assembly]:
        yield Assembly(
            cast("Any", None),
            None,
            {None: NotebookRef("notebook-1")},
            "http://127.0.0.1:1000",
            lambda: "http://127.0.0.1:1000/#key=a",
            editors={None: "http://127.0.0.1:1001"} if started else {},
        )

    monkeypatch.setattr(open_command, "until_signal", interrupted)
    monkeypatch.setattr(open_command, "compose_host", compose_host)

    result = CliRunner().invoke(
        cli, ["open", "--sandbox", "--watch", "--json", "--", "--region", "north"]
    )

    assert result.exit_code == 0, result.output
    warnings = [json.loads(line) for line in result.stderr.splitlines()]
    assert [warning["code"] for warning in warnings] == (
        [] if started else ["options-ignored"]
    )
    if not started:
        assert warnings[0]["message"].startswith(
            "Studio ignored --sandbox, --watch and the arguments after --, because "
        )


@pytest.mark.parametrize("header", [True, False], ids=["packages", "no-packages"])
def test_an_export_whose_cells_failed_keeps_the_folder_and_exits_1(
    notebook_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, header: bool
) -> None:
    prepare_view(notebook_path)
    if not header:
        source = notebook_path.read_text(encoding="utf-8")
        notebook_path.write_text(
            re.sub(r"(?m)^# dependencies = .*", "# dependencies = []", source),
            encoding="utf-8",
        )

    async def export_views(target: Path, output: Path, *_: Any, **__: Any) -> Any:
        return ExportResult(
            target,
            target,
            None,
            {"dashboard": "sha256:1"},
            output,
            7,
            1200,
            (
                ExportWarning(
                    "cell-execution-error",
                    "Cell 'load' raised ModuleNotFoundError: No module named 'cvxpy'",
                ),
            ),
            (),
        )

    monkeypatch.setattr(export_command, "export_views", export_views)
    monkeypatch.setattr(export_command, "provider_bootstrap_required", lambda _: False)
    arguments = ["export", str(notebook_path), "-o", str(tmp_path / "dist")]

    said = CliRunner().invoke(cli, arguments)
    data = CliRunner().invoke(cli, [*arguments, "--json"])

    assert (said.exit_code, data.exit_code) == (1, 1)
    lines = unstyle(said.stdout).splitlines()
    assert lines[0] == (
        "error[cell-execution-error]: Cell 'load' raised ModuleNotFoundError: "
        "No module named 'cvxpy'"
    )
    assert any("--sandbox" in line for line in lines) is header
    assert f"Exported dashboard to {tmp_path / 'dist'}." in lines
    assert unstyle(said.stderr) == (
        "Error: Export was successful, but some cells failed to execute.\n"
    )
    result = json.loads(data.stdout)
    assert (result["ok"], len(result["failures"])) == (False, 1)
    (event,) = map(json.loads, data.stderr.splitlines())
    assert (event["severity"], event["code"]) == ("error", "cell-execution-error")


@pytest.mark.parametrize(
    ("values", "message"),
    [
        (("theory=a/b", "theory=c/d"), "selects a second notebook"),
        (("a/b", "c/d"), "selects a second notebook"),
        (("theory=",), "Expected NOTEBOOK_ID"),
        (("theory=/b",), "Expected NOTEBOOK_ID"),
    ],
)
def test_attach_names_one_running_notebook_for_each_source(
    tmp_path: Path, values: tuple[str, ...], message: str
) -> None:
    arguments = [item for value in values for item in ("--attach", value)]

    result = CliRunner().invoke(cli, ["open", str(course_at(tmp_path)), *arguments])

    assert result.exit_code == 2
    assert message in result.output


@pytest.mark.parametrize("json_output", [False, True], ids=["text", "json"])
def test_export_without_a_view_publishes_every_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, json_output: bool
) -> None:
    config = course_at(tmp_path) / "studio.toml"
    output = tmp_path / "dist"
    calls: dict[str, Any] = {}

    async def export_views(
        target: Path,
        destination: Path,
        launch: Launch,
        *,
        view: str | None,
        force: bool,
        attach: dict[str | None, NotebookRef],
        progress: Callable[[StaticExportProgress], None],
        record_timeout: float,
    ) -> ExportResult:
        calls.update(
            target=target,
            launch=launch,
            view=view,
            force=force,
            attach=attach,
            record_timeout=record_timeout,
        )
        progress(
            StaticExportProgress.from_step(
                "record_started", view="compare", host="snapshot", message="lab"
            )
        )
        warning = ExportWarning(
            "value-missing", "No variable binds total", "compare", "lab"
        )
        return ExportResult(
            config,
            None,
            None,
            {"compare": "sha256:1"},
            destination,
            7,
            1200,
            (),
            (warning,),
        )

    monkeypatch.setattr(export_command, "export_views", export_views)
    monkeypatch.setattr(export_command, "provider_bootstrap_required", lambda _: False)
    arguments = [
        *(
            "export",
            str(config),
            "--output",
            str(output),
        ),
        *("--force", "--attach", "lab=notebook-1", "--marimo", "uv run marimo"),
        *(["--json"] if json_output else []),
        *("--", "--region", "north"),
    ]

    result = CliRunner().invoke(cli, arguments)

    assert result.exit_code == 0, result.output
    assert calls == {
        "target": config,
        "launch": Launch(("uv", "run", "marimo"), (), ("--region", "north")),
        "force": True,
        "view": None,
        "attach": {"lab": NotebookRef("notebook-1")},
        "record_timeout": 30.0,
    }
    if not json_output:
        lines = unstyle(result.stdout).splitlines()
        assert lines[0] == (
            "warning[value-missing]: compare: lab: No variable binds total"
        )
        assert lines[-2:] == [
            f"Exported compare to {output}.",
            f"Try it with `python -m http.server --directory {output}`.",
        ]
        return
    assert json.loads(result.stdout) == {
        "schema": 1,
        "notebook": None,
        "views": {"compare": "sha256:1"},
        "output": str(output),
        "entrypoint": str(output / "index.html"),
        "files": 7,
        "bytes": 1200,
        "ok": True,
        "failures": [],
        "warnings": [
            {
                "code": "value-missing",
                "message": "No variable binds total",
                "view": "compare",
                "notebook": "lab",
            }
        ],
    }
    events = [json.loads(line) for line in result.stderr.splitlines()]
    assert events[-1]["details"] == {"view": "compare", "notebook": "lab"}


def test_results_say_how_to_run_a_notebook_and_refuse_an_unknown_id(
    notebook_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(notebook_path.parent)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    prepare_view(notebook_path)

    offline = CliRunner().invoke(cli, ["results", "analysis.py"])
    unknown = CliRunner().invoke(cli, ["results", "analysis.py", "--attach", "nb-9"])

    machine = CliRunner().invoke(cli, ["results", "analysis.py", "--json"])

    assert (offline.exit_code, offline.stdout) == (1, "")
    assert offline.stderr == (
        "analysis.py is not running. Run `marimo edit analysis.py`.\n"
    )
    assert isinstance(unknown.exception, ConfigurationError)
    assert "with the ID nb-9. `marimo pair list` prints" in str(unknown.exception)
    assert machine.exit_code == 1
    (source,) = json.loads(machine.stdout)["notebooks"]
    assert (source["status"], source["results"]) == ("offline", [])


@pytest.mark.parametrize("as_file", [False, True], ids=["directory", "file"])
def test_serve_passes_a_studio_toml_to_the_reader_composition(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    as_file: bool,
) -> None:
    folder = course_at(tmp_path)
    target = folder / "studio.toml" if as_file else folder
    socket = SimpleNamespace(
        getsockname=lambda: ("127.0.0.1", 4321),
        family=SimpleNamespace(name="AF_INET"),
    )
    assembly = SimpleNamespace(
        listener=SimpleNamespace(app=object(), sock=socket),
        gateway=Gateway(),
        url="http://127.0.0.1:4321/",
        views=(
            ViewLink(
                "compare", "http://127.0.0.1:4321", "http://127.0.0.1:4321/compare"
            ),
            ViewLink("lesson", "http://127.0.0.1:4321", "http://127.0.0.1:4321/lesson"),
        ),
    )
    seen: dict[str, Any] = {}

    @asynccontextmanager
    async def compose_readers(
        notebook: Path, launch: Launch, **settings: Any
    ) -> AsyncGenerator[object]:
        seen.update(notebook=notebook, launch=launch, settings=settings)
        yield assembly

    monkeypatch.setattr(serve_command, "until_signal", interrupted)
    monkeypatch.setattr(serve_command, "compose_readers", compose_readers)
    monkeypatch.setattr(serve_command, "Server", Server)

    result = CliRunner().invoke(
        cli,
        [
            "serve",
            str(target),
            "--no-token",
            "--attach",
            "lab=notebook-1",
            "--marimo",
            "uv run marimo",
            "--json",
            "--",
            "--region",
            "north",
        ],
    )

    assert result.exit_code == 0, result.output
    assert seen["notebook"] == (folder / "studio.toml").resolve()
    assert seen["launch"] == Launch(("uv", "run", "marimo"), (), ("--region", "north"))
    assert seen["settings"] == {
        "host": "127.0.0.1",
        "port": 0,
        "origin": None,
        "base": "",
        "password": None,
        "limit": 4,
        "idle": 120,
        "copy_limit": 1_000_000_000,
        "attach": {"lab": NotebookRef("notebook-1")},
    }
    assert json.loads(result.stdout) == {
        "url": "http://127.0.0.1:4321/",
        "listening": "127.0.0.1:4321",
        "health": "http://127.0.0.1:4321/health",
        "authentication": "none",
        "max_readers": 4,
        "session_ttl": 120,
        "views": [
            {"view": "compare", "url": "http://127.0.0.1:4321/compare"},
            {"view": "lesson", "url": "http://127.0.0.1:4321/lesson"},
        ],
    }
