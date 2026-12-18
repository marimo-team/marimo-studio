"""Observe a notebook on a running marimo host through a site's page."""

from __future__ import annotations

import os
from pathlib import Path

import anyio
import httpx
import pytest

from marimo_studio import _composition
from marimo_studio._protocol import protocol
from marimo_studio._serving import serving
from marimo_studio._upstream.connection import start_upstream
from marimo_studio._upstream.discovery import Probe
from marimo_studio._upstream.targets import targets
from marimo_studio.errors import ConfigurationError

from ..live_support import MARIMO, SMALL, environment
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
def observer(tmp_path: Path) -> Path:
    root = tmp_path / "course"
    page = root / "views" / "results"
    page.mkdir(parents=True)
    (root / "studio.toml").write_text(
        'title = "Lab"\ndefault = "results"\n'
        '[sources.lab]\nnotebook = "data.py"\nobserve = true\n'
        '[pages.results]\ntitle = "Results"\n'
    )
    (root / "data.py").write_text(SMALL)
    (page / "view.toml").write_text(
        'schema = 2\nprovider = "marimo-studio/vanilla"\n'
        '[sources.lab]\ncapabilities = ["run", "values", "controls"]\n'
    )
    (page / "index.html").write_text(
        "<!doctype html><html><head><title>Results</title></head>"
        '<body><main id="app-shell">'
        '<marimo-cell name="answer" source="lab"></marimo-cell>'
        "</main></body></html>"
    )
    return root


async def test_observe_requires_a_running_target(
    observer: Path, tmp_path: Path
) -> None:
    env = environment(tmp_path / "state")
    with pytest.raises(ConfigurationError, match="--bind lab"):
        async with _composition.compose_site(
            observer, command=MARIMO, environment=env, serve=serving
        ):
            pytest.fail("The site opened with a missing target")
    assert not await targets(env)


