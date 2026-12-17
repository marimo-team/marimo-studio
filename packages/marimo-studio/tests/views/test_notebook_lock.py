"""Protect Studio's cross-process lock for notebook writes."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

from marimo_studio._workspace.mutation_lock import notebook_file_lock


def _write_under_lock(notebook: Path, started: Event) -> None:
    started.set()
    with notebook_file_lock(notebook):
        notebook.write_text("second\n", encoding="utf-8")


def test_a_second_writer_waits_for_the_notebook_lock(tmp_path: Path) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text("", encoding="utf-8")
    started = Event()

    with ThreadPoolExecutor(max_workers=1) as executor:
        with notebook_file_lock(notebook):
            pending = executor.submit(_write_under_lock, notebook, started)
            assert started.wait(timeout=10)
            assert not pending.done()
            notebook.write_text("first\n", encoding="utf-8")
        pending.result(timeout=10)

    assert notebook.read_text(encoding="utf-8") == "second\n"


def test_writers_of_different_notebooks_do_not_wait_for_each_other(
    tmp_path: Path,
) -> None:
    first = tmp_path / "first.py"
    second = tmp_path / "second.py"
    started = Event()

    with (
        ThreadPoolExecutor(max_workers=1) as executor,
        notebook_file_lock(first),
    ):
        executor.submit(_write_under_lock, second, started).result(timeout=10)

    assert second.read_text(encoding="utf-8") == "second\n"


def test_locking_a_notebook_writes_nothing_beside_it(tmp_path: Path) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text("", encoding="utf-8")

    with notebook_file_lock(notebook):
        pass

    assert [path.name for path in tmp_path.iterdir()] == ["analysis.py"]
