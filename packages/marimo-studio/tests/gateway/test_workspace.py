"""The Studio shell and the workspace API on the Studio origin, for the
Studio session, and the view origins that follow the workspace's views.

The gateway runs in front of a `FakeHost`, over a development loop for a
notebook with one Vanilla view. Requests arrive as from the shell's page,
and view pages are read on each view's own origin with its view session.
Each origin answers in process: `Served` stands in for the HTTP server and
records which ports serve.
"""

from __future__ import annotations

import json
import shutil
import socket
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import anyio
import httpx
import msgspec
import pytest

from marimo_studio._gateway.app import Gateway, LoopbackView, ViewSite
from marimo_studio._gateway.files import Assets
from marimo_studio._gateway.listeners import App, ViewListeners
from marimo_studio._gateway.protocol.grants import serves
from marimo_studio._gateway.studio import Studio as StudioOrigin
from marimo_studio._host.grant import Grant
from marimo_studio._protocol import workspace
from marimo_studio._upstream.port import Frame, FrameReader
from marimo_studio._workspace.config import load_studio
from marimo_studio._workspace.locations import studio_command
from marimo_studio._workspace_api.authoring import Authoring
from marimo_studio._workspace_api.development import Development

from ..app_helpers import created_one_view
from ..asgi_client import client_for
from ..upstream.support import FakeHost
from .asgi_support import UNREAD, redeem

pytestmark = pytest.mark.anyio

PORT = 49241
STUDIO_PORT = 49242
ORIGIN = f"http://127.0.0.1:{STUDIO_PORT}"
PAGE = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
API = "/api"
EDITOR = "http://127.0.0.1:2718/?access_token=t"


class Served:
    """Serves each listener's app in process. `apps` maps each port that
    serves to its app, and `ended` lists the ports whose listener ended, in
    order."""

    def __init__(self) -> None:
        self.apps: dict[int, App] = {}
        self.ended: list[int] = []

    @asynccontextmanager
    async def __call__(self, app: App, sock: socket.socket) -> AsyncGenerator[None]:
        port = sock.getsockname()[1]
        self.apps[port] = app
        try:
            yield
        finally:
            del self.apps[port]
            self.ended.append(port)


class Studio:
    def __init__(
        self,
        gateway: Gateway,
        development: Development,
        shell: StudioOrigin,
        listeners: ViewListeners,
        served: Served,
    ) -> None:
        self.gateway = gateway
        self.development = development
        self.shell = shell
        self.listeners = listeners
        self.served = served

    async def origin(self, view: str) -> LoopbackView:
        origin = await self.listeners.serving(view)
        assert origin is not None
        return origin


@pytest.fixture
async def studio(tmp_path: Path, notebook_path: Path) -> AsyncIterator[Studio]:
    created_one_view(notebook_path)
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "studio.js").write_text("export {};", encoding="utf-8")
    (assets / "studio.css").write_text("body {}", encoding="utf-8")
    served = Served()
    async with (
        FakeHost(tmp_path / "host") as fake,
        Development(notebook_path, editor=EDITOR) as development,
    ):
        notebook_id = fake.add_notebook("analysis.py", ("answer",))
        gateway = Gateway(
            fake,
            offered=fake.project.operations,
            grant=Grant(serves(())),
            token="workspace-test-token",
            port=PORT,
            site=ViewSite(notebook_id, development, assets, framing=(STUDIO_PORT,)),
        )
        authoring = Authoring(development, lambda _: None)
        async with ViewListeners(gateway, authoring, served) as listeners:
            shell = StudioOrigin(
                authoring,
                port=STUDIO_PORT,
                assets=Assets(assets),
                launch=listeners.launch,
                ping=15,
                sources=UNREAD,
            )
            yield Studio(gateway, development, shell, listeners, served)
            await shell.aclose()
        await gateway.aclose()


@asynccontextmanager
async def shell(studio: Studio) -> AsyncGenerator[httpx.AsyncClient]:
    """A client holding the Studio session, as the shell's page after a
    launch."""
    async with client_for(studio.shell, port=STUDIO_PORT) as (http, _):
        opened = await redeem(http, studio.shell.launch_link())
        assert opened.status_code == 204
        http.headers.update(PAGE)
        yield http


@asynccontextmanager
async def pages(
    studio: Studio, view: str = "dashboard"
) -> AsyncGenerator[httpx.AsyncClient]:
    """A client of `view`'s origin holding its view session."""
    origin = await studio.origin(view)
    async with client_for(origin, port=origin.origin.port) as (http, _):
        opened = await redeem(http, origin.launch_link())
        assert opened.status_code == 204
        yield http


def mutation(etag: str, key: str = "k-1") -> dict[str, str]:
    return {"Idempotency-Key": key, "If-Match": etag}


async def json_of(response: httpx.Response) -> Any:
    await response.aread()
    return json.loads(response.content)


