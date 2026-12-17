"""Studio never stops marimo: each failure leaves marimo serving and logs
one diagnostic."""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from starlette.applications import Starlette

from marimo_studio._marimo_server.compose import open_dock
from marimo_studio._marimo_server.dock import Dock
from marimo_studio.errors import ConfigurationError

from .support import (
    DOCUMENT,
    Fakes,
    SessionMode,
    dock_key,
    dock_over,
    exchange,
    serving,
)

pytestmark = pytest.mark.anyio


@pytest.fixture
def fakes(tmp_path: Path) -> Fakes:
    return Fakes({None: tmp_path / "analysis.py"})


async def test_marimo_serves_when_its_host_record_never_appears(
    monkeypatch: pytest.MonkeyPatch, fakes: Fakes, tmp_path: Path
) -> None:
    fakes.found = False
    reports: list[str] = []
    async with serving(monkeypatch, dock_over(fakes, tmp_path, reports)) as http:
        key = dock_key((await http.get("/")).text)
        answer = await exchange(http, key, wait=5)
        data = await http.get("/api/data")

    assert answer.json() == {
        "state": "failed",
        "message": "marimo published no host record for this server, so Studio "
        "cannot reach its notebooks",
    }
    assert data.status_code == 200
    assert len(reports) == 1


async def test_marimo_serves_when_studio_cannot_open_a_notebook(
    monkeypatch: pytest.MonkeyPatch, fakes: Fakes, tmp_path: Path
) -> None:
    fakes.failure = ConfigurationError("view.toml names no provider")
    reports: list[str] = []
    async with serving(monkeypatch, dock_over(fakes, tmp_path, reports)) as http:
        key = dock_key((await http.get("/")).text)
        first = await exchange(http, key)
        second = await exchange(http, key)
        data = await http.get("/api/data")

    assert first.json() == {"state": "failed", "message": "view.toml names no provider"}
    assert second.json()["state"] == "failed"
    assert data.status_code == 200
    assert (
        reports[0] == "Studio could not serve analysis.py: view.toml names no provider"
    )


async def test_marimo_serves_when_the_dock_cannot_open(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    @asynccontextmanager
    async def broken(_app: Starlette) -> AsyncGenerator[Dock | None]:
        raise OSError("no loopback port left")
        yield None

    with caplog.at_level(logging.WARNING, logger="marimo_studio"):
        async with serving(monkeypatch, broken) as http:
            document = await http.get("/")

    assert document.text == DOCUMENT
    assert [record.message for record in caplog.records] == [
        "Studio could not start inside marimo's editor"
    ]


async def test_marimo_stops_when_studio_fails_to_stop(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    @asynccontextmanager
    async def stuck(_app: Starlette) -> AsyncGenerator[Dock | None]:
        yield None
        raise OSError("a socket would not close")

    with caplog.at_level(logging.WARNING, logger="marimo_studio"):
        async with serving(monkeypatch, stuck) as http:
            await http.get("/")

    assert [record.message for record in caplog.records] == [
        "Studio did not stop cleanly"
    ]


async def test_studio_without_marimos_credential_logs_one_notice(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    monkeypatch.delenv("MARIMO_STUDIO_UPSTREAM", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    with caplog.at_level(logging.WARNING, logger="marimo_studio"):
        async with serving(monkeypatch, open_dock) as http:
            document = await http.get("/")

    assert "data-marimo-studio-dock" in document.text
    assert [record.message for record in caplog.records] == [
        "Studio cannot read marimo's editor credential, so views in marimo's "
        "editor show their controls read-only."
    ]


async def test_marimo_run_serves_its_apps_without_studio(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    monkeypatch.delenv("MARIMO_STUDIO_UPSTREAM", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    with caplog.at_level(logging.DEBUG, logger="marimo_studio"):
        async with serving(monkeypatch, open_dock, mode=SessionMode.RUN) as http:
            document = await http.get("/")
            script = await http.get("/_studio/dock.js")

    assert document.text == DOCUMENT
    assert script.status_code == 404
    assert caplog.records == []
