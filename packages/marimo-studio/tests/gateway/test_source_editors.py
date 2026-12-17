from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from marimo_export.host import HostClient

from marimo_studio._delivery.asgi_client import client_for
from marimo_studio._gateway.files import Assets
from marimo_studio._gateway.studio import Studio
from marimo_studio._gateway.workspace import Sources
from marimo_studio._protocol import protocol, workspace
from marimo_studio._upstream.marimo import MarimoHost
from marimo_studio._upstream.port import Snapshot
from marimo_studio._upstream.sources import Input, editor_links, inspect_sources
from marimo_studio._workspace_api.port import Workspace

from .asgi_support import redeem

pytestmark = pytest.mark.anyio


async def test_editor_redirect_follows_the_active_notebook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notebook = protocol.NotebookId("lab")
    async with HostClient(
        "http://127.0.0.1:2718/base/api/marimo/v1",
        "discovery-secret",
        access_token="editor-secret",
    ) as client:
        host = MarimoHost(client, launched_notebook=notebook)
        monkeypatch.setattr(host, "notebook", AsyncMock(return_value=Snapshot((), "c")))
        active = [(host, notebook)]

        async def inspect() -> workspace.SourceList:
            return await inspect_sources(
                [Input("lab", None, active=active[0])],
                {"XDG_STATE_HOME": str(tmp_path)},
            )

        studio = Studio(
            AsyncMock(spec=Workspace),
            port=49242,
            assets=Assets(tmp_path),
            launch=AsyncMock(),
            ping=15,
            sources=Sources(inspect, AsyncMock(), lambda: editor_links(active)),
        )
        try:
            async with client_for(studio, port=49242) as (http, _):
                assert (await redeem(http, studio.launch_link())).status_code == 204
                response = await http.get("/api/sources")
                assert response.status_code == 200
                assert "discovery-secret" not in response.text
                assert "editor-secret" not in response.text
                path = response.json()["sources"][0]["editor"]
                assert path.startswith("/editor/")
                blocked = await http.get(path, headers={"Sec-Fetch-Site": "same-site"})
                assert blocked.status_code == 403
                opened = await http.get(path, headers={"Sec-Fetch-Site": "same-origin"})
                assert opened.status_code == 302
                assert opened.headers["location"] == client.editor_url
                assert opened.headers["cache-control"] == "no-store"
                assert opened.headers["referrer-policy"] == "no-referrer"
                active.clear()
                assert (await http.get(path)).status_code == 404
                active.append((host, notebook))
                http.cookies.clear()
                assert (await http.get(path)).status_code == 401
        finally:
            await studio.aclose()


async def test_editor_requires_the_notebook_launched_by_studio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notebook = protocol.NotebookId("lab")
    async with HostClient(
        "http://127.0.0.1:2718/api/marimo/v1",
        "discovery-secret",
        access_token="editor-secret",
    ) as client:
        attached = MarimoHost(client)
        launched = MarimoHost(client, launched_notebook=notebook)
        monkeypatch.setattr(
            MarimoHost, "notebook", AsyncMock(return_value=Snapshot((), "c"))
        )
        result = await inspect_sources(
            [
                Input("attached", None, active=(attached, notebook)),
                Input("other", None, active=(launched, protocol.NotebookId("other"))),
            ],
            {"XDG_STATE_HOME": str(tmp_path)},
        )
        assert [source.editor for source in result.sources] == [None, None]
