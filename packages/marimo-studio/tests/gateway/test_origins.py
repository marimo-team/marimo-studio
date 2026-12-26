"""The Studio origin and a view's origin keep their sessions apart.

A browser sends the cookies of `127.0.0.1` to every port, so a client here
holds both origins' cookies once it redeemed both links, as a browser would.
A view page's script reaches the Studio origin with the view's origin in
`Origin` and `same-site` in `Sec-Fetch-Site`. The gateway runs in front of a
`FakeHost`, with one published Vanilla view.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import msgspec
import pytest

from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._gateway.app import Gateway, LoopbackView, ViewSite
from marimo_studio._gateway.files import Assets
from marimo_studio._gateway.protocol.grants import serves
from marimo_studio._gateway.studio import Studio
from marimo_studio._host.grant import Grant
from marimo_studio._protocol import protocol

from ..asgi_client import client_for
from ..upstream.support import FakeHost
from ..workspace_api.fakes import StaticViews, StaticWorkspace
from .asgi_support import UNREAD, redeem
from .test_views import publish

pytestmark = pytest.mark.anyio

VIEW_PORT = 49311
STUDIO_PORT = 49312
HOST_PORT = 49313
VIEW_ORIGIN = f"http://127.0.0.1:{VIEW_PORT}"
STUDIO_ORIGIN = f"http://127.0.0.1:{STUDIO_PORT}"
# What a browser sends with a request from a view page to the Studio origin.
FROM_VIEW_PAGE = {"Origin": VIEW_ORIGIN, "Sec-Fetch-Site": "same-site"}
FROM_SHELL = {"Origin": STUDIO_ORIGIN, "Sec-Fetch-Site": "same-origin"}
MUTATION = {"Idempotency-Key": "k-1", "If-Match": "static"}
VIEW_TOML = "/api/views/runner/documents/view.toml"


@dataclass(frozen=True)
class Cookies:
    """The `name=value` of each origin's session cookie."""

    view: str
    studio: str

    @property
    def both(self) -> dict[str, str]:
        return {"Cookie": f"{self.view}; {self.studio}"}


@pytest.fixture
def runner(tmp_path: Path) -> Iterator[ArtifactLease]:
    lease = publish(tmp_path, "runner", ("run",))
    yield lease
    lease.close()


@dataclass(frozen=True)
class Origins:
    """The runner view's origin and the Studio origin of one gateway."""

    view: LoopbackView
    studio: Studio


@pytest.fixture
async def origins(tmp_path: Path, runner: ArtifactLease) -> AsyncIterator[Origins]:
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "studio.js").write_text("export {};", encoding="utf-8")
    async with FakeHost(tmp_path / "host") as fake:
        notebook_id = fake.add_notebook("report.py", ("answer",))
        static = StaticViews({"runner": runner})
        gateway = Gateway(
            fake,
            offered=fake.project.operations,
            grant=Grant(serves(())),
            token="origins-test-token",
            port=HOST_PORT,
            site=ViewSite(notebook_id, static, assets, framing=(STUDIO_PORT,)),
        )
        view = gateway.view("runner", VIEW_PORT)

        async def launch(name: str, at: str) -> str | None:
            return view.launch_link(at) if name == view.name else None

        studio = Studio(
            StaticWorkspace(static),
            port=STUDIO_PORT,
            assets=Assets(assets),
            launch=launch,
            ping=15,
            sources=UNREAD,
        )
        yield Origins(view, studio)
        await studio.aclose()
        await gateway.aclose()


def cookie_of(response: httpx.Response) -> str:
    assert response.status_code == 204
    return response.headers["set-cookie"].partition(";")[0]


@pytest.fixture
async def cookies(origins: Origins) -> Cookies:
    async with client_for(origins.view, port=VIEW_PORT) as (views, _):
        view = cookie_of(await redeem(views, origins.view.launch_link()))
    async with client_for(origins.studio, port=STUDIO_PORT) as (shell, _):
        launched = cookie_of(await redeem(shell, origins.studio.launch_link()))
    return Cookies(view, launched)


@asynccontextmanager
async def studio_client(origins: Origins) -> AsyncGenerator[httpx.AsyncClient]:
    async with client_for(origins.studio, port=STUDIO_PORT) as (http, _):
        yield http


