"""Stable records and protocols implemented by view providers."""

from __future__ import annotations

import base64
from collections.abc import Mapping
from dataclasses import KW_ONLY, dataclass, field
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Literal, Protocol

from marimo_export.values import Representation, Size

from marimo_studio._filesystem.paths import validate_relative_path
from marimo_studio._host.grant import ViewCapability
from marimo_studio._notebook.records import CellRef, NotebookSpec
from marimo_studio._processes.operation import (
    ProviderCancellation,
    ProviderRunner,
)

JsonValue = None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]
BuildProfile = Literal["development", "production"]
DocumentAccess = Literal["edit", "read"]
ProjectionKind = Literal["cell", "output", "value"]
BuildInputKind = Literal["file", "directory"]


@dataclass(frozen=True)
class ProviderInfo:
    """Describe a provider in the view picker.

    ``options`` names the ``view.toml`` options the provider reads. Studio
    rejects any other option before it inspects or builds a view.
    ``requirement`` names what the provider needs to build, such as
    ``"Quarto 1.9.38+"``, and the New view dialog shows it while the provider
    is unavailable.
    """

    title: str
    summary: str
    options: frozenset[str] = frozenset()
    requirement: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": 1,
            "title": self.title,
            "summary": self.summary,
            "options": sorted(self.options),
            "requirement": self.requirement,
        }


@dataclass(frozen=True)
class ProviderAvailability:
    available: bool
    version: str | None = None
    reason: str | None = None
    action: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "available": self.available,
            "version": self.version,
            "reason": self.reason,
            "action": self.action,
        }


SettingValue = str | bool
SettingKind = Literal["boolean", "choice", "text"]


@dataclass(frozen=True)
class SettingChoice:
    """One value a choice setting offers, with the label the dialog shows."""

    value: str
    label: str

    def to_dict(self) -> dict[str, object]:
        return {"value": self.value, "label": self.label}


@dataclass(frozen=True)
class StarterSetting:
    """One value a person can set before a starter creates a view's files.

    A ``bool`` default makes a switch. ``choices`` make a choice whose default
    names one of their values. Any other ``str`` default makes a text field.
    ``help`` explains the setting beside its control in the New view dialog,
    and ``create()`` reads the chosen value from ``StarterContext.settings``.
    """

    key: str
    label: str
    help: str
    default: SettingValue
    choices: tuple[SettingChoice, ...] = ()

    @property
    def kind(self) -> SettingKind:
        if isinstance(self.default, bool):
            return "boolean"
        return "choice" if self.choices else "text"

    def to_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "label": self.label,
            "help": self.help,
            "kind": self.kind,
            "default": self.default,
            "choices": [choice.to_dict() for choice in self.choices],
        }


@dataclass(frozen=True)
class ProviderStarter:
    """Describe one starting point that the New view dialog offers.

    ``format`` is a short label for what the starter makes, such as
    ``"Web app"``, ``"Slides"``, or ``"PDF"``. ``icon`` holds the SVG markup of
    a square mark for the technology the starter builds with. Studio paints
    the mark's shapes in the theme's text color. ``preview`` holds a PNG, JPEG,
    or WebP image of the view the starter creates, ideally 16:10 and 1280
    pixels wide. ``homepage`` links the technology. ``settings`` lists the
    values a person can change before ``create()`` runs. ``capabilities``
    lists what the starter's page does with the notebook, and Studio writes
    it into the new view's ``view.toml``: ``run`` starts the notebook and
    runs its cells, ``controls`` sets its UI elements, ``values`` reads its
    values, ``edit`` changes and saves its source, and ``execute`` runs
    arbitrary code. A starter without capabilities makes a read-only view.
    """

    key: str
    title: str
    summary: str
    documents: tuple[PurePosixPath, ...]
    _: KW_ONLY
    format: str | None = None
    icon: str | None = field(default=None, repr=False)
    preview: bytes | None = field(default=None, repr=False)
    homepage: str | None = None
    settings: tuple[StarterSetting, ...] = ()
    capabilities: tuple[ViewCapability, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": 1,
            "key": self.key,
            "title": self.title,
            "summary": self.summary,
            "documents": [item.as_posix() for item in self.documents],
            "format": self.format,
            "icon": self.icon,
            "preview": (
                base64.b64encode(self.preview).decode("ascii")
                if self.preview is not None
                else None
            ),
            "homepage": self.homepage,
            "settings": [setting.to_dict() for setting in self.settings],
            "capabilities": list(self.capabilities),
        }


