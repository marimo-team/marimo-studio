"""Which notebook a page of marimo's editor shows, from the host's catalog.

marimo serves one notebook at `/` for `marimo edit notebook.py`, and each
notebook of a folder at `/?file=<path>` for `marimo edit folder/`, with the
path relative to the folder.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from marimo_studio._upstream.marimo import notebook_for

from .support import FakeHost

pytestmark = pytest.mark.anyio


async def test_a_page_without_a_file_shows_the_hosts_only_notebook(
    tmp_path: Path,
) -> None:
    async with FakeHost(tmp_path) as host:
        host.add_notebook("analysis.py", ("answer",))
        catalog = await host.catalog()

    assert notebook_for(catalog, None) == tmp_path / "analysis.py"


async def test_a_folder_page_without_a_file_shows_no_notebook(tmp_path: Path) -> None:
    async with FakeHost(tmp_path) as host:
        host.add_notebook("a.py", ("answer",))
        host.add_notebook("sub/b.py", ("answer",))
        catalog = await host.catalog()

    assert notebook_for(catalog, None) is None


@pytest.mark.parametrize("file", ["sub/b.py", "./sub/b.py", "sub/../sub/b.py"])
async def test_a_file_names_a_notebook_below_the_folder(
    tmp_path: Path, file: str
) -> None:
    async with FakeHost(tmp_path) as host:
        host.add_notebook("a.py", ("answer",))
        host.add_notebook("sub/b.py", ("answer",))
        catalog = await host.catalog()

    assert notebook_for(catalog, file) == tmp_path / "sub" / "b.py"


async def test_a_file_may_name_the_notebook_by_its_absolute_path(
    tmp_path: Path,
) -> None:
    async with FakeHost(tmp_path) as host:
        host.add_notebook("a.py", ("answer",))
        host.add_notebook("sub/b.py", ("answer",))
        catalog = await host.catalog()

    assert notebook_for(catalog, str(tmp_path / "a.py")) == tmp_path / "a.py"


async def test_a_file_the_host_does_not_serve_shows_no_notebook(
    tmp_path: Path,
) -> None:
    async with FakeHost(tmp_path) as host:
        host.add_notebook("a.py", ("answer",))
        catalog = await host.catalog()

    assert notebook_for(catalog, "elsewhere.py") is None
