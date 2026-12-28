"""View changes that rewrite the script header wait for marimo's editor."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest

from marimo_studio._protocol import workspace as records
from marimo_studio._views.create import prepare_view
from marimo_studio._workspace_api.authoring import Authoring
from marimo_studio._workspace_api.development import Development
from marimo_studio.authoring import Workspace, open_workspace
from marimo_studio.errors import NotebookUnsavedError

pytestmark = pytest.mark.anyio

Change = Callable[[Workspace], Awaitable[object]]

REWRITES: dict[str, Change] = {
    "create": lambda workspace: workspace.create_view("draft", make_default=True),
    "default": lambda workspace: workspace.view("report").make_default(),
    "rename": lambda workspace: workspace.view("dashboard").rename("summary"),
    "remove": lambda workspace: workspace.view("dashboard").remove(),
}


def files(folder: Path) -> dict[str, bytes]:
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in folder.rglob("*")
        if path.is_file() and ".locks" not in path.parts
    }


@pytest.fixture
def workspace(notebook_path: Path) -> Workspace:
    prepare_view(notebook_path, "dashboard")
    prepare_view(notebook_path, "report")
    return open_workspace(notebook_path)


def editor_with(monkeypatch: pytest.MonkeyPatch, *hosts: str) -> None:
    async def unsaved_hosts(_notebook: Path) -> tuple[str, ...]:
        return hosts

    monkeypatch.setattr("marimo_studio._composition.unsaved_hosts", unsaved_hosts)


@pytest.mark.parametrize("change", REWRITES.values(), ids=REWRITES)
async def test_an_unsaved_editor_stops_a_change_before_it_touches_a_file(
    workspace: Workspace, change: Change, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor_with(monkeypatch, "host-a")
    before = files(workspace.path.parent)

    with pytest.raises(NotebookUnsavedError):
        await change(workspace)

    assert files(workspace.path.parent) == before


async def test_a_change_outside_the_header_needs_no_saved_editor(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor_with(monkeypatch, "host-a")

    renamed = await workspace.view("report").rename("summary")

    assert renamed.name == "summary"


SHELL: dict[str, Callable[[Authoring], Awaitable[object]]] = {
    "rename": lambda authoring: authoring.update_view(
        "dashboard",
        records.UpdateViewRequest(name=records.ViewName("summary")),
        authoring.view("dashboard").etag,
    ),
    "add notebook": lambda authoring: authoring.add_notebook(
        "lab", None, authoring.read_workspace().etag
    ),
}


@pytest.mark.parametrize("change", SHELL.values(), ids=SHELL)
async def test_the_shell_refuses_the_same_change(
    notebook_path: Path, change: Callable[[Authoring], Awaitable[object]]
) -> None:
    prepare_view(notebook_path, "dashboard")

    def refuse(notebook: Path) -> None:
        raise NotebookUnsavedError(notebook, ("host-a",))

    async with Development(notebook_path) as development:
        authoring = Authoring(development, refuse)
        before = files(notebook_path.parent / "studio")
        saved = notebook_path.read_bytes()
        with pytest.raises(NotebookUnsavedError):
            await change(authoring)

    assert files(notebook_path.parent / "studio") == before
    assert notebook_path.read_bytes() == saved
