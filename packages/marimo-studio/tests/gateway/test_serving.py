"""The serving gateway: a notebook's views served to readers, each on a host
of their own, behind a sign-in and a reverse proxy.

Readers are httpx clients with cookie jars of their own, which reach the
gateway as a proxy forwards a browser's requests: from a non-loopback
address, with the public `Host`. Each reader's host is a `FakeHost` from a
`FakeLocator`, behind a real `RuntimePool`, and the views are real
publications of Vanilla projects.
"""

from __future__ import annotations

import base64
import hashlib
import re
from collections.abc import AsyncGenerator, Iterator
from contextlib import ExitStack, asynccontextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import cast
from urllib.parse import urljoin

import anyio
import httpx
import msgspec
import pytest
from starlette.types import Message, Scope

from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._gateway.origin import Public
from marimo_studio._gateway.protocol.api import Upstream
from marimo_studio._gateway.serving import Notebooks, ServingGateway
from marimo_studio._host.grant import ViewCapability
from marimo_studio._protocol import protocol
from marimo_studio._renders.service import Renders
from marimo_studio._renders.store import Bundles
from marimo_studio._upstream.port import Frame, FrameReader
from marimo_studio._upstream.process_per_reader import RuntimePool
from marimo_studio._views.build import publish_view
from marimo_studio._views.renders import BundleFile, RenderBundle
from marimo_studio._workspace.project_manifest import encode_view_manifest

from ..asgi_client import App, StreamingASGI
from ..helpers import load_standalone_project
from ..upstream.support import FakeLocator, ManualClock
from ..workspace_api.fakes import StaticViews

pytestmark = pytest.mark.anyio

ORIGIN = "https://notebooks.example.com"
LISTENING = "127.0.0.1:8000"
PASSWORD = "correct horse battery staple"
IDLE = 300.0
PAGE = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
OPEN = {"Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "navigate"}
DOCUMENT = (
    "<!doctype html><html><head><title>Report</title></head>"
    '<body><main id="app-shell"></main></body></html>'
)


def publish(
    root: Path, name: str, capabilities: tuple[ViewCapability, ...]
) -> ArtifactLease:
    project = root / "views" / name
    project.mkdir(parents=True)
    (project / "view.toml").write_text(
        encode_view_manifest("marimo-studio/vanilla", capabilities), encoding="utf-8"
    )
    (project / "index.html").write_text(DOCUMENT, encoding="utf-8")
    return publish_view(load_standalone_project(project), "development")


@pytest.fixture
def views(tmp_path: Path) -> Iterator[StaticViews]:
    with ExitStack() as stack:
        leases = {
            "runner": publish(tmp_path, "runner", ("run", "edit", "execute")),
            "report": publish(tmp_path, "report", ()),
        }
        for lease in leases.values():
            stack.callback(lease.close)
        yield StaticViews(leases)


@pytest.fixture
def assets(tmp_path: Path) -> Path:
    directory = tmp_path / "assets"
    directory.mkdir()
    (directory / "runtime.js").write_text("export {};\n", encoding="utf-8")
    return directory


@pytest.fixture
def notebook(tmp_path: Path) -> Path:
    notebook = tmp_path / "analysis" / "analysis.py"
    notebook.parent.mkdir()
    notebook.write_text("import marimo\napp = marimo.App()\n", encoding="utf-8")
    return notebook


@asynccontextmanager
async def connected(
    locator: FakeLocator, notebook: Path, views: StaticViews, renders: Renders | None
) -> AsyncGenerator[Notebooks]:
    async with (
        locator.locate(notebook) as host,
        Renders(views, lambda _: nullcontext()) as none,
    ):
        upstream = Upstream(
            host,
            frozenset(await host.operations()),
            notebook=await host.resolve(Path(host.project.root or "") / notebook.name),
        )
        yield Notebooks(lambda _source: nullcontext(upstream), renders or none)


@dataclass
class Served:
    gateway: ServingGateway
    locator: FakeLocator
    clock: ManualClock
    readers: RuntimePool[Notebooks]


@asynccontextmanager
async def serving(
    notebook: Path,
    views: StaticViews,
    assets: Path,
    *,
    password: str | None = PASSWORD,
    base: str = "",
    limit: int = 2,
    renders: Renders | None = None,
) -> AsyncGenerator[Served]:
    locator = FakeLocator()
    clock = ManualClock()
    async with RuntimePool(
        lambda _: connected(locator, notebook, views, renders),
        limit=limit,
        idle=IDLE,
        clock=clock,
    ) as readers:
        gateway = ServingGateway(
            views,
            assets,
            readers,
            public=Public.of(ORIGIN, LISTENING),
            base=base,
            home="report",
            password=password,
            now=clock.now,
        )
        try:
            yield Served(gateway, locator, clock, readers)
        finally:
            await gateway.aclose()


@asynccontextmanager
async def browser(
    gateway: App,
    base_url: str = ORIGIN,
    address: str = "10.0.0.9",
) -> AsyncGenerator[httpx.AsyncClient]:
    """A reader's browser at `address`, behind a proxy on another machine."""
    async with anyio.create_task_group() as tasks:
        transport = StreamingASGI(gateway, tasks, client=(address, 50000))
        async with httpx.AsyncClient(transport=transport, base_url=base_url) as http:
            yield http
        tasks.cancel_scope.cancel()


async def sign_in(http: httpx.AsyncClient, path: str = "/_studio/login") -> None:
    response = await http.post(path, json={"password": PASSWORD}, headers=PAGE)
    assert response.status_code == 204, response.text


async def opening(response: httpx.Response) -> list[Frame]:
    reader = FrameReader()
    seen: list[Frame] = []
    async for chunk in response.aiter_raw():
        for frame in reader.feed(chunk):
            seen.append(frame)
            if frame.event == "ready":
                return seen
    raise AssertionError("The stream ended before `ready`")


async def notebook_of(
    http: httpx.AsyncClient, view: str = "runner"
) -> protocol.Notebook:
    """The one notebook the view's catalog stream names for this reader."""
    async with http.stream(
        "GET", f"/{view}/api/marimo/v1/events", headers=PAGE
    ) as response:
        assert response.status_code == 200, await response.aread()
        frames = await opening(response)
    # The gateway releases the reader's claim once it sees the disconnect.
    await anyio.wait_all_tasks_blocked()
    (notebook,) = [
        frame.decode(protocol.NotebookMessage).notebook
        for frame in frames
        if frame.event == "notebook"
    ]
    return notebook


# Health


async def test_health_answers_without_a_session_or_the_public_host(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets) as served,
        browser(served.gateway, "http://10.1.2.3:8000") as probe,
    ):
        response = await probe.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "healthy"}


