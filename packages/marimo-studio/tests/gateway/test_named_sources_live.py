"""Read a notebook on a running marimo host through a page of a workspace."""

from __future__ import annotations

import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import httpx
import pytest

from marimo_studio import _composition
from marimo_studio._protocol import protocol
from marimo_studio._serving import serving
from marimo_studio._upstream.connection import start_upstream
from marimo_studio._upstream.discovery import targets
from marimo_studio._upstream.port import Launch
from marimo_studio.errors import ConfigurationError

from ..live_support import MARIMO, SMALL, environment
from .asgi_support import redeem
from .test_serving import opening

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.marimo_host,
    pytest.mark.xdist_group("marimo-host"),
    pytest.mark.skipif(os.name != "posix", reason="live hosts are verified on POSIX"),
]


async def source_notebook(http: httpx.AsyncClient, alias: str) -> protocol.Notebook:
    async with http.stream(
        "GET", f"/results/sources/{alias}/api/marimo/v1/events"
    ) as response:
        assert response.status_code == 200, await response.aread()
        frames = await opening(response)
    (notebook,) = [
        frame.decode(protocol.NotebookMessage).notebook
        for frame in frames
        if frame.event == "notebook"
    ]
    return notebook


@pytest.fixture
def course(tmp_path: Path) -> Path:
    root = tmp_path / "course"
    page = root / "views" / "results"
    page.mkdir(parents=True)
    (root / "studio.toml").write_text(
        'title = "Lab"\ndefault = "results"\n[sources.lab]\nnotebook = "data.py"\n'
    )
    (root / "data.py").write_text(SMALL)
    (page / "view.toml").write_text(
        'schema = 2\nprovider = "marimo-studio/vanilla"\n'
        "[sources.lab]\ncapabilities = []\n"
    )
    (page / "index.html").write_text(
        "<!doctype html><html><head><title>Results</title></head>"
        '<body><main id="app-shell">'
        '<marimo-cell name="lab:answer"></marimo-cell>'
        "</main></body></html>"
    )
    return root


async def test_a_page_without_capabilities_leaves_the_authors_host_alone(
    course: Path,
    tmp_path: Path,
) -> None:
    env = environment(tmp_path / "state")
    async with start_upstream(course / "data.py", Launch(MARIMO, environment=env)) as (
        host,
        ids,
    ):
        (target,) = await targets(env)
        async with _composition.compose_host(
            course,
            Launch(MARIMO, environment=env),
            serve=serving,
            attach={"lab": target.ref},
        ) as opened:
            origin = opened.views[0].origin
            async with httpx.AsyncClient(
                base_url=origin,
                trust_env=False,
                headers={"Origin": origin, "Sec-Fetch-Site": "same-origin"},
            ) as http:
                await redeem(http, opened.views[0].url)
                api = "/results/sources/lab/api/marimo/v1"
                notebook = await source_notebook(http, "lab")
                assert notebook.id == target.ref.notebook_id
                assert "runtime.start" not in notebook.operations
                assert "studio.value.read" not in notebook.operations
                refused = await http.put(
                    f"{api}/notebooks/{notebook.id}/runtime", json={}
                )
                assert refused.status_code == 403
        assert not (await host.notebook(ids[0])).messages(
            "runtime", protocol.RuntimeMessage
        )
        assert list(await targets(env)) == [target]
    assert not await targets(env)