class Events:
    """The frames of one event stream response, read across calls."""

    def __init__(self, response: httpx.Response) -> None:
        self.headers = response.headers
        self._chunks = response.aiter_raw()
        self._reader = FrameReader()
        self._pending: list[Frame] = []

    async def until(self, event: str, view: str | None = None) -> list[Frame]:
        """The frames up to and including the next `event`, or with `view`
        the next completed build of that view."""
        seen: list[Frame] = []
        while True:
            while self._pending:
                frame = self._pending.pop(0)
                seen.append(frame)
                if frame.event == event and (view is None or _built(frame, view)):
                    return seen
            chunk = await anext(self._chunks)
            self._pending.extend(self._reader.feed(chunk))


def _built(frame: Frame, view: str) -> bool:
    build = json.loads(frame.data)["build"]
    return build["view"] == view and build["state"]["status"] == "completed"


@asynccontextmanager
async def stream(
    http: httpx.AsyncClient, path: str, headers: dict[str, str] | None = None
) -> AsyncGenerator[Events]:
    async with http.stream("GET", path, headers=headers) as response:
        yield Events(response)


def document_path(name: str) -> str:
    return quote(name, safe="")


# The shell


async def test_the_shell_document_loads_studio_s_assets(studio: Studio) -> None:
    async with shell(studio) as http:
        response = await http.get("/")
        script = await http.get("/assets/studio.js")

    assert response.status_code == 200
    assert '<script type="module" src="assets/studio.js">' in response.text
    assert 'href="assets/studio.css"' in response.text
    assert '<div id="marimo-studio-root">' in response.text
    assert script.text == "export {};"


async def test_the_shell_link_opens_the_shell(studio: Studio) -> None:
    link = urlsplit(studio.shell.launch_link())
    async with client_for(studio.shell, port=STUDIO_PORT) as (http, _):
        page = await http.get(link.path)

    assert f"{link.scheme}://{link.netloc}" == ORIGIN
    assert (link.path, link.query) == ("/open", "")
    assert page.status_code == 200
    assert 'data-marimo-studio-state="launching"' in page.text


async def test_the_shell_needs_the_session(studio: Studio) -> None:
    async with client_for(studio.shell, port=STUDIO_PORT) as (http, _):
        response = await http.get("/")

    assert response.status_code == 401
    assert "terminal" in response.text


async def test_the_workspace_api_needs_the_session(studio: Studio) -> None:
    async with client_for(studio.shell, port=STUDIO_PORT) as (http, _):
        response = await http.get(f"{API}/views", headers=PAGE)

    assert response.status_code == 401
    assert response.json()["type"] == "urn:marimo:problem:unauthorized"


async def test_the_workspace_api_answers_only_studio_s_own_pages(
    studio: Studio,
) -> None:
    async with shell(studio) as http:
        response = await http.get(
            f"{API}/views", headers={"Sec-Fetch-Site": "cross-site"}
        )

    assert response.status_code == 403


# Reads


async def test_the_views_list_their_provider_default_and_revision(
    studio: Studio,
) -> None:
    async with shell(studio) as http:
        response = await http.get(f"{API}/views")

    (view,) = msgspec.json.decode(response.content, type=workspace.ViewList).views
    assert (view.name, view.provider, view.default, view.url) == (
        "dashboard",
        "marimo-studio/vanilla",
        True,
        "/dashboard/",
    )
    assert view.revision is not None


async def test_the_workspace_names_its_default_view(studio: Studio) -> None:
    async with shell(studio) as http:
        response = await http.get(f"{API}/workspace")

    record = msgspec.json.decode(response.content, type=workspace.Workspace)
    assert record.default_view == "dashboard"
    assert record.view_root == "studio/analysis"


async def test_the_workspace_links_the_notebook_s_editor(studio: Studio) -> None:
    async with shell(studio) as http:
        response = await http.get(f"{API}/workspace")

    record = msgspec.json.decode(response.content, type=workspace.Workspace)
    assert record.editor == EDITOR


async def test_providers_and_starters_are_listed(studio: Studio) -> None:
    async with shell(studio) as http:
        providers = await http.get(f"{API}/providers")
        starters = await http.get(f"{API}/starters")

    keys = {
        provider.key
        for provider in msgspec.json.decode(
            providers.content, type=workspace.ProviderList
        ).providers
    }
    listed = msgspec.json.decode(starters.content, type=workspace.StarterList)
    assert "marimo-studio/vanilla" in keys
    assert listed.default_starter in {starter.id for starter in listed.starters}


async def test_a_view_lists_its_editable_documents(studio: Studio) -> None:
    async with shell(studio) as http:
        response = await http.get(f"{API}/views/dashboard/documents")

    listed = msgspec.json.decode(response.content, type=workspace.DocumentList)
    documents = {str(document.path): document for document in listed.documents}
    assert {"view.toml", "index.html"} <= documents.keys()
    assert documents["index.html"].access == "edit"
    assert documents["index.html"].revision is not None