async def test_launch_rejects_a_rebound_notebook_during_discovery(
    observer: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = observer / "studio.toml"
    initial = config.read_text().replace("observe = true", "observe = false")
    config.write_text(initial)
    (observer / "other.py").write_text(SMALL)
    env = environment(tmp_path / "state")

    async def discover(*_args: object) -> Probe:
        config.write_text(initial.replace("data.py", "other.py"))
        return Probe(())

    monkeypatch.setattr(_composition, "probe", discover)
    with pytest.raises(ConfigurationError, match="Reopen the site"):
        async with _composition.compose_site(
            observer, command=MARIMO, environment=env, serve=serving
        ):
            pytest.fail("The site opened with a different source")


async def test_observer_cannot_start_a_kernel_on_the_authors_host(
    observer: Path,
    tmp_path: Path,
) -> None:
    env = environment(tmp_path / "state")
    async with start_upstream(
        observer / "data.py", command=MARIMO, environment=env, copy=False
    ) as (host, ids):
        (target,) = await targets(env)
        async with _composition.compose_site(
            observer,
            command=MARIMO,
            serve=serving,
            environment=env,
            bindings={"lab": (target.host_id, target.notebook_id)},
        ) as site:
            origin = site.views[0].origin
            async with httpx.AsyncClient(
                base_url=origin,
                trust_env=False,
                headers={"Origin": origin, "Sec-Fetch-Site": "same-origin"},
            ) as http:
                await _composition._open_session(http, site.url)
                api = "/results/sources/lab/api/marimo/v1"
                notebook = await source_notebook(http, "lab")
                assert notebook.id == target.notebook_id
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


async def test_observing_a_studio_gateway_excludes_reads_that_can_run_python(
    observer: Path, tmp_path: Path
) -> None:
    env = environment(tmp_path / "state")
    async with _composition.compose_host(
        observer / "data.py", command=MARIMO, environment=env, serve=serving
    ) as inner:
        inner.record.write()
        host_id = inner.record.path.stem
        (target,) = [item for item in await targets(env) if item.host_id == host_id]
        async with _composition.compose_site(
            observer,
            command=MARIMO,
            serve=serving,
            environment=env,
            bindings={"lab": (host_id, target.notebook_id)},
        ) as site:
            origin = site.views[0].origin
            async with httpx.AsyncClient(
                base_url=origin,
                trust_env=False,
                headers={"Origin": origin, "Sec-Fetch-Site": "same-origin"},
            ) as http:
                await _composition._open_session(http, site.url)
                notebook = await source_notebook(http, "lab")
                assert "studio.value.read" not in notebook.operations
                response = await http.get(
                    f"/results/sources/lab/api/marimo/v1/notebooks/{notebook.id}/studio/values/answer"
                )
                assert response.status_code == 403


async def test_author_selects_between_hosts_serving_the_same_file(
    observer: Path, tmp_path: Path
) -> None:
    env = environment(tmp_path / "state")
    notebook = observer / "data.py"
    async with (
        start_upstream(notebook, command=MARIMO, environment=env, copy=False),
        start_upstream(notebook, command=MARIMO, environment=env, copy=False),
    ):
        options = await targets(env)
        assert len(options) == 2
        with pytest.raises(ConfigurationError, match="Several hosts") as refused:
            async with _composition.compose_site(
                observer, command=MARIMO, environment=env, serve=serving
            ):
                pytest.fail("Selected a host without a binding")
        for target in options:
            assert f"--bind lab {target.host_id}" in str(refused.value)
        selected = options[1]
        async with _composition.compose_site(
            observer,
            command=MARIMO,
            serve=serving,
            environment=env,
            bindings={"lab": (selected.host_id, selected.notebook_id)},
        ) as site:
            origin = site.views[0].origin
            async with httpx.AsyncClient(
                base_url=origin,
                trust_env=False,
                headers={"Origin": origin, "Sec-Fetch-Site": "same-origin"},
            ) as http:
                await _composition._open_session(http, site.url)
                assert (await source_notebook(http, "lab")).id == selected.notebook_id
        assert set(await targets(env)) == set(options)


async def test_directory_host_exposes_distinct_notebooks_to_one_page(
    observer: Path, tmp_path: Path
) -> None:
    env = environment(tmp_path / "state")
    (observer / "theory.py").write_text(SMALL)
    config = observer / "studio.toml"
    config.write_text(config.read_text() + '[sources.theory]\nnotebook = "theory.py"\n')
    manifest = observer / "views/results/view.toml"
    manifest.write_text(
        manifest.read_text() + '[sources.theory]\ncapabilities = ["run"]\n'
    )
    async with start_upstream(
        observer, command=MARIMO, environment=env, copy=False
    ) as (host, ids):
        assert len(ids) == 2
        async with _composition.compose_site(
            observer, command=MARIMO, serve=serving, environment=env
        ) as site:
            origin = site.views[0].origin
            async with httpx.AsyncClient(
                base_url=origin,
                trust_env=False,
                headers={"Origin": origin, "Sec-Fetch-Site": "same-origin"},
            ) as http:
                await _composition._open_session(http, site.url)
                lab = await source_notebook(http, "lab")
                theory = await source_notebook(http, "theory")
                assert lab.id == await host.resolve(observer / "data.py")
                assert theory.id == await host.resolve(observer / "theory.py")
                assert lab.id != theory.id
                assert "runtime.run" not in lab.operations
                assert "runtime.run" in theory.operations
                wrong = f"/results/sources/lab/api/marimo/v1/notebooks/{theory.id}"
                assert (await http.get(f"{wrong}/events")).status_code == 404
        assert len(await targets(env)) == 2


async def test_running_site_serves_a_source_added_on_disk(
    observer: Path, tmp_path: Path
) -> None:
    env = environment(tmp_path / "state")
    theory = observer / "theory.py"
    theory.write_text(SMALL)
    async with (
        start_upstream(observer, command=MARIMO, environment=env, copy=False) as (
            host,
            _,
        ),
        _composition.compose_site(
            observer, command=MARIMO, serve=serving, environment=env
        ) as site,
    ):
        origin = site.views[0].origin
        shell = str(httpx.URL(site.studio).copy_with(path="/", fragment=None))
        async with (
            httpx.AsyncClient(
                base_url=origin,
                trust_env=False,
                headers={"Origin": origin, "Sec-Fetch-Site": "same-origin"},
            ) as page,
            httpx.AsyncClient(
                base_url=shell,
                trust_env=False,
                headers={"Origin": shell.rstrip("/"), "Sec-Fetch-Site": "same-origin"},
            ) as studio,
        ):
            await _composition._open_session(page, site.url)
            await _composition._open_session(studio, site.studio)
            lab = await source_notebook(page, "lab")
            config = observer / "studio.toml"
            config.write_text(
                config.read_text()
                + '[sources.theory]\nnotebook = "theory.py"\nobserve = true\n'
            )
            with anyio.fail_after(15):
                while True:
                    response = await studio.get("/api/sources")
                    response.raise_for_status()
                    if any(
                        source["alias"] == "theory"
                        for source in response.json()["sources"]
                    ):
                        break
                    await anyio.sleep(0.1)
            path = "/results/sources/theory/api/marimo/v1/events"
            assert (await page.get(path)).status_code == 404
            manifest = observer / "views/results/view.toml"
            manifest.write_text(
                manifest.read_text() + '[sources.theory]\ncapabilities = ["run"]\n'
            )
            with anyio.fail_after(20):
                while True:
                    async with page.stream("GET", path) as stream:
                        if stream.status_code != 404:
                            assert stream.status_code == 200, await stream.aread()
                            break
                    await anyio.sleep(0.1)
            added = await source_notebook(page, "theory")
            assert added.id == await host.resolve(theory)
            assert "runtime.run" not in added.operations
            assert (await source_notebook(page, "lab")).id == lab.id
