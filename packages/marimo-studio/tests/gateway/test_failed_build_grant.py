"""Once a build settles, a page holds no capability its `view.toml` on disk
withholds, even when that build failed and the page keeps its publication.

The gateway serves a view of the development loop in front of a `FakeHost`,
as `marimo-studio open` does. An agent rewrites `view.toml` on disk, and the
loop builds it. The page's grant shows in the operations of its notebook
record and in what the gateway answers its requests.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx
import msgspec
import pytest

from marimo_studio._gateway.app import Gateway, ViewSite
from marimo_studio._gateway.protocol.grants import serves
from marimo_studio._host.grant import GRANTED_BY, Grant
from marimo_studio._protocol import workspace
from marimo_studio._workspace.config import load_studio
from marimo_studio._workspace_api.development import Development

from ..app_helpers import created_one_view
from ..asgi_client import client_for
from ..upstream.support import FakeHost, accepted_run
from ..workspace_api.support import build_completed, opening, until
from .asgi_support import redeem

pytestmark = pytest.mark.anyio

PORT = 49321
VIEW = "dashboard"
BROKEN = '<script type="module" src="./missing.js"></script>'
PAGE = {"Origin": f"http://127.0.0.1:{PORT}", "Sec-Fetch-Site": "same-origin"}


@dataclass
class Page:
    """A view page's session on its origin, and the loop that builds it."""

    http: httpx.AsyncClient
    development: Development
    manifest: Path
    notebook: str

    async def operations(self) -> list[str]:
        """The operations the page's catalog advertises on its notebook."""
        path = f"/{VIEW}/api/marimo/v1/events"
        async with self.http.stream("GET", path, headers=PAGE) as response:
            assert response.status_code == 200
            async for line in response.aiter_lines():
                if line.startswith("data: ") and '"notebook":{' in line:
                    record = msgspec.json.decode(line[6:].encode())["notebook"]
                    return list(record["operations"])
        raise AssertionError("The catalog named no notebook")

    async def run(self, key: str) -> int:
        """The status the page's `runtime.run` request answers."""
        response = await self.http.post(
            f"/{VIEW}/api/marimo/v1/notebooks/{self.notebook}/runtime/runs",
            headers={**PAGE, "Idempotency-Key": key},
            json={"cells": [{"id": "cell-answer"}]},
        )
        return response.status_code

    async def write(
        self, manifest: str | None = None, *, break_page: bool = False
    ) -> workspace.Build:
        """Write `view.toml`, or a page entry whose script is missing, on
        disk as an agent does, and return the build that settles after."""
        async with self.development.feed.subscribe(
            None, self.development.snapshot
        ) as stream:
            opening(stream)
            if manifest is not None:
                self.manifest.write_text(manifest, encoding="utf-8")
            if break_page:
                entry = self.manifest.parent / "index.html"
                entry.write_text(
                    entry.read_text(encoding="utf-8").replace(
                        "</body>", f"{BROKEN}</body>"
                    ),
                    encoding="utf-8",
                )
            await self.development.refresh()
            events = await until(stream, build_completed(VIEW))
        return msgspec.convert(events[-1].data["build"], type=workspace.Build)


@asynccontextmanager
async def opened(tmp_path: Path, notebook_path: Path) -> AsyncGenerator[Page]:
    """The starter view of `notebook_path`, granted `run`, `controls`, and
    `values`, open on its origin. The host accepts every run it forwards."""
    created_one_view(notebook_path)
    manifest = load_studio(notebook_path).views[VIEW].root / "view.toml"
    async with (
        FakeHost(tmp_path / "host") as fake,
        Development(notebook_path) as development,
    ):
        notebook = fake.add_notebook("analysis.py", ("answer",))
        fake.reply("POST", f"/notebooks/{notebook}/runtime/runs", 202, accepted_run())
        gateway = Gateway(
            fake,
            offered=fake.project.operations,
            grant=Grant(serves(())),
            token="token",
            port=PORT,
            site=ViewSite(notebook, development, tmp_path),
        )
        origin = gateway.view(VIEW, PORT)
        async with client_for(origin, port=PORT) as (http, _):
            assert (await redeem(http, origin.launch_link())).status_code == 204
            yield Page(http, development, manifest, notebook)


def failed(build: workspace.Build) -> bool:
    return isinstance(build.state, workspace.BuildCompleted) and isinstance(
        build.state.outcome, workspace.BuildFailed
    )


async def test_a_failed_build_narrows_the_page_to_the_capabilities_on_disk(
    tmp_path: Path, notebook_path: Path
) -> None:
    async with opened(tmp_path, notebook_path) as page:
        before = await page.operations()
        ran = await page.run("before")
        build = await page.write(
            page.manifest.read_text().replace('"run", ', ""), break_page=True
        )
        after = await page.operations()
        refused = await page.run("after")

    assert "runtime.run" in before and ran == 202
    assert failed(build)
    assert set(before) - set(after) == set(before) & GRANTED_BY["run"]
    assert refused == 403


@pytest.mark.parametrize(
    "unreadable",
    [
        lambda content: content.replace('"run", ', "") + "\nunexpected_field = 1\n",
        lambda content: content.replace("capabilities = [", "capabilities = [["),
    ],
    ids=["unsupported field", "invalid TOML"],
)
async def test_a_manifest_studio_cannot_read_leaves_the_page_its_streams_alone(
    tmp_path: Path, notebook_path: Path, unreadable: Callable[[str], str]
) -> None:
    async with opened(tmp_path, notebook_path) as page:
        build = await page.write(unreadable(page.manifest.read_text()))
        after = await page.operations()
        refused = await page.run("after")

    assert failed(build)
    assert after == []
    assert refused == 403


async def test_a_failed_build_that_keeps_the_capabilities_keeps_the_grant(
    tmp_path: Path, notebook_path: Path
) -> None:
    async with opened(tmp_path, notebook_path) as page:
        before = await page.operations()
        build = await page.write(break_page=True)
        after = await page.operations()

    assert failed(build)
    assert after == before


async def test_a_build_that_publishes_again_restores_the_publication_s_grant(
    tmp_path: Path, notebook_path: Path
) -> None:
    async with opened(tmp_path, notebook_path) as page:
        original = page.manifest.read_text()
        await page.write(original + "\nunexpected_field = 1\n")
        narrowed = await page.operations()
        build = await page.write(original)
        restored = await page.operations()
        ran = await page.run("restored")

    assert narrowed == []
    assert isinstance(build.state, workspace.BuildCompleted)
    assert isinstance(build.state.outcome, workspace.BuildSucceeded)
    assert "runtime.run" in restored and ran == 202
