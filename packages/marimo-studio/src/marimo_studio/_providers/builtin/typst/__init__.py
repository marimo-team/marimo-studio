"""Render Typst documents with notebook values, outputs, and cells.

Authors read notebook values in Typst with
``marimo_value("selector", default: ...)``, place rendered outputs such as
figures with ``marimo_output("selector", width: ...)``, and place a named
cell's output with ``marimo_cell("name")``, all from the project's
``marimo.typ``. The view renders its entry document,
``main.typ`` by default. The build copies the project into the render template,
measures the size the document places each output at, and writes a page that
shows the render. Studio renders the PDF whenever a reader's values change. The
compile runs in a child process with embedded and project fonts only, so a
document renders the same way on every machine and a stuck compile can be
stopped.

Studio delivers each output as an image in the first of ``IMAGE_TYPES`` the
value supports, drawn at its measured size, so a matplotlib figure arrives as a
PDF whose text keeps its point size. A cell arrives as marimo shows it, when
that is one of those images. The render writes images beneath
``/.marimo-studio`` in its copy of the template. ``marimo.typ`` reads the
values and image paths from ``sys.inputs``, so the project also compiles with
the Typst CLI or an editor preview, where every call returns its default.

A render also sets the ``marimo-regions`` input, so ``marimo.typ`` records the
corners of each placed output and cell, and of each ``marimo_region()``, as
``<marimo-region>`` metadata. The render returns them as ``RenderRegion``
records of the PDF, in fractions of the size each page laid out at.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from importlib import resources
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path, PurePosixPath
from typing import cast

from packaging.version import InvalidVersion, Version

from marimo_studio._providers.builtin._typeset import (
    TypesetLanguage,
    inspect_typeset,
    largest_sizes,
    write_media,
)
from marimo_studio._providers.builtin.typst._sources import (
    IMAGE_TYPES,
    typst_reads,
)
from marimo_studio._providers.builtin.typst.starters import STARTERS
from marimo_studio.view_providers import (
    BuildRequest,
    BuildResult,
    InspectionRequest,
    ProjectDiagnostic,
    ProjectInspection,
    ProviderAvailability,
    ProviderInfo,
    ProviderRunner,
    ProviderStarter,
    Rect,
    RenderFile,
    RenderRegion,
    RenderRequest,
    RenderResult,
    Representation,
    Size,
    Snippets,
    SourceLocation,
    StarterContext,
    StarterPlan,
    copy_inputs,
    create_starter,
    project_path,
    render_page,
)

TYPST_MIN_VERSION = "0.15"
INSTALL_ACTION = (
    "Install marimo-studio[typst] in the Python environment that runs Studio."
)
_OUTPUTS = PurePosixPath(".marimo-studio/outputs")
TYPST = TypesetLanguage(
    name="Typst",
    entry=PurePosixPath("main.typ"),
    languages={
        ".bib": "bibtex",
        ".csv": "plaintext",
        ".json": "json",
        ".md": "markdown",
        ".svg": "xml",
        ".toml": "toml",
        ".typ": "typst",
        ".yaml": "yaml",
        ".yml": "yaml",
    },
    sources=frozenset({".typ"}),
    reads=typst_reads,
)


def _number(value: object) -> float | None:
    return float(cast("float", value)) if type(value) in (int, float) else None


def _regions(
    records: object, pages: object, rendered: PurePosixPath
) -> tuple[RenderRegion, ...]:
    """Return a region for each pair of ``<marimo-region>`` corner records.

    A part's start record precedes the records of parts inside it, so pairs
    match like brackets. Records hold points from the page's top left corner,
    and ``pages`` holds the width and height of each page in points.
    """
    sizes = pages if isinstance(pages, list) else []
    regions: list[RenderRegion] = []
    open_parts: list[dict[str, object]] = []
    for record in records if isinstance(records, list) else ():
        if not isinstance(record, dict):
            continue
        if record.get("edge") == "start":
            open_parts.append(record)
            continue
        if record.get("edge") != "end" or not open_parts:
            continue
        start = open_parts.pop()
        page, reads, natural = (
            start.get("page"),
            start.get("reads"),
            start.get("natural"),
        )
        corners = [_number(item.get(key)) for item in (start, record) for key in "xy"]
        size = sizes[page - 1] if type(page) is int and 0 < page <= len(sizes) else None
        page_size = [_number(item) for item in size] if isinstance(size, list) else []
        if (
            not isinstance(reads, list)
            or None in corners
            or len(page_size) != 2
            or not all(value is not None and value > 0 for value in page_size)
        ):
            continue
        x, y, right, bottom = cast("list[float]", corners)
        width, height = right - x, bottom - y
        if isinstance(natural, dict) and (_number(natural.get("width")) or 0) > 0:
            width = cast("float", _number(natural.get("width")))
            height = _number(natural.get("height")) or height
        page_width, page_height = cast("list[float]", page_size)
        label = start.get("label")
        regions.append(
            RenderRegion(
                rendered,
                Rect(
                    x / page_width,
                    y / page_height,
                    width / page_width,
                    height / page_height,
                ),
                reads=tuple(str(read) for read in reads if isinstance(read, str)),
                page=cast("int", page),
                label=label if isinstance(label, str) else None,
            )
        )
    return tuple(regions)


def _compile_diagnostic(
    item: dict[str, object],
    severity: str,
    root: Path,
    document: PurePosixPath,
) -> ProjectDiagnostic:
    message = str(item.get("message") or f"Typst could not compile {document}.").strip()
    path, line, column = item.get("path"), item.get("line"), item.get("column")
    source = None
    if isinstance(path, str) and isinstance(line, int) and isinstance(column, int):
        try:
            relative = project_path(path)
        except ValueError:
            relative = None
        # A diagnostic inside a Typst package names a file outside the view
        # project, so its location stays in the message.
        if (
            relative
            and line > 0
            and column > 0
            and root.joinpath(*relative.parts).is_file()
        ):
            source = SourceLocation(relative, line, column)
        else:
            message = f"{path}:{line}:{column}: {message}"
    hints = item.get("hints")
    return ProjectDiagnostic(
        code="typst-compile-error" if severity == "error" else "typst-compile-warning",
        severity="error" if severity == "error" else "warning",
        message=message,
        hint=" ".join(str(hint) for hint in hints) if isinstance(hints, list) else "",
        source=source,
    )


def _run_typst(
    runner: ProviderRunner,
    root: Path,
    document: PurePosixPath,
    inputs: Path,
    output: str,
    timeout: float,
    *options: str,
) -> dict[str, object] | ProjectDiagnostic:
    """Run ``_compile.py`` and return its report, or the diagnostic it failed with."""
    compiler = resources.files(__name__).joinpath("_compile.py")
    with resources.as_file(compiler) as script:
        completed = runner.run(
            [
                sys.executable,
                # Isolated mode keeps this package's directory off sys.path.
                "-I",
                str(script),
                str(root),
                document.as_posix(),
                str(inputs),
                output,
                *options,
            ],
            cwd=root,
            timeout=timeout,
        )
    try:
        report = json.loads(completed.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        return ProjectDiagnostic(
            "typst-compile-failed",
            "error",
            " ".join(
                (
                    f"Typst stopped before it finished {document}.",
                    completed.stderr.strip()[-2_000:].strip(),
                )
            ).strip(),
            f"Fix {document}, then save it to render again.",
        )
    if completed.returncode != 0 or "error" in report:
        return _compile_diagnostic(report.get("error", {}), "error", root, document)
    return report


def _output_sizes(records: object) -> dict[str, Size]:
    """Return the largest size the document places each output at."""
    placements: list[tuple[str, Size]] = []
    for record in records if isinstance(records, list) else ():
        if not isinstance(record, dict) or not isinstance(record.get("target"), str):
            continue
        try:
            size = Size(
                cast("float | None", record.get("width")),
                cast("float | None", record.get("height")),
            )
        except (TypeError, ValueError):
            # A slot without a size, or one larger than a figure can be drawn,
            # places the output at the size the notebook drew it.
            continue
        placements.append((record["target"], size))
    return largest_sizes(placements)


class TypstProvider:
    """Inspect Typst source and render it to PDF with notebook values."""

    info = ProviderInfo(
        title="Typst",
        summary="Renders a Typst document to PDF with live notebook values.",
        options=frozenset({"entrypoint"}),
        requirement="marimo-studio[typst]",
        snippets=Snippets(
            variable='#marimo_value("$name")', cell='#marimo_cell("$name")'
        ),
    )

    def availability(self) -> ProviderAvailability:
        try:
            installed = version("typst")
        except PackageNotFoundError:
            return ProviderAvailability(
                False,
                reason="The typst Python package is not installed.",
                action=INSTALL_ACTION,
            )
        try:
            supported = Version(installed) >= Version(TYPST_MIN_VERSION)
        except InvalidVersion:
            supported = False
        if not supported:
            return ProviderAvailability(
                False,
                version=installed,
                reason=f"typst {installed} is older than {TYPST_MIN_VERSION}.",
                action=INSTALL_ACTION,
            )
        return ProviderAvailability(True, version=installed)

    def starters(self) -> tuple[ProviderStarter, ...]:
        return tuple(starter.info for starter in STARTERS)

    def create(self, starter: ProviderStarter, context: StarterContext) -> StarterPlan:
        return create_starter(STARTERS, starter, context)

    def inspect(self, request: InspectionRequest) -> ProjectInspection:
        return inspect_typeset(request.project, TYPST)

    def build(self, request: BuildRequest) -> BuildResult:
        entry = TYPST.entrypoint(request.project)
        copy_inputs(request, request.template_root)
        inputs = request.work_root / "inputs.json"
        inputs.write_text("{}", encoding="utf-8")
        report = _run_typst(
            request.runner,
            request.template_root,
            entry,
            inputs,
            "--sizes",
            request.command_timeout,
        )
        if isinstance(report, ProjectDiagnostic):
            return BuildResult(None, (report,))
        sizes = _output_sizes(report.get("sizes"))
        return BuildResult(
            render_page(request, entry),
            output_sizes={
                render.source: {
                    output.target: sizes[output.target]
                    for output in render.outputs
                    if output.target in sizes
                }
                for render in request.inspection.renders
            },
        )

    def render(self, request: RenderRequest) -> RenderResult:
        root = request.template_root

        def place(media: Mapping[str, Representation]) -> str:
            names = write_media(root.joinpath(*_OUTPUTS.parts), media, IMAGE_TYPES)
            return json.dumps(
                {
                    target: f"/{_OUTPUTS.as_posix()}/{name}"
                    for target, name in names.items()
                }
            )

        inputs = root.joinpath(*_OUTPUTS.parent.parts, "inputs.json")
        inputs.parent.mkdir(parents=True, exist_ok=True)
        inputs.write_text(
            json.dumps(
                {
                    "marimo-values": json.dumps(
                        dict(request.values), ensure_ascii=False
                    ),
                    "marimo-outputs": place(request.outputs),
                    "marimo-cells": place(request.cells),
                    "marimo-regions": "true",
                }
            ),
            encoding="utf-8",
        )
        rendered = PurePosixPath(f"{request.source.stem}.pdf")
        located = root.joinpath(*_OUTPUTS.parent.parts, "regions.json")
        report = _run_typst(
            request.runner,
            root,
            request.source,
            inputs,
            str(request.output_root.joinpath(*rendered.parts)),
            request.command_timeout,
            f"--regions={located}",
        )
        if isinstance(report, ProjectDiagnostic):
            return RenderResult(diagnostics=(report,))
        warnings = report.get("warnings")
        try:
            found = json.loads(located.read_text("utf-8"))
        except (OSError, ValueError):
            found = {}
        return RenderResult(
            (RenderFile(rendered, "application/pdf"),),
            rendered,
            diagnostics=tuple(
                _compile_diagnostic(item, "warning", root, request.source)
                for item in (warnings if isinstance(warnings, list) else ())
            ),
            regions=_regions(found.get("records"), found.get("pages"), rendered)
            if isinstance(found, dict)
            else (),
        )


provider = TypstProvider()