async def test_a_missing_asset_does_not_start_a_reader(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets, password=None) as served,
        browser(served.gateway) as http,
    ):
        response = await http.get("/report/missing.css", headers=PAGE)

    assert response.status_code == 404
    assert served.locator.located == []


@pytest.mark.parametrize(
    "path", ["/report/@file/5-chart.png", "/report/public/style.css"]
)
async def test_notebook_file_paths_reject_writes_before_starting_a_reader(
    notebook: Path, views: StaticViews, assets: Path, path: str
) -> None:
    async with (
        serving(notebook, views, assets) as served,
        browser(served.gateway) as http,
    ):
        await sign_in(http)
        response = await http.post(path, headers=PAGE)

    assert response.status_code == 405
    assert response.headers["allow"] == "GET, HEAD"
    assert served.locator.located == []


# Sign-in


async def test_a_page_without_a_session_opens_the_login_page(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets) as served,
        browser(served.gateway) as http,
    ):
        response = await http.get("/report/", headers=OPEN)

    assert response.status_code == 401
    assert 'data-marimo-studio-state="login"' in response.text
    action = re.search(r'<form action="([^"]+)"', response.text)
    assert action is not None
    assert urljoin(f"{ORIGIN}/report/", action[1]) == f"{ORIGIN}/_studio/login"
    assert served.locator.located == []


async def test_the_login_page_policy_admits_its_own_style(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets) as served,
        browser(served.gateway) as http,
    ):
        response = await http.get("/report/", headers=OPEN)

    (sheet,) = re.findall(r"<style>(.*?)</style>", response.text, re.DOTALL)
    digest = base64.b64encode(hashlib.sha256(sheet.encode()).digest()).decode()
    policy = dict(
        directive.strip().split(" ", 1)
        for directive in response.headers["content-security-policy"].split(";")
    )
    assert f"'sha256-{digest}'" in policy["style-src"].split()


async def test_the_right_password_starts_a_session_that_opens_the_views(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets) as served,
        browser(served.gateway) as http,
    ):
        await sign_in(http)
        page = await http.get("/report/", headers=OPEN)

    assert page.status_code == 200
    assert "<title>Report</title>" in page.text


