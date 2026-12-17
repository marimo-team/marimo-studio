"""Read the results one render reads, between two runs of its notebook.

A render reads three kinds of target. A value target, such as
`summary.rooms` or a value `view.toml` declares, reads as JSON. An output
target, such as `chart`, reads as the first media type the render accepts
that the value has, drawn at the size the build measured where the render
places it. Both read through the `ValueReader` with the view's transform and
rules, as a page's hosts do. A cell target reads the cell's output as the
notebook stream shows it, in the first accepted type it carries.

`capture` starts only while `Results` is settled and reads every target.
It then checks that `Results.epoch` has not moved and that every variable
still holds the revision its read was stamped with. Otherwise a run started
in between, and it raises `Unsettled`, so the caller reads again once the
notebook settles. A target without a current result is absent, and the
render places its default.
"""

from __future__ import annotations

import json
from collections.abc import Hashable, Mapping
from dataclasses import dataclass, replace
from typing import Any, Literal

from marimo_export import ReadSpec
from marimo_export.recording import MediaValue

from marimo_studio._capabilities.values.port import ValueReader
from marimo_studio._host.errors import Conflict, NotFound, Rejected, Uncertain
from marimo_studio._host.values import NO_VALUES, Values, in_types, selector_read
from marimo_studio._protocol import protocol, workspace
from marimo_studio._renders.output_media import MAX_OUTPUT_BYTES, output_representation
from marimo_studio._renders.results import Results
from marimo_studio._views.records import DiagnosticsError
from marimo_studio._views.renders import value_not_json, value_read_failure
from marimo_studio.view_providers import Representation
from marimo_studio.view_providers._artifact_sites import ArtifactSite


class Unsettled(Exception):
    """The notebook ran, or its runtime went away, while a render's reads ran."""


class _Unrepresented(Exception):
    """A value has no representation the render reads, or only beyond the
    read limit."""

    def __init__(self, detail: str, *, too_large: bool) -> None:
        super().__init__(detail)
        self.too_large = too_large


@dataclass(frozen=True)
class Reads:
    """The read sites of one render, by kind, in declaration order, and the
    values and rules its view declares."""

    values: tuple[ArtifactSite, ...]
    outputs: tuple[ArtifactSite, ...]
    cells: tuple[ArtifactSite, ...]
    declared: Values = NO_VALUES

    @classmethod
    def of(cls, sites: tuple[ArtifactSite, ...], declared: Values = NO_VALUES) -> Reads:
        def kind(name: str) -> tuple[ArtifactSite, ...]:
            return tuple(site for site in sites if site.kind == name and site.targets)

        return cls(kind("value"), kind("output"), kind("cell"), declared)

    def read(self, site: ArtifactSite) -> ReadSpec:
        """The read of a value or output site: the value its target names,
        in the site's media types and at its size."""
        target = _target(site)
        entry = self.declared.declared.get(target)
        if entry is None:
            return replace(selector_read(target, site.accept), size=site.size)
        return replace(in_types(entry, site.accept).read, size=site.size)


@dataclass(frozen=True)
class Inputs:
    """What one capture read: values in their JSON form and media by target,
    the targets without a current result, and each read's producer."""

    values: Mapping[str, Any]
    outputs: Mapping[str, Representation]
    cells: Mapping[str, Representation]
    absent: tuple[str, ...]
    reads: tuple[workspace.RenderRead, ...]


def _target(site: ArtifactSite) -> str:
    assert site.targets
    return site.targets[0]


def signature(results: Results, reads: Reads) -> Hashable:
    """What the results a render reads are now. Two equal signatures name
    the same results, and a change to any of them changes it."""
    parts: list[object] = [None if results.runtime is None else results.runtime.id]
    for site in (*reads.values, *reads.outputs):
        parts.append(results.variable(reads.read(site).variable))
    for site in reads.cells:
        cell = results.cell(_target(site))
        execution = None if cell is None else results.latest(cell.id)
        output = None if execution is None else results.output(execution.id)
        parts.append((None if cell is None else cell.id, execution, output))
    return tuple(parts)


