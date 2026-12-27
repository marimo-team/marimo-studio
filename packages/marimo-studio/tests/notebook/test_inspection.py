"""Protect saved notebook inspection."""

from __future__ import annotations

import hashlib
from pathlib import Path
from textwrap import indent
from types import SimpleNamespace

import pytest

from marimo_studio import inspect_notebook
from marimo_studio._filesystem import settle
from marimo_studio._notebook.cell_refs import (
    _cell_fingerprint,
    _layout_fingerprint,
)
from marimo_studio._notebook.inspection import (
    inspect_notebook_result,
    select_cells,
)
from marimo_studio.errors import (
    CapabilityInputError,
    ConfigurationError,
    NotebookSourceError,
)

from ..helpers import empty_notebook_source


def test_inspection_accepts_a_canonical_empty_notebook(tmp_path: Path) -> None:
    notebook = tmp_path / "empty.py"
    notebook.write_text(empty_notebook_source(), encoding="utf-8")

    assert inspect_notebook(notebook).cells == ()


_APP = 'import marimo\n\n__generated_with = "0.0.0"\napp = marimo.App()\n\n'
_RUN_GUARD = '\n\nif __name__ == "__main__":\n    app.run()\n'


def _cell(body: str, *, refs: str = "") -> str:
    return f"\n@app.cell\ndef _({refs}):\n{indent(body, '    ')}\n"


