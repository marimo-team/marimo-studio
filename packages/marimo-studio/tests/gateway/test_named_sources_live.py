"""Read a notebook on a running marimo host through a page of a workspace."""

from __future__ import annotations

import os
from pathlib import Path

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
