"""The `site` commands and site dispatch of `open` and `serve`."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anyio
import pytest
from click.testing import CliRunner

from marimo_studio import _composition
from marimo_studio._cli.commands import open as open_command
from marimo_studio._cli.commands import serve as serve_command
from marimo_studio._cli.main import cli
from marimo_studio._composition import SiteAssembly, ViewLink
from marimo_studio._delivery.site import SiteExportResult
from marimo_studio._upstream.discovery import HostCatalog, Probe
from marimo_studio._upstream.port import Target

from ..upstream.support import FakeHost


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


def site_at(tmp_path: Path) -> Path:
    folder = tmp_path / "course"
    folder.mkdir()
    (folder / "studio.toml").write_text('title = "Course"\n', encoding="utf-8")
    return folder


def test_open_rejects_a_binding_for_a_notebook(tmp_path: Path) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text("import marimo\n", encoding="utf-8")

    result = CliRunner().invoke(
        cli,
        ["open", str(notebook), "--bind", "theory", "host", "notebook"],
    )

    assert result.exit_code == 2
    assert "select a source of a studio.toml site" in result.output


@pytest.mark.parametrize("as_file", [False, True], ids=["directory", "file"])
def test_open_serves_site_pages_from_the_composition(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    as_file: bool,
) -> None:
    folder = site_at(tmp_path)
    target = folder / "studio.toml" if as_file else folder
    seen: dict[str, Any] = {}

    @asynccontextmanager
    async def compose_site(
        path: Path,
        *,
        command: tuple[str, ...],
        arguments: tuple[str, ...] = (),
        serve: object,
        bindings: dict[str, tuple[str, str]] | None = None,
        decisions: dict[str, dict[str, str]] | None = None,
        start_sources: bool = False,
        environment: object = None,
    ) -> AsyncGenerator[SiteAssembly]:
        _ = (serve, environment)
        seen.update(
            path=path,
            command=command,
            arguments=arguments,
            bindings=bindings,
            decisions=decisions,
            start_sources=start_sources,
        )
        yield SiteAssembly(
            "http://127.0.0.1:1000/launch",
            (
                ViewLink("compare", "http://127.0.0.1:1001", "http://127.0.0.1:1001/"),
                ViewLink("lesson", "http://127.0.0.1:1002", "http://127.0.0.1:1002/"),
            ),
            "http://127.0.0.1:1003/open",
        )

    monkeypatch.setattr(open_command, "until_signal", interrupted)
    monkeypatch.setattr(_composition, "compose_site", compose_site)

    result = CliRunner().invoke(
        cli,
        [
            "open",
            str(target),
            "--bind",
            "theory",
            "host-1",
            "notebook-1",
            "--decide",
            "theory",
            "editor",
            "temporary",
            "--marimo",
            "uv run marimo",
            "--json",
            "--",
            "--headless",
        ],
    )

    assert result.exit_code == 0, result.output
    assert seen == {
        "path": target.resolve(),
        "command": ("uv", "run", "marimo"),
        "arguments": ("--headless",),
        "bindings": {"theory": ("host-1", "notebook-1")},
        "decisions": {"theory": {"editor": "temporary"}},
        "start_sources": False,
    }
    assert json.loads(result.stdout) == {
        "url": "http://127.0.0.1:1000/launch",
        "studio": "http://127.0.0.1:1003/open",
        "views": [
            {
                "view": "compare",
                "origin": "http://127.0.0.1:1001",
                "url": "http://127.0.0.1:1001/",
            },
            {
                "view": "lesson",
                "origin": "http://127.0.0.1:1002",
                "url": "http://127.0.0.1:1002/",
            },
        ],
    }


def test_open_rejects_a_duplicate_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = site_at(tmp_path)
    monkeypatch.setattr(open_command, "until_signal", interrupted)

    result = CliRunner().invoke(
        cli,
        [
            "open",
            str(folder),
            "--bind",
            "theory",
            "host-1",
            "notebook-1",
            "--bind",
            "theory",
            "host-2",
            "notebook-2",
        ],
    )

    assert result.exit_code == 2
    assert "duplicate source 'theory'" in result.output


@pytest.mark.parametrize("json_output", [False, True], ids=["text", "json"])
def test_site_export_reports_the_published_folder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    json_output: bool,
) -> None:
    folder = site_at(tmp_path)
    output = tmp_path / "dist"
    calls: dict[str, Any] = {}

    async def export_site(
        target: Path,
        destination: Path,
        *,
        force: bool,
        command: tuple[str, ...],
        arguments: tuple[str, ...] = (),
    ) -> SiteExportResult:
        calls.update(
            target=target,
            output=destination,
            force=force,
            command=command,
            arguments=arguments,
        )
        return SiteExportResult(
            site=folder, output=output, pages={"overview": "rev-1"}, files=3, size=42
        )

    monkeypatch.setattr(_composition, "export_site", export_site)
    arguments = [
        "site",
        "export",
        str(folder / "studio.toml"),
        "--output",
        str(output),
        "--force",
        "--marimo",
        "uv run marimo",
    ]
    if json_output:
        arguments.append("--json")
    arguments.extend(["--", "--headless"])

    result = CliRunner().invoke(cli, arguments)

    assert result.exit_code == 0, result.output
    assert calls == {
        "target": (folder / "studio.toml").resolve(),
        "output": output,
        "force": True,
        "command": ("uv", "run", "marimo"),
        "arguments": ("--headless",),
    }
    if json_output:
        assert json.loads(result.stdout) == {
            "schema": 1,
            "site": str(folder),
            "output": str(output),
            "entrypoint": str(output / "index.html"),
            "pages": [{"page": "overview", "revision": "rev-1"}],
            "files": 3,
            "bytes": 42,
            "warnings": [],
        }
    else:
        assert f"Exported {folder} to {output}" in result.output
        assert "--bind 127.0.0.1" in result.output


@pytest.mark.parametrize("json_output", [False, True], ids=["text", "json"])
def test_site_targets_lists_only_public_notebook_identities(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    json_output: bool,
) -> None:
    path = tmp_path / "theory.py"
    folder = site_at(tmp_path)
    asked: list[Path | None] = []

    async def site_targets(site: Path | None = None) -> Probe:
        asked.append(site)
        targets = (
            Target("host-1", "notebook-1", "Theory", path),
            Target("hub", "project:notebook", "Scratch", None),
            Target("studio", "notebook-1", "Theory", path, gateway=True),
        )
        return Probe(
            [HostCatalog("all", None, "", FakeHost(tmp_path), targets)],
            {"archive": "unauthorized"},
            {"archive": "http://127.0.0.1:9/api answered: 401 Unauthorized"},
        )

    monkeypatch.setattr(_composition, "site_targets", site_targets)
    arguments = ["site", "targets", str(folder)]
    if json_output:
        arguments.append("--json")

    result = CliRunner().invoke(cli, arguments)

    assert result.exit_code == 1, result.output
    assert asked == [folder.resolve()]
    if json_output:
        assert json.loads(result.stdout) == {
            "schema": 1,
            "targets": [
                {
                    "host_id": "host-1",
                    "notebook_id": "notebook-1",
                    "name": "Theory",
                    "path": str(path),
                    "gateway": False,
                },
                {
                    "host_id": "hub",
                    "notebook_id": "project:notebook",
                    "name": "Scratch",
                    "path": None,
                    "gateway": False,
                },
                {
                    "host_id": "studio",
                    "notebook_id": "notebook-1",
                    "name": "Theory",
                    "path": str(path),
                    "gateway": True,
                },
            ],
            "refused": [
                {
                    "host_id": "archive",
                    "status": "unauthorized",
                    "cause": "http://127.0.0.1:9/api answered: 401 Unauthorized",
                }
            ],
        }
        assert "token" not in result.stdout
    else:
        assert result.output.startswith("NAME HOST_ID NOTEBOOK_ID PATH\n")
        assert f"Theory host-1 notebook-1 {path}" in result.output
        assert "http://127.0.0.1:9/api answered: 401" in result.stderr
        assert "Scratch hub project:notebook" in result.output
        assert f"Theory studio notebook-1 {path} (Studio gateway)" in result.output
        assert "Host 'archive' refused Studio's bearer token" in result.stderr


@pytest.mark.parametrize("as_file", [False, True], ids=["directory", "file"])
def test_serve_passes_a_site_to_the_reader_composition(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    as_file: bool,
) -> None:
    folder = site_at(tmp_path)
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
        notebook: Path, **settings: Any
    ) -> AsyncGenerator[object]:
        seen.update(notebook=notebook, settings=settings)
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
            "--marimo",
            "uv run marimo",
            "--json",
            "--",
            "--headless",
        ],
    )

    assert result.exit_code == 0, result.output
    assert seen["notebook"] == target.resolve()
    assert seen["settings"] == {
        "command": ("uv", "run", "marimo"),
        "arguments": ("--headless",),
        "host": "127.0.0.1",
        "port": 0,
        "origin": None,
        "base": "",
        "password": None,
        "limit": 4,
        "idle": 600.0,
        "copy_limit": 1_000_000_000,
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


def test_site_targets_lists_notebooks_while_a_page_folder_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "site"
    folder.mkdir()
    (folder / "studio.toml").write_text(
        'title = "Site"\ndefault = "overview"\n'
        '[sources.sales]\nnotebook = "sales.py"\n'
        '[pages.overview]\ntitle = "Overview"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    result = CliRunner().invoke(cli, ["site", "targets", str(folder), "--json"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"schema": 1, "targets": [], "refused": []}
