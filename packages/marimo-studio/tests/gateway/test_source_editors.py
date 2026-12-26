"""Studio links marimo's editor by a path of its own, which never shows the
editor's credential."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from marimo_studio._gateway.files import Assets
from marimo_studio._gateway.studio import Studio
from marimo_studio._gateway.workspace import Sources
from marimo_studio._workspace_api.port import Workspace

from ..asgi_client import client_for
from .asgi_support import redeem

pytestmark = pytest.mark.anyio

EDITOR = "http://127.0.0.1:2718/base/?access_token=editor-secret"


async def test_an_editor_path_redirects_the_session_that_may_open_it(
    tmp_path: Path,
) -> None:
    editors = {"/editor/key": EDITOR}
    studio = Studio(
        AsyncMock(spec=Workspace),
        port=49242,
        assets=Assets(tmp_path),
        launch=AsyncMock(),
        ping=15,
        sources=Sources(AsyncMock(), AsyncMock(), lambda: editors),
    )
    try:
        async with client_for(studio, port=49242) as (http, _):
            assert (await http.get("/editor/key")).status_code == 401
            assert (await redeem(http, studio.launch_link())).status_code == 204
            blocked = await http.get(
                "/editor/key", headers={"Sec-Fetch-Site": "same-site"}
            )
            assert blocked.status_code == 403
            opened = await http.get(
                "/editor/key", headers={"Sec-Fetch-Site": "same-origin"}
            )
            assert opened.status_code == 302
            assert opened.headers["location"] == EDITOR
            assert opened.headers["cache-control"] == "no-store"
            assert opened.headers["referrer-policy"] == "no-referrer"
            editors.clear()
            assert (await http.get("/editor/key")).status_code == 404
    finally:
        await studio.aclose()
