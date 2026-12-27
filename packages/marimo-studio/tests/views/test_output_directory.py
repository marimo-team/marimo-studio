from __future__ import annotations

import sys
from pathlib import Path

import pytest

from marimo_studio._workspace.locations import notebook_output_directory


@pytest.mark.supported_python
def test_view_state_sits_in_the_marimo_folder_beside_the_notebook(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    notebook = (tmp_path / "project" / "notebooks" / "analysis.py").resolve()
    monkeypatch.setattr(sys, "pycache_prefix", None)

    assert notebook_output_directory(notebook) == notebook.parent / "__marimo__"


@pytest.mark.supported_python
def test_view_state_mirrors_the_notebook_folder_under_a_cache_prefix(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    notebook = (tmp_path / "project" / "notebooks" / "analysis.py").resolve()
    prefix = (tmp_path / "cache-prefix").resolve()
    monkeypatch.setattr(sys, "pycache_prefix", str(prefix))

    assert notebook_output_directory(notebook) == Path(
        prefix, *notebook.parent.parts[1:], "__marimo__"
    )


@pytest.mark.skipif(
    sys.platform == "win32", reason="symlink creation needs elevated Windows access"
)
def test_view_state_mirrors_the_resolved_notebook_folder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder = tmp_path / "folder"
    folder.mkdir()
    link = tmp_path / "link"
    link.symlink_to(folder, target_is_directory=True)
    prefix = (tmp_path / "prefix").resolve()
    monkeypatch.setattr(sys, "pycache_prefix", str(prefix))

    assert notebook_output_directory(link / "analysis.py") == Path(
        prefix, *folder.resolve().parts[1:], "__marimo__"
    )
