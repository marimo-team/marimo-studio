"""Commands on a `studio.toml`, whose views read notebooks by name."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import anyio
import pytest
from click.testing import CliRunner

from marimo_studio import _composition
from marimo_studio._cli.commands import notebook as notebook_command
from marimo_studio._cli.commands import open as open_command
from marimo_studio._cli.commands import serve as serve_command
from marimo_studio._cli.commands import view_delivery
from marimo_studio._cli.main import cli
from marimo_studio._composition import Assembly, ViewLink
from marimo_studio._delivery.export import ExportResult
from marimo_studio._delivery.progress import StaticExportProgress
from marimo_studio._delivery.recording import ExportWarning
from marimo_studio._upstream.port import Launch, NotebookRef, Target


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
            {"theory": NotebookRef("host-1", "notebook-1")},
            "http://127.0.0.1:1000",
            "http://127.0.0.1:1000/launch",
            (ViewLink("lesson", "http://127.0.0.1:1002", "http://127.0.0.1:1002/"),),
            lacking={"theory": "runtime", "survey": "results"},
            editors={"theory": "http://127.0.0.1:1003/"},
        )

    monkeypatch.setattr(open_command, "until_signal", interrupted)
    monkeypatch.setattr(open_command, "compose_host", compose_host)

    result = CliRunner().invoke(
        cli,
        [
            *("open", str(target), "--attach", "theory=host-1/notebook-1"),
            *("--marimo", "uv run marimo", "--json", "--", "--headless"),
        ],
    )

    assert result.exit_code == 0, result.output
    assert seen == {
        "path": target.resolve(),
        "launch": Launch(("uv", "run", "marimo"), ("--headless",)),
        "attach": {"theory": NotebookRef("host-1", "notebook-1")},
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
                "attach": "host-1/notebook-1",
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


@pytest.mark.parametrize(
    ("values", "message"),
    [
        (("theory=a/b", "theory=c/d"), "selects a second notebook"),
        (("a/b", "c/d"), "selects a second notebook"),
        (("theory",), "Expected HOST_ID/NOTEBOOK_ID"),
        (("theory=/b",), "Expected HOST_ID/NOTEBOOK_ID"),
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
            (warning,),
        )

    monkeypatch.setattr(view_delivery, "export_views", export_views)
    monkeypatch.setattr(view_delivery, "provider_bootstrap_required", lambda _: False)
    arguments = [
        *("view", "export", "--target", str(config), "--output", str(output)),
        *("--force", "--attach", "lab=host-1/notebook-1", "--marimo", "uv run marimo"),
        *(["--json"] if json_output else []),
        *("--", "--headless"),
    ]

    result = CliRunner().invoke(cli, arguments)

    assert result.exit_code == 0, result.output
    assert calls == {
        "target": config,
        "launch": Launch(("uv", "run", "marimo"), ("--headless",)),
        "force": True,
        "view": None,
        "attach": {"lab": NotebookRef("host-1", "notebook-1")},
        "record_timeout": 30.0,
    }
    if not json_output:
        assert "compare lab value-missing: No variable binds total" in result.output
        assert f"Exported compare to {output}" in result.output
        return
    assert json.loads(result.stdout) == {
        "schema": 1,
        "notebook": None,
        "views": {"compare": "sha256:1"},
        "output": str(output),
        "entrypoint": str(output / "index.html"),
        "files": 7,
        "bytes": 1200,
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


@pytest.mark.anyio
async def test_a_notebook_studio_relays_is_listed_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def target(host: str, notebook: str, *, relayed: bool = False) -> Target:
        path = tmp_path / f"{notebook}.py"
        return Target(NotebookRef(host, notebook), notebook, path, relayed=relayed)

    # The host of `far` is not listed, so only Studio can name it.
    listed = (
        target("studio", "near", relayed=True),
        target("marimo", "near"),
        target("studio", "far", relayed=True),
    )

    async def targets() -> tuple[Target, ...]:
        return listed

    monkeypatch.setattr(_composition, "targets", targets)

    assert await _composition.running_notebooks() == listed[1:]


@pytest.mark.parametrize("json_output", [False, True], ids=["text", "json"])
def test_the_running_notebooks_are_listed_as_attach_names_them(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, json_output: bool
) -> None:
    path = tmp_path / "theory.py"

    async def running_notebooks() -> tuple[Target, ...]:
        return (
            Target(NotebookRef("host-1", "notebook-1"), "Theory", path),
            Target(NotebookRef("host-2", "notebook-2"), "Scratch", None),
        )

    monkeypatch.setattr(notebook_command, "running_notebooks", running_notebooks)

    result = CliRunner().invoke(
        cli, ["notebook", "list", *(["--json"] if json_output else [])]
    )

    assert result.exit_code == 0, result.output
    if not json_output:
        assert f"Theory host-1/notebook-1 {path}" in result.output
        assert "Scratch host-2/notebook-2" in result.output
        return
    assert json.loads(result.stdout) == {
        "schema": 1,
        "notebooks": [
            {"attach": "host-1/notebook-1", "name": "Theory", "path": str(path)},
            {"attach": "host-2/notebook-2", "name": "Scratch", "path": None},
        ],
    }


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
            "lab=host-1/notebook-1",
            "--marimo",
            "uv run marimo",
            "--json",
            "--",
            "--headless",
        ],
    )

    assert result.exit_code == 0, result.output
    assert seen["notebook"] == target.resolve()
    assert seen["launch"] == Launch(("uv", "run", "marimo"), ("--headless",))
    assert seen["settings"] == {
        "host": "127.0.0.1",
        "port": 0,
        "origin": None,
        "base": "",
        "password": None,
        "limit": 4,
        "idle": 600.0,
        "copy_limit": 1_000_000_000,
        "attach": {"lab": NotebookRef("host-1", "notebook-1")},
    }
    assert json.loads(result.stdout) == {
        "url": "http://127.0.0.1:4321/",
        "listening": "127.0.0.1:4321",
        "health": "http://127.0.0.1:4321/health",
        "authentication": "none",
        "max_readers": 4,
        "idle_timeout": 600.0,
        "views": [
            {"view": "compare", "url": "http://127.0.0.1:4321/compare"},
            {"view": "lesson", "url": "http://127.0.0.1:4321/lesson"},
        ],
    }
