"""Studio on the origin of the marimo server it runs in.

`compose_attached` with an `EditorOrigin` serves the shell, the workspace
API, and every view below `/_studio/` of marimo's server, each under a path
token. `carrier` stands in for marimo's server with Studio's dock: it
answers below a prefix and hands each request below `/_studio/` to the
Studio whose token it names, as the dock does once marimo admitted it.
Requests carry no cookie and no `Origin`, as through a proxy that drops
them.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urljoin

import httpx
import pytest

from marimo_studio._composition import Attached, EditorOrigin, compose_attached
from marimo_studio._delivery.asgi_client import client_for
from marimo_studio._gateway.listeners import App
from marimo_studio._host.capability import Receive, Scope, Send
from marimo_studio._serving import serving

from ..app_helpers import created_one_view
from ..upstream.support import FakeHost
from .test_workspace import mutation, policy_of, stream

pytestmark = pytest.mark.anyio

PREFIX = "/proxy/abc"
STUDIO = f"{PREFIX}/_studio/"


def carrier(attached: Attached) -> App:
    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        path: str = scope["path"]
        assert attached.mounted is not None
        below = path.removeprefix(STUDIO)
        assert path.startswith(STUDIO) and attached.mounted.serves(below), path
        await attached.mounted.answer(scope, receive, send, below)

    return app


@asynccontextmanager
async def mounted(
    tmp_path: Path, notebook: Path
) -> AsyncGenerator[tuple[httpx.AsyncClient, str]]:
    """A client of marimo's server with Studio for `notebook` on its
    origin, and the shell's URL as the dock opens it."""
    async with FakeHost(tmp_path) as fake:
        fake.add_notebook("analysis.py", ("answer",))
        async with (
            compose_attached(
                notebook,
                fake,
                serve=serving,
                framed_by=EditorOrigin(),
                report=lambda message: pytest.fail(message),
            ) as attached,
            client_for(carrier(attached), port=2718) as (http, _),
        ):
            yield (
                http,
                urljoin(f"http://127.0.0.1:2718{STUDIO}dock", attached.launch("")),
            )


@pytest.fixture
def with_view(notebook_path: Path) -> Path:
    created_one_view(notebook_path)
    return notebook_path


async def test_the_shell_loads_its_assets_and_api_beside_its_document(
    tmp_path: Path, with_view: Path
) -> None:
    async with mounted(tmp_path, with_view) as (http, shell):
        document = await http.get(shell)
        workspace = await http.get(urljoin(shell, "api/workspace"))

    policy = policy_of(document)
    assert shell.startswith(f"http://127.0.0.1:2718{STUDIO}s/")
    assert document.status_code == 200
    assert 'src="assets/' in document.text
    assert policy["frame-src"] == "'self'"
    assert workspace.status_code == 200
    assert workspace.json()["default_view"] == "dashboard"


async def test_a_view_link_opens_the_view_and_its_api_below_the_prefix(
    tmp_path: Path, with_view: Path
) -> None:
    async with mounted(tmp_path, with_view) as (http, shell):
        api = urljoin(shell, "api/")
        async with stream(http, f"{api}events") as events:
            await events.until("build", "dashboard")
        etag = (await http.get(f"{api}views/dashboard")).json()["etag"]
        launched = await http.post(
            f"{api}views/dashboard/launches", headers=mutation(etag)
        )
        view = urljoin(shell, launched.json()["url"])
        page = await http.get(view)
        async with http.stream("GET", f"{view}api/marimo/v1/events") as relayed:
            relayed_status = relayed.status_code
            relayed_type = relayed.headers["content-type"]

    assert launched.json()["url"].startswith("../../v/")
    assert view.startswith(f"http://127.0.0.1:2718{STUDIO}v/")
    assert view.endswith("/dashboard/")
    assert page.status_code == 200
    assert relayed_status == 200
    assert relayed_type.startswith("text/event-stream")


async def test_a_token_from_elsewhere_names_no_studio(
    tmp_path: Path, with_view: Path
) -> None:
    async with FakeHost(tmp_path) as fake:
        fake.add_notebook("analysis.py", ("answer",))
        async with compose_attached(
            with_view,
            fake,
            serve=serving,
            framed_by=EditorOrigin(),
            report=lambda message: pytest.fail(message),
        ) as attached:
            assert attached.mounted is not None
            shell = attached.launch("")

            assert attached.mounted.serves(shell)
            assert not attached.mounted.serves("s/guessed/")
            assert not attached.mounted.serves(shell.replace("s/", "v/", 1))


async def test_a_new_view_writes_studios_settings_into_the_notebook(
    tmp_path: Path, notebook_path: Path
) -> None:
    async with mounted(tmp_path, notebook_path) as (http, shell):
        api = urljoin(shell, "api/")
        etag = (await http.get(f"{api}workspace")).json()["etag"]
        created = await http.post(
            f"{api}views",
            headers=mutation(etag),
            json={"name": "summary", "starter": "marimo-studio/vanilla:default"},
        )

    assert created.status_code == 201, created.text
    assert "[tool.marimo-studio]" in notebook_path.read_text(encoding="utf-8")
