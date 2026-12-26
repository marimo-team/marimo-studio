"""Read the results one render reads from a notebook, between two of its runs,
and combine what it reads from several.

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

What a capture read is data by the notebook's own names. `combine` gives a
render its inputs from the captures of every notebook it reads, by the
references its view writes.
"""

from __future__ import annotations

import json
from collections.abc import Hashable, Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import PurePosixPath
from typing import Any

from marimo_export import ReadSpec
from marimo_export.recording import MediaValue

from marimo_studio._artifacts.records import ViewArtifact
from marimo_studio._capabilities.values.port import ValueReader
from marimo_studio._host.errors import Closed, Conflict, NotFound, Rejected, Uncertain
from marimo_studio._host.references import bind
from marimo_studio._host.values import NO_VALUES, Values, in_types, selector_read
from marimo_studio._protocol import protocol, workspace
from marimo_studio._renders.output_media import MAX_OUTPUT_BYTES, output_representation
from marimo_studio._renders.results import Results
from marimo_studio._upstream.port import UpstreamHost
from marimo_studio._views.records import DiagnosticsError
from marimo_studio._views.renders import value_not_json, value_read_failure
from marimo_studio.view_providers import ProjectionKind, Representation
from marimo_studio.view_providers._artifact_sites import (
    ArtifactSite,
    literal_targets,
    read_sites,
)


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
            return tuple(site for site in sites if site.kind == name)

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
class RenderSource:
    """A notebook renders read: its host, the reader of its values, and the
    host's ID of it."""

    host: UpstreamHost
    reader: ValueReader
    notebook_id: protocol.NotebookId


ReadKey = tuple[ProjectionKind, str]


@dataclass(frozen=True)
class Captured:
    """What one capture read from a notebook, by target: values in their JSON
    form and media. A target without a current result is in none of them.
    `producers` holds the cell behind each read, as its id and name."""

    values: Mapping[str, Any]
    outputs: Mapping[str, Representation]
    cells: Mapping[str, Representation]
    producers: Mapping[ReadKey, tuple[str, str] | None]


@dataclass(frozen=True)
class Inputs:
    """What one render reads, by reference: values in their JSON form and
    media, the references without a current result, and each read's producer."""

    values: Mapping[str, Any]
    outputs: Mapping[str, Representation]
    cells: Mapping[str, Representation]
    absent: tuple[str, ...]
    reads: tuple[workspace.RenderRead, ...]


def combine(
    sites: Iterable[ArtifactSite], captured: Mapping[str | None, Captured]
) -> Inputs:
    """The inputs of a render with read `sites`, from the `captured` results of
    each notebook it reads, by source."""
    values: dict[str, Any] = {}
    outputs: dict[str, Representation] = {}
    cells: dict[str, Representation] = {}
    absent: list[str] = []
    reads: list[workspace.RenderRead] = []
    for site in sites:
        for target in literal_targets(site):
            reference = bind(target, captured)
            part = captured[reference.source]
            held, into = {
                "value": (part.values, values),
                "output": (part.outputs, outputs),
                "cell": (part.cells, cells),
            }[site.kind]
            if reference.target in held:
                into[target] = held[reference.target]
            else:
                absent.append(target)
            cell = part.producers[site.kind, reference.target]
            reads.append(
                workspace.RenderRead(
                    kind=site.kind,
                    target=target,
                    cell_id=None if cell is None else workspace.CellId(cell[0]),
                    cell_name=None if cell is None else cell[1],
                )
            )
    return Inputs(values, outputs, cells, tuple(sorted(absent)), tuple(reads))


def render_reads(
    artifact: ViewArtifact, render: PurePosixPath, source: str | None
) -> Reads:
    """What `render` reads from the notebook of `source`."""
    return Reads.of(
        read_sites(artifact.source_sites(source), render),
        artifact.sources[source].values,
    )


def _target(site: ArtifactSite) -> str:
    return literal_targets(site)[0]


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


async def capture(
    results: Results,
    reader: ValueReader,
    notebook_id: protocol.NotebookId,
    reads: Reads,
) -> Captured:
    """Read every target of `reads` from notebook `notebook_id` between two
    runs.

    Raises `Unsettled` when the notebook is not settled or ran during the
    reads, and `DiagnosticsError` for a value the render cannot read.
    """
    if not results.settled:
        raise Unsettled
    epoch = results.epoch
    revisions: dict[str, protocol.Revision] = {}
    values: dict[str, Any] = {}
    outputs: dict[str, Representation] = {}
    cells: dict[str, Representation] = {}

    async def read(site: ArtifactSite) -> MediaValue | None:
        spec = reads.read(site)
        variable = results.variable(spec.variable)
        if variable is None:
            return None
        try:
            info, value = await reader.read(
                notebook_id,
                spec,
                rules=reads.declared.rules,
                revision=variable.revision,
            )
        except NotFound:
            return None
        except Rejected as error:
            status = error.problem.status
            if status not in (406, 409, 413):
                raise
            raise _Unrepresented(
                error.problem.detail or str(error), too_large=status == 413
            ) from error
        except (Closed, Conflict, Uncertain) as error:
            # A host or runtime that went away, or a value that kept changing.
            raise Unsettled from error
        revisions[info.variable_id] = info.revision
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
            continue
        if value is None:
            continue
        if not value.bytes or len(value.bytes) > MAX_OUTPUT_BYTES:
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
        if media is not None:
            cells[target] = media

    if results.epoch != epoch or not results.settled:
        raise Unsettled
    for variable_id, revision in revisions.items():
        current = results.variable_by_id(variable_id)
        if current is None or current.revision != revision:
            raise Unsettled
    return Captured(values, outputs, cells, _producers(results, reads))


def _producers(results: Results, reads: Reads) -> dict[ReadKey, tuple[str, str] | None]:
    """The cell whose result each read of a render showed."""
    producers: dict[ReadKey, tuple[str, str] | None] = {}
    for site in (*reads.values, *reads.outputs, *reads.cells):
        target = _target(site)
        if site.kind == "cell":
            cell = results.cell(target)
        else:
            variable = results.variable(reads.read(site).variable)
            cell = None if variable is None else results.cell_of(variable.execution_id)
        producers[site.kind, target] = None if cell is None else (cell.id, cell.name)
    return producers