async def test_the_session_cookie_is_http_only_lax_and_secure_on_https(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets) as served,
        browser(served.gateway) as http,
    ):
        response = await http.post(
            "/_studio/login", json={"password": PASSWORD}, headers=PAGE
        )

    attributes = {
        part.strip().split("=")[0].lower()
        for part in response.headers["set-cookie"].split(";")[1:]
    }
    assert {"httponly", "samesite", "secure"} <= attributes
    assert "SameSite=Lax" in response.headers["set-cookie"]


async def test_a_wrong_password_starts_no_session(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets) as served,
        browser(served.gateway) as http,
    ):
        response = await http.post(
            "/_studio/login", json={"password": "guess"}, headers=PAGE
        )
        page = await http.get("/report/", headers=OPEN)

    assert response.status_code == 401
    assert "set-cookie" not in response.headers
    assert page.status_code == 401


async def test_ten_wrong_passwords_hold_off_the_address_for_a_minute(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets) as served,
        browser(served.gateway) as http,
    ):
        for _attempt in range(10):
            wrong = await http.post(
                "/_studio/login", json={"password": "guess"}, headers=PAGE
            )
            assert wrong.status_code == 401
            served.clock.advance(1)
        held = await http.post(
            "/_studio/login", json={"password": PASSWORD}, headers=PAGE
        )
        served.clock.advance(51)
        allowed = await http.post(
            "/_studio/login", json={"password": PASSWORD}, headers=PAGE
        )

    assert held.status_code == 429
    assert held.headers["retry-after"] == "50"
    assert held.json()["type"] == "urn:marimo-studio:problem:too-many-attempts"
    assert "set-cookie" not in held.headers
    assert allowed.status_code == 204


def login_scope() -> Scope:
    """A sign-in request from the reader at 10.0.0.9, for the ASGI app."""
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "headers": [
            (b"host", b"notebooks.example.com"),
            *((k.lower().encode(), v.encode()) for k, v in PAGE.items()),
        ],
        "scheme": "https",
        "path": "/_studio/login",
        "raw_path": b"/_studio/login",
        "query_string": b"",
        "server": ("notebooks.example.com", 443),
        "client": ("10.0.0.9", 50000),
        "root_path": "",
    }


async def test_concurrent_wrong_passwords_count_toward_one_limit(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    # Each body arrives only once `sent` is set, so all twenty attempts are in
    # flight before the gateway reads any password.
    sent = anyio.Event()
    statuses: list[int] = []
    scope = login_scope()

    async def receive() -> Message:
        await sent.wait()
        return {"type": "http.request", "body": b'{"password": "guess"}'}

    async def send(message: Message) -> None:
        if message["type"] == "http.response.start":
            statuses.append(int(message["status"]))

    async with (
        serving(notebook, views, assets) as served,
        anyio.create_task_group() as tasks,
    ):
        for _attempt in range(20):
            tasks.start_soon(served.gateway, scope, receive, send)
        await anyio.wait_all_tasks_blocked()
        sent.set()

    assert sorted(statuses) == [401] * 10 + [429] * 10


async def test_attempts_that_leave_before_a_password_do_not_count(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async def leave() -> Message:
        return {"type": "http.disconnect"}

    async def ignore(_message: Message) -> None:
        pass

    async with (
        serving(notebook, views, assets) as served,
        browser(served.gateway) as http,
    ):
        for _attempt in range(20):
            await served.gateway(login_scope(), leave, ignore)
        response = await http.post(
            "/_studio/login", json={"password": PASSWORD}, headers=PAGE
        )

    assert response.status_code == 204


async def test_wrong_passwords_hold_off_only_their_own_address(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with serving(notebook, views, assets) as served:
        async with browser(served.gateway) as http:
            for _attempt in range(10):
                await http.post(
                    "/_studio/login", json={"password": "guess"}, headers=PAGE
                )
        async with browser(served.gateway, address="10.0.0.7") as other:
            response = await other.post(
                "/_studio/login", json={"password": PASSWORD}, headers=PAGE
            )

    assert response.status_code == 204


async def test_without_a_password_the_first_page_starts_a_session(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets, password=None) as served,
        browser(served.gateway) as http,
    ):
        page = await http.get("/report/", headers=OPEN)
        api = await notebook_of(http, "report")

    assert page.status_code == 200
    assert "set-cookie" in page.headers
    assert api.path == notebook.name


async def test_an_api_request_without_a_session_is_unauthorized(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets, password=None) as served,
        browser(served.gateway) as http,
    ):
        response = await http.get("/report/api/marimo/v1/events", headers=PAGE)

    assert response.status_code == 401
    assert response.json()["type"] == "urn:marimo:problem:unauthorized"


async def test_a_cookie_from_another_gateway_process_is_no_session(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets) as first,
        browser(first.gateway) as http,
    ):
        await sign_in(http)
        cookie = next(iter(http.cookies.jar))
    async with (
        serving(notebook, views, assets) as second,
        browser(second.gateway) as http,
    ):
        http.cookies.set(second.gateway.sessions.cookie, cookie.value or "")
        page = await http.get("/report/", headers=OPEN)

    assert page.status_code == 401


