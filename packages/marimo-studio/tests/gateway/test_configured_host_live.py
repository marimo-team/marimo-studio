"""Build a site over a notebook on a host that configuration names by URL.

The host here is a marimo host behind a proxy that serves its API below
`/hub/api/host/v1` and accepts a bearer token of its own, as a notebook hub
in front of marimo does. Studio finds it through `studio.toml` alone: the
proxy publishes no discovery record, and Studio's state directory holds none.
"""

from __future__ import annotations

import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import anyio
import httpx
import pytest
from marimo_export.host import discover_hosts, hosts_directory

from marimo_studio import _composition
from marimo_studio._gateway.listeners import loopback_socket
from marimo_studio._gateway.startup import OpenRun, Ran
from marimo_studio._protocol import protocol
from marimo_studio._serving import serving
from marimo_studio._upstream.connection import start_upstream
from marimo_studio._upstream.port import UpstreamHost
from marimo_studio.errors import ConfigurationError

from ..live_support import MARIMO, SMALL, environment
from .test_site_live import source_notebook

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.marimo_host,
    pytest.mark.xdist_group("marimo-host"),
    pytest.mark.skipif(os.name != "posix", reason="live hosts are verified on POSIX"),
]

BASE = "/hub/api/host/v1"
TOKEN = "hub-token"
_DROPPED = {b"host", b"authorization", b"content-length", b"connection"}


class Proxy:
    """Serve the host API at `upstream` below `BASE`, for bearer `TOKEN`."""

    def __init__(self, upstream: str, token: str) -> None:
        self._upstream = upstream.rstrip("/")
        self._token = token
        self._http = httpx.AsyncClient(trust_env=False, timeout=None)

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "lifespan":
            while (await receive())["type"] != "lifespan.shutdown":
                await send({"type": "lifespan.startup.complete"})
            await self._http.aclose()
            await send({"type": "lifespan.shutdown.complete"})
            return
        headers = dict(scope["headers"])
        if not scope["path"].startswith(BASE + "/"):
            await self._answer(send, 404)
            return
        if headers.get(b"authorization") != f"Bearer {TOKEN}".encode():
            await self._answer(send, 401)
            return
        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        forwarded: list[tuple[str, str]] = [
            (name.decode(), value.decode())
            for name, value in scope["headers"]
            if name not in _DROPPED
        ]
        forwarded.append(("Authorization", f"Bearer {self._token}"))
        request = self._http.build_request(
            scope["method"],
            self._upstream + scope["path"].removeprefix(BASE),
            params=scope["query_string"].decode(),
            headers=forwarded,
            content=body,
        )
        response = await self._http.send(request, stream=True)
        async with anyio.create_task_group() as tasks:

            async def disconnected() -> None:
                while (await receive())["type"] != "http.disconnect":
                    pass
                tasks.cancel_scope.cancel()

            tasks.start_soon(disconnected)
            try:
                await send(
                    {
                        "type": "http.response.start",
                        "status": response.status_code,
                        "headers": [
                            (name.encode(), value.encode())
                            for name, value in response.headers.multi_items()
                            if name.lower() not in {"content-length", "connection"}
                        ],
                    }
                )
                async for chunk in response.aiter_raw():
                    await send(
                        {"type": "http.response.body", "body": chunk, "more_body": True}
                    )
                await send({"type": "http.response.body", "body": b""})
            finally:
                await response.aclose()
                tasks.cancel_scope.cancel()

    @staticmethod
    async def _answer(send, status: int) -> None:
        body = (
            b'{"type":"urn:marimo:problem:unauthorized","title":"Unauthorized",'
            b'"status":401}'
            if status == 401
            else b""
        )
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [(b"content-type", b"application/problem+json")],
            }
        )
        await send({"type": "http.response.body", "body": body})


@dataclass(frozen=True)
class Remote:
    url: str
    notebook_id: str
    host: UpstreamHost


@asynccontextmanager
async def remote_host(notebook: Path, state: Path) -> AsyncGenerator[Remote]:
    """A marimo host for `notebook`, reached only through the proxy."""
    env = environment(state)
    async with start_upstream(
        notebook, command=MARIMO, environment=env, copy=False
    ) as (host, ids):
        (record,) = discover_hosts(directory=hosts_directory(env))
        sock = loopback_socket()
        async with serving(Proxy(record.url, record.token), sock):
            port = sock.getsockname()[1]
            yield Remote(f"http://127.0.0.1:{port}{BASE}", ids[0], host)


