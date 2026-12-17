from __future__ import annotations

from pathlib import Path

from marimo_studio._views.build import build_view_project_sync
from marimo_studio._views.create import prepare_view
from marimo_studio._workspace.config import load_studio
from marimo_studio._workspace.models import StudioWorkspace

from .helpers import replace_app_shell


def set_shell(studio: StudioWorkspace, view_name: str, content: str) -> None:
    document = studio.views[view_name].root / "index.html"
    document.write_text(
        replace_app_shell(document.read_text(encoding="utf-8"), content),
        encoding="utf-8",
    )


def created_one_view(notebook: Path) -> StudioWorkspace:
    prepare_view(notebook)
    return load_studio(notebook)


def _configured_dashboard(notebook: Path) -> StudioWorkspace:
    studio = created_one_view(notebook)
    set_shell(
        studio,
        "dashboard",
        '<span mo-value="doubled"></span>'
        '<marimo-output value="doubled"></marimo-output>'
        '<marimo-cell name="result"></marimo-cell>',
    )
    return studio


def published_dashboard(notebook: Path) -> StudioWorkspace:
    studio = _configured_dashboard(notebook)
    with build_view_project_sync(studio.views[studio.default_view]):
        pass
    return load_studio(notebook)


def configured(notebook: Path) -> StudioWorkspace:
    studio = _configured_dashboard(notebook)
    prepare_view(notebook, "executive")
    studio = load_studio(notebook)
    set_shell(
        studio,
        "executive",
        '<span mo-value="x"></span><marimo-output value="x"></marimo-output>',
    )
    for project in studio.views.values():
        with build_view_project_sync(project):
            pass
    return load_studio(notebook)
