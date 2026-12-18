"""Protect reading marimo's notebook file format without marimo."""

from __future__ import annotations

from pathlib import Path

import pytest

from marimo_studio._notebook.source_reader import (
    StaticCell,
    StaticNotebook,
    read_notebook_source,
)
from marimo_studio.errors import NotebookSourceError

_HEADER = 'import marimo\n\n__generated_with = "0.0.0"\napp = marimo.App()\n\n'
_GUARD = '\n\nif __name__ == "__main__":\n    app.run()\n'


def _read(source: str, name: str = "analysis.py") -> StaticNotebook:
    return read_notebook_source(Path(name), source)


def _cell(notebook: StaticNotebook, name: str) -> StaticCell:
    return next(cell for cell in notebook.cells if cell.name == name)


def test_app_keywords_are_the_app_config() -> None:
    notebook = _read(
        'import marimo\n\napp = marimo.App(width="medium", app_title="Rio 2016", '
        'auto_download=["html"])\n' + _GUARD
    )

    assert notebook.app_config == {
        "width": "medium",
        "app_title": "Rio 2016",
        "auto_download": ["html"],
    }
    assert notebook.cells == ()


def test_cell_names_and_decorator_config_come_from_each_cell_function() -> None:
    notebook = _read(
        _HEADER
        + "@app.cell(hide_code=True)\ndef introduction():\n    1\n    return\n\n\n"
        + "@app.cell(disabled=True, column=2)\ndef _():\n    2\n    return\n"
        + _GUARD
    )

    first, second = notebook.cells
    assert (first.name, first.hide_code, first.disabled, first.column) == (
        "introduction",
        True,
        False,
        None,
    )
    assert (second.name, second.hide_code, second.disabled, second.column) == (
        "_",
        False,
        True,
        2,
    )
    assert first.kind == second.kind == "cell"


def test_definitions_include_names_the_return_tuple_omits() -> None:
    # marimo writes only the definitions another cell reads into the return.
    notebook = _read(
        _HEADER
        + "@app.cell\ndef load_athletes(io, pl, urllib):\n"
        + '    source_url = "https://example.test/athletes.csv"\n'
        + "    with urllib.request.urlopen(source_url) as response:\n"
        + "        source = io.BytesIO(response.read())\n"
        + "    athletes = pl.read_csv(source)\n"
        + "    return (athletes,)\n"
        + _GUARD
    )

    (cell,) = notebook.cells
    assert cell.definitions == ("athletes", "response", "source", "source_url")
    assert cell.references == ("io", "pl", "urllib")


def test_references_follow_the_cell_body_rather_than_the_signature() -> None:
    notebook = _read(
        _HEADER
        + "@app.cell\ndef one():\n    import numpy as np\n\n\n"
        + "@app.cell\ndef three():\n    y = x + 1\n\n\n"
        + "@app.cell\ndef four(y):\n    _scale = 2\n    z = np.array(x + y) * _scale\n"
        + "    print(z)\n    return (z,)\n"
        + _GUARD
    )

    one, three, four = notebook.cells
    assert three.references == ("x",)
    assert four.references == ("np", "print", "x", "y")
    assert four.definitions == ("z",)
    assert four.parents == (0, 1)
    assert one.children == (2,)


def test_a_name_a_function_reads_and_the_cell_binds_later_is_not_a_reference() -> None:
    notebook = _read(
        _HEADER
        + "@app.cell\ndef _():\n    def report():\n        return total\n\n"
        + "    total = 1\n    return\n"
        + _GUARD
    )

    (cell,) = notebook.cells
    assert cell.references == ()
    assert cell.definitions == ("report", "total")


def test_setup_function_and_class_cells_keep_their_marimo_names() -> None:
    notebook = _read(
        _HEADER
        + "with app.setup:\n    import dataclasses\n    import marimo as mo\n\n\n"
        + "@app.function\ndef fun_that_uses_mo():\n"
        + '    return mo.md("Hello there!")\n\n\n'
        + "@app.class_definition\n@dataclasses.dataclass\nclass Example:\n"
        + "    value: int = 1\n"
        + _GUARD
    )

    setup, function, definition = notebook.cells
    assert (setup.name, setup.kind) == ("setup", "setup")
    assert setup.definitions == ("dataclasses", "mo")
    assert (function.name, function.kind) == ("*fun_that_uses_mo", "function")
    assert function.definitions == ("fun_that_uses_mo",)
    assert function.parents == (0,)
    assert (definition.name, definition.kind) == ("*Example", "class")
    assert definition.code.startswith("@dataclasses.dataclass\nclass Example:")
    assert definition.references == ("dataclasses", "int")


def test_an_async_cell_reads_like_any_other_cell() -> None:
    notebook = _read(
        _HEADER
        + "@app.cell\ndef one():\n    import asyncio\n\n    return (asyncio,)\n\n\n"
        + "@app.cell\nasync def two(asyncio):\n    x = 0\n"
        + "    await asyncio.sleep(1)\n    x\n    return (x,)\n"
        + _GUARD
    )

    _one, two = notebook.cells
    assert two.code == "x = 0\nawait asyncio.sleep(1)\nx"
    assert two.definitions == ("x",)
    assert two.references == ("asyncio",)
    assert two.has_output_expression


def test_a_literal_markdown_cell_exposes_its_text() -> None:
    notebook = _read(
        _HEADER
        + "@app.cell(hide_code=True)\ndef _(mo):\n"
        + '    mo.md(r"""\n    # SQL notebook\n\n    Current results.\n    """)\n'
        + _GUARD
    )

    (cell,) = notebook.cells
    assert cell.markdown == "# SQL notebook\n\nCurrent results."
    assert cell.may_display_output


def test_a_sql_cell_references_the_tables_its_signature_names() -> None:
    notebook = _read(
        _HEADER
        + "@app.cell\ndef _(fn_that_creates_engine):\n"
        + '    mem_engine = fn_that_creates_engine("sqlite:///:memory:")\n'
        + "    return (mem_engine,)\n\n\n"
        + "@app.cell\ndef _(mem_engine, mo, my_table):\n"
        + '    export = mo.sql(\n        f"""\n        SELECT * FROM my_table;\n'
        + '        """,\n        output=False,\n        engine=mem_engine\n    )\n'
        + "    return (export,)\n"
        + _GUARD
    )

    _engine, query = notebook.cells
    assert query.references == ("mem_engine", "mo", "my_table")
    assert query.parents == (0,)


def test_an_unparsable_cell_names_its_line() -> None:
    source = _HEADER + 'app._unparsable_cell(r"""\nx = (\n""", name="_")\n' + _GUARD

    with pytest.raises(NotebookSourceError) as raised:
        _read(source)

    assert raised.value.line == 6
    assert raised.value.path == Path("analysis.py")


def test_a_syntax_error_names_the_file_and_line() -> None:
    source = _HEADER + "@app.cell\ndef _():\n    x = (\n" + _GUARD

    with pytest.raises(NotebookSourceError) as raised:
        _read(source)

    assert raised.value.path == Path("analysis.py")
    assert raised.value.line == 8
    assert raised.value.public_message() == "analysis.py has a syntax error at line 8."


def test_source_revision_changes_with_the_saved_bytes() -> None:
    source = _HEADER + "@app.cell\ndef _():\n    x = 1\n    return (x,)\n" + _GUARD

    assert _read(source).source_revision != _read(source + "\n").source_revision
    assert _read(source).source_revision == _read(source).source_revision
