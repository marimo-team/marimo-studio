"""Saved notebook cell records and their stable references."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal, TypeAlias

from marimo_export import ReadSpec, Rules

from marimo_studio.errors import CapabilityInputError


@dataclass(frozen=True, order=True)
class CellRef:
    fingerprint: str
    layout_fingerprint: str
    occurrence: int = 0

    PREFIX = "cell:v1:"

    def __post_init__(self) -> None:
        fingerprint = self._digest(self.fingerprint)
        layout_fingerprint = self._digest(self.layout_fingerprint)
        if self.occurrence < 0:
            raise ValueError("Cell reference occurrence must be non-negative")
        object.__setattr__(self, "fingerprint", fingerprint)
        object.__setattr__(self, "layout_fingerprint", layout_fingerprint)

    @staticmethod
    def _digest(value: str) -> str:
        digest = value.lower()
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise ValueError("Cell references require full SHA-256 digests")
        return digest

    @classmethod
    def parse(cls, value: CellRef | str) -> CellRef:
        if isinstance(value, cls):
            return value
        if not isinstance(value, str):
            raise TypeError("Cell reference must be a string or CellRef")
        if not value.startswith(cls.PREFIX):
            raise ValueError(f"Invalid cell reference: {value}")
        payload, separator, occurrence = value.removeprefix(cls.PREFIX).rpartition(":")
        fingerprint, digest_separator, layout_fingerprint = payload.partition(":")
        if not separator or not digest_separator:
            raise ValueError(f"Invalid cell reference: {value}")
        try:
            occurrence_index = int(occurrence)
        except ValueError as error:
            raise ValueError(f"Invalid cell reference occurrence: {value}") from error
        return cls(fingerprint, layout_fingerprint, occurrence_index)

    def __str__(self) -> str:
        return (
            f"{self.PREFIX}{self.fingerprint}:{self.layout_fingerprint}:"
            f"{self.occurrence}"
        )


CellSelector = CellRef | str | int
InspectionContext = Literal["selected", "upstream"]
CellKind = Literal["cell", "setup", "function", "class", "unparsable"]


@dataclass(frozen=True)
class SourceSpan:
    start_line: int
    end_line: int
    start_column: int = 0
    end_column: int = 0


@dataclass(frozen=True)
class CellConfigSpec:
    column: int | None
    disabled: bool
    hide_code: bool


@dataclass(frozen=True)
class CellSpec:
    ref: CellRef
    index: int
    kind: CellKind
    name: str | None
    source: SourceSpan
    code_sha256: str
    preview: str
    definitions: tuple[str, ...]
    references: tuple[str, ...]
    upstream: tuple[CellRef, ...]
    downstream: tuple[CellRef, ...]
    config: CellConfigSpec
    may_display_output: bool
    markdown: str | None
    code: str | None = None

    def to_dict(self) -> dict[str, Any]:
        value: dict[str, Any] = {
            "ref": str(self.ref),
            "index": self.index,
            "kind": self.kind,
            "name": self.name,
            "source": asdict(self.source),
            "code_sha256": self.code_sha256,
            "preview": self.preview,
            "definitions": list(self.definitions),
            "references": list(self.references),
            "upstream": [str(ref) for ref in self.upstream],
            "downstream": [str(ref) for ref in self.downstream],
            "config": asdict(self.config),
            "may_display_output": self.may_display_output,
            "markdown": self.markdown,
        }
        if self.code is not None:
            value["code"] = self.code
        return value


@dataclass(frozen=True)
class NotebookSpec:
    path: Path
    revision: str
    cells: tuple[CellSpec, ...]
    app_config: dict[str, Any]

    def by_ref(self) -> dict[CellRef, CellSpec]:
        return {cell.ref: cell for cell in self.cells}

    def named_cells(self) -> dict[str, CellSpec]:
        return {cell.name: cell for cell in self.cells if cell.name is not None}

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": 1,
            "notebook": str(self.path),
            "revision": self.revision,
            "app_config": self.app_config,
            "cells": [cell.to_dict() for cell in self.cells],
        }


def resolve_cell(
    notebook: NotebookSpec,
    selector: CellSelector,
    *,
    error_code: str = "invalid-inspection-request",
    field: str = "selectors",
) -> CellSpec:
    """Resolve one cell ref, name, or zero-based index."""
    selected: CellSpec | None
    if isinstance(selector, CellRef):
        selected = notebook.by_ref().get(selector)
    elif type(selector) is int:
        selected = {cell.index: cell for cell in notebook.cells}.get(selector)
    elif isinstance(selector, str):
        if selector.startswith(CellRef.PREFIX):
            try:
                selected = notebook.by_ref().get(CellRef.parse(selector))
            except ValueError:
                selected = None
        else:
            selected = notebook.named_cells().get(selector)
    else:
        selected = None
    if selected is None:
        raise CapabilityInputError(
            error_code,
            field,
            f"Unknown cell selector: {selector!r}",
        )
    return selected


def select_cells(
    notebook: NotebookSpec,
    *,
    selectors: Sequence[CellSelector] = (),
    may_display_output: bool = False,
    context: InspectionContext = "selected",
    limit: int | None = None,
) -> tuple[CellSpec, ...]:
    """Select notebook cells for an inspection result."""
    if limit is not None and (
        not isinstance(limit, int) or isinstance(limit, bool) or limit < 1
    ):
        raise CapabilityInputError(
            "invalid-inspection-request",
            "limit",
            "limit must be an integer greater than or equal to 1",
        )
    if isinstance(selectors, (str, bytes)):
        raise CapabilityInputError(
            "invalid-inspection-request",
            "selectors",
            "selectors must be a sequence of cell refs, names, or indices",
        )
    if context not in {"selected", "upstream"}:
        raise CapabilityInputError(
            "invalid-inspection-request",
            "context",
            "context must be selected or upstream",
        )
    selected_refs: set[CellRef] | None = None
    if selectors:
        selected_refs = {resolve_cell(notebook, selector).ref for selector in selectors}
    cells = tuple(
        cell
        for cell in notebook.cells
        if (selected_refs is None or cell.ref in selected_refs)
        and (not may_display_output or cell.may_display_output)
    )
    cells = cells if limit is None else cells[:limit]
    if context == "selected":
        return cells
    by_ref = notebook.by_ref()
    included = {cell.ref for cell in cells}
    pending = list(included)
    while pending:
        current = by_ref[pending.pop()]
        for upstream in current.upstream:
            if upstream not in included:
                included.add(upstream)
                pending.append(upstream)
    return tuple(cell for cell in notebook.cells if cell.ref in included)


@dataclass(frozen=True)
class RuntimeVariable:
    """One name a cell's latest execution bound, as the host reports it.

    ``type`` and ``preview`` are the runtime's label for the value's type and
    a short rendering of the value. A host may leave either None.
    """

    name: str
    type: str | None
    preview: str | None

    def to_dict(self) -> dict[str, object]:
        return {"name": self.name, "type": self.type, "preview": self.preview}


@dataclass(frozen=True)
class CellRun:
    """One cell's latest execution on a marimo host.

    ``status`` is ``queued``, ``running``, or ``completed``, and None when the
    cell has no execution. ``outcome`` is how a completed execution ended:
    ``succeeded``, ``failed``, ``cancelled``, ``skipped``, or a kind a later
    protocol defines. ``errors`` describes a failed or skipped execution.
    ``output`` is the media type of what the cell displays, and None when it
    displays nothing.
    """

    status: str | None
    outcome: str | None
    errors: tuple[str, ...]
    output: str | None
    variables: tuple[RuntimeVariable, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "outcome": self.outcome,
            "output": self.output,
            "errors": list(self.errors),
            "variables": [variable.to_dict() for variable in self.variables],
        }


@dataclass(frozen=True)
class ValueRequest:
    """Read ``read``, a marimo-export ``ReadSpec``, representing it with
    ``rules`` ahead of the default rules."""

    read: ReadSpec
    rules: tuple[Rules, ...] = ()


@dataclass(frozen=True)
class ValueAnswer:
    """A value read in ``mimetype``."""

    mimetype: str


ValueFailureReason = Literal["missing", "not-found", "too-large", "unavailable"]


@dataclass(frozen=True)
class ValueFailure:
    """Why a value read produced no value.

    ``missing``: the running notebook binds no variable of that name.
    ``not-found``: the pointer selects nothing. ``too-large``: the value
    exceeds the byte limit of its media type. ``unavailable``: the value has
    none of the accepted media types, or rendering it raised.
    """

    reason: ValueFailureReason
    message: str


ListedCell: TypeAlias = tuple[str, str, Mapping[str, object]]
"""A cell a marimo host lists: its name, its code, and its config."""


@dataclass(frozen=True)
class NotebookRun:
    """What one notebook run on a marimo host produced.

    ``cells`` holds every cell the host holds, by the ref its source has.
    ``values`` answers each requested read. ``listed`` holds the cells as the
    host lists them, in order.
    """

    cells: Mapping[CellRef, CellRun]
    values: Mapping[ValueRequest, ValueAnswer | ValueFailure]
    listed: tuple[ListedCell, ...] = ()


@dataclass(frozen=True)
class InspectionResult:
    """Selected notebook cells with the notebook they belong to.

    With ``runtime``, each cell record gains ``runtime``: its latest execution
    on a marimo host, or None when the host holds no cell with its saved
    source.
    """

    notebook: NotebookSpec
    cells: tuple[CellSpec, ...]
    runtime: NotebookRun | None = None

    def to_dict(self) -> dict[str, object]:
        payload = self.notebook.to_dict()
        payload["cells"] = [self._cell(cell) for cell in self.cells]
        return payload

    def _cell(self, cell: CellSpec) -> dict[str, Any]:
        value = cell.to_dict()
        if self.runtime is not None:
            run = self.runtime.cells.get(cell.ref)
            value["runtime"] = None if run is None else run.to_dict()
        return value