@pytest.mark.parametrize(
    ("source", "summary", "line"),
    [
        (
            _APP + 'app._unparsable_cell(r"""\nx = (\n""", name="_")\n' + _RUN_GUARD,
            "The notebook cell at line 6 contains invalid code.",
            6,
        ),
        (
            _APP + _cell("42x = 1\nreturn") + _RUN_GUARD,
            "analysis.py has a syntax error at line 9.",
            9,
        ),
        (
            _APP + "x = 1\n" + _cell("y = 1") + _RUN_GUARD,
            "analysis.py is not a readable Marimo notebook near line 6.",
            6,
        ),
        (
            _APP
            + _cell("x = 1\nreturn (x,)")
            + _cell("x = 2\nreturn (x,)")
            + _RUN_GUARD,
            "More than one notebook cell defines the same name.",
            12,
        ),
        (
            _APP
            + _cell("a = b\nreturn (a,)", refs="b")
            + _cell("b = a\nreturn (b,)", refs="a")
            + _RUN_GUARD,
            "Notebook cells depend on each other in a cycle.",
            7,
        ),
        (
            'print("hello")\n',
            "analysis.py is not a Marimo notebook.",
            None,
        ),
        (
            "",
            "analysis.py has no Marimo cells.",
            None,
        ),
    ],
    ids=["unparsable", "syntax", "statement", "duplicate", "cycle", "script", "empty"],
)
def test_inspection_names_the_notebook_source_problem(
    tmp_path: Path,
    source: str,
    summary: str,
    line: int | None,
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(source, encoding="utf-8")

    with pytest.raises(NotebookSourceError) as raised:
        inspect_notebook(notebook)

    assert raised.value.public_message() == summary
    assert raised.value.public_hint
    assert raised.value.diagnostic_details()["source"] == (
        {"path": str(notebook.resolve())}
        if line is None
        else {"path": str(notebook.resolve()), "line": line}
    )


def test_inspection_waits_for_a_save_paused_partway_through_writing(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    saved = notebook_path.read_bytes()
    notebook_path.write_bytes(saved[: saved.index(b"doubled = x * 2")])

    def finish_save(_seconds: float) -> None:
        notebook_path.write_bytes(saved)

    monkeypatch.setattr(settle, "time", SimpleNamespace(sleep=finish_save))

    notebook = inspect_notebook(notebook_path)

    assert notebook.cells[1].definitions == ("doubled",)


def test_inspection_reports_a_notebook_that_is_not_utf8(tmp_path: Path) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_bytes(
        empty_notebook_source().encode() + "# caf\xe9\n".encode("latin-1")
    )

    with pytest.raises(ConfigurationError, match="Notebook is not UTF-8 text"):
        inspect_notebook(notebook)


def test_inspection_builds_graph_without_executing_cells(
    notebook_path: Path,
) -> None:
    marker = notebook_path.parent / "cell-executed"

    spec = inspect_notebook(notebook_path)

    assert not marker.exists()
    assert spec.path == notebook_path
    assert len(spec.cells) == 2
    producer, output = spec.cells
    assert "x" in producer.definitions
    assert output.references == ("x",)
    assert output.upstream == (producer.ref,)
    assert producer.downstream == (output.ref,)
    assert output.may_display_output is True
    assert producer.kind == output.kind == "cell"
    assert producer.markdown is None
    assert output.code is None
    assert output.source.start_line < output.source.end_line


def test_inspection_can_return_complete_cell_code(notebook_path: Path) -> None:
    spec = inspect_notebook(notebook_path, include_code=True)

    assert spec.cells[1].code is not None
    assert "doubled = x * 2" in spec.cells[1].code
    assert spec.cells[1].preview == spec.cells[1].code


def test_cell_spec_serializes_whether_a_cell_may_display_output(
    notebook_path: Path,
) -> None:
    output = inspect_notebook(notebook_path).cells[1]

    assert output.may_display_output is True
    assert output.to_dict()["may_display_output"] is True


def test_inspection_reports_complete_decorated_cell_spans(
    tmp_path: Path,
) -> None:
    source = (
        "\n\n"
        + """\
import marimo

__generated_with = "0.24.0"
app = marimo.App()


with app.setup:
    import math


@app.cell(
    hide_code=True,
)
def _(
    value,
):
    total = value + 1
    total
    return (total,)


@app.function
def normalize(value: int) -> int:
    return value + 1


@app.class_definition
class Model:
    value = 1


@app.cell
async def async_result():
    result = 2
    result
    return
"""
    )
    notebook = tmp_path / "spans.py"
    notebook.write_text(source, encoding="utf-8")

    cells = inspect_notebook(notebook).cells
    multiline = next(cell for cell in cells if "total = value + 1" in cell.preview)
    setup = next(cell for cell in cells if cell.name == "setup")
    function = next(cell for cell in cells if cell.name == "*normalize")
    class_definition = next(cell for cell in cells if cell.name == "*Model")
    async_cell = next(cell for cell in cells if cell.name == "async_result")
    lines = source.splitlines()

    assert setup.source.start_line == lines.index("with app.setup:") + 1
    assert setup.source.end_line == lines.index("    import math") + 1
    assert multiline.source.start_line == lines.index("@app.cell(") + 1
    assert multiline.source.end_line == lines.index("    return (total,)") + 1
    assert function.source.start_line == lines.index("@app.function") + 1
    assert function.source.end_line == lines.index("    return value + 1") + 1
    assert (
        class_definition.source.start_line == lines.index("@app.class_definition") + 1
    )
    assert class_definition.source.end_line == lines.index("    value = 1") + 1
    assert async_cell.source.start_line == lines.index("@app.cell", 20) + 1
    assert async_cell.source.end_line == lines.index("    return", 20) + 1
    assert setup.kind == "setup"
    assert function.kind == "function"
    assert class_definition.kind == "class"
    assert multiline.kind == async_cell.kind == "cell"


def test_inspection_exposes_literal_marimo_markdown(tmp_path: Path) -> None:
    notebook = tmp_path / "markdown.py"
    notebook.write_text(
        '''\
import marimo

__generated_with = "0.0.0"
app = marimo.App(app_title="Notebook title")

@app.cell
def _():
    import marimo as mo
    return (mo,)

@app.cell
def introduction(mo):
    mo.md(r"""
    # Evidence report

    Current results.
    """)
    return

if __name__ == "__main__":
    app.run()
''',
        encoding="utf-8",
    )

    spec = inspect_notebook(notebook, include_code=True)

    assert spec.app_config["app_title"] == "Notebook title"
    assert spec.cells[1].markdown == "# Evidence report\n\nCurrent results."


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        pytest.param('mo.md("shown")', True, id="final-expression"),
        pytest.param('mo.md("hidden");', False, id="final-semicolon"),
        pytest.param("None", False, id="final-none"),
        pytest.param("value = 1", False, id="assignment"),
        pytest.param('rows = mo.sql("SELECT 1")', True, id="sql"),
        pytest.param(
            'rows = mo.sql("SELECT 1", output=False)', False, id="sql-output-off"
        ),
        pytest.param('mo.output.append("shown")\nvalue = 1', True, id="append"),
        pytest.param('mo.output.replace("shown")\nvalue = 1', True, id="replace"),
        pytest.param(
            'mo.output.replace_at_index("shown", 0)\nvalue = 1',
            True,
            id="replace-at-index",
        ),
        pytest.param(
            'for _ in range(2):\n    marimo.output.append("shown")',
            True,
            id="nested-call",
        ),
        pytest.param(
            'def emit():\n    mo.output.append("shown")\nvalue = 1',
            True,
            id="call-in-function",
        ),
        pytest.param("output = []\noutput.append(1)\nvalue = 1", False, id="list"),
    ],
)
def test_inspection_reports_cells_that_may_display_output(
    tmp_path: Path, body: str, expected: bool
) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        _APP + _cell(f"{body}\nreturn", refs="mo") + _RUN_GUARD, encoding="utf-8"
    )

    (cell,) = inspect_notebook(notebook).cells

    assert cell.may_display_output is expected


