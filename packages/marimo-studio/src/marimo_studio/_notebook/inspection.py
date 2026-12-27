"""Inspect a saved notebook's cells and their dependency graph."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path

from marimo_studio._filesystem.files import FileTree
from marimo_studio._filesystem.settle import while_unchanged
from marimo_studio._notebook.cell_refs import cell_refs
from marimo_studio._notebook.records import (
    CellConfigSpec,
    CellSelector,
    CellSpec,
    InspectionContext,
    InspectionResult,
    ListedCell,
    NotebookSpec,
    select_cells,
)
from marimo_studio._notebook.source_generation import (
    NotebookSourceGeneration,
    capture_notebook_source_generation,
)
from marimo_studio._notebook.source_reader import (
    StaticNotebook,
    read_cells,
    read_notebook_source,
)
from marimo_studio.errors import ConfigurationError

_PREVIEW_LINES = 8
_PREVIEW_CHARS = 600


def _revision(static: StaticNotebook, cells: tuple[CellSpec, ...]) -> str:
    payload = {
        "app_config": static.app_config,
        "cells": [cell.to_dict() for cell in cells],
    }
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _preview(code: str) -> str:
    lines = code.strip().splitlines()
    preview = "\n".join(lines[:_PREVIEW_LINES])
    if len(lines) > _PREVIEW_LINES:
        preview += "\n…"
    if len(preview) > _PREVIEW_CHARS:
        preview = preview[: _PREVIEW_CHARS - 1] + "…"
    return preview


def inspect_notebook(
    path: str | Path,
    *,
    include_code: bool = False,
    source: str | None = None,
) -> NotebookSpec:
    """Return the static cell inventory for a marimo notebook.

    Cell bodies are compiled for graph analysis and are never executed.
    """
    notebook, static = _notebook_snapshot(path, source)
    if not include_code:
        return notebook
    return replace(
        notebook,
        cells=_attach_selected_code(static, notebook.cells),
    )


def _saved_source(path: Path) -> str:
    try:
        content = FileTree(path.parent).read(path).content
    except FileNotFoundError as error:
        raise ConfigurationError(f"Notebook does not exist: {path}") from error
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ConfigurationError(f"Notebook is not UTF-8 text: {path}") from error


def _notebook_snapshot(
    path: str | Path,
    source: str | None = None,
) -> tuple[NotebookSpec, StaticNotebook]:
    notebook_path = Path(path).expanduser().resolve()
    if notebook_path.suffix != ".py":
        raise ConfigurationError(
            f"Expected a Python marimo notebook: {notebook_path}. "
            "Convert other notebook formats with `marimo convert`."
        )
    static = (
        while_unchanged(
            notebook_path,
            lambda: read_notebook_source(notebook_path, _saved_source(notebook_path)),
        )
        if source is None
        else read_notebook_source(notebook_path, source)
    )
    return _spec(notebook_path, static), static


def inspect_cells(path: Path, cells: Iterable[ListedCell]) -> NotebookSpec:
    """Return the inventory of cells a marimo host lists, each a name, its
    code, and its config, for a notebook without a file here."""
    return _spec(path, read_cells(path, cells))


def _spec(path: Path, static: StaticNotebook) -> NotebookSpec:
    source_digests = [
        hashlib.sha256(cell.code.encode("utf-8")).hexdigest() for cell in static.cells
    ]
    refs = cell_refs(cell.code for cell in static.cells)
    cells = tuple(
        CellSpec(
            ref=refs[index],
            index=index,
            kind=cell.kind,
            name=cell.name if cell.name != "_" else None,
            source=cell.source,
            code_sha256=source_digests[index],
            preview=_preview(cell.code),
            definitions=cell.definitions,
            references=cell.references,
            upstream=tuple(refs[parent] for parent in cell.parents),
            downstream=tuple(refs[child] for child in cell.children),
            config=CellConfigSpec(
                column=cell.column,
                disabled=cell.disabled,
                hide_code=cell.hide_code,
            ),
            may_display_output=cell.may_display_output,
            markdown=cell.markdown,
            code=None,
        )
        for index, cell in enumerate(static.cells)
    )
    return NotebookSpec(
        path=path,
        revision=_revision(static, cells),
        cells=cells,
        app_config=static.app_config,
    )


def inspect_notebook_result(
    path: str | Path,
    *,
    include_code: bool = False,
    selectors: tuple[CellSelector, ...] = (),
    may_display_output: bool = False,
    context: InspectionContext = "selected",
    limit: int | None = None,
) -> InspectionResult:
    """Return selected static notebook cells as one capability result."""
    return _selected(
        *_notebook_snapshot(path),
        include_code=include_code,
        selectors=selectors,
        may_display_output=may_display_output,
        context=context,
        limit=limit,
    )


def inspect_notebook_generation(
    path: str | Path,
    *,
    include_code: bool = False,
    selectors: tuple[CellSelector, ...] = (),
    may_display_output: bool = False,
    context: InspectionContext = "selected",
    limit: int | None = None,
) -> tuple[InspectionResult, NotebookSourceGeneration]:
    """Return selected static notebook cells and the generation of the saved
    file they were read from, so a caller can refuse a file that changed
    while it used them."""
    notebook, static = _notebook_snapshot(path)
    result = _selected(
        notebook,
        static,
        include_code=include_code,
        selectors=selectors,
        may_display_output=may_display_output,
        context=context,
        limit=limit,
    )
    return result, capture_notebook_source_generation(
        notebook.path, static.source_revision
    )


def _selected(
    notebook: NotebookSpec,
    static: StaticNotebook,
    *,
    include_code: bool,
    selectors: tuple[CellSelector, ...],
    may_display_output: bool,
    context: InspectionContext,
    limit: int | None,
) -> InspectionResult:
    cells = select_cells(
        notebook,
        selectors=selectors,
        may_display_output=may_display_output,
        context=context,
        limit=limit,
    )
    if include_code:
        cells = _attach_selected_code(static, cells)
    return InspectionResult(notebook=notebook, cells=cells)


def _attach_selected_code(
    static: StaticNotebook,
    cells: tuple[CellSpec, ...],
) -> tuple[CellSpec, ...]:
    return tuple(replace(cell, code=static.cells[cell.index].code) for cell in cells)