@dataclass(frozen=True)
class ViewProject:
    name: str
    root: Path
    manifest: Path
    provider: str
    options: Mapping[str, JsonValue]

    def path_option(
        self,
        name: str,
        *,
        default: str,
        suffix: str | None = None,
    ) -> PurePosixPath:
        """Return a project-relative path option from ``view.toml``.

        Raises ``ProviderError`` located at ``view.toml`` when the option is not
        a relative POSIX path inside the project, or lacks ``suffix``.
        """
        try:
            path = validate_relative_path(
                self.options.get(name, default),
                field=f"view.toml option {name!r}",
            )
            if suffix is not None and path.suffix.lower() != suffix.lower():
                raise ValueError(f"view.toml option {name!r} must name a {suffix} file")
        except ValueError as error:
            raise ProviderError(
                str(error),
                hint=f"Set {name} in view.toml to a path such as {default!r}.",
                source=SourceLocation(PurePosixPath("view.toml"), 1, 1),
                code="provider-options-invalid",
            ) from error
        return path


@dataclass(frozen=True)
class SourceDocument:
    """One Source document: a UTF-8 text file shown in Studio's Source panel."""

    path: PurePosixPath
    language: str
    access: DocumentAccess
    label: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "path": self.path.as_posix(),
            "language": self.language,
            "access": self.access,
            "label": self.label,
        }


@dataclass(frozen=True)
class BuildInput:
    """One build input: an exact file or a bounded recursive directory."""

    path: PurePosixPath
    kind: BuildInputKind

    def to_dict(self) -> dict[str, str]:
        return {"path": self.path.as_posix(), "kind": self.kind}


@dataclass(frozen=True)
class SourceLocation:
    path: PurePosixPath
    line: int
    column: int

    def to_dict(self) -> dict[str, object]:
        return {"path": self.path.as_posix(), "line": self.line, "column": self.column}


class ProviderError(Exception):
    """Report a problem with a view project as a diagnostic.

    Raise it from ``inspect()``, ``build()``, or ``render()``. Studio shows
    ``message`` and ``hint`` beside ``source`` instead of a provider failure.
    """

    def __init__(
        self,
        message: str,
        *,
        hint: str = "",
        source: SourceLocation | None = None,
        code: str = "provider-error",
    ) -> None:
        super().__init__(message)
        self.diagnostic = ProjectDiagnostic(
            code, "error", message.strip(), hint.strip(), source
        )


@dataclass(frozen=True)
class ProjectionSite:
    """One projection site: the source location of a projection host.

    ``offset`` is the UTF-8 byte offset inside the host's start tag where Studio
    inserts the runtime site attribute in the build snapshot. An output site
    with ``accept`` shows the value in the first of those media types it
    supports, such as ``("image/svg+xml",)`` for a crisp figure. Without
    ``accept``, the site shows marimo's native output. ``notebook`` names the
    source the host selects in ``view.toml``. With ``None``, Studio uses the
    view's implicit notebook or its sole named source. A view with several
    named sources requires an explicit alias.
    """

    kind: ProjectionKind
    targets: tuple[str, ...] | Literal["*"]
    source: SourceLocation
    offset: int
    accept: tuple[str, ...] = ()
    notebook: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "targets": self.targets if self.targets == "*" else list(self.targets),
            "source": self.source.to_dict(),
            "offset": self.offset,
            "accept": list(self.accept),
            "notebook": self.notebook,
        }


