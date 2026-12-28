"""Read a notebook on a host the workspace names by address.

The host here is a marimo host behind a proxy that serves its API below
`/hub/api/host/v1` and accepts a bearer token of its own, as a notebook hub
in front of marimo does. Studio finds it through the workspace's configuration
alone: the proxy publishes no discovery record, and Studio's state directory
holds none.
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncGenerator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import anyio
import httpx
import pytest
from marimo_export import open_recording
from marimo_export.host import discover_hosts, hosts_directory

from marimo_studio import _composition
from marimo_studio._gateway.listeners import loopback_socket
from marimo_studio._gateway.startup import OpenRun, Ran
from marimo_studio._protocol import protocol
from marimo_studio._serving import serving
from marimo_studio._upstream.connection import start_upstream
from marimo_studio._upstream.port import Launch, UpstreamHost
from marimo_studio._views.create import create_view
from marimo_studio._workspace.config import load_studio
from marimo_studio.authoring import open_workspace
from marimo_studio.errors import ConfigurationError

from ..helpers import replace_app_shell, update_notebook_config
from ..live_support import MARIMO, SMALL, environment
from .asgi_support import redeem
from .test_serving import opening
from .test_source_open_live import shell_at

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
    """Serve the host API at `upstream` below `BASE`, for bearer `accepts`.
    `refused` counts the requests with another token."""

    accepts = TOKEN
    refused = 0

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
        if headers.get(b"authorization") != f"Bearer {self.accepts}".encode():
            self.refused += 1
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
    notebook_id: protocol.NotebookId
    host: UpstreamHost
    proxy: Proxy

    async def run(self) -> None:
        """Run the notebook as its author does."""
        assert isinstance(await OpenRun(self.host, self.notebook_id).run(), Ran)


@pytest.fixture
async def remote(tmp_path: Path) -> AsyncGenerator[Remote]:
    """A marimo host on "another machine", reached only through the proxy."""
    notebook = tmp_path / "remote" / "rates.py"
    notebook.parent.mkdir()
    notebook.write_text(SMALL.replace("40 + 2", "5 + 2"), encoding="utf-8")
    env = environment(tmp_path / "remote-state")
    async with start_upstream(notebook, Launch(MARIMO, environment=env)) as (host, ids):
        (record,) = discover_hosts(directory=hosts_directory(env))
        sock = loopback_socket()
        proxy = Proxy(record.url, record.token)
        async with serving(proxy, sock):
            port = sock.getsockname()[1]
            yield Remote(f"http://127.0.0.1:{port}{BASE}", ids[0], host, proxy)


@pytest.fixture
def notebook(tmp_path: Path, remote: Remote) -> Path:
    """A notebook whose view also reads `rates`, which runs on the hub."""
    notebook = tmp_path / "work" / "analysis.py"
    notebook.parent.mkdir()
    notebook.write_text(SMALL, encoding="utf-8")
    create_view(notebook, "report")

    def declare(config) -> None:
        config["sources"] = {"rates": {"attach": f"hub/{remote.notebook_id}"}}
        config["hosts"] = {"hub": {"url": remote.url, "token_env": "HUB_TOKEN"}}

    update_notebook_config(notebook, declare)
    view = load_studio(notebook).view("report")
    with view.manifest.open("a", encoding="utf-8") as manifest:
        manifest.write('\n[sources.rates]\ncapabilities = ["values"]\n')
    document = view.root / "index.html"
    shell = '<b mo-value="value"></b><b mo-value="rates:value"></b>'
    document.write_text(
        replace_app_shell(document.read_text(encoding="utf-8"), shell),
        encoding="utf-8",
    )
    return notebook


def launch(tmp_path: Path, token: str = TOKEN) -> Launch:
    env = {**environment(tmp_path / "state"), "HUB_TOKEN": token}
    return Launch(MARIMO, environment=env)


@asynccontextmanager
async def page_of(assembly: _composition.Assembly) -> AsyncGenerator[httpx.AsyncClient]:
    (view,) = assembly.views
    async with httpx.AsyncClient(
        base_url=view.origin,
        trust_env=False,
        timeout=60,
        headers={"Origin": view.origin, "Sec-Fetch-Site": "same-origin"},
    ) as http:
        await redeem(http, view.url)
        yield http


async def read(http: httpx.AsyncClient, below: str) -> bytes:
    """The page's `value` from the notebook that answers at `below`."""
    api = f"/report/{below}api/marimo/v1"
    async with http.stream("GET", f"{api}/events") as response:
        assert response.status_code == 200, await response.aread()
        frames = await opening(response)
    (notebook,) = [
        frame.decode(protocol.NotebookMessage).notebook
        for frame in frames
        if frame.event == "notebook"
    ]
    with anyio.fail_after(120):
        while True:
            answer = await http.get(
                f"{api}/notebooks/{notebook.id}/studio/values/value",
                params={"accept": "application/json"},
            )
            if answer.status_code == 200:
                return answer.content
            await anyio.sleep(0.2)


