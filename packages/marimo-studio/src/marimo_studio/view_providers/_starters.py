"""Create starter projects from files a provider ships as package data."""

from __future__ import annotations

import html
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from importlib import resources
from pathlib import PurePosixPath
from types import MappingProxyType
from typing import TYPE_CHECKING

from marimo_studio.view_providers._records import (
    ProviderStarter,
    StarterCellTarget,
    StarterContext,
    StarterPlan,
)

if TYPE_CHECKING:
    from importlib.resources.abc import Traversable

# A marker parses as an identifier in JavaScript, TypeScript, Svelte, and Typst
# source, and Markdown formatters read its inner underscores as text.
_MARKER_NAME = re.compile(r"STARTER(?:_[A-Z0-9]+)+")
_LINE_SEPARATOR = re.compile(r"\r\n|\r|\n")


@dataclass(frozen=True)
class StarterMarkers:
    """Values for one starter's ``STARTER_*`` markers and the cells it names."""

    values: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    cell_targets: tuple[StarterCellTarget, ...] = ()


def _no_markers(context: StarterContext) -> StarterMarkers:
    del context
    return StarterMarkers()


@dataclass(frozen=True)
class PackagedStarter:
    """A starter whose files live in ``<package>/files``.

    ``markers`` returns the values for the starter's own ``STARTER_*``
    markers, such as ``STARTER_CELLS``. Every starter can also use
    ``STARTER_NOTEBOOK_LABEL_HTML``, ``STARTER_VIEW_TITLE_HTML``,
    ``STARTER_NOTEBOOK_LABEL_JSON``, and ``STARTER_VIEW_TITLE_JSON``.

    ``shared`` holds text files that several starters place in a new view, by
    their path in it. ``create_starter()`` writes them as they are.
    """

    info: ProviderStarter
    package: str
    markers: Callable[[StarterContext], StarterMarkers] = _no_markers
    shared: Mapping[PurePosixPath, str] = field(
        default_factory=lambda: MappingProxyType({})
    )


def script_json(value: str) -> str:
    """Return a JSON string literal that cannot close an HTML ``<script>`` element."""
    return (
        json.dumps(value, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _replacements(
    context: StarterContext,
    additions: Mapping[str, str],
) -> dict[str, str]:
    label = context.notebook_label
    replacements = {
        "STARTER_NOTEBOOK_LABEL_HTML": html.escape(label),
        "STARTER_VIEW_TITLE_HTML": html.escape(context.title),
        "STARTER_NOTEBOOK_LABEL_JSON": script_json(label),
        "STARTER_VIEW_TITLE_JSON": script_json(context.title),
    }
    for marker, value in additions.items():
        if _MARKER_NAME.fullmatch(marker) is None:
            raise ValueError(
                f"Invalid starter marker {marker!r}. Name markers like STARTER_CELLS."
            )
        if marker in replacements:
            raise ValueError(f"Duplicate starter marker {marker!r}")
        replacements[marker] = value
    return replacements


def _tree_files(
    root: Traversable,
    replacements: Mapping[str, str],
    marker_pattern: re.Pattern[str],
) -> dict[PurePosixPath, bytes]:
    files: dict[PurePosixPath, bytes] = {}

    def visit(node: Traversable, prefix: PurePosixPath) -> None:
        for child in sorted(node.iterdir(), key=lambda item: item.name):
            relative = prefix / child.name
            if child.is_dir():
                if child.name != "__pycache__":
                    visit(child, relative)
                continue
            payload = child.read_bytes()
            try:
                source = payload.decode("utf-8")
            except UnicodeDecodeError:
                files[relative] = payload
                continue
            separators = _LINE_SEPARATOR.findall(source)
            line_separator = (
                separators[0]
                if separators and all(item == separators[0] for item in separators)
                else None
            )

            def replacement(
                match: re.Match[str],
                separator: str | None = line_separator,
            ) -> str:
                value = replacements[match.group(0)]
                if separator is None:
                    return value
                normalized = _LINE_SEPARATOR.sub("\n", value)
                return normalized.replace("\n", separator)

            files[relative] = marker_pattern.sub(replacement, source).encode()

    visit(root, PurePosixPath())
    return files


def create_starter(
    starters: Sequence[PackagedStarter],
    requested: ProviderStarter,
    context: StarterContext,
) -> StarterPlan:
    """Render the requested starter's files with its marker values.

    Raises ``ValueError`` when ``requested`` is not one of ``starters`` or a
    document it lists is missing from its files.
    """
    starter = next((item for item in starters if item.info == requested), None)
    if starter is None:
        raise ValueError(f"Unknown starter {requested.key!r}")
    selected = resources.files(starter.package).joinpath("files")
    if not selected.is_dir():
        raise ValueError(f"Starter {requested.key!r} has no files in {starter.package}")
    markers = starter.markers(context)
    values = _replacements(context, markers.values)
    marker_pattern = re.compile(
        r"(?<![\w$])(?:"
        + "|".join(re.escape(marker) for marker in values)
        + r")(?![\w$])"
    )
    files = _tree_files(selected, values, marker_pattern)
    files.update({path: text.encode() for path, text in starter.shared.items()})
    missing = sorted(set(requested.documents) - files.keys())
    if missing:
        raise ValueError(
            f"Starter {requested.key!r} is missing {missing[0].as_posix()!r}"
        )
    return StarterPlan(
        files=dict(sorted(files.items(), key=lambda item: item[0].as_posix())),
        cell_targets=markers.cell_targets,
    )
