"""A view's origin: its pages and the Studio API narrowed to the view.

A browser establishes the view session from a launch key, loads the view's
published page below `/<view>/`, and calls the API at `/<view>/api/marimo/v1`
with the operations the view's manifest grants. Each view's origin serves
that view alone. The gateway runs in front of a `FakeHost`, and the views
are real publications of Vanilla projects.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterator, Mapping
from contextlib import ExitStack, asynccontextmanager
from dataclasses import replace
from html import unescape
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit

import anyio
import httpx
import msgspec
import pytest

from marimo_studio._artifacts.paths import artifact_root
from marimo_studio._artifacts.repository import read_build_state
from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._delivery.pages.browser import BrowserWheel
from marimo_studio._delivery.published import grant_for
from marimo_studio._gateway.app import Gateway, InBrowser, LoopbackView, ViewSite
from marimo_studio._gateway.files import send_artifact_file
from marimo_studio._gateway.protocol.grants import serves
from marimo_studio._host.grant import Grant, ViewCapability
from marimo_studio._protocol import browser as browser_model
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import Frame, FrameReader
from marimo_studio._views.build import publish_view
from marimo_studio._workspace.project_manifest import encode_view_manifest
from marimo_studio._workspace_api.port import Unpublished

from ..asgi_client import client_for
from ..helpers import load_standalone_project
from ..upstream.support import STABLE_OPERATIONS, FakeHost, accepted_run
from ..workspace_api.fakes import StaticViews
from .asgi_support import redeem

pytestmark = pytest.mark.anyio

PORT = 49233
STUDIO_PORT = 49234
OTHER_PORT = 49235
ORIGIN = f"http://127.0.0.1:{PORT}"
OTHER_ORIGIN = f"http://127.0.0.1:{OTHER_PORT}"
TOKEN = "view-test-token"
BEARER = {"Authorization": f"Bearer {TOKEN}"}
# What a browser sends from a page the gateway served.
PAGE = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
RUNTIME = b"export function connect() {}\n"
DOCUMENT = (
    "<!doctype html><html><head><title>Report</title>"
    '<link rel="stylesheet" href="app.css">'
    "<script>document.documentElement.dataset.ready = 'yes';</script></head><body>"
    '<main id="app-shell"><span mo-value="metrics.total"></span></main>'
    "</body></html>"
)


def publish(
    root: Path, name: str, capabilities: tuple[ViewCapability, ...]
) -> ArtifactLease:
    project_root = root / "views" / name
    project_root.mkdir(parents=True)
    (project_root / "view.toml").write_text(
        encode_view_manifest("marimo-studio/vanilla", capabilities), encoding="utf-8"
    )
    (project_root / "index.html").write_text(DOCUMENT, encoding="utf-8")
    (project_root / "app.css").write_text("main { color: teal; }\n", encoding="utf-8")
    return publish_view(load_standalone_project(project_root), "development")


def _site(
    notebook_id: str, views: Mapping[str, ArtifactLease | Unpublished], assets: Path
) -> ViewSite:
    return ViewSite(notebook_id, StaticViews(views), assets, framing=(STUDIO_PORT,))


@pytest.fixture
async def fake(tmp_path: Path) -> AsyncIterator[FakeHost]:
    async with FakeHost(tmp_path) as host:
        yield host


@pytest.fixture
def notebook_id(fake: FakeHost) -> protocol.NotebookId:
    return fake.add_notebook("report.py", ("answer",))


@pytest.fixture
def views(tmp_path: Path) -> Iterator[dict[str, ArtifactLease | Unpublished]]:
    published = {
        "runner": publish(tmp_path, "runner", ("run",)),
        "reader": publish(tmp_path, "reader", ()),
    }
    with ExitStack() as stack:
        for view in published.values():
            stack.callback(view.close)
        yield {
            **published,
            "broken": Unpublished(
                "view-project-error", "index.html has no <head>", "Add a <head>."
            ),
        }


@pytest.fixture
def assets(tmp_path: Path) -> Path:
    directory = tmp_path / "assets"
    directory.mkdir()
    (directory / "runtime.js").write_bytes(RUNTIME)
    (directory / "chunks").mkdir()
    (directory / "chunks" / "arrow-table-DEkHGByJ.js").write_text(
        "export {};", encoding="utf-8"
    )
    (directory / "runtime-manifest.json").write_text(
        json.dumps(
            {
                "src/runtime.ts": {
                    "file": "runtime.js",
                    "isEntry": True,
                    "dynamicImports": ["src/arrow-table.ts"],
                },
                "src/arrow-table.ts": {
                    "file": "chunks/arrow-table-DEkHGByJ.js",
                    "isDynamicEntry": True,
                },
            }
        ),
        encoding="utf-8",
    )
    renderer = directory / "renderer"
    (renderer / "chunks").mkdir(parents=True)
    (renderer / "renderer.js").write_text("export {};", encoding="utf-8")
    (renderer / "renderer.css").write_text("main {}", encoding="utf-8")
    (renderer / "chunks" / "plot-D2Nh3lIp.js").write_text(
        "export {};", encoding="utf-8"
    )
    (renderer / "manifest.json").write_text(
        json.dumps(
            {
                "bundle/renderer.tsx": {
                    "file": "renderer.js",
                    "isEntry": True,
                    "imports": ["_plot-D2Nh3lIp.js"],
                },
                "_plot-D2Nh3lIp.js": {
                    "file": "chunks/plot-D2Nh3lIp.js",
                    "css": ["renderer.css"],
                },
            }
        ),
        encoding="utf-8",
    )
    return directory


@pytest.fixture
def gateway(
    fake: FakeHost,
    notebook_id: protocol.NotebookId,
    views: Mapping[str, ArtifactLease | Unpublished],
    assets: Path,
) -> Gateway:
    return Gateway(
        fake,
        offered=fake.project.operations,
        grant=Grant(serves(())),
        token=TOKEN,
        port=PORT,
        site=_site(notebook_id, views, assets),
    )


@pytest.fixture
def runner(gateway: Gateway) -> LoopbackView:
    return gateway.view("runner", PORT)


@asynccontextmanager
async def browser(
    gateway: Gateway, view: str = "runner"
) -> AsyncGenerator[httpx.AsyncClient]:
    """A client holding the session cookie of `view`'s origin, as after a
    launch."""
    origin = gateway.view(view, PORT)
    async with client_for(origin, port=PORT) as (http, _):
        opened = await redeem(http, origin.launch_link())
        assert opened.status_code == 204
        yield http


async def opening(response: httpx.Response) -> list[Frame]:
    reader = FrameReader()
    seen: list[Frame] = []
    async for chunk in response.aiter_raw():
        for frame in reader.feed(chunk):
            seen.append(frame)
            if frame.event == "ready":
                return seen
    raise AssertionError("The stream ended before `ready`")


def jar(http: httpx.AsyncClient) -> str:
    """The `Cookie` header of the cookies `http` holds."""
    return "; ".join(f"{name}={value}" for name, value in http.cookies.items())


def problem_of(response: httpx.Response) -> protocol.Problem:
    assert response.headers["content-type"] == "application/problem+json"
    return msgspec.json.decode(response.content, type=protocol.Problem)


def notebooks_in(frames: list[Frame]) -> dict[str, list[str]]:
    return {
        record["id"]: record["operations"]
        for record in (
            msgspec.json.decode(frame.data)["notebook"]
            for frame in frames
            if frame.event == "notebook"
        )
    }


# Sessions


async def test_a_launch_key_establishes_a_strict_http_only_session(
    runner: LoopbackView,
) -> None:
    async with client_for(runner, port=PORT) as (http, _):
        opened = await redeem(http, runner.launch_link())
        page = await http.get("/runner/")

    name, _, rest = opened.headers["set-cookie"].partition("=")
    attributes = {part.strip() for part in rest.split(";")[1:]}
    assert opened.status_code == 204
    assert name == runner.sessions.cookie
    assert attributes == {"HttpOnly", "SameSite=Strict", "Path=/"}
    assert page.status_code == 200


async def test_a_launch_key_opens_one_session_only(runner: LoopbackView) -> None:
    link = runner.launch_link()
    async with client_for(runner, port=PORT) as (first, _):
        await redeem(first, link)
    async with client_for(runner, port=PORT) as (second, _):
        replayed = await redeem(second, link)

    assert isinstance(problem_of(replayed), protocol.UnauthorizedProblem)
    assert "set-cookie" not in replayed.headers


async def test_a_view_link_opens_its_view_on_its_own_origin(
    runner: LoopbackView,
) -> None:
    link = urlsplit(runner.launch_link())

    assert f"{link.scheme}://{link.netloc}" == ORIGIN
    assert (link.path, link.query) == ("/_studio/open", "view=runner")


async def test_a_launch_key_opens_a_session_only_on_the_origin_that_issued_it(
    gateway: Gateway, runner: LoopbackView
) -> None:
    reader = gateway.view("reader", OTHER_PORT)
    key = parse_qs(urlsplit(reader.launch_link()).fragment)["key"][0]
    async with client_for(runner, port=PORT) as (http, _):
        response = await redeem(http, f"{ORIGIN}/_studio/open?view=runner#key={key}")

    assert isinstance(problem_of(response), protocol.UnauthorizedProblem)


async def test_each_view_origin_names_its_cookie_at_random(
    gateway: Gateway, runner: LoopbackView
) -> None:
    reader = gateway.view("reader", OTHER_PORT)

    assert reader.sessions.cookie != runner.sessions.cookie


async def test_the_launch_page_reads_the_key_from_the_fragment(
    runner: LoopbackView,
) -> None:
    async with client_for(runner, port=PORT) as (http, _):
        page = await http.get("/_studio/open", params={"view": "runner"})

    assert page.status_code == 200
    assert "location.hash" in page.text
    assert page.headers["referrer-policy"] == "no-referrer"
    assert "script-src 'sha256-" in page.headers["content-security-policy"]


@pytest.mark.parametrize(
    "query",
    [{}, {"view": "elsewhere"}, {"view": "reader"}],
    ids=["no view", "unknown view", "another view"],
)
async def test_a_launch_names_the_view_of_its_origin(
    runner: LoopbackView, query: dict[str, str]
) -> None:
    async with client_for(runner, port=PORT) as (http, _):
        page = await http.get("/_studio/open", params=query)

    assert page.status_code == 404


@pytest.mark.parametrize(
    "path", ["/", "/api/views", "/assets/studio.js", "/api/marimo/v1/events"]
)
async def test_a_view_origin_serves_no_shell_workspace_or_host_api(
    gateway: Gateway, path: str
) -> None:
    async with browser(gateway) as http:
        response = await http.get(path)

    assert response.status_code == 404


async def test_a_page_without_a_session_points_to_the_terminal(
    runner: LoopbackView,
) -> None:
    async with client_for(runner, port=PORT) as (http, _):
        response = await http.get("/runner/")

    assert response.status_code == 401
    assert response.headers["content-type"].startswith("text/html")
    assert "terminal" in response.text


async def test_an_api_request_without_a_session_is_unauthorized(
    runner: LoopbackView,
) -> None:
    async with client_for(runner, port=PORT) as (http, _):
        response = await http.get("/runner/api/marimo/v1/events", headers=PAGE)

    assert isinstance(problem_of(response), protocol.UnauthorizedProblem)


async def test_the_bearer_token_does_not_open_the_view_surface(
    runner: LoopbackView, fake: FakeHost
) -> None:
    async with client_for(runner, port=PORT) as (http, _):
        response = await http.get("/runner/api/marimo/v1/events", headers=BEARER)

    assert isinstance(problem_of(response), protocol.UnauthorizedProblem)
    assert fake.forwarded == []


async def test_the_session_cookie_does_not_open_the_host_surface(
    gateway: Gateway, fake: FakeHost
) -> None:
    async with browser(gateway) as http:
        cookie = jar(http)
    async with client_for(gateway, port=PORT) as (http, _):
        response = await http.get(
            "/api/marimo/v1/events", headers={**PAGE, "Cookie": cookie}
        )

    assert isinstance(problem_of(response), protocol.UnauthorizedProblem)
    assert fake.forwarded == []


async def test_the_host_surface_serves_no_view(gateway: Gateway) -> None:
    async with client_for(gateway, port=PORT) as (http, _):
        response = await http.get("/runner/")

    assert isinstance(problem_of(response), protocol.NotFoundProblem)


# Another view's origin


@pytest.mark.parametrize(
    "path",
    ["/reader/", "/reader/app.css", "/reader/_studio/events", "/broken/"],
)
async def test_a_view_origin_serves_no_other_view(gateway: Gateway, path: str) -> None:
    async with browser(gateway) as http:
        response = await http.get(path, headers=PAGE)

    assert response.status_code == 404


async def test_a_view_page_cannot_call_another_views_api_on_its_own_origin(
    gateway: Gateway, fake: FakeHost, notebook_id: protocol.NotebookId
) -> None:
    async with browser(gateway, "reader") as http:
        response = await http.post(
            f"/runner/api/marimo/v1/notebooks/{notebook_id}/runtime/runs",
            content=b"{}",
            headers={
                "Origin": ORIGIN,
                "Sec-Fetch-Site": "same-origin",
                "Idempotency-Key": "k-1",
            },
        )

    assert isinstance(problem_of(response), protocol.NotFoundProblem)
    assert fake.forwarded == []


async def test_a_view_page_cannot_call_another_view_origin(
    gateway: Gateway, fake: FakeHost, notebook_id: protocol.NotebookId
) -> None:
    runner = gateway.view("runner", OTHER_PORT)
    async with client_for(runner, port=OTHER_PORT) as (http, _):
        assert (await redeem(http, runner.launch_link())).status_code == 204
        runner_cookie = jar(http)
    reader = gateway.view("reader", PORT)
    async with client_for(reader, port=PORT) as (http, _):
        assert (await redeem(http, reader.launch_link())).status_code == 204
        reader_cookie = jar(http)
    # What a browser sends from the reader's page to the runner's origin:
    # both origins' cookies, since cookies name a host and not a port.
    sent = {
        "Cookie": f"{runner_cookie}; {reader_cookie}",
        "Origin": ORIGIN,
        "Sec-Fetch-Site": "same-site",
        "Idempotency-Key": "k-1",
    }
    async with client_for(runner, port=OTHER_PORT) as (http, _):
        ran = await http.post(
            f"/runner/api/marimo/v1/notebooks/{notebook_id}/runtime/runs",
            content=b"{}",
            headers=sent,
        )
        read = await http.get(
            "/runner/api/marimo/v1/events",
            headers={"Cookie": reader_cookie, "Sec-Fetch-Site": "same-origin"},
        )

    assert isinstance(problem_of(ran), protocol.ForbiddenProblem)
    assert isinstance(problem_of(read), protocol.UnauthorizedProblem)
    assert fake.forwarded == []


@pytest.mark.parametrize(
    "headers",
    [
        {"Sec-Fetch-Site": "same-origin"},
        {"Origin": "http://127.0.0.1:2718", "Sec-Fetch-Site": "same-site"},
        {"Origin": "https://example.invalid", "Sec-Fetch-Site": "cross-site"},
    ],
    ids=["no-origin", "other-port", "cross-site"],
)
async def test_a_mutation_must_come_from_a_studio_page(
    gateway: Gateway,
    fake: FakeHost,
    notebook_id: protocol.NotebookId,
    headers: dict[str, str],
) -> None:
    async with browser(gateway) as http:
        response = await http.post(
            f"/runner/api/marimo/v1/notebooks/{notebook_id}/runtime/runs",
            content=b"{}",
            headers={"Idempotency-Key": "k-1", **headers},
        )

    assert isinstance(problem_of(response), protocol.ForbiddenProblem)
    assert fake.forwarded == []


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
async def test_a_read_from_another_site_is_forbidden(
    gateway: Gateway, site: str
) -> None:
    async with browser(gateway) as http:
        page = await http.get("/runner/", headers={"Sec-Fetch-Site": site})
        api = await http.get(
            "/runner/api/marimo/v1/events", headers={"Sec-Fetch-Site": site}
        )

    assert isinstance(problem_of(page), protocol.ForbiddenProblem)
    assert isinstance(problem_of(api), protocol.ForbiddenProblem)


async def test_a_page_the_person_opens_directly_is_served(gateway: Gateway) -> None:
    async with browser(gateway) as http:
        response = await http.get("/runner/", headers={"Sec-Fetch-Site": "none"})

    assert response.status_code == 200


# The API narrowed to a view


async def test_a_run_view_can_run_and_cannot_edit(
    gateway: Gateway, fake: FakeHost, notebook_id: protocol.NotebookId
) -> None:
    runs = f"/notebooks/{notebook_id}/runtime/runs"
    accepted = accepted_run()
    fake.reply("POST", runs, 202, accepted)

    async with browser(gateway) as http:
        ran = await http.post(
            f"/runner/api/marimo/v1{runs}",
            content=b"{}",
            headers={**PAGE, "Idempotency-Key": "k-1"},
        )
        edited = await http.post(
            f"/runner/api/marimo/v1/notebooks/{notebook_id}/edits",
            content=b"{}",
            headers={**PAGE, "Idempotency-Key": "k-2"},
        )

    assert (ran.status_code, ran.content) == (202, accepted)
    assert isinstance(problem_of(edited), protocol.ForbiddenProblem)
    assert [request.path for request in fake.forwarded] == [runs]
    forwarded = {name.lower() for name, _ in fake.forwarded[0].headers}
    assert not forwarded & {"cookie", "origin", "sec-fetch-site"}


async def test_a_read_only_view_sees_a_notebook_it_may_not_change(
    gateway: Gateway, notebook_id: protocol.NotebookId
) -> None:
    async with (
        browser(gateway, "reader") as http,
        http.stream("GET", "/reader/api/marimo/v1/events") as response,
    ):
        frames = await opening(response)

    assert notebooks_in(frames) == {notebook_id: []}


async def test_the_view_catalog_lists_the_opened_notebook_alone(
    gateway: Gateway, fake: FakeHost, notebook_id: protocol.NotebookId
) -> None:
    fake.add_notebook("other.py", ("cell",))

    async with (
        browser(gateway) as http,
        http.stream("GET", "/runner/api/marimo/v1/events") as response,
    ):
        frames = await opening(response)

    listed = notebooks_in(frames)
    assert listed.keys() == {notebook_id}
    assert set(listed[notebook_id]) == {
        "runtime.start",
        "runtime.run",
        "runtime.interrupt",
        "runtime.cancel",
        "input.reply",
    }


async def test_another_notebook_is_not_found_on_a_view_surface(
    gateway: Gateway, fake: FakeHost
) -> None:
    other = fake.add_notebook("other.py", ("cell",))

    async with browser(gateway) as http:
        response = await http.get(f"/runner/api/marimo/v1/notebooks/{other}/events")

    assert isinstance(problem_of(response), protocol.NotFoundProblem)
    assert fake.forwarded == []


async def test_a_view_without_a_publication_has_no_api(gateway: Gateway) -> None:
    async with browser(gateway, "broken") as http:
        response = await http.get("/broken/api/marimo/v1/events")

    assert isinstance(problem_of(response), protocol.NotFoundProblem)


def test_a_view_grant_names_the_values_its_page_declares(
    views: Mapping[str, ArtifactLease | Unpublished],
) -> None:
    runner = views["runner"]
    assert isinstance(runner, ArtifactLease)

    grant = grant_for(runner.artifact)

    assert {
        name: entry.read.pointer for name, entry in grant.values.declared.items()
    } == {"metrics.total": "/total"}
    assert not grant.values.any_selector


# Pages and files


class _Head(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.scripts: list[tuple[dict[str, str | None], str]] = []
        self.title = ""
        self._in: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._in = tag
        if tag == "script":
            self.scripts.append((dict(attrs), ""))

    def handle_data(self, data: str) -> None:
        if self._in == "script":
            attributes, text = self.scripts[-1]
            self.scripts[-1] = (attributes, text + data)
        elif self._in == "title":
            self.title += data

    def handle_endtag(self, tag: str) -> None:
        self._in = None


async def test_the_entry_document_loads_the_runtime_through_an_import_map(
    gateway: Gateway,
) -> None:
    async with browser(gateway) as http:
        response = await http.get("/runner/")

    head = _Head()
    head.feed(response.text)
    (import_map, imports), (module, _), _, (authored, _) = head.scripts
    page = f"{ORIGIN}/runner/"
    runtime = f"{ORIGIN}/_studio/assets/runtime.js"
    assert head.title == "Report"
    assert urljoin(page, json.loads(imports)["imports"]["marimo-studio"]) == runtime
    assert (import_map["type"], module["type"], urljoin(page, module["src"])) == (
        "importmap",
        "module",
        runtime,
    )
    assert "src" not in authored


async def test_the_entry_document_names_its_view_root_relative_to_itself(
    gateway: Gateway,
) -> None:
    async with browser(gateway) as http:
        response = await http.get("/runner/index.html")

    root = re.search(r'data-marimo-studio-root="([^"]*)"', response.text)
    assert root is not None
    assert urljoin(f"{ORIGIN}/runner/index.html", root[1]) == f"{ORIGIN}/runner/"


async def test_the_entry_document_runs_only_its_own_inline_scripts(
    gateway: Gateway,
) -> None:
    async with browser(gateway) as http:
        response = await http.get("/runner/")

    policy = dict(
        directive.strip().split(" ", 1)
        for directive in response.headers["content-security-policy"].split(";")
    )
    head = _Head()
    head.feed(response.text)
    inline = [text for attributes, text in head.scripts if "src" not in attributes]
    assert len(re.findall(r"'sha256-[^']+'", policy["script-src"])) == len(inline)
    assert policy["frame-ancestors"] == f"'self' http://127.0.0.1:{STUDIO_PORT}"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"


async def test_a_view_page_inside_marimos_editor_admits_each_frame_around_it(
    fake: FakeHost,
    notebook_id: protocol.NotebookId,
    views: Mapping[str, ArtifactLease | Unpublished],
    assets: Path,
) -> None:
    # A browser checks every frame around a page against `frame-ancestors`:
    # the view's frame sits in the shell's, which sits in marimo's editor.
    editor = 2718
    gateway = Gateway(
        fake,
        offered=fake.project.operations,
        grant=Grant(serves(())),
        token=TOKEN,
        port=PORT,
        site=ViewSite(
            notebook_id, StaticViews(views), assets, framing=(STUDIO_PORT, editor)
        ),
    )
    origin = gateway.view("runner", PORT)
    async with client_for(origin, port=PORT) as (http, _):
        http.headers["Host"] = f"localhost:{PORT}"
        opened = await redeem(http, origin.launch_link("localhost"))
        page = await http.get("/runner/")

    policy = dict(
        directive.strip().split(" ", 1)
        for directive in page.headers["content-security-policy"].split(";")
    )
    assert opened.status_code == 204
    assert policy["frame-ancestors"] == (
        f"'self' http://localhost:{STUDIO_PORT} http://localhost:{editor}"
    )


async def test_a_view_page_may_compile_expressions_and_studio_pages_may_not(
    gateway: Gateway,
) -> None:
    async with browser(gateway) as http:
        view = await http.get("/runner/")
        launch = await http.get("/_studio/open?view=runner")

    def scripts(response: httpx.Response) -> list[str]:
        policy = dict(
            directive.strip().split(" ", 1)
            for directive in response.headers["content-security-policy"].split(";")
        )
        return policy["script-src"].split()

    assert "'unsafe-eval'" in scripts(view)
    assert "'unsafe-eval'" not in scripts(launch)


def admits(header: str, directive: str, url: str) -> bool:
    """Whether a content security policy lets a page reach `url` under
    `directive`, falling back to `default-src`, by scheme or origin source."""
    policy = {
        name: sources.split()
        for name, _, sources in (
            part.strip().partition(" ") for part in header.split(";")
        )
    }
    sources = policy.get(directive, policy.get("default-src", []))
    parts = urlsplit(url)
    return bool(
        {"*", f"{parts.scheme}:", f"{parts.scheme}://{parts.netloc}"} & set(sources)
    )


REMOTE = [
    ("script-src", "https://cdn.jsdelivr.net/npm/@unocss/runtime"),
    ("style-src", "https://fonts.googleapis.com/css2?family=Inter"),
    ("connect-src", "https://api.example.org/data.json"),
    ("connect-src", "wss://stream.example.org/feed"),
]


@pytest.mark.parametrize(("directive", "url"), REMOTE)
async def test_a_view_page_may_load_and_connect_to_remote_sources(
    gateway: Gateway, directive: str, url: str
) -> None:
    async with browser(gateway) as http:
        response = await http.get("/runner/")

    assert admits(response.headers["content-security-policy"], directive, url)


@pytest.mark.parametrize(("directive", "url"), REMOTE)
@pytest.mark.parametrize(
    ("view", "path"), [("runner", "/_studio/open?view=runner"), ("broken", "/broken/")]
)
async def test_studio_pages_admit_no_remote_sources(
    gateway: Gateway, view: str, path: str, directive: str, url: str
) -> None:
    async with browser(gateway, view) as http:
        response = await http.get(path)

    assert not admits(response.headers["content-security-policy"], directive, url)


async def test_public_files_are_served_with_their_media_types(
    gateway: Gateway,
) -> None:
    async with browser(gateway) as http:
        stylesheet = await http.get("/runner/app.css")
        revalidated = await http.get(
            "/runner/app.css", headers={"If-None-Match": stylesheet.headers["etag"]}
        )
        runtime = await http.get("/_studio/assets/runtime.js")

    assert stylesheet.headers["content-type"] == "text/css; charset=utf-8"
    assert stylesheet.text == "main { color: teal; }\n"
    assert revalidated.status_code == 304
    assert runtime.headers["content-type"] == "text/javascript"
    assert runtime.content == RUNTIME


@pytest.mark.parametrize(
    "path", ["chunks/arrow-table-DEkHGByJ.js", "renderer/chunks/plot-D2Nh3lIp.js"]
)
async def test_a_hashed_asset_is_cached_as_immutable(
    gateway: Gateway, path: str
) -> None:
    async with browser(gateway) as http:
        chunk = await http.get(f"/_studio/assets/{path}")

    assert chunk.status_code == 200
    assert chunk.headers["cache-control"] == "public, max-age=31536000, immutable"


@pytest.mark.parametrize(
    "path", ["runtime.js", "renderer/renderer.js", "renderer/renderer.css"]
)
async def test_a_stable_named_asset_revalidates_by_its_etag(
    gateway: Gateway, path: str
) -> None:
    async with browser(gateway) as http:
        first = await http.get(f"/_studio/assets/{path}")
        again = await http.get(
            f"/_studio/assets/{path}", headers={"If-None-Match": first.headers["etag"]}
        )

    assert first.status_code == 200
    assert first.headers["cache-control"] == "no-cache"
    assert (again.status_code, again.content) == (304, b"")


@pytest.mark.parametrize(
    "path",
    [
        "/runner/view.toml",
        "/runner/unlisted.js",
        "/runner/%2E%2E/reader/app.css",
        "/elsewhere/",
        "/_studio/assets/missing.js",
        "/_studio/assets/%2E%2E/views/runner/view.toml",
    ],
)
async def test_only_public_files_are_served(
    gateway: Gateway, views: Mapping[str, ArtifactLease | Unpublished], path: str
) -> None:
    runner = views["runner"]
    assert isinstance(runner, ArtifactLease)
    (runner.artifact.root / "unlisted.js").write_text("hidden", encoding="utf-8")

    async with browser(gateway) as http:
        response = await http.get(path)

    assert response.status_code == 404


async def test_a_view_path_without_its_slash_redirects(gateway: Gateway) -> None:
    async with browser(gateway) as http:
        response = await http.get("/runner", params={"tab": "2"})

    assert response.status_code == 308
    assert urljoin(f"{ORIGIN}/runner", response.headers["location"]) == (
        f"{ORIGIN}/runner/?tab=2"
    )


async def test_a_view_whose_build_failed_shows_its_error(gateway: Gateway) -> None:
    async with browser(gateway, "broken") as http:
        response = await http.get("/broken/")

    assert response.status_code == 503
    assert 'data-marimo-studio-error="view-project-error"' in response.text
    assert "index.html has no &lt;head&gt;" in response.text


async def test_runtime_control_requires_a_served_run_or_execute_grant(
    tmp_path: Path, assets: Path
) -> None:
    async with FakeHost(
        tmp_path, operations=STABLE_OPERATIONS - {"runtime.execute"}
    ) as fake:
        notebook = fake.add_notebook("report.py", ("answer",))
        with publish(tmp_path, "scratch", ("execute",)) as artifact:
            gateway = Gateway(
                fake,
                offered=fake.project.operations,
                grant=Grant(serves(())),
                token=TOKEN,
                port=PORT,
                site=_site(notebook, {"scratch": artifact}, assets),
            )
            base = f"/scratch/api/marimo/v1/notebooks/{notebook}/runtime"
            async with browser(gateway, "scratch") as http:
                execute = await http.post(f"{base}/execute", headers=PAGE)
                interrupt = await http.post(f"{base}/interrupt", headers=PAGE)
                cancel = await http.delete(f"{base}/runs/scratch", headers=PAGE)

    assert (execute.status_code, interrupt.status_code, cancel.status_code) == (
        501,
        403,
        403,
    )
    assert fake.forwarded == []


async def test_a_corrupted_file_is_not_served_and_marks_the_view_stale(
    gateway: Gateway, views: Mapping[str, ArtifactLease | Unpublished]
) -> None:
    runner = views["runner"]
    assert isinstance(runner, ArtifactLease)
    stylesheet = runner.artifact.root / "app.css"
    stylesheet.write_bytes(b"x" * len(stylesheet.read_bytes()))

    async with browser(gateway) as http:
        response = await http.get("/runner/app.css")

    assert response.status_code == 404
    state = read_build_state(runner.project, "development")
    assert (state.phase, state.diagnostics[0].code) == (
        "stale",
        "artifact-integrity-failed",
    )


async def test_cancelling_a_corruption_report_releases_the_artifact_pin(
    gateway: Gateway,
    views: Mapping[str, ArtifactLease | Unpublished],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lease = views["runner"]
    assert isinstance(lease, ArtifactLease)
    pins = artifact_root(lease.project) / ".pins"
    stylesheet = lease.artifact.root / "app.css"
    stylesheet.write_bytes(b"x" * len(stylesheet.read_bytes()))
    reporting = anyio.Event()
    run_sync = anyio.to_thread.run_sync

    async def hold_report(
        function: Callable[..., Any], *args: Any, **kwargs: Any
    ) -> Any:
        if getattr(function, "__func__", None) is ArtifactLease.record_corruption:
            reporting.set()
            await anyio.sleep_forever()
        return await run_sync(function, *args, **kwargs)

    monkeypatch.setattr(anyio.to_thread, "run_sync", hold_report)
    origin = gateway.view("runner", PORT)
    async with client_for(origin, port=PORT) as (http, _):
        assert (await redeem(http, origin.launch_link())).status_code == 204

        async def request() -> None:
            response = await http.get("/runner/app.css", headers=PAGE)
            assert response.status_code == 500

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(request)
            with anyio.fail_after(2):
                await reporting.wait()
                await origin.aclose()
    lease.close()

    assert not list(pins.iterdir())


# A notebook that runs in the reader's browser


@pytest.fixture
def saved(tmp_path: Path) -> Path:
    notebook = tmp_path / "report.py"
    notebook.write_text("import marimo\napp = marimo.App()\n", encoding="utf-8")
    return notebook


@pytest.fixture
def in_browser(
    fake: FakeHost,
    notebook_id: protocol.NotebookId,
    views: Mapping[str, ArtifactLease | Unpublished],
    assets: Path,
    saved: Path,
) -> Gateway:
    wheel = BrowserWheel(
        PurePosixPath("wheels/marimo-0.0.0-py3-none-any.whl"),
        "https://cdn.test/",
        "3.14.0",
        {},
    )
    site = replace(
        _site(notebook_id, views, assets), browser=InBrowser({None: saved}, wheel)
    )
    return Gateway(
        fake,
        offered=fake.project.operations,
        grant=Grant(serves(())),
        token=TOKEN,
        port=PORT,
        site=site,
    )


async def test_a_page_whose_notebook_runs_in_the_browser_names_its_configuration(
    in_browser: Gateway,
) -> None:
    async with browser(in_browser) as http:
        response = await http.get("/runner/")

    assert '{"":{"browser":"./_studio/browser/configuration.json"' in unescape(
        response.text
    )


async def test_the_configuration_carries_the_source_as_saved_now_and_the_grant(
    in_browser: Gateway, saved: Path
) -> None:
    async with browser(in_browser) as http:
        first = await http.get(
            "/runner/_studio/browser/configuration.json", headers=PAGE
        )
        saved.write_text("import marimo\napp = marimo.App(width='full')\n")
        second = await http.get(
            "/runner/_studio/browser/configuration.json", headers=PAGE
        )

    loaded = msgspec.json.decode(first.content, type=browser_model.BrowserConfiguration)
    assert first.headers["cache-control"] == "no-store"
    configuration = f"{ORIGIN}/runner/_studio/browser/configuration.json"
    assert urljoin(configuration, loaded.wheel) == (
        f"{ORIGIN}/_studio/assets/wheels/marimo-0.0.0-py3-none-any.whl"
    )
    assert loaded.pyodide == "https://cdn.test/"
    assert "runtime.run" in loaded.grant.operations
    assert "notebook.edit" not in loaded.grant.operations
    assert (
        "width='full'"
        in msgspec.json.decode(
            second.content, type=browser_model.BrowserConfiguration
        ).notebook.source
    )


async def test_a_server_host_serves_no_configuration(gateway: Gateway) -> None:
    async with browser(gateway) as http:
        response = await http.get(
            "/runner/_studio/browser/configuration.json", headers=PAGE
        )

    assert response.status_code == 404


async def test_a_file_response_cancelled_before_its_body_releases_its_lease(
    tmp_path: Path,
) -> None:
    lease = publish(tmp_path, "report", ())
    project = load_standalone_project(tmp_path / "views" / "report")
    pins = artifact_root(project) / ".pins"
    started = anyio.Event()

    async def send(message: Mapping[str, object]) -> None:
        if message["type"] == "http.response.start":
            started.set()
            await anyio.sleep_forever()

    scope = {"type": "http", "method": "GET", "headers": []}
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(
            send_artifact_file, lease, PurePosixPath("app.css"), scope, send
        )
        await started.wait()
        tasks.cancel_scope.cancel()
    lease.close()

    assert not any(pins.iterdir())
