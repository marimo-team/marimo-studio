"""Define the notebook-populated Reveal.js deck starter."""

from __future__ import annotations

import json
import re
from importlib import resources
from pathlib import PurePosixPath

from marimo_studio._providers.builtin._deno.starters import PAGE_API, page_api
from marimo_studio.view_providers import (
    CellSpec,
    PackagedStarter,
    ProviderStarter,
    StarterCellTarget,
    StarterContext,
    StarterMarkers,
    script_json,
)

_SLIDE_HOSTS_MARKER = "STARTER_NOTEBOOK_SLIDE_HOSTS_TSX"
_TITLE_MARKER = "STARTER_NOTEBOOK_TITLE_JSON"
_ATX_HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.*?)[ \t]*$")
_SETEXT_HEADING = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_CLOSING_HASHES = re.compile(r"[ \t]+#+[ \t]*$")
_INLINE_LINK = re.compile(r"!?\[([^\]]+)\]\([^)]*\)")
_CODE_SPAN = re.compile(r"`+([^`]+?)`+")
_INLINE_MARKERS = (
    re.compile(r"\*\*(.+?)\*\*"),
    re.compile(r"__(.+?)__"),
    re.compile(r"~~(.+?)~~"),
    re.compile(r"(?<!\*)\*([^*]+?)\*(?!\*)"),
    re.compile(r"(?<!_)_([^_]+?)_(?!_)"),
)
_ESCAPED_PUNCTUATION = re.compile(r"\\([\\`*{}\[\]()#+\-.!_>~|])")
_DOCUMENTS = (
    PurePosixPath("AGENTS.md"),
    PurePosixPath("src/App.tsx"),
    PurePosixPath("src/marimo-studio.d.ts"),
    PAGE_API,
    PurePosixPath("src/lib/use-notebook-value.ts"),
    PurePosixPath("src/main.tsx"),
    PurePosixPath("src/index.html"),
    PurePosixPath("src/style.css"),
    PurePosixPath("deno.json"),
    PurePosixPath("deno.lock"),
)


def _humanize(value: str) -> str:
    """Write an identifier in sentence case, keeping the author's capitals."""
    words = " ".join(value.replace("_", " ").replace("-", " ").split())
    return words[:1].upper() + words[1:]


def _heading_text(source: str) -> str:
    text = _CLOSING_HASHES.sub("", source)
    text = _INLINE_LINK.sub(r"\1", text)
    text = _CODE_SPAN.sub(r"\1", text)
    for marker in _INLINE_MARKERS:
        text = marker.sub(r"\1", text)
    return _ESCAPED_PUNCTUATION.sub(r"\1", text).strip()


def _markdown_headings(markdown: str | None) -> tuple[tuple[int, str], ...]:
    if markdown is None:
        return ()
    headings: list[tuple[int, str]] = []
    lines = markdown.splitlines()
    fence: tuple[str, int] | None = None
    for index, line in enumerate(lines):
        fence_match = _FENCE.match(line)
        if fence_match is not None:
            marker = fence_match.group(1)
            if fence is None:
                fence = (marker[0], len(marker))
            elif (
                marker[0] == fence[0]
                and len(marker) >= fence[1]
                and not fence_match.group(2).strip()
            ):
                fence = None
            continue
        if fence is not None:
            continue
        match = _ATX_HEADING.match(line)
        if match is not None:
            text = _heading_text(match.group(2))
            if text:
                headings.append((len(match.group(1)), text))
            continue
        if (
            index > 0
            and lines[index - 1].strip()
            and (setext := _SETEXT_HEADING.match(line)) is not None
        ):
            level = 1 if setext.group(1).startswith("=") else 2
            text = _heading_text(lines[index - 1].strip())
            if text:
                headings.append((level, text))
    return tuple(headings)


def _notebook_title(
    context: StarterContext,
    cells: tuple[tuple[CellSpec, StarterCellTarget], ...],
) -> str:
    """Prefer the app title, then the first top-level heading, then the filename."""
    heading = next(
        (
            text
            for cell, _target in cells
            for level, text in _markdown_headings(cell.markdown)
            if level == 1
        ),
        None,
    )
    return context.app_title or heading or _humanize(context.notebook_name)


def _slide_title(cell: CellSpec) -> tuple[str, bool]:
    heading = next(iter(_markdown_headings(cell.markdown)), None)
    if heading is not None:
        return heading[1], False
    if cell.name is not None:
        return _humanize(cell.name), True
    return f"Cell {cell.index + 1}", True


def _typescript_slides(
    cells: tuple[tuple[CellSpec, StarterCellTarget], ...],
    *,
    indent: str = "",
) -> str:
    lines = ["["]
    for cell, target in cells:
        title, show_title = _slide_title(cell)
        target_source = json.dumps(target.target, ensure_ascii=False)
        title_source = json.dumps(title, ensure_ascii=False)
        lines.extend(
            (
                f"{indent}  {{",
                f'{indent}    "target": {target_source},',
                f'{indent}    "title": {title_source},',
                f'{indent}    "showTitle": {str(show_title).lower()},',
                f"{indent}  }},",
            )
        )
    lines.append(f"{indent}]")
    return "\n".join(lines)


def _markers(context: StarterContext) -> StarterMarkers:
    by_ref = context.notebook.by_ref()
    cells = tuple((by_ref[target.cell], target) for target in context.output_cells)
    hosts = (
        "{"
        + _typescript_slides(cells, indent="      ")
        + ".map(({ target, title, showTitle }) => (\n"
        + "        <Slide key={target}>\n"
        + "          {showTitle ? <h2>{title}</h2> : null}\n"
        + "          <marimo-cell name={target} />\n"
        + "        </Slide>\n"
        + "      ))}"
        if cells
        else ""
    )
    return StarterMarkers(
        values={
            _SLIDE_HOSTS_MARKER: hosts,
            _TITLE_MARKER: script_json(_notebook_title(context, cells)),
        },
        cell_targets=tuple(target for _cell, target in cells),
    )


starter = PackagedStarter(
    info=ProviderStarter(
        key="reveal",
        title="Reveal.js slides",
        summary="A React slide deck with one slide for each notebook output.",
        documents=_DOCUMENTS,
        homepage="https://revealjs.com",
        format="Slides",
        icon=resources.files(__name__).joinpath("icon.svg").read_text("utf-8"),
        preview=resources.files(__name__).joinpath("preview.webp").read_bytes(),
        capabilities=("run", "controls", "values"),
    ),
    package=__name__,
    shared=page_api(),
    markers=_markers,
)