async def test_a_document_reads_with_its_revision(studio: Studio) -> None:
    async with shell(studio) as http:
        listed = await http.get(f"{API}/views/dashboard/documents")
        response = await http.get(f"{API}/views/dashboard/documents/index.html")

    documents = msgspec.json.decode(listed.content, type=workspace.DocumentList)
    revision = {str(item.path): item.revision for item in documents.documents}[
        "index.html"
    ]
    content = msgspec.json.decode(response.content, type=workspace.DocumentContent)
    assert content.revision == revision
    assert "<html" in content.content


async def test_a_document_the_view_does_not_list_is_not_found(studio: Studio) -> None:
    async with shell(studio) as http:
        response = await http.get(
            f"{API}/views/dashboard/documents/{document_path('../analysis.py')}"
        )

    assert response.status_code == 404
    assert response.json()["type"] == "urn:marimo:problem:not-found"


async def test_a_view_whose_folder_was_removed_says_so(studio: Studio) -> None:
    async with shell(studio) as http:
        await create(http, "other")
        dashboard = (await http.get(f"{API}/views/dashboard")).json()
        await http.patch(
            f"{API}/views/dashboard",
            headers=mutation(dashboard["etag"]),
            json={"default": True},
        )
        root = studio.development.path.parent / "studio" / "analysis" / "dashboard"
        async with stream(http, f"{API}/events") as events:
            await events.until("ready")
            await anyio.to_thread.run_sync(shutil.rmtree, root)
            await studio.development.refresh()
            frames = await events.until("build", "dashboard")
        reads = [
            await http.get(f"{API}/views/dashboard/documents/{path}")
            for path in ("view.toml", "index.html")
        ]

    for response in reads:
        assert response.status_code == 404
        problem = response.json()
        assert problem["type"] == "urn:marimo:problem:not-found"
        assert "has no project folder" in problem["detail"]
    [diagnostic] = json.loads(frames[-1].data)["build"]["state"]["diagnostics"]
    assert diagnostic["code"] == "view-project-missing"
    command = studio_command("view", "create", studio.development.path, "dashboard")
    assert f"`{command}`" in diagnostic["hint"]


# Writes


async def read(http: httpx.AsyncClient, name: str) -> workspace.DocumentContent:
    response = await http.get(f"{API}/views/dashboard/documents/{name}")
    return msgspec.json.decode(response.content, type=workspace.DocumentContent)


async def test_a_write_at_the_read_revision_rebuilds_the_view(studio: Studio) -> None:
    async with shell(studio) as http:
        before = await read(http, "index.html")
        old = studio.development.view("dashboard")
        async with stream(http, f"{API}/events") as events:
            await events.until("ready")
            written = await http.put(
                f"{API}/views/dashboard/documents/index.html",
                headers=mutation(before.revision),
                json={"content": before.content.replace("</body>", "<p>Q4</p></body>")},
            )
            live = await events.until("view")

    record = msgspec.json.decode(written.content, type=workspace.Document)
    assert written.status_code == 200
    assert record.revision != before.revision
    kinds = [frame.event for frame in live]
    assert kinds[0] == "document" and "build" in kinds
    view = msgspec.json.decode(live[-1].data, type=workspace.ViewMessage).view
    assert old is not None and view.revision != old.revision


async def test_a_stale_write_answers_with_the_current_document(studio: Studio) -> None:
    async with shell(studio) as http:
        before = await read(http, "index.html")
        first = await http.put(
            f"{API}/views/dashboard/documents/index.html",
            headers=mutation(before.revision, "first"),
            json={"content": before.content + "\n"},
        )
        stale = await http.put(
            f"{API}/views/dashboard/documents/index.html",
            headers=mutation(before.revision, "second"),
            json={"content": "overwrite"},
        )
        after = await read(http, "index.html")

    problem = msgspec.json.decode(stale.content, type=workspace.SourceConflictProblem)
    assert first.status_code == 200
    assert stale.status_code == 412
    assert problem.document is not None
    assert problem.document.revision == after.revision
    assert problem.document.content == before.content + "\n"
    assert after.content == before.content + "\n"


async def test_a_write_to_a_removed_file_answers_with_no_document(
    studio: Studio, notebook_path: Path
) -> None:
    notes = load_studio(notebook_path).views["dashboard"].root / "AGENTS.md"
    async with shell(studio) as http:
        before = await read(http, "AGENTS.md")
        notes.unlink()
        stale = await http.put(
            f"{API}/views/dashboard/documents/AGENTS.md",
            headers=mutation(before.revision),
            json={"content": before.content + "\n"},
        )

    problem = msgspec.json.decode(stale.content, type=workspace.SourceConflictProblem)
    assert stale.status_code == 412
    assert problem.document is None
    assert not notes.exists()