async def test_a_page_reads_a_notebook_on_another_machine_beside_its_own(
    notebook: Path, remote: Remote, tmp_path: Path
) -> None:
    await remote.run()

    async with (
        _composition.compose_host(
            notebook, launch(tmp_path), serve=serving
        ) as assembly,
        page_of(assembly) as http,
    ):
        assert str(assembly.attached["rates"]) == f"hub/{remote.notebook_id}"
        assert assembly.limits == {
            "rates": "Pages cannot change controls or show files that outputs link "
            "to. The host offers Studio no operation for it and no access as "
            "marimo's editor."
        }
        own, other = await read(http, ""), await read(http, "sources/rates/")

    assert b"42" in own
    assert b"7" in other
    assert TOKEN.encode() not in own + other


async def test_a_page_follows_a_notebook_its_author_runs_on_a_named_host(
    notebook: Path, remote: Remote, tmp_path: Path
) -> None:
    async with (
        _composition.compose_host(
            notebook, launch(tmp_path), serve=serving
        ) as assembly,
        page_of(assembly) as http,
    ):
        assert assembly.lacking["rates"] == "results"
        assert "rates" not in assembly.opened
        before = await remote.host.notebook(remote.notebook_id)
        assert before.messages("runtime", protocol.RuntimeMessage) == ()

        await remote.run()
        assert b"7" in await read(http, "sources/rates/")


async def test_a_page_reads_a_named_host_again_once_its_token_file_changes(
    notebook: Path, remote: Remote, tmp_path: Path
) -> None:
    await remote.run()
    token = tmp_path / "token"
    token.write_text(TOKEN, encoding="utf-8")

    def keep(config) -> None:
        config["hosts"] = {"hub": {"url": remote.url, "token_file": str(token)}}

    update_notebook_config(notebook, keep)
    api = "/report/sources/rates/api/marimo/v1"
    async with (
        _composition.compose_host(
            notebook, launch(tmp_path), serve=serving
        ) as assembly,
        page_of(assembly) as http,
    ):
        assert b"7" in await read(http, "sources/rates/")

        remote.proxy.accepts = "rotated"
        # The page asks as it reconnects, and each answer lets it ask again.
        answers = [await http.get(f"{api}/events") for _ in range(4)]
        refused = remote.proxy.refused
        await anyio.sleep(1)
        assert remote.proxy.refused == refused <= 2 * len(answers)
        assert {answer.status_code for answer in answers} == {502}
        assert {answer.json()["type"] for answer in answers} == {
            "urn:marimo-studio:problem:host-unauthorized"
        }
        assert assembly.alive()

        token.write_text("rotated", encoding="utf-8")
        assert b"7" in await read(http, "sources/rates/")


async def test_a_new_address_of_a_named_host_asks_to_reopen_the_workspace(
    notebook: Path, remote: Remote, tmp_path: Path
) -> None:
    await remote.run()

    def move(config) -> None:
        config["hosts"]["hub"]["url"] = "http://127.0.0.1:9/elsewhere"

    async with (
        _composition.compose_host(
            notebook, launch(tmp_path), serve=serving
        ) as assembly,
        page_of(assembly) as http,
    ):
        assert b"7" in await read(http, "sources/rates/")
        update_notebook_config(notebook, move)
        with anyio.fail_after(30):
            while True:
                async with http.stream(
                    "GET", "/report/sources/rates/api/marimo/v1/events"
                ) as answer:
                    if answer.status_code == 409:
                        await answer.aread()
                        break
                await anyio.sleep(0.2)

    assert "notebook 'rates' changed. Reopen the workspace" in answer.json()["detail"]


