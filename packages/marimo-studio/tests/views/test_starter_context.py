"""Protect notebook-aware starter target planning."""

from __future__ import annotations

from pathlib import Path

from marimo_studio import inspect_notebook
from marimo_studio._views.creation_plan import starter_context


def _notebook(path: Path) -> None:
    path.write_text(
        """\
import marimo

__generated_with = "0.0.0"
app = marimo.App()

@app.cell
def summary():
    "Summary"
    return

@app.cell
def _():
    "Details"
    return

@app.cell
def conclusion():
    "Conclusion"
    return

@app.cell
def parameters():
    limit = 3
    return (limit,)

if __name__ == "__main__":
    app.run()
""",
        encoding="utf-8",
    )


def test_starter_context_targets_each_named_cell_by_its_name(tmp_path: Path) -> None:
    path = tmp_path / "analysis.py"
    _notebook(path)
    notebook = inspect_notebook(path, include_code=True)
    first, _second, third, fourth = notebook.cells

    context = starter_context(notebook, "dashboard")

    assert {ref: target.target for ref, target in context.cell_targets.items()} == {
        first.ref: "summary",
        third.ref: "conclusion",
        fourth.ref: "parameters",
    }
    assert [target.target for target in context.output_cells] == [
        "summary",
        "conclusion",
    ]