# Readers and their hosts


async def test_each_reader_reaches_a_host_of_their_own(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets) as served,
        browser(served.gateway) as ada,
        browser(served.gateway) as grace,
    ):
        await sign_in(ada)
        await sign_in(grace)
        first = await notebook_of(ada)
        second = await notebook_of(grace)
        hosts = {
            notebook_id
            for path, host in served.locator.hosts.items()
            if (notebook_id := await host.resolve(path)) is not None
        }

    assert first.id != second.id
    assert {first.id, second.id} == hosts


async def test_a_readers_tabs_share_one_host(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets) as served,
        browser(served.gateway) as http,
    ):
        await sign_in(http)
        first = await notebook_of(http)
        second = await notebook_of(http, "report")

    assert first.id == second.id
    assert len(served.locator.located) == 1


async def test_a_reader_may_not_edit_or_save_even_when_the_view_declares_edit(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets) as served,
        browser(served.gateway) as http,
    ):
        await sign_in(http)
        record = await notebook_of(http)
        save = await http.post(
            f"/runner/api/marimo/v1/notebooks/{record.id}/save",
            json={},
            headers={**PAGE, "Idempotency-Key": "save-1"},
        )

    assert "runtime.run" in record.operations
    assert "notebook.edit" not in record.operations
    assert "notebook.save" not in record.operations
    assert save.status_code == 403


async def test_a_reader_cannot_execute_scratch_code(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets) as served,
        browser(served.gateway) as http,
    ):
        await sign_in(http)
        record = await notebook_of(http)
        response = await http.post(
            f"/runner/api/marimo/v1/notebooks/{record.id}/runtime/execute",
            json={"code": "print('scratch')"},
            headers={**PAGE, "Idempotency-Key": "scratch"},
        )

    assert "runtime.run" in record.operations
    assert "runtime.execute" not in record.operations
    assert response.status_code == 403


@pytest.mark.parametrize("view_events", [False, True])
async def test_a_stream_rejects_a_request_body_and_releases_the_reader(
    notebook: Path, views: StaticViews, assets: Path, view_events: bool
) -> None:
    path = "/runner/_studio/events" if view_events else "/runner/api/marimo/v1/events"
    async with (
        serving(notebook, views, assets, limit=1) as served,
        browser(served.gateway) as ada,
        browser(served.gateway) as grace,
    ):
        await sign_in(ada)
        await sign_in(grace)
        with anyio.fail_after(2):
            async with ada.stream("GET", path, content=b"body", headers=PAGE) as stream:
                assert stream.status_code == 400
        assert (await grace.get("/runner/", headers=OPEN)).status_code == 200


async def test_an_oversized_chunked_mutation_releases_the_reader(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async def content() -> AsyncGenerator[bytes]:
        chunk = b"x" * (1024 * 1024)
        for _ in range(17):
            yield chunk
        raise AssertionError("The gateway continued reading past the size limit")

    async with (
        serving(notebook, views, assets, limit=1) as served,
        browser(served.gateway) as ada,
        browser(served.gateway) as grace,
    ):
        await sign_in(ada)
        await sign_in(grace)
        record = await notebook_of(ada)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=served.gateway),
            base_url=ORIGIN,
            cookies=ada.cookies,
        ) as http:
            response = await http.post(
                f"/runner/api/marimo/v1/notebooks/{record.id}/runtime/runs",
                content=content(),
                headers={**PAGE, "Idempotency-Key": "large-run"},
            )
        assert response.status_code == 413
        assert (await grace.get("/runner/", headers=OPEN)).status_code == 200