async def read_answer(opened: _composition.SiteAssembly, remote: Remote) -> bytes:
    """The page's `answer` value, once the notebook has run."""
    origin = opened.views[0].origin
    async with httpx.AsyncClient(
        base_url=origin,
        trust_env=False,
        timeout=60,
        headers={"Origin": origin, "Sec-Fetch-Site": "same-origin"},
    ) as http:
        await _composition._open_session(http, opened.url)
        notebook = await source_notebook(http, "lab")
        assert notebook.id == remote.notebook_id
        assert "studio.value.read" in notebook.operations
        read = (
            f"/results/sources/lab/api/marimo/v1/notebooks/{notebook.id}"
            "/studio/values/answer"
        )
        with anyio.fail_after(120):
            while True:
                answer = await http.get(read, params={"accept": "application/json"})
                if answer.status_code == 200:
                    return answer.content
                await anyio.sleep(0.2)


@pytest.fixture
def site(tmp_path: Path) -> Path:
    root = tmp_path / "course"
    page = root / "views" / "results"
    page.mkdir(parents=True)
    (tmp_path / "data.py").write_text(SMALL)
    (page / "view.toml").write_text(
        'schema = 2\nprovider = "marimo-studio/vanilla"\n'
        '[sources.lab]\ncapabilities = ["values"]\n'
        '[sources.lab.values.answer]\nvariable = "value"\n'
    )
    (page / "index.html").write_text(
        "<!doctype html><html><head><title>Results</title></head>"
        '<body><main id="app-shell">'
        '<span mo-source="lab" mo-value="answer"></span>'
        "</main></body></html>"
    )
    return root


def configure(site: Path, remote: Remote) -> None:
    (site / "studio.toml").write_text(
        'title = "Lab"\ndefault = "results"\n'
        f'[sources.lab]\nhost = "hub"\nnotebook_id = "{remote.notebook_id}"\n'
        '[pages.results]\ntitle = "Results"\n'
        f'[hosts.hub]\nurl = "{remote.url}"\ntoken_env = "HUB_TOKEN"\n'
    )


async def test_a_site_reads_values_from_a_host_configured_by_url(
    site: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with remote_host(tmp_path / "data.py", tmp_path / "remote") as remote:
        configure(site, remote)
        monkeypatch.setenv("HUB_TOKEN", TOKEN)
        # Other hosts on this machine may be discovered beside the hub.
        probed = await _composition.site_targets(site)
        assert [
            (item.host_id, item.notebook_id)
            for item in probed.targets
            if item.host_id == "hub"
        ] == [("hub", remote.notebook_id)]
        assert probed.refused == {}
        # The host's own client runs the notebook, and Studio leaves the
        # runtime it attaches to as it is.
        assert isinstance(
            await OpenRun(remote.host, protocol.NotebookId(remote.notebook_id)).run(),
            Ran,
        )
        env = {**environment(tmp_path / "studio"), "HUB_TOKEN": TOKEN}
        async with _composition.compose_site(
            site, command=MARIMO, serve=serving, environment=env
        ) as opened:
            answer = await read_answer(opened, remote)
        assert b"42" in answer
        assert TOKEN not in answer.decode()


async def test_decide_starts_and_runs_a_notebook_on_a_configured_host(
    site: Path, tmp_path: Path
) -> None:
    async with remote_host(tmp_path / "data.py", tmp_path / "remote") as remote:
        configure(site, remote)
        env = {**environment(tmp_path / "studio"), "HUB_TOKEN": TOKEN}
        async with _composition.compose_site(
            site,
            command=MARIMO,
            serve=serving,
            environment=env,
            decisions={"lab": {"environment": "current"}},
        ) as opened:
            assert b"42" in await read_answer(opened, remote)


async def test_a_refused_token_names_the_host_and_its_fix(
    site: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with remote_host(tmp_path / "data.py", tmp_path / "remote") as remote:
        configure(site, remote)
        monkeypatch.setenv("HUB_TOKEN", "stale-token")
        probed = await _composition.site_targets(site)
        assert not [item for item in probed.targets if item.host_id == "hub"]
        assert probed.refused == {"hub": "unauthorized"}
        assert probed.causes["hub"].startswith(f"{remote.url} answered: 401")
        env = {**environment(tmp_path / "studio"), "HUB_TOKEN": "stale-token"}
        with pytest.raises(ConfigurationError, match="refused Studio's bearer token"):
            async with _composition.compose_site(
                site, command=MARIMO, serve=serving, environment=env
            ):
                pytest.fail("The site opened with a refused token")