async def capture(results: Results, reader: ValueReader, reads: Reads) -> Inputs:
    """Read every target of `reads` between two runs.

    Raises `Unsettled` when the notebook is not settled or ran during the
    reads, and `DiagnosticsError` for a value the render cannot read.
    """
    if not results.settled:
        raise Unsettled
    epoch = results.epoch
    notebook_id = results.notebook_id
    revisions: dict[str, protocol.Revision] = {}
    absent: list[str] = []
    values: dict[str, Any] = {}
    outputs: dict[str, Representation] = {}
    cells: dict[str, Representation] = {}

    async def read(site: ArtifactSite) -> MediaValue | None:
        target = _target(site)
        spec = reads.read(site)
        variable = results.variable(spec.variable)
        if variable is None:
            absent.append(target)
            return None
        try:
            info, value = await reader.read(
                notebook_id, spec, rules=reads.declared.rules
            )
        except NotFound:
            absent.append(target)
            return None
        except Rejected as error:
            status = error.problem.status
            if status not in (406, 409, 413):
                raise
            raise _Unrepresented(
                error.problem.detail or str(error), too_large=status == 413
            ) from error
        except (Conflict, Uncertain) as error:
            # A runtime that went away, or a value that kept changing.
            raise Unsettled from error
        revisions[info.variable_id] = protocol.Revision(
            execution_id=protocol.ExecutionId(info.revision.execution_id),
            update=info.revision.update,
        )
        return value

    for site in reads.values:
        target = _target(site)
        try:
            value = await read(site)
        except _Unrepresented as error:
            diagnostic = (
                value_read_failure("too-large", f"{target}: {error}")
                if error.too_large
                else value_not_json(target, str(error))
            )
            raise DiagnosticsError((diagnostic,)) from error
        if value is None:
            continue
        if value.mimetype != "application/json":
            raise DiagnosticsError((value_not_json(target, "it read as media"),))
        values[target] = json.loads(value.bytes)

    for site in reads.outputs:
        target = _target(site)
        try:
            value = await read(site)
        except _Unrepresented:
            # An output without an accepted type renders with its default.
            absent.append(target)
            continue
        if value is None:
            continue
        if not value.bytes or len(value.bytes) > MAX_OUTPUT_BYTES:
            absent.append(target)
            continue
        outputs[target] = Representation(value.mimetype, value.bytes)

    for site in reads.cells:
        target = _target(site)
        cell = results.cell(target)
        execution = None if cell is None else results.latest(cell.id)
        output = None if execution is None else results.output(execution.id)
        shown = None if output is None else output.media
        media = (
            None
            if shown is None
            else output_representation(shown.mimetype, shown.data, site.accept)
        )
        if media is None:
            absent.append(target)
        else:
            cells[target] = media

    if results.epoch != epoch or not results.settled:
        raise Unsettled
    for variable_id, revision in revisions.items():
        current = results.variable_by_id(variable_id)
        if current is None or current.revision != revision:
            raise Unsettled
    return Inputs(
        values, outputs, cells, tuple(sorted(absent)), _producers(results, reads)
    )


def _producers(results: Results, reads: Reads) -> tuple[workspace.RenderRead, ...]:
    """Each target the render reads and the cell whose result it read."""
    records: list[workspace.RenderRead] = []
    kinds: tuple[
        tuple[Literal["value", "output", "cell"], tuple[ArtifactSite, ...]], ...
    ]
    kinds = (("value", reads.values), ("output", reads.outputs), ("cell", reads.cells))
    for kind, sites in kinds:
        for site in sites:
            target = _target(site)
            if kind == "cell":
                cell = results.cell(target)
            else:
                variable = results.variable(reads.read(site).variable)
                cell = (
                    None if variable is None else results.cell_of(variable.execution_id)
                )
            records.append(
                workspace.RenderRead(
                    kind=kind,
                    target=target,
                    cell_id=None if cell is None else workspace.CellId(cell.id),
                    cell_name=None if cell is None else cell.name,
                )
            )
    return tuple(records)