async def test_a_retried_write_answers_once(studio: Studio) -> None:
    async with shell(studio) as http:
        before = await read(http, "index.html")
        body = {"content": before.content + "<!-- once -->"}
        first = await http.put(
            f"{API}/views/dashboard/documents/index.html",
            headers=mutation(before.revision, "retry"),
            json=body,
        )
        again = await http.put(
            f"{API}/views/dashboard/documents/index.html",
            headers=mutation(before.revision, "retry"),
            json=body,
        )
        other = await http.put(
            f"{API}/views/dashboard/documents/index.html",
            headers=mutation(before.revision, "retry"),
            json={"content": "something else"},
        )

    assert (first.status_code, again.status_code) == (200, 200)
    assert again.content == first.content
    assert other.status_code == 409


@pytest.mark.parametrize(
    "headers",
    [{"If-Match": "sha256:0"}, {"Idempotency-Key": "k"}],
    ids=["no key", "no precondition"],
)
async def test_a_write_needs_its_key_and_precondition(
    studio: Studio, headers: dict[str, str]
) -> None:
    async with shell(studio) as http:
        response = await http.put(
            f"{API}/views/dashboard/documents/index.html",
            headers=headers,
            json={"content": "x"},
        )

    assert response.status_code == 400
    assert response.json()["type"] == "urn:marimo:problem:invalid-request"


async def test_a_write_with_an_unknown_member_is_invalid(studio: Studio) -> None:
    async with shell(studio) as http:
        before = await read(http, "index.html")
        response = await http.put(
            f"{API}/views/dashboard/documents/index.html",
            headers=mutation(before.revision),
            json={"content": "x", "revision": before.revision},
        )
        after = await read(http, "index.html")

    assert response.status_code == 400
    assert after.content == before.content


# Views


async def test_a_view_created_from_a_starter_is_listed_and_served(
    studio: Studio,
) -> None:
    async with shell(studio) as http:
        etag = (await http.get(f"{API}/workspace")).json()["etag"]
        async with stream(http, f"{API}/events") as events:
            await events.until("ready")
            created = await http.post(
                f"{API}/views",
                headers=mutation(etag),
                json={"name": "summary", "starter": "marimo-studio/vanilla:default"},
            )
            await events.until("build", "summary")
        listed = await http.get(f"{API}/views")
    async with pages(studio, "summary") as viewer:
        page = await viewer.get("/summary/")
        other = await viewer.get("/dashboard/")

    view = msgspec.json.decode(created.content, type=workspace.View)
    assert created.status_code == 201
    assert (view.name, view.default) == ("summary", False)
    assert [item["name"] for item in listed.json()["views"]] == ["dashboard", "summary"]
    assert page.status_code == 200
    assert other.status_code == 404


async def test_a_created_view_gets_an_origin_of_its_own(studio: Studio) -> None:
    dashboard = await studio.origin("dashboard")
    async with shell(studio) as http:
        await create(http, "summary")
    summary = await studio.origin("summary")

    assert summary.origin.port != dashboard.origin.port
    assert set(studio.served.apps) == {dashboard.origin.port, summary.origin.port}


async def test_a_view_created_against_a_stale_workspace_answers_412(
    studio: Studio,
) -> None:
    async with shell(studio) as http:
        response = await http.post(
            f"{API}/views",
            headers=mutation("stale"),
            json={"name": "summary", "starter": "marimo-studio/vanilla:default"},
        )
        current = await http.get(f"{API}/workspace")

    problem = msgspec.json.decode(
        response.content, type=workspace.WorkspaceChangedProblem
    )
    assert response.status_code == 412
    assert problem.workspace == msgspec.json.decode(
        current.content, type=workspace.Workspace
    )


async def test_a_taken_name_is_a_conflict(studio: Studio) -> None:
    async with shell(studio) as http:
        etag = (await http.get(f"{API}/workspace")).json()["etag"]
        response = await http.post(
            f"{API}/views",
            headers=mutation(etag),
            json={"name": "dashboard", "starter": "marimo-studio/vanilla:default"},
        )

    assert response.status_code == 409


async def create(http: httpx.AsyncClient, name: str) -> workspace.View:
    etag = (await http.get(f"{API}/workspace")).json()["etag"]
    response = await http.post(
        f"{API}/views",
        headers=mutation(etag, f"create-{name}"),
        json={"name": name, "starter": "marimo-studio/vanilla:default"},
    )
    assert response.status_code == 201, response.text
    return msgspec.json.decode(response.content, type=workspace.View)