@pytest.mark.parametrize("viewed", [True, False], ids=["with a view", "without one"])
async def test_a_host_named_while_studio_is_open_lists_its_notebooks(
    remote: Remote, tmp_path: Path, viewed: bool
) -> None:
    notebook = tmp_path / "work" / "analysis.py"
    notebook.parent.mkdir()
    header = '# /// script\n# dependencies = ["marimo"]\n# ///\n'
    notebook.write_text(f"{header}\n{SMALL}", encoding="utf-8")
    if viewed:
        create_view(notebook, "report")
    hosts = "" if viewed else '# [tool.marimo-studio]\n# default = "report"\n'
    hosts += "".join(
        f'# [tool.marimo-studio.hosts.{name}]\n# url = "{remote.url}"\n'
        f'# token_env = "{name.upper()}_TOKEN"\n'
        for name in ("hub", "old")
    )
    environ = {**environment(tmp_path / "state"), "HUB_TOKEN": TOKEN, "OLD_TOKEN": "x"}
    async with (
        _composition.compose_host(
            notebook, Launch(MARIMO, environment=environ), serve=serving
        ) as assembly,
        shell_at(assembly.studio) as shell,
    ):
        assert (await shell.http.get("/api/sources")).json()["available"] == []
        source = notebook.read_text(encoding="utf-8")
        notebook.write_text(
            source.replace("# ///\n", f"{hosts}# ///\n", 1), encoding="utf-8"
        )
        with anyio.fail_after(30):
            while not (listed := (await shell.http.get("/api/sources")).json())[
                "available"
            ]:
                await anyio.sleep(0.2)
        attach = f"hub/{remote.notebook_id}"
        etag = (await shell.http.get("/api/workspace")).json()["etag"]
        added = await shell.http.post(
            "/api/sources",
            json={"name": "rates", "attach": attach},
            headers={"If-Match": etag, "Idempotency-Key": "add"},
        )

    assert [item["attach"] for item in listed["available"]] == [attach]
    assert listed["unanswered"] == [
        {
            "name": "old",
            "reason": "Host 'old' refused Studio's token. Check the one in OLD_TOKEN.",
        }
    ]
    # A notebook joins the workspace once it has a view to show it.
    assert added.status_code == (204 if viewed else 409), added.text


async def test_an_export_and_a_runtime_check_read_a_named_host(
    notebook: Path, remote: Remote, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await remote.run()

    result = await _composition.export_views(
        notebook, tmp_path / "out", launch(tmp_path), view="report", force=False
    )
    state = open_recording(result.output / "sources/rates").state()
    assert json.loads(state.read("value", accept=["application/json"]).bytes) == 7

    environ = launch(tmp_path).environment
    assert environ is not None
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    report = await open_workspace(notebook).validate(
        level="runtime", marimo=list(MARIMO)
    )
    assert report.ok, report.to_dict()


async def test_readers_share_the_recording_of_a_named_host(
    notebook: Path, remote: Remote, tmp_path: Path
) -> None:
    def readers() -> AbstractAsyncContextManager[_composition.ReaderAssembly]:
        return _composition.compose_readers(
            notebook,
            launch(tmp_path),
            host="127.0.0.1",
            port=0,
            origin=None,
            base="",
            password=None,
            limit=1,
            idle=60,
            copy_limit=1_000_000_000,
        )

    await remote.run()
    with pytest.raises(ConfigurationError, match="needs its file"):
        async with readers():
            pytest.fail("Readers got a copy of a notebook on another machine")

    def share(config) -> None:
        config["sources"]["rates"]["delivery"] = "recorded"

    update_notebook_config(notebook, share)
    async with (
        readers() as served,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(served.gateway), base_url=served.url
        ) as http,
    ):
        page = await http.get(
            "/report/",
            headers={"Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "navigate"},
        )
        recording = await http.get(
            "/report/sources/rates/recording.json",
            headers={"Sec-Fetch-Site": "same-origin"},
        )

    assert page.status_code == 200
    assert recording.status_code == 200


async def test_a_refused_token_reads_the_same_wherever_it_shows(
    notebook: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    refused = "Host 'hub' refused Studio's token. Check the one in HUB_TOKEN."
    monkeypatch.setenv("HUB_TOKEN", "stale")

    (source,) = [
        item
        for item in (await _composition.notebook_results(notebook, {})).sources
        if item.name == "rates"
    ]
    with pytest.raises(ConfigurationError) as raised:
        async with _composition.compose_host(
            notebook, launch(tmp_path, "stale"), serve=serving
        ):
            pytest.fail("The workspace opened with a refused token")

    assert source.reason == refused
    assert refused in str(raised.value)
