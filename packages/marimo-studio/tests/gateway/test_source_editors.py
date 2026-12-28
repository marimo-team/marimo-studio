"""Studio leads to marimo's editor through the notebook's own host."""

from __future__ import annotations

from pathlib import Path

import pytest

from marimo_studio._host.errors import Conflict
from marimo_studio._upstream.sources import Input, inspect_sources, open_source

from ..upstream.support import STABLE_OPERATIONS, FakeHost

pytestmark = pytest.mark.anyio


async def test_the_editor_of_a_notebook_is_where_its_host_says(tmp_path: Path) -> None:
    async def editor(host: FakeHost, source: Input) -> str:
        listed = await inspect_sources([source], {"XDG_STATE_HOME": str(tmp_path)})
        return listed.sources[0].editor

    async with FakeHost(tmp_path) as host:
        notebook = host.add_notebook("lab.py", ("load",))
        source = Input("lab", None, active=(host, notebook))
        assert await editor(host, source) == "closed"

        # Studio's own streams, another Studio's, and an agent are no editor.
        async with host.events(notebook):
            with (
                host.attached(notebook, "another-studio", kind="studio"),
                host.attached(notebook, "assistant", kind="agent"),
            ):
                assert await editor(host, source) == "closed"
            with host.attached(notebook, "s_1a2b3c"):
                assert await editor(host, source) == "open"
        assert await editor(host, source) == "closed"

    async with FakeHost(
        tmp_path, operations=STABLE_OPERATIONS - {"notebook.open"}
    ) as host:
        notebook = host.add_notebook("lab.py", ("load",))
        source = Input("lab", None, active=(host, notebook))
        assert await editor(host, source) == "unavailable"


async def test_opening_a_notebook_asks_its_own_host(tmp_path: Path) -> None:
    async with FakeHost(tmp_path) as host:
        notebook = host.add_notebook("lab.py", ("load",))
        await open_source(Input("lab", None, active=(host, notebook)))
        assert host.shown == [notebook]


async def test_a_notebook_no_host_serves_cannot_open(tmp_path: Path) -> None:
    environment = {"XDG_STATE_HOME": str(tmp_path)}
    for reference in (None, tmp_path / "lab.py"):
        with pytest.raises(Conflict, match="not running"):
            await open_source(Input("lab", reference), environment)