async def test_a_renamed_view_moves_to_its_new_page(studio: Studio) -> None:
    async with shell(studio) as http:
        draft = await create(http, "draft")
        async with stream(http, f"{API}/events") as events:
            await events.until("ready")
            renamed = await http.patch(
                f"{API}/views/draft",
                headers=mutation(draft.etag),
                json={"name": "final"},
            )
            live = await events.until("build", "final")
    async with pages(studio, "final") as viewer:
        new = await viewer.get("/final/")
        old = await viewer.get("/draft/")

    view = msgspec.json.decode(renamed.content, type=workspace.View)
    assert renamed.status_code == 200
    assert view.name == "final"
    assert ("view.removed", {"id": "draft"}) in [
        (frame.event, {"id": json.loads(frame.data).get("id")}) for frame in live
    ]
    assert (old.status_code, new.status_code) == (404, 200)


async def test_a_renamed_view_gets_a_fresh_origin_and_its_old_one_closes(
    studio: Studio,
) -> None:
    async with shell(studio) as http:
        draft = await create(http, "draft")
        before = await studio.origin("draft")
        async with stream(http, f"{API}/events") as events:
            await events.until("ready")
            await http.patch(
                f"{API}/views/draft",
                headers=mutation(draft.etag),
                json={"name": "final"},
            )
            await events.until("build", "final")
    after = await studio.origin("final")
    async with client_for(before, port=before.origin.port) as (http, _):
        refused = await http.get("/draft/")

    assert await studio.listeners.serving("draft") is None
    assert after.origin.port != before.origin.port
    assert before.origin.port in studio.served.ended
    assert before.origin.port not in studio.served.apps
    assert refused.json()["detail"] == "Studio is shutting down"


async def test_a_view_made_default_is_the_workspace_s_default(studio: Studio) -> None:
    async with shell(studio) as http:
        draft = await create(http, "draft")
        updated = await http.patch(
            f"{API}/views/draft", headers=mutation(draft.etag), json={"default": True}
        )
        listed = await http.get(f"{API}/views")
        current = (await http.get(f"{API}/workspace")).json()

    assert updated.json()["default"] is True
    assert {item["name"]: item["default"] for item in listed.json()["views"]} == {
        "dashboard": False,
        "draft": True,
    }
    assert current["default_view"] == "draft"


async def test_a_deleted_view_leaves_the_list_and_stops_serving(studio: Studio) -> None:
    async with shell(studio) as http:
        draft = await create(http, "draft")
        port = (await studio.origin("draft")).origin.port
        deleted = await http.delete(f"{API}/views/draft", headers=mutation(draft.etag))
        listed = await http.get(f"{API}/views")
        launched = await launch(http, "draft", draft.etag)

    assert deleted.status_code == 204
    assert [item["name"] for item in listed.json()["views"]] == ["dashboard"]
    assert await studio.listeners.serving("draft") is None
    assert port not in studio.served.apps
    assert launched.status_code == 404


async def test_a_deleted_view_ends_its_streams_and_its_session(studio: Studio) -> None:
    async with shell(studio) as http:
        draft = await create(http, "draft")
        origin = await studio.origin("draft")
        async with pages(studio, "draft") as viewer:
            async with stream(viewer, "/draft/_studio/events") as events:
                await events.until("ready")
                await http.delete(f"{API}/views/draft", headers=mutation(draft.etag))
                with pytest.raises(StopAsyncIteration):
                    await events.until("view")
            page = await viewer.get("/draft/")

    assert origin.origin.port in studio.served.ended
    assert page.json()["detail"] == "Studio is shutting down"


async def test_a_link_to_another_view_leads_to_that_view_s_origin(
    studio: Studio,
) -> None:
    navigation = {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "navigate"}
    async with shell(studio) as http:
        await create(http, "summary")
    summary = await studio.origin("summary")
    async with pages(studio) as viewer:
        followed = await viewer.get("/summary/", headers=navigation)
        fetched = await viewer.get("/summary/", headers={"Sec-Fetch-Mode": "cors"})
    dashboard = await studio.origin("dashboard")
    async with client_for(dashboard, port=dashboard.origin.port) as (http, _):
        unopened = await http.get("/summary/", headers=navigation)
    link = urlsplit(followed.headers["location"])
    async with client_for(summary, port=summary.origin.port) as (http, _):
        opened = await redeem(http, followed.headers["location"])

    assert followed.status_code == 303
    assert (f"{link.scheme}://{link.netloc}", link.path, link.query) == (
        summary.origin.url,
        "/_studio/open",
        "view=summary",
    )
    assert opened.status_code == 204
    assert (fetched.status_code, unopened.status_code) == (404, 404)


async def test_closing_the_listeners_ends_every_view_origin(
    studio: Studio,
) -> None:
    served = Served()
    async with ViewListeners(
        studio.gateway, Authoring(studio.development, lambda _: None), served
    ) as listeners:
        async with shell(studio) as http:
            await create(http, "summary")
        origins = [await listeners.serving(name) for name in ("dashboard", "summary")]
        ports = {origin.origin.port for origin in origins if origin is not None}

    assert len(ports) == 2
    assert served.apps == {}
    assert set(served.ended) == ports
    assert await listeners.serving("dashboard") is None