async def test_a_page_reads_a_notebook_another_studio_serves(
    course: Path, tmp_path: Path
) -> None:
    env = environment(tmp_path / "state")
    # The notebook has a Studio of its own, and the page only names it.
    authored = (course / "data.py").rename(tmp_path / "data.py")
    config = course / "studio.toml"
    config.write_text(config.read_text().replace('notebook = "data.py"\n', ""))
    async with _composition.compose_host(
        authored, Launch(MARIMO, environment=env), serve=serving
    ) as inner:
        assert inner.record is not None
        inner.record.write()
        host_id = inner.record.path.stem
        (target,) = [item for item in await targets(env) if item.ref.host_id == host_id]
        async with _composition.compose_host(
            course,
            Launch(MARIMO, environment=env),
            serve=serving,
            attach={"lab": target.ref},
        ) as opened:
            origin = opened.views[0].origin
            async with httpx.AsyncClient(
                base_url=origin,
                trust_env=False,
                headers={"Origin": origin, "Sec-Fetch-Site": "same-origin"},
            ) as http:
                await redeem(http, opened.views[0].url)
                notebook = await source_notebook(http, "lab")
                assert "studio.value.read" not in notebook.operations
                response = await http.get(
                    f"/results/sources/lab/api/marimo/v1/notebooks/{notebook.id}/studio/values/answer"
                )
                assert response.status_code == 403


async def test_author_selects_between_hosts_serving_the_same_file(
    course: Path, tmp_path: Path
) -> None:
    env = environment(tmp_path / "state")
    notebook = course / "data.py"
    async with (
        start_upstream(notebook, Launch(MARIMO, environment=env)),
        start_upstream(notebook, Launch(MARIMO, environment=env)),
    ):
        options = await targets(env)
        assert len(options) == 2
        with pytest.raises(
            ConfigurationError, match="2 running marimo hosts"
        ) as refused:
            async with _composition.compose_host(
                course, Launch(MARIMO, environment=env), serve=serving
            ):
                pytest.fail("Selected a host without a binding")
        for target in options:
            assert f"--attach lab={target.ref}" in str(refused.value)
        selected = options[1]
        async with _composition.compose_host(
            course,
            Launch(MARIMO, environment=env),
            serve=serving,
            attach={"lab": selected.ref},
        ) as opened:
            origin = opened.views[0].origin
            async with httpx.AsyncClient(
                base_url=origin,
                trust_env=False,
                headers={"Origin": origin, "Sec-Fetch-Site": "same-origin"},
            ) as http:
                await redeem(http, opened.views[0].url)
                assert (
                    await source_notebook(http, "lab")
                ).id == selected.ref.notebook_id
        assert set(await targets(env)) == set(options)


async def test_directory_host_exposes_distinct_notebooks_to_one_page(
    course: Path, tmp_path: Path
) -> None:
    env = environment(tmp_path / "state")
    (course / "theory.py").write_text(SMALL)
    config = course / "studio.toml"
    config.write_text(config.read_text() + '[sources.theory]\nnotebook = "theory.py"\n')
    manifest = course / "views/results/view.toml"
    manifest.write_text(
        manifest.read_text() + '[sources.theory]\ncapabilities = ["run"]\n'
    )
    async with start_upstream(course, Launch(MARIMO, environment=env)) as (host, ids):
        assert len(ids) == 2
        async with _composition.compose_host(
            course, Launch(MARIMO, environment=env), serve=serving
        ) as opened:
            origin = opened.views[0].origin
            async with httpx.AsyncClient(
                base_url=origin,
                trust_env=False,
                headers={"Origin": origin, "Sec-Fetch-Site": "same-origin"},
            ) as http:
                await redeem(http, opened.views[0].url)
                lab = await source_notebook(http, "lab")
                theory = await source_notebook(http, "theory")
                assert lab.id == await host.resolve(course / "data.py")
                assert theory.id == await host.resolve(course / "theory.py")
                assert lab.id != theory.id
                assert "runtime.run" not in lab.operations
                assert "runtime.run" in theory.operations
                wrong = f"/results/sources/lab/api/marimo/v1/notebooks/{theory.id}"
                assert (await http.get(f"{wrong}/events")).status_code == 404
        assert len(await targets(env)) == 2


@asynccontextmanager
async def browser(link: str) -> AsyncGenerator[httpx.AsyncClient]:
    """A page of `link`'s origin, with the session its key establishes."""
    origin = str(httpx.URL(link).copy_with(path="/", query=None, fragment=None))
    async with httpx.AsyncClient(
        base_url=origin,
        trust_env=False,
        headers={"Origin": origin.rstrip("/"), "Sec-Fetch-Site": "same-origin"},
    ) as http:
        await redeem(http, link)
        yield http