def test_a_reusable_function_displays_no_output(tmp_path: Path) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        _APP
        + '\n@app.function\ndef emit(mo):\n    mo.output.append("shown")\n'
        + _RUN_GUARD,
        encoding="utf-8",
    )

    (cell,) = inspect_notebook(notebook).cells

    assert cell.kind == "function"
    assert not cell.may_display_output


def test_notebook_revision_tracks_provider_visible_source_locations(
    notebook_path: Path,
) -> None:
    original = inspect_notebook(notebook_path, include_code=True)
    notebook_path.write_text(
        "# Project metadata changed.\n" + notebook_path.read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    updated = inspect_notebook(notebook_path, include_code=True)

    assert updated.revision != original.revision
    assert updated.cells[0].source.start_line == original.cells[0].source.start_line + 1


def test_inspection_selects_cells_that_may_display_output_before_applying_the_limit(
    notebook_path: Path,
) -> None:
    spec = inspect_notebook(notebook_path)

    selected = select_cells(spec, may_display_output=True, limit=1)

    assert selected == (spec.cells[1],)


def test_inspection_selects_exact_cells_by_ref_name_and_index(
    notebook_path: Path,
) -> None:
    spec = inspect_notebook(notebook_path)
    producer, output = spec.cells

    selected = select_cells(
        spec,
        selectors=(producer.ref, str(output.ref), output.index),
    )

    assert selected == (producer, output)
    with pytest.raises(CapabilityInputError) as raised:
        select_cells(spec, selectors=("missing-cell",))
    assert raised.value.code == "invalid-inspection-request"
    assert raised.value.field == "selectors"


def test_inspection_includes_complete_upstream_context(
    notebook_path: Path,
) -> None:
    spec = inspect_notebook(notebook_path)

    selected = select_cells(
        spec,
        selectors=(1,),
        may_display_output=True,
        context="upstream",
        limit=1,
    )

    assert selected == spec.cells


def test_selected_inspection_attaches_code_only_to_result_cells(
    notebook_path: Path,
) -> None:
    result = inspect_notebook_result(
        notebook_path,
        include_code=True,
        selectors=(1,),
    )

    assert len(result.cells) == 1
    assert result.cells[0].index == 1
    expected = inspect_notebook(notebook_path, include_code=True).cells[1]
    assert result.cells[0].code == expected.code
    assert result.cells[0].code is not None
    assert hashlib.sha256(result.cells[0].code.encode()).hexdigest() == (
        result.cells[0].code_sha256
    )
    assert all(cell.code is None for cell in result.notebook.cells)


def test_cell_fingerprint_survives_marimo_string_formatting() -> None:
    expanded = '''\
mo.md(
    f"""
    ## Report
    Value: {value}
    """
)
'''
    serialized = '''\
mo.md(f"""
## Report
Value: {value}
""")
'''

    assert _cell_fingerprint(expanded) != _cell_fingerprint(serialized)
    assert _layout_fingerprint(expanded) == _layout_fingerprint(serialized)
    assert _layout_fingerprint(serialized) != _layout_fingerprint(
        serialized.replace("Report", "Forecast")
    )


def test_cell_fingerprint_ignores_python_formatting_and_comments() -> None:
    compact = "total=sum(values)\ntotal"
    formatted = """\
# Aggregate the current selection.
total = sum(values)

total
"""

    assert _cell_fingerprint(compact) == _cell_fingerprint(formatted)


def test_cell_fingerprint_distinguishes_multiline_string_values() -> None:
    indented = 'value = """\\n    alpha\\n    beta\\n"""'
    flush = 'value = """\\nalpha\\nbeta\\n"""'
    leading_newline = 'value = """\\nalpha\\n"""'
    no_leading_newline = 'value = """alpha\\n"""'

    assert _cell_fingerprint(indented) != _cell_fingerprint(flush)
    assert _cell_fingerprint(leading_newline) != _cell_fingerprint(no_leading_newline)
    assert _layout_fingerprint(indented) != _layout_fingerprint(flush)


def test_inspecting_a_markdown_notebook_names_the_file_and_the_conversion(
    tmp_path: Path,
) -> None:
    notebook = tmp_path / "notes.md"
    notebook.write_text(
        "---\ntitle: Notes\n---\n\n```python {.marimo}\nx = 1\n```\n",
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError) as raised:
        inspect_notebook(notebook)

    message = str(raised.value)
    assert str(notebook.resolve()) in message
    assert "marimo convert" in message