async def test_a_view_whose_socket_cannot_bind_waits_for_its_record_to_change(
    studio: Studio,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    binds: list[None] = []

    def refuse() -> socket.socket:
        binds.append(None)
        raise OSError("no free port")

    monkeypatch.setattr("marimo_studio._gateway.listeners.loopback_socket", refuse)
    async with shell(studio) as http:
        async with stream(http, f"{API}/events") as events:
            await events.until("ready")
            await create(http, "summary")
            await events.until("build", "summary")
        unbound = await studio.listeners.serving("summary")
        refused = len(binds)
        before = await read(http, "index.html")
        async with stream(http, f"{API}/events") as events:
            await events.until("ready")
            await http.put(
                f"{API}/views/dashboard/documents/index.html",
                headers=mutation(before.revision),
                json={"content": before.content.replace("</body>", "<p>Q4</p></body>")},
            )
            await events.until("build", "dashboard")
        still = await studio.listeners.serving("summary")
        retried = len(binds)
        monkeypatch.undo()
        summary = (await http.get(f"{API}/views/summary")).json()
        await http.patch(
            f"{API}/views/summary",
            headers=mutation(summary["etag"], "k-2"),
            json={"default": True},
        )
        bound = await studio.listeners.serving("summary")

    reports = [
        record
        for record in caplog.records
        if "could not serve view summary" in record.getMessage()
    ]
    assert (unbound, still) == (None, None)
    assert retried == refused
    assert len(reports) == refused
    assert bound is not None


class Failing(Served):
    """Serves each view in process, except that the server of view `name`
    fails as it starts, or with `serving` once `crash` is set. `failed` is
    set once that server has stopped."""

    def __init__(self, name: str, *, serving: bool) -> None:
        super().__init__()
        self.name = name
        self.serving = serving
        self.crash = anyio.Event()
        self.failed = anyio.Event()

    @asynccontextmanager
    async def __call__(self, app: App, sock: socket.socket) -> AsyncGenerator[None]:
        if not isinstance(app, LoopbackView) or app.name != self.name:
            async with super().__call__(app, sock):
                yield
            return
        if not self.serving:
            self.failed.set()
            raise RuntimeError("the server could not start")
        # A server runs in a task beside its context, so its failure cancels
        # the context's body and leaves the context with the error.
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(self._fail)
            try:
                async with super().__call__(app, sock):
                    yield
            finally:
                self.failed.set()
            tasks.cancel_scope.cancel()

    async def _fail(self) -> None:
        await self.crash.wait()
        raise RuntimeError("the server stopped")


@pytest.mark.parametrize("serving", [False, True], ids=["starting", "serving"])
async def test_a_view_whose_server_fails_ends_alone(
    studio: Studio, serving: bool, caplog: pytest.LogCaptureFixture
) -> None:
    async with shell(studio) as http, stream(http, f"{API}/events") as events:
        await events.until("ready")
        await create(http, "summary")
        await events.until("build", "summary")
    served = Failing("summary", serving=serving)
    async with ViewListeners(
        studio.gateway, Authoring(studio.development, lambda _: None), served
    ) as listeners:
        served.crash.set()
        await served.failed.wait()
        await anyio.wait_all_tasks_blocked()
        failed = await listeners.serving("summary")
        dashboard = await listeners.serving("dashboard")
        ports = set(served.apps)

    reports = [
        record
        for record in caplog.records
        if "could not serve view summary" in record.getMessage()
    ]
    assert failed is None
    assert dashboard is not None
    assert ports == {dashboard.origin.port}
    assert len(reports) == 1


async def test_a_stale_view_etag_answers_with_the_current_view(studio: Studio) -> None:
    async with shell(studio) as http:
        response = await http.delete(
            f"{API}/views/dashboard", headers=mutation("stale")
        )
        current = (await http.get(f"{API}/views/dashboard")).json()

    problem = msgspec.json.decode(response.content, type=workspace.ViewChangedProblem)
    assert response.status_code == 412
    assert problem.view is not None and problem.view.etag == current["etag"]


# Streams


async def test_the_workspace_stream_opens_with_a_snapshot(studio: Studio) -> None:
    async with shell(studio) as http, stream(http, f"{API}/events") as events:
        frames = await events.until("ready")

    assert events.headers["content-type"].startswith("text/event-stream")
    assert [frame.event for frame in frames][:2] == ["workspace", "view"]
    assert frames[-1].id is not None
    assert all(frame.id is None for frame in frames[:-1])


async def test_a_reconnect_at_the_current_cursor_receives_ready_alone(
    studio: Studio,
) -> None:
    async with shell(studio) as http:
        async with stream(http, f"{API}/events") as first:
            cursor = (await first.until("ready"))[-1].id
        assert cursor is not None
        async with stream(
            http, f"{API}/events", headers={"Last-Event-ID": cursor}
        ) as second:
            frames = await second.until("ready")

    assert [frame.event for frame in frames] == ["ready"]


async def test_a_view_page_learns_its_new_revision(studio: Studio) -> None:
    async with shell(studio) as http, pages(studio) as viewer:
        before = await read(http, "index.html")
        async with stream(viewer, "/dashboard/_studio/events") as events:
            opened = await events.until("ready")
            await http.put(
                f"{API}/views/dashboard/documents/index.html",
                headers=mutation(before.revision),
                json={
                    "content": before.content.replace("</body>", "<i>new</i></body>")
                },
            )
            live = await events.until("view")

    first = msgspec.json.decode(opened[0].data, type=workspace.ViewMessage).view
    latest = msgspec.json.decode(live[-1].data, type=workspace.ViewMessage).view
    assert [frame.event for frame in opened] == ["view", "ready"]
    assert {frame.event for frame in live} == {"view"}
    assert latest.revision != first.revision


# Preview frames


def policy_of(response: httpx.Response) -> dict[str, str]:
    return {
        name: sources.strip()
        for name, _, sources in (
            part.strip().partition(" ")
            for part in response.headers["content-security-policy"].split(";")
        )
    }


async def launch(
    http: httpx.AsyncClient, name: str, etag: str, key: str = "launch-1"
) -> httpx.Response:
    return await http.post(f"{API}/views/{name}/launches", headers=mutation(etag, key))


async def dashboard_etag(http: httpx.AsyncClient) -> str:
    return (await http.get(f"{API}/views/dashboard")).json()["etag"]


async def test_the_shell_frames_loopback_origins_and_connects_to_its_own(
    studio: Studio,
) -> None:
    async with shell(studio) as http:
        response = await http.get("/")

    policy = policy_of(response)
    assert policy["frame-src"] == "http://127.0.0.1:* http://localhost:*"
    assert policy["connect-src"] == "'self'"
    assert policy["script-src"] == "'self'"
    assert policy["frame-ancestors"] == "'none'"


@pytest.mark.parametrize("path", ["/open", "/missing"])
async def test_studio_origin_pages_are_never_framed(studio: Studio, path: str) -> None:
    async with shell(studio) as http:
        response = await http.get(path)

    assert policy_of(response)["frame-ancestors"] == "'none'"


async def test_a_view_launch_opens_the_view_on_its_own_origin(studio: Studio) -> None:
    async with shell(studio) as http:
        response = await launch(http, "dashboard", await dashboard_etag(http))
    issued = msgspec.json.decode(response.content, type=workspace.ViewLaunch)
    link = urlsplit(issued.url)
    origin = await studio.origin("dashboard")
    async with client_for(origin, port=origin.origin.port) as (viewer, _):
        framed = await viewer.get(
            f"{link.path}?{link.query}",
            headers={"Sec-Fetch-Site": "same-site", "Sec-Fetch-Dest": "iframe"},
        )
        opened = await redeem(viewer, issued.url)
        page = await viewer.get(
            "/dashboard/", headers={"Sec-Fetch-Site": "same-origin"}
        )

    assert response.status_code == 200
    assert issued.view == "dashboard"
    assert (f"{link.scheme}://{link.netloc}", link.path, link.query) == (
        origin.origin.url,
        "/_studio/open",
        "view=dashboard",
    )
    assert framed.status_code == 200
    assert policy_of(framed)["frame-ancestors"] == ORIGIN
    assert opened.status_code == 204
    assert page.status_code == 200
    assert policy_of(page)["frame-ancestors"] == f"'self' {ORIGIN}"


async def test_a_shell_opened_at_localhost_opens_its_views_at_localhost(
    studio: Studio,
) -> None:
    # `127.0.0.1` and `localhost` are two sites, and a browser withholds a
    # `SameSite=Strict` session from a frame of the other site.
    local = f"http://localhost:{STUDIO_PORT}"
    async with client_for(studio.shell, port=STUDIO_PORT) as (http, _):
        http.headers["Host"] = f"localhost:{STUDIO_PORT}"
        opened = await redeem(http, studio.shell.launch_link("localhost"))
        http.headers.update({"Origin": local, "Sec-Fetch-Site": "same-origin"})
        response = await launch(http, "dashboard", await dashboard_etag(http))
    link = urlsplit(response.json()["url"])
    origin = await studio.origin("dashboard")
    async with client_for(origin, port=origin.origin.port) as (viewer, _):
        viewer.headers["Host"] = link.netloc
        launched = await redeem(viewer, response.json()["url"])
        page = await viewer.get(
            "/dashboard/", headers={"Sec-Fetch-Site": "same-origin"}
        )

    assert opened.status_code == 204
    assert link.netloc == f"localhost:{origin.origin.port}"
    assert launched.status_code == 204
    assert policy_of(page)["frame-ancestors"] == f"'self' {local}"


async def test_a_shell_inside_marimos_editor_is_framed_by_the_editor_alone(
    studio: Studio, tmp_path: Path
) -> None:
    editor = "http://localhost:2718"
    framed = StudioOrigin(
        Authoring(studio.development, lambda _: None),
        port=STUDIO_PORT,
        assets=Assets(tmp_path / "assets"),
        launch=studio.listeners.launch,
        ping=15,
        sources=UNREAD,
        framed_by=2718,
    )
    async with client_for(framed, port=STUDIO_PORT) as (http, _):
        http.headers["Host"] = f"localhost:{STUDIO_PORT}"
        link = urlsplit(framed.launch_link("localhost"))
        # What the editor's frame sends when it opens the launch link.
        launch_page = await http.get(
            link.path,
            headers={"Sec-Fetch-Site": "same-site", "Sec-Fetch-Dest": "iframe"},
        )
        opened = await redeem(http, link.geturl())
        page = await http.get("/", headers={"Sec-Fetch-Site": "same-origin"})
        elsewhere = await http.get(
            "/", headers={"Sec-Fetch-Site": "same-site", "Sec-Fetch-Dest": "iframe"}
        )
    await framed.aclose()

    assert launch_page.status_code == 200
    assert policy_of(launch_page)["frame-ancestors"] == editor
    assert opened.status_code == 204
    assert page.status_code == 200
    assert policy_of(page)["frame-ancestors"] == editor
    assert elsewhere.status_code == 403


async def test_a_view_launch_key_opens_one_view_session(studio: Studio) -> None:
    async with shell(studio) as http:
        response = await launch(http, "dashboard", await dashboard_etag(http))
    url = response.json()["url"]
    origin = await studio.origin("dashboard")
    async with client_for(origin, port=origin.origin.port) as (first, _):
        opened = await redeem(first, url)
    async with client_for(origin, port=origin.origin.port) as (second, _):
        replayed = await redeem(second, url)
        page = await second.get("/dashboard/")

    assert opened.status_code == 204
    assert replayed.status_code == 401
    assert page.status_code == 401


async def test_a_retried_launch_answers_with_the_same_link(studio: Studio) -> None:
    async with shell(studio) as http:
        etag = await dashboard_etag(http)
        first = await launch(http, "dashboard", etag, "once")
        again = await launch(http, "dashboard", etag, "once")
        other = await launch(http, "dashboard", etag, "twice")

    assert again.json() == first.json()
    assert other.json()["url"] != first.json()["url"]


async def test_a_launch_of_a_changed_view_answers_with_the_current_view(
    studio: Studio,
) -> None:
    async with shell(studio) as http:
        response = await launch(http, "dashboard", "stale")
        etag = await dashboard_etag(http)

    problem = msgspec.json.decode(response.content, type=workspace.ViewChangedProblem)
    assert response.status_code == 412
    assert problem.view is not None and problem.view.etag == etag


async def test_a_launch_of_an_unknown_view_is_not_found(studio: Studio) -> None:
    async with shell(studio) as http:
        response = await launch(http, "elsewhere", "any")

    assert response.status_code == 404
    assert response.json()["type"] == "urn:marimo:problem:not-found"


@pytest.mark.parametrize(
    "headers",
    [{"If-Match": "sha256:0"}, {"Idempotency-Key": "k"}],
    ids=["no key", "no precondition"],
)
async def test_a_launch_needs_its_key_and_precondition(
    studio: Studio, headers: dict[str, str]
) -> None:
    async with shell(studio) as http:
        response = await http.post(f"{API}/views/dashboard/launches", headers=headers)

    assert response.status_code == 400


async def test_the_entry_document_names_the_revision_its_view_serves(
    studio: Studio,
) -> None:
    async with shell(studio) as http, pages(studio) as viewer:
        before = (await http.get(f"{API}/views/dashboard")).json()["revision"]
        first = await viewer.get("/dashboard/")
        document = await read(http, "index.html")
        async with stream(http, f"{API}/events") as events:
            await events.until("ready")
            await http.put(
                f"{API}/views/dashboard/documents/index.html",
                headers=mutation(document.revision),
                json={
                    "content": document.content.replace("</body>", "<b>2</b></body>")
                },
            )
            await events.until("view")
        after = (await http.get(f"{API}/views/dashboard")).json()["revision"]
        second = await viewer.get("/dashboard/")

    assert before != after
    assert f'data-marimo-studio-revision="{before}"' in first.text
    assert f'data-marimo-studio-revision="{after}"' in second.text