@dataclass(frozen=True)
class RenderValue:
    """Locate one notebook value that a render reads as JSON.

    ``notebook`` names the ``view.toml`` source that supplies the value, and is
    ``None`` for a standalone view's implicit notebook.
    """

    target: str
    source: SourceLocation
    notebook: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "target": self.target,
            "source": self.source.to_dict(),
            "notebook": self.notebook,
        }


@dataclass(frozen=True)
class RenderOutput:
    """Locate one notebook value that a render places as media.

    ``accept`` lists the media types the render can place, in order of
    preference, such as ``("application/pdf", "image/svg+xml", "image/png")``.
    Studio represents the value in the first type it supports, so a matplotlib
    figure arrives as a vector image with the notebook's settings unchanged.
    ``notebook`` names the ``view.toml`` source that supplies the output, and
    is ``None`` for a standalone view's implicit notebook.
    """

    target: str
    source: SourceLocation
    accept: tuple[str, ...]
    notebook: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "target": self.target,
            "source": self.source.to_dict(),
            "accept": list(self.accept),
            "notebook": self.notebook,
        }


@dataclass(frozen=True)
class RenderCell:
    """Locate one notebook cell whose rendered output a render places as media.

    ``target`` is the cell's name. ``accept`` lists the media types the render
    can place, in order of preference. Studio passes the cell's output as marimo
    rendered it, in the first listed type the output carries, so a cell that
    shows a matplotlib figure arrives as a PNG image. ``notebook`` names the
    ``view.toml`` source that supplies the cell, and is ``None`` for a
    standalone view's implicit notebook.
    """

    target: str
    source: SourceLocation
    accept: tuple[str, ...]
    notebook: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "target": self.target,
            "source": self.source.to_dict(),
            "accept": list(self.accept),
            "notebook": self.notebook,
        }


@dataclass(frozen=True)
class Render:
    """Declare that the provider renders ``source`` into files.

    ``source`` is the project file the render starts from, such as
    ``main.typ``, and a page shows the render with
    ``<marimo-output render="main.typ">``. ``values``, ``outputs``, and
    ``cells`` name the notebook results the render reads. Each render reads its
    targets on its own, so two renders, or a render and a page host, can read
    one figure in different media types and sizes.
    """

    source: PurePosixPath
    values: tuple[RenderValue, ...] = ()
    outputs: tuple[RenderOutput, ...] = ()
    cells: tuple[RenderCell, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "source": self.source.as_posix(),
            "values": [item.to_dict() for item in self.values],
            "outputs": [item.to_dict() for item in self.outputs],
            "cells": [item.to_dict() for item in self.cells],
        }


@dataclass(frozen=True)
class ProjectDiagnostic:
    code: str
    severity: Literal["warning", "error"]
    message: str
    hint: str = ""
    source: SourceLocation | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "hint": self.hint,
            "source": self.source.to_dict() if self.source is not None else None,
        }


@dataclass(frozen=True)
class ProjectInspection:
    """Describe a view project's Source documents, build inputs, sites, and renders.

    Studio adds ``view.toml`` and ``states.yaml`` to the inputs, and shows
    ``AGENTS.md`` and ``DESIGN.md`` in Source when they exist.
    """

    documents: tuple[SourceDocument, ...]
    inputs: tuple[BuildInput, ...]
    sites: tuple[ProjectionSite, ...] = ()
    diagnostics: tuple[ProjectDiagnostic, ...] = ()
    renders: tuple[Render, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": 5,
            "documents": [item.to_dict() for item in self.documents],
            "inputs": [item.to_dict() for item in self.inputs],
            "sites": [item.to_dict() for item in self.sites],
            "diagnostics": [item.to_dict() for item in self.diagnostics],
            "renders": [item.to_dict() for item in self.renders],
        }


@dataclass(frozen=True)
class StarterCellTarget:
    """Name one saved notebook cell in generated provider source."""

    cell: CellRef
    target: str

    def to_dict(self) -> dict[str, str]:
        return {"cell": str(self.cell), "target": self.target}