async def test_a_rendered_file_survives_eviction_during_its_readers_transfer(
    notebook: Path, views: StaticViews, assets: Path, tmp_path: Path
) -> None:
    directory = tmp_path / "bundles"
    directory.mkdir()
    store = Bundles(directory, max_bytes=8)
    path = PurePosixPath("chart.txt")

    def keep(name: str, data: bytes) -> RenderBundle:
        pending = store.pending()
        pending.mkdir()
        (pending / path).write_bytes(data)
        item = BundleFile(
            path, "text/plain", hashlib.sha256(data).hexdigest(), len(data)
        )
        return store.keep(
            "runner", name, RenderBundle(name, pending, (item,), path, None, ()), ()
        )

    original = keep("original", b"12345678")
    target = f"/runner/_studio/renders/{original.id}/{path}"
    started = anyio.Event()
    proceed = anyio.Event()
    async with serving(
        notebook, views, assets, limit=1, renders=cast(Renders, store)
    ) as served:

        async def app(scope: Scope, receive, send) -> None:
            async def paused(message: Message) -> None:
                await send(message)
                if scope["path"] == target and message["type"] == "http.response.start":
                    started.set()
                    await proceed.wait()

            await served.gateway(scope, receive, paused)

        async with (
            browser(app) as ada,
            browser(served.gateway) as grace,
            anyio.create_task_group() as tasks,
        ):
            await sign_in(ada)
            await sign_in(grace)

            async def transfer() -> None:
                response = await ada.get(target, headers=PAGE)
                assert response.status_code == 200
                assert response.content == b"12345678"

            tasks.start_soon(transfer)
            with anyio.fail_after(2):
                await started.wait()
                other = await grace.get("/runner/", headers=OPEN)
                await anyio.to_thread.run_sync(keep, "next", b"abcdefgh")
                proceed.set()
                assert other.status_code == 503

        assert not original.root.exists()


async def test_a_reader_beyond_the_limit_sees_the_full_page_while_every_reader_reads(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets, limit=1) as served,
        browser(served.gateway) as ada,
        browser(served.gateway) as grace,
    ):
        await sign_in(ada)
        await sign_in(grace)
        async with ada.stream(
            "GET", "/runner/api/marimo/v1/events", headers=PAGE
        ) as stream:
            await opening(stream)
            page = await grace.get("/runner/", headers=OPEN)

    assert page.status_code == 503
    assert 'data-marimo-studio-state="full"' in page.text
    assert page.headers["retry-after"] == "60"


async def test_an_api_call_beyond_the_limit_answers_internal_while_every_reader_reads(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets, limit=1) as served,
        browser(served.gateway) as ada,
        browser(served.gateway) as grace,
    ):
        await sign_in(ada)
        await sign_in(grace)
        async with ada.stream(
            "GET", "/runner/api/marimo/v1/events", headers=PAGE
        ) as stream:
            await opening(stream)
            call = await grace.get("/runner/api/marimo/v1/events", headers=PAGE)

    assert call.status_code == 500
    assert call.json()["type"] == "urn:marimo:problem:internal"
    assert "Try again once one leaves" in call.json()["detail"]


async def test_a_new_reader_takes_the_place_of_an_idle_one(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets, limit=1) as served,
        browser(served.gateway) as ada,
        browser(served.gateway) as grace,
    ):
        await sign_in(ada)
        await sign_in(grace)
        await notebook_of(ada)
        first = served.locator.located[0]
        served.clock.advance(1)
        page = await grace.get("/runner/", headers=OPEN)
        await notebook_of(grace)

    assert page.status_code == 200
    assert first in served.locator.released


async def test_an_idle_readers_host_is_reclaimed_and_started_again_on_return(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets) as served,
        browser(served.gateway) as http,
    ):
        await sign_in(http)
        await notebook_of(http)
        first = served.locator.located[0]
        served.clock.advance(IDLE)
        await served.readers.reclaim()
        reclaimed = served.locator.released == [first]
        await notebook_of(http)

    assert reclaimed
    assert len(served.locator.located) == 2


# Behind a proxy


@pytest.mark.parametrize(
    ("headers", "detail"),
    [
        ({"Host": "evil.example"}, "Studio answers only at"),
        (
            {"Host": "evil.example", "X-Forwarded-Host": "notebooks.example.com"},
            "Studio answers only at",
        ),
        ({"Origin": "https://evil.example"}, "only pages it serves"),
        ({"Sec-Fetch-Site": "cross-site", "Origin": ORIGIN}, "only pages it serves"),
    ],
    ids=["host", "forwarded host", "origin", "cross-site fetch"],
)
async def test_a_request_from_elsewhere_is_refused(
    notebook: Path,
    views: StaticViews,
    assets: Path,
    headers: dict[str, str],
    detail: str,
) -> None:
    async with (
        serving(notebook, views, assets) as served,
        browser(served.gateway) as http,
    ):
        await sign_in(http)
        response = await http.get(
            "/report/api/marimo/v1/events", headers={**PAGE, **headers}
        )

    assert response.status_code == 403
    assert detail in response.json()["detail"]