async def notebooks_of(shell: httpx.AsyncClient) -> dict[str | None, dict[str, Any]]:
    response = await shell.get("/api/sources")
    response.raise_for_status()
    return {source["name"]: source for source in response.json()["sources"]}


async def served(page: httpx.AsyncClient, name: str) -> protocol.Notebook:
    """The notebook a page reads as `name`, once its view grants it."""
    path = f"/results/sources/{name}/api/marimo/v1/events"
    with anyio.fail_after(20):
        while True:
            async with page.stream("GET", path) as stream:
                if stream.status_code != 404:
                    assert stream.status_code == 200, await stream.aread()
                    break
            await anyio.sleep(0.1)
    return await source_notebook(page, name)


async def test_an_open_workspace_reads_a_notebook_added_on_disk(
    course: Path, tmp_path: Path
) -> None:
    env = environment(tmp_path / "state")
    theory = course / "theory.py"
    theory.write_text(SMALL)
    async with (
        start_upstream(course, Launch(MARIMO, environment=env)) as (host, _),
        _composition.compose_host(
            course, Launch(MARIMO, environment=env), serve=serving
        ) as opened,
        browser(opened.views[0].url) as page,
        browser(opened.studio or "") as shell,
    ):
        lab = await source_notebook(page, "lab")
        config = course / "studio.toml"
        config.write_text(
            config.read_text() + '[sources.theory]\nnotebook = "theory.py"\n'
        )
        with anyio.fail_after(15):
            while "theory" not in await notebooks_of(shell):
                await anyio.sleep(0.1)
        path = "/results/sources/theory/api/marimo/v1/events"
        assert (await page.get(path)).status_code == 404
        manifest = course / "views/results/view.toml"
        manifest.write_text(
            manifest.read_text() + '[sources.theory]\ncapabilities = ["run"]\n'
        )
        added = await served(page, "theory")
        assert added.id == await host.resolve(theory)
        assert "runtime.run" in added.operations
        assert (await source_notebook(page, "lab")).id == lab.id


async def test_the_shell_adds_a_notebook_that_runs_outside_the_folder(
    course: Path, tmp_path: Path
) -> None:
    env = environment(tmp_path / "state")
    elsewhere = tmp_path / "elsewhere" / "forecast.py"
    elsewhere.parent.mkdir()
    elsewhere.write_text(SMALL)
    launch = Launch(MARIMO, environment=env)
    config = course / "studio.toml"
    async with (
        start_upstream(elsewhere, launch) as (host, (forecast,)),
        _composition.compose_host(course, launch, serve=serving) as opened,
        browser(opened.views[0].url) as page,
        browser(opened.studio or "") as shell,
    ):
        listed = (await shell.get("/api/sources")).json()
        (offered,) = listed["available"]
        assert offered["path"] == str(elsewhere)
        # Studio started `lab`, so its editor opens through the shell alone.
        editor = {item["name"]: item for item in listed["sources"]}["lab"]["editor"]
        assert (await shell.get(editor)).status_code == 302

        workspace = (await shell.get("/api/workspace")).json()
        body = {"name": "forecast", "attach": offered["attach"]}
        stale = await shell.post(
            "/api/sources",
            json=body,
            headers={"If-Match": "stale", "Idempotency-Key": "k-1"},
        )
        assert stale.status_code == 412
        added = await shell.post(
            "/api/sources",
            json=body,
            headers={"If-Match": workspace["etag"], "Idempotency-Key": "k-2"},
        )
        assert added.status_code == 204, added.text
        assert "[sources.forecast]" in config.read_text()
        assert str(elsewhere) not in config.read_text()
        found = (await notebooks_of(shell))["forecast"]
        assert (found["status"], found["editor"]) == ("connected", None)

        manifest = course / "views/results/view.toml"
        manifest.write_text(
            manifest.read_text() + '[sources.forecast]\ncapabilities = ["values"]\n'
        )
        assert (await served(page, "forecast")).id == forecast
        assert await host.resolve(elsewhere) == forecast