@dataclass(frozen=True)
class StarterContext:
    """Describe the saved notebook revision used to create a view project.

    ``title`` is the title the starter writes into the view, and ``settings``
    holds a value for every setting the starter declares.
    """

    view_name: str
    notebook_name: str
    notebook: NotebookSpec
    cell_targets: Mapping[CellRef, StarterCellTarget]
    _: KW_ONLY
    title: str
    settings: Mapping[str, SettingValue] = field(
        default_factory=lambda: MappingProxyType({})
    )

    @property
    def app_title(self) -> str | None:
        """Return the notebook's configured app title, if it has one."""
        configured = self.notebook.app_config.get("app_title")
        if isinstance(configured, str) and configured.strip():
            return configured.strip()
        return None

    @property
    def notebook_label(self) -> str:
        """Return the notebook's app title, or a readable form of its filename."""
        return (
            self.app_title
            or " ".join(
                self.notebook_name.replace("_", " ").replace("-", " ").split()
            ).title()
        )

    @property
    def output_cells(self) -> tuple[StarterCellTarget, ...]:
        """Return targets for named runnable cells that may display output.

        A page shows a cell by its name, so an unnamed cell has no target.
        Cells that are disabled, or downstream of a disabled cell, never run.
        """
        cells = self.notebook.by_ref()
        disabled = {cell.ref for cell in self.notebook.cells if cell.config.disabled}
        pending = list(disabled)
        while pending:
            for child in cells[pending.pop()].downstream:
                if child not in disabled:
                    disabled.add(child)
                    pending.append(child)
        return tuple(
            self.cell_targets[cell.ref]
            for cell in self.notebook.cells
            if cell.ref in self.cell_targets
            and cell.ref not in disabled
            and cell.may_display_output
        )


@dataclass(frozen=True)
class StarterPlan:
    """Return generated project files and the cell targets they contain."""

    files: Mapping[PurePosixPath, bytes]
    cell_targets: tuple[StarterCellTarget, ...]


@dataclass(frozen=True)
class InspectionRequest:
    project: ViewProject
    runner: ProviderRunner
    cancellation: ProviderCancellation
    cache_root: Path
    command_timeout: float


@dataclass(frozen=True)
class BuildRequest:
    """Build one view project snapshot.

    ``staging_root`` receives the public page and its assets. ``template_root``
    receives the private files renders start from, such as a copy of the
    project. Studio stores them with the artifact and never serves them.
    """

    project: ViewProject
    inspection: ProjectInspection
    inputs: tuple[PurePosixPath, ...]
    project_revision: str
    profile: BuildProfile
    staging_root: Path
    template_root: Path
    work_root: Path
    cache_root: Path
    cancellation: ProviderCancellation
    runner: ProviderRunner
    command_timeout: float


@dataclass(frozen=True)
class BuildResult:
    """The page a build publishes and what the build measured for its renders.

    ``document`` is the HTML entry beneath ``staging_root``. ``output_sizes``
    maps a render's source to the size in points at which it places each of its
    output targets, such as a column width. Studio then draws each figure or
    chart at that size, so its text keeps its point size in the rendered file.
    """

    document: PurePosixPath | None
    diagnostics: tuple[ProjectDiagnostic, ...] = ()
    output_sizes: Mapping[PurePosixPath, Mapping[str, Size]] = field(
        default_factory=dict
    )


@dataclass(frozen=True)
class RenderRequest:
    """Render one declared render with the notebook results a reader sees.

    ``source`` is the ``Render.source`` to render, and ``template_root`` is a
    private, writable copy of everything the build wrote beneath
    ``BuildRequest.template_root``. ``values``
    holds the JSON form of each available value target, so a table arrives as
    a list of row objects and a date as ISO 8601 text. ``outputs`` holds each
    available output target in the first media type of its
    ``RenderOutput.accept`` that the value supports, drawn at the render's
    measured size. ``cells`` holds the rendered output of each available cell
    in the first media type of its ``RenderCell.accept`` that the output
    carries. A target that is absent has no current value, and the template
    applies its default. All three come from the notebook a reader is viewing
    and are untrusted data.
    """

    source: PurePosixPath
    template_root: Path
    values: Mapping[str, JsonValue]
    outputs: Mapping[str, Representation]
    cells: Mapping[str, Representation]
    output_root: Path
    cancellation: ProviderCancellation
    runner: ProviderRunner
    command_timeout: float