async def test_a_state_change_without_an_origin_is_refused(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets) as served,
        browser(served.gateway) as http,
    ):
        response = await http.post(
            "/_studio/login",
            json={"password": PASSWORD},
            headers={"Sec-Fetch-Site": "same-origin"},
        )

    assert response.status_code == 403


async def test_a_link_from_another_site_opens_a_view(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets) as served,
        browser(served.gateway) as http,
    ):
        await sign_in(http)
        page = await http.get(
            "/report/", headers={"Sec-Fetch-Site": "cross-site", **OPEN}
        )

    assert page.status_code == 200


async def test_a_proxy_that_rewrites_host_to_the_listening_address_is_admitted(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets) as served,
        browser(served.gateway, f"http://{LISTENING}") as http,
    ):
        page = await http.get("/report/", headers=OPEN)

    assert page.status_code == 401
    assert 'data-marimo-studio-state="login"' in page.text


async def test_behind_a_stripping_proxy_every_url_stays_below_the_prefix(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    public = f"{ORIGIN}/occupancy/"
    async with (
        serving(notebook, views, assets) as served,
        browser(served.gateway) as http,
    ):
        await sign_in(http)
        home = await http.get("/", headers=OPEN)
        unslashed = await http.get("/report", headers=OPEN)
        page = await http.get("/report/", headers=OPEN)

    assert urljoin(public, home.headers["location"]) == f"{public}report/"
    assert urljoin(f"{public}report", unslashed.headers["location"]) == (
        f"{public}report/"
    )
    runtime = re.search(r'<script type="module" src="([^"]+)"', page.text)
    root = re.search(r'data-marimo-studio-root="([^"]+)"', page.text)
    assert runtime is not None and root is not None
    assert urljoin(f"{public}report/", runtime[1]) == (
        f"{public}_studio/assets/runtime.js"
    )
    assert urljoin(f"{public}report/", root[1]) == f"{public}report/"


async def test_with_a_base_url_the_gateway_answers_below_it_alone(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets, base="/occupancy") as served,
        browser(served.gateway) as http,
    ):
        await sign_in(http, "/occupancy/_studio/login")
        bare = await http.get("/occupancy", headers=OPEN)
        page = await http.get("/occupancy/report/", headers=OPEN)
        outside = await http.get("/report/", headers=OPEN)
        health = await http.get("/occupancy/health")
        record = await notebook_of_below(http, "/occupancy")

    assert urljoin(f"{ORIGIN}/occupancy", bare.headers["location"]) == (
        f"{ORIGIN}/occupancy/"
    )
    assert page.status_code == 200
    assert outside.status_code == 404
    assert health.json() == {"status": "healthy"}
    assert record.path == notebook.name
    cookie = next(iter(http.cookies.jar))
    assert cookie.path == "/occupancy/"


async def notebook_of_below(http: httpx.AsyncClient, base: str) -> protocol.Notebook:
    async with http.stream(
        "GET", f"{base}/report/api/marimo/v1/events", headers=PAGE
    ) as response:
        assert response.status_code == 200
        frames = await opening(response)
    return msgspec.json.decode(
        next(frame for frame in frames if frame.event == "notebook").data,
        type=protocol.NotebookMessage,
    ).notebook


# Shutdown


async def test_closing_ends_a_readers_open_stream(
    notebook: Path, views: StaticViews, assets: Path
) -> None:
    async with (
        serving(notebook, views, assets) as served,
        browser(served.gateway) as http,
    ):
        await sign_in(http)
        events: list[str] = []
        async with http.stream(
            "GET", "/report/api/marimo/v1/events", headers=PAGE
        ) as stream:
            reader = FrameReader()
            async for chunk in stream.aiter_raw():
                events.extend(frame.event for frame in reader.feed(chunk))
                if "ready" in events:
                    await served.gateway.aclose()
        after = await http.get("/report/", headers=OPEN)

    assert "ready" in events
    assert after.status_code == 500
