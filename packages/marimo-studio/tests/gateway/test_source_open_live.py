"""An author opens a notebook without results in marimo, which runs it."""

from __future__ import annotations

import os
import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

import anyio
import httpx
import pytest

from marimo_studio._composition import compose_attached, compose_host
from marimo_studio._protocol import protocol
from marimo_studio._serving import serving
from marimo_studio._upstream.connection import start_upstream
from marimo_studio._upstream.port import Launch

from ..live_support import MARIMO, SMALL, environment
from .asgi_support import redeem

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.marimo_host,
    pytest.mark.xdist_group("marimo-host"),
    pytest.mark.skipif(os.name != "posix", reason="live hosts are verified on POSIX"),
]


class Shell:
    """The Studio shell's client of the workspace API."""

    def __init__(self, http: httpx.AsyncClient) -> None:
        self.http = http

    async def source(self, name: str | None = None) -> dict[str, Any]:
        answer = await self.http.get("/api/sources")
        answer.raise_for_status()
        sources = {source["name"]: source for source in answer.json()["sources"]}
        return sources[name]

    async def open(self, etag: str | None = None) -> httpx.Response:
        workspace = (await self.http.get("/api/workspace")).json()
        return await self.http.post(
            "/api/sources/open",
            json={"name": None},
            headers={
                "If-Match": etag or workspace["etag"],
                "Idempotency-Key": uuid4().hex,
            },
        )


@asynccontextmanager
async def shell_at(link: str | None) -> AsyncGenerator[Shell]:
    assert link is not None
    origin = str(httpx.URL(link).copy_with(path="/", fragment=None)).rstrip("/")
    headers = {"Origin": origin, "Sec-Fetch-Site": "same-origin"}
    async with httpx.AsyncClient(
        base_url=origin, trust_env=False, headers=headers, timeout=30
    ) as http:
        await redeem(http, link)
        yield Shell(http)


def recording_browser(tmp_path: Path) -> tuple[dict[str, str], Path]:
    """An environment whose browser writes the address it is asked to open."""
    opened = tmp_path / "opened.txt"
    script = tmp_path / "browser.py"
    script.write_text(
        f"#!{sys.executable}\nimport pathlib, sys\n"
        f"pathlib.Path({str(opened)!r}).write_text(sys.argv[1])\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return {**environment(tmp_path / "state"), "BROWSER": str(script)}, opened


async def written(path: Path) -> str:
    with anyio.fail_after(20):
        while not path.exists() or not path.read_text():
            await anyio.sleep(0.05)
    return path.read_text()


async def test_the_host_opens_a_notebook_without_results_and_keeps_its_token(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "small.py"
    notebook.write_text(SMALL)
    env, opened = recording_browser(tmp_path)
    launch = Launch(MARIMO, environment=env)
    async with (
        start_upstream(notebook, launch) as (host, (notebook_id,)),
        compose_host(notebook, launch, serve=serving) as assembly,
        shell_at(assembly.launch()) as shell,
    ):
        source = await shell.source()
        assert (source["results"], source["editor"]) == ("none", "closed")
        assert assembly.lacking == {None: "results"}
        assert (await shell.open("stale")).status_code == 412
        assert not opened.exists()

        answer = await shell.open()
        address = await written(opened)

        assert (answer.status_code, answer.json()) == (200, {"url": None})
        assert "small.py" in address and "access_token=" in address
        token = address.partition("access_token=")[2]
        assert (
            token
            not in str(answer.headers) + (await shell.http.get("/api/sources")).text
        )
        # Studio ran nothing. marimo runs the cells for the author.
        snapshot = await host.notebook(notebook_id)
        assert snapshot.messages("runtime", protocol.RuntimeMessage) == ()


async def test_studio_runs_nothing_in_marimos_editor(tmp_path: Path) -> None:
    notebook = tmp_path / "small.py"
    notebook.write_text(SMALL)
    launch = Launch(MARIMO, environment=environment(tmp_path / "state"))
    async with (
        start_upstream(notebook, launch) as (host, (notebook_id,)),
        compose_attached(notebook, host, serve=serving, framed_by=2718) as attached,
        shell_at(attached.launch("127.0.0.1")) as shell,
    ):
        source = await shell.source()
        assert (source["results"], source["editor"]) == ("none", "here")
        snapshot = await host.notebook(notebook_id)
        assert snapshot.messages("runtime", protocol.RuntimeMessage) == ()