@dataclass(frozen=True)
class RenderFile:
    """One rendered file beneath ``RenderRequest.output_root`` and its media type."""

    path: PurePosixPath
    media_type: str


@dataclass(frozen=True)
class Rect:
    """A rectangle on a rendered surface, in fractions of its width and height.

    ``x`` and ``y`` locate the top left corner, so ``Rect(0, 0, 1, 1)`` covers
    the whole page, image, or video frame.
    """

    x: float
    y: float
    width: float
    height: float

    def to_dict(self) -> dict[str, float]:
        return {"x": self.x, "y": self.y, "width": self.width, "height": self.height}


@dataclass(frozen=True)
class RenderRegion:
    """A part of a rendered file and the notebook results that produced it.

    ``file`` names a file in ``RenderResult.files``, and ``rect`` locates the
    part on one of its surfaces: ``page`` of a PDF, counted from 1, a still
    image, or a video's frames from ``start`` until ``end`` seconds. A video
    region without ``start`` begins with the first frame, and one without
    ``end`` lasts until the video ends.

    ``reads`` names the notebook results the part shows, at least one. Each is
    a target the render reads, optionally narrowed by ``.field`` and
    ``[index]`` steps, such as ``"joint[2][3]"`` for one cell of the ``joint``
    table. ``source`` is the project line that placed the part. Without it,
    Studio uses the line where the render reads its first result. ``label``
    is a readable name for the part. Without it, the first read names the
    part.
    """

    file: PurePosixPath
    rect: Rect
    _: KW_ONLY
    reads: tuple[str, ...]
    page: int | None = None
    start: float | None = None
    end: float | None = None
    source: SourceLocation | None = None
    label: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "file": self.file.as_posix(),
            "rect": self.rect.to_dict(),
            "reads": list(self.reads),
            "page": self.page,
            "start": self.start,
            "end": self.end,
            "source": self.source.to_dict() if self.source is not None else None,
            "label": self.label,
        }


@dataclass(frozen=True)
class RenderResult:
    """The files one render publishes.

    ``files`` lists every file Studio publishes, with its media type, such as
    ``RenderFile(PurePosixPath("report.pdf"), "application/pdf")``. Studio
    keeps their relative paths, so an HTML file can load its images and
    stylesheets. ``main`` names the file a reader opens and downloads.
    ``preview`` optionally names a file a page shows in its place, such as a
    video's poster image or a PDF of a Word document. ``regions`` locates the
    parts of those files that notebook results produced. An error diagnostic
    fails the render, and Studio publishes none of its files.
    """

    files: tuple[RenderFile, ...] = ()
    main: PurePosixPath | None = None
    preview: PurePosixPath | None = None
    diagnostics: tuple[ProjectDiagnostic, ...] = ()
    regions: tuple[RenderRegion, ...] = ()


class ViewProvider(Protocol):
    """Create, inspect, and build one kind of view project."""

    info: ProviderInfo

    def availability(self) -> ProviderAvailability: ...

    def starters(self) -> tuple[ProviderStarter, ...]: ...

    def create(
        self,
        starter: ProviderStarter,
        context: StarterContext,
    ) -> StarterPlan: ...

    def inspect(self, request: InspectionRequest) -> ProjectInspection: ...

    def build(self, request: BuildRequest) -> BuildResult: ...


class RenderProvider(ViewProvider, Protocol):
    """Build a page and render the renders its inspection declares.

    ``render()`` runs whenever the notebook results a render reads change for a
    reader. It writes files beneath ``output_root`` and returns them in a
    ``RenderResult``.
    """

    def render(self, request: RenderRequest) -> RenderResult: ...
