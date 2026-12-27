"""Protect notebook symbol graph construction."""

from __future__ import annotations

from pathlib import Path

from marimo_studio._notebook.inspection import inspect_notebook
from marimo_studio._views.projections.symbol_graph import build_notebook_symbol_graph


def test_symbol_graph_indexes_named_cells_variables_and_dependencies(
    notebook_path: Path,
) -> None:
    notebook = inspect_notebook(notebook_path)
    first, second = notebook.cells

    graph = build_notebook_symbol_graph(notebook)

    assert graph.cell_targets == {"result": (second.ref,)}
    assert graph.variables["x"].producers == (first.ref,)
    assert graph.variables["x"].consumers == (second.ref,)
    assert graph.variables["doubled"].producers == (second.ref,)
    assert graph.dependency_closure(second.ref) == (first.ref, second.ref)

    payload = graph.to_dict()
    assert payload["revision"] == graph.revision
    assert payload["cellTargets"] == {"result": [str(second.ref)]}


def test_symbol_graph_revision_tracks_cell_names(notebook_path: Path) -> None:
    original = build_notebook_symbol_graph(inspect_notebook(notebook_path))
    repeated = build_notebook_symbol_graph(inspect_notebook(notebook_path))
    source = notebook_path.read_text(encoding="utf-8")
    notebook_path.write_text(
        source.replace("def result(x):", "def summary(x):"), encoding="utf-8"
    )
    renamed = build_notebook_symbol_graph(inspect_notebook(notebook_path))

    assert repeated.revision == original.revision
    assert renamed.revision != original.revision