@asynccontextmanager
async def view_client(origins: Origins) -> AsyncGenerator[httpx.AsyncClient]:
    async with client_for(origins.view, port=VIEW_PORT) as (http, _):
        yield http


def problem_of(response: httpx.Response) -> protocol.Problem:
    assert response.headers["content-type"] == "application/problem+json"
    return msgspec.json.decode(response.content, type=protocol.Problem)


async def test_each_origin_names_its_own_cookie(cookies: Cookies) -> None:
    assert cookies.view.partition("=")[0] != cookies.studio.partition("=")[0]


async def test_each_origin_accepts_its_cookie_beside_the_other(
    origins: Origins, cookies: Cookies
) -> None:
    async with studio_client(origins) as shell, view_client(origins) as views:
        listed = await shell.get("/api/views", headers={**cookies.both, **FROM_SHELL})
        page = await views.get("/runner/", headers=cookies.both)

    assert listed.status_code == 200
    assert page.status_code == 200


async def test_the_view_session_does_not_open_the_workspace_api(
    origins: Origins, cookies: Cookies
) -> None:
    session = {"Cookie": cookies.view, **FROM_SHELL}
    async with studio_client(origins) as http:
        read = await http.get("/api/views", headers=session)
        written = await http.put(
            VIEW_TOML, headers={**session, **MUTATION}, json={"content": ""}
        )
        shell = await http.get("/", headers={"Cookie": cookies.view})

    assert isinstance(problem_of(read), protocol.UnauthorizedProblem)
    assert isinstance(problem_of(written), protocol.UnauthorizedProblem)
    assert shell.status_code == 401


async def test_the_studio_session_does_not_open_view_pages(
    origins: Origins, cookies: Cookies
) -> None:
    async with view_client(origins) as http:
        page = await http.get("/runner/", headers={"Cookie": cookies.studio})
        api = await http.get(
            "/runner/api/marimo/v1/events",
            headers={"Cookie": cookies.studio, "Sec-Fetch-Site": "same-origin"},
        )

    assert page.status_code == 401
    assert isinstance(problem_of(api), protocol.UnauthorizedProblem)


async def test_a_view_page_cannot_call_the_workspace_api(
    origins: Origins, cookies: Cookies
) -> None:
    sent = {**cookies.both, **FROM_VIEW_PAGE}
    async with studio_client(origins) as http:
        read = await http.get("/api/views", headers=sent)
        created = await http.post(
            "/api/views",
            headers={**sent, **MUTATION},
            json={"name": "planted", "starter": "marimo-studio/vanilla:default"},
        )
        written = await http.put(
            VIEW_TOML, headers={**sent, **MUTATION}, json={"content": ""}
        )

    for response in (read, created, written):
        assert isinstance(problem_of(response), protocol.ForbiddenProblem)


async def test_a_view_page_cannot_read_the_shell_document(
    origins: Origins, cookies: Cookies
) -> None:
    async with studio_client(origins) as http:
        fetched = await http.get("/", headers={**cookies.both, **FROM_VIEW_PAGE})
        framed = await http.get(
            "/", headers={**cookies.both, "Sec-Fetch-Site": "same-site"}
        )

    assert isinstance(problem_of(fetched), protocol.ForbiddenProblem)
    assert isinstance(problem_of(framed), protocol.ForbiddenProblem)


async def test_a_request_must_name_the_port_it_reaches(
    origins: Origins, cookies: Cookies
) -> None:
    async with studio_client(origins) as http:
        response = await http.get(
            "/api/views",
            headers={
                **cookies.both,
                "Host": f"127.0.0.1:{VIEW_PORT}",
                "Origin": VIEW_ORIGIN,
                "Sec-Fetch-Site": "same-origin",
            },
        )

    assert isinstance(problem_of(response), protocol.ForbiddenProblem)


async def test_a_studio_key_does_not_open_a_view_session(origins: Origins) -> None:
    key = parse_qs(urlsplit(origins.studio.launch_link()).fragment)["key"][0]
    async with view_client(origins) as http:
        response = await redeem(
            http, f"{VIEW_ORIGIN}/_studio/open?view=runner#key={key}"
        )

    assert isinstance(problem_of(response), protocol.UnauthorizedProblem)
