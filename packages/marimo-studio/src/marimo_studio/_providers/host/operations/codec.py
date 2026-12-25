"""JSON records exchanged with one isolated provider operation."""

from __future__ import annotations

import base64
import hashlib
import os
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Literal, cast

from marimo_studio._filesystem.budgets import BUILD_INPUT_BUDGET, FileBudgetTracker
from marimo_studio._filesystem.errors import (
    ConcurrentChangeError,
    FileTooLargeError,
    UnsafePathError,
)
from marimo_studio._filesystem.files import FileTree
from marimo_studio._host.grant import parse_view_capabilities
from marimo_studio.view_providers import (
    BuildInput,
    BuildResult,
    CellConfigSpec,
    CellKind,
    CellRef,
    CellSpec,
    JsonValue,
    NotebookSpec,
    ProjectDiagnostic,
    ProjectInspection,
    ProjectionKind,
    ProjectionSite,
    ProviderAvailability,
    ProviderInfo,
    ProviderStarter,
    Rect,
    Render,
    RenderCell,
    RenderFile,
    RenderOutput,
    RenderRegion,
    RenderResult,
    RenderValue,
    Representation,
    SettingChoice,
    SettingValue,
    Size,
    SourceDocument,
    SourceLocation,
    SourceSpan,
    StarterCellTarget,
    StarterContext,
    StarterPlan,
    StarterSetting,
    ViewProject,
)

# The worker compares its parent with the Studio process that launched it to
# detect an orphan.
LAUNCHER_PROCESS_ENV = "MARIMO_STUDIO_PROVIDER_LAUNCHER_PID"
ACTIVITY_LOG = "activity"
"""The file beside the response where a worker appends its request's activity,
one word per line, for the launcher to relay."""


def project_payload(project: ViewProject) -> dict[str, object]:
    return {
        "name": project.name,
        "root": str(project.root),
        "manifest": str(project.manifest),
        "provider": project.provider,
        "options": dict(project.options),
    }


def provider_description_payload(
    info: ProviderInfo,
    can_render: bool,
) -> dict[str, object]:
    return {"info": info.to_dict(), "can_render": can_render}


def provider_description_from_payload(value: object) -> tuple[ProviderInfo, bool]:
    data = _record(value, {"info", "can_render"}, "provider description")
    if type(data["can_render"]) is not bool:
        raise ValueError("Provider render capability must be a boolean")
    return _provider_info(data["info"]), data["can_render"]


def _provider_info(value: object) -> ProviderInfo:
    data = _record(
        value,
        {"schema", "title", "summary", "options", "requirement"},
        "provider info",
    )
    if data["schema"] != 1:
        raise ValueError("Provider info schema is unsupported")
    return ProviderInfo(
        _text(data["title"], "provider title"),
        _text(data["summary"], "provider summary"),
        frozenset(_text(item, "provider option") for item in _items(data["options"])),
        _optional_text(data["requirement"], "provider requirement"),
    )


def availability_payload(value: ProviderAvailability) -> dict[str, object]:
    return value.to_dict()


def availability_from_payload(value: object) -> ProviderAvailability:
    data = _record(
        value,
        {"available", "version", "reason", "action"},
        "provider availability",
    )
    if type(data["available"]) is not bool:
        raise ValueError("Provider availability must contain a boolean state")
    return ProviderAvailability(
        data["available"],
        _optional_text(data["version"], "provider availability version"),
        _optional_text(data["reason"], "provider availability reason"),
        _optional_text(data["action"], "provider availability action"),
    )


def starter_payload(value: ProviderStarter) -> dict[str, object]:
    return value.to_dict()


def starter_from_payload(value: object) -> ProviderStarter:
    data = _record(
        value,
        {
            "schema",
            "key",
            "title",
            "summary",
            "documents",
            "format",
            "icon",
            "preview",
            "homepage",
            "settings",
            "capabilities",
        },
        "provider starter",
    )
    if data["schema"] != 1:
        raise ValueError("Provider starter schema is unsupported")
    preview = _optional_text(data["preview"], "provider starter preview")
    return ProviderStarter(
        _text(data["key"], "provider starter key"),
        _text(data["title"], "provider starter title"),
        _text(data["summary"], "provider starter summary"),
        tuple(
            PurePosixPath(_text(item, "provider starter document"))
            for item in _items(data["documents"])
        ),
        format=_optional_text(data["format"], "provider starter format"),
        icon=_optional_text(data["icon"], "provider starter icon"),
        preview=(
            base64.b64decode(preview, validate=True) if preview is not None else None
        ),
        homepage=_optional_text(data["homepage"], "provider starter homepage"),
        settings=tuple(_starter_setting(item) for item in _items(data["settings"])),
        capabilities=parse_view_capabilities(data["capabilities"]),
    )


def _starter_setting(value: object) -> StarterSetting:
    data = _record(
        value,
        {"key", "label", "help", "kind", "default", "choices"},
        "starter setting",
    )
    default = data["default"]
    if not isinstance(default, (str, bool)):
        raise ValueError("Starter setting default must be text or a boolean")
    choices = tuple(
        SettingChoice(
            _text(choice["value"], "setting choice value"),
            _text(choice["label"], "setting choice label"),
        )
        for choice in (
            _record(item, {"value", "label"}, "setting choice")
            for item in _items(data["choices"])
        )
    )
    return StarterSetting(
        _text(data["key"], "starter setting key"),
        _text(data["label"], "starter setting label"),
        _text(data["help"], "starter setting help"),
        default,
        choices,
    )


def starters_payload(values: tuple[ProviderStarter, ...]) -> list[dict[str, object]]:
    return [starter_payload(value) for value in values]


def starters_from_payload(value: object) -> tuple[ProviderStarter, ...]:
    return tuple(starter_from_payload(item) for item in _items(value))


def starter_context_payload(value: StarterContext) -> dict[str, object]:
    return {
        "view_name": value.view_name,
        "notebook_name": value.notebook_name,
        "title": value.title,
        "settings": dict(value.settings),
        "notebook": value.notebook.to_dict(),
        "cell_targets": [
            value.cell_targets[cell.ref].to_dict()
            for cell in value.notebook.cells
            if cell.ref in value.cell_targets
        ],
    }


def starter_context_from_payload(value: object) -> StarterContext:
    data = _record(
        value,
        {"view_name", "notebook_name", "title", "settings", "notebook", "cell_targets"},
        "starter context",
    )
    notebook = _notebook(data["notebook"])
    cell_targets = tuple(
        _starter_cell_target(item) for item in _items(data["cell_targets"])
    )
    settings = data["settings"]
    if not isinstance(settings, dict) or not all(
        isinstance(item, (str, bool)) for item in settings.values()
    ):
        raise ValueError("Starter settings must map names to text or booleans")
    return StarterContext(
        _text(data["view_name"], "starter view name"),
        _text(data["notebook_name"], "starter notebook name"),
        notebook,
        {target.cell: target for target in cell_targets},
        title=_text(data["title"], "starter view title"),
        settings=MappingProxyType(cast(dict[str, SettingValue], settings)),
    )


def starter_plan_payload(
    plan: StarterPlan,
    transfer_root: Path,
) -> dict[str, object]:
    return {
        **_files_payload(plan.files, transfer_root),
        "cell_targets": [target.to_dict() for target in plan.cell_targets],
    }


def _files_payload(
    files: Mapping[PurePosixPath, bytes],
    transfer_root: Path,
) -> dict[str, object]:
    transfer_root.mkdir(mode=0o700)
    records: list[dict[str, object]] = []
    for index, (path, payload) in enumerate(
        sorted(files.items(), key=lambda item: item[0].as_posix())
    ):
        blob = f"{index:08x}.bin"
        target = transfer_root / blob
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(target, flags, 0o600)
        try:
            view = memoryview(payload)
            while view:
                written = os.write(descriptor, view)
                if written <= 0:
                    raise OSError("Provider starter transfer stopped before completion")
                view = view[written:]
        finally:
            os.close(descriptor)
        records.append(
            {
                "path": path.as_posix(),
                "blob": blob,
                "size": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
        )
    return {"files": records}


def starter_plan_from_payload(
    value: object,
    transfer_root: Path,
) -> StarterPlan:
    data = _record(value, {"files", "cell_targets"}, "provider starter plan")
    return StarterPlan(
        files=_files_from_payload({"files": data["files"]}, transfer_root),
        cell_targets=tuple(
            _starter_cell_target(item) for item in _items(data["cell_targets"])
        ),
    )


def _files_from_payload(
    value: object,
    transfer_root: Path,
) -> Mapping[PurePosixPath, bytes]:
    data = _record(value, {"files"}, "provider starter files")
    items = _items(data["files"])
    tracker = FileBudgetTracker(BUILD_INPUT_BUDGET, "Provider starter")
    tracker.require_count(len(items))
    files: dict[PurePosixPath, bytes] = {}
    for index, item in enumerate(items):
        record = _record(
            item,
            {"path", "blob", "size", "sha256"},
            "provider starter file",
        )
        path = PurePosixPath(_text(record["path"], "provider starter file path"))
        blob = _text(record["blob"], "provider starter blob")
        if blob != f"{index:08x}.bin":
            raise ValueError("Provider starter blob identity is invalid")
        size = record["size"]
        if type(size) is not int or size < 0:
            raise ValueError("Provider starter blob size is invalid")
        expected_digest = _text(record["sha256"], "provider starter digest")
        if len(expected_digest) != 64:
            raise ValueError("Provider starter digest is invalid")
        tracker.add(path.as_posix(), size)
        payload = _read_blob(transfer_root / blob, size)
        if hashlib.sha256(payload).hexdigest() != expected_digest:
            raise ValueError("Provider starter blob digest does not match")
        if path in files:
            raise ValueError("Provider starter file paths must be unique")
        files[path] = payload
    return files


def _notebook(value: object) -> NotebookSpec:
    data = _record(
        value,
        {"schema", "notebook", "revision", "app_config", "cells"},
        "starter notebook",
    )
    if data["schema"] != 1:
        raise ValueError("Starter notebook schema is unsupported")
    app_config = data["app_config"]
    if not isinstance(app_config, dict):
        raise ValueError("Starter notebook app config must be an object")
    return NotebookSpec(
        path=Path(_text(data["notebook"], "starter notebook path")),
        revision=_text(data["revision"], "starter notebook revision"),
        cells=tuple(_cell_spec(item) for item in _items(data["cells"])),
        app_config=cast(dict[str, object], app_config),
    )


def _cell_spec(value: object) -> CellSpec:
    data = _record(
        value,
        {
            "ref",
            "index",
            "kind",
            "name",
            "source",
            "code_sha256",
            "preview",
            "definitions",
            "references",
            "upstream",
            "downstream",
            "config",
            "has_output_expression",
            "may_display_output",
            "markdown",
            "code",
        },
        "starter notebook cell",
    )
    index = data["index"]
    has_output_expression = data["has_output_expression"]
    may_display_output = data["may_display_output"]
    if (
        type(index) is not int
        or type(has_output_expression) is not bool
        or type(may_display_output) is not bool
    ):
        raise ValueError("Starter notebook cell scalars are invalid")
    return CellSpec(
        ref=CellRef.parse(_text(data["ref"], "starter notebook cell ref")),
        index=index,
        kind=cast(CellKind, _text(data["kind"], "starter notebook cell kind")),
        name=_optional_text(data["name"], "starter notebook cell name"),
        source=_source_span(data["source"]),
        code_sha256=_text(data["code_sha256"], "starter notebook cell digest"),
        preview=_text(data["preview"], "starter notebook cell preview", empty=True),
        definitions=tuple(
            _text(item, "starter notebook cell definition")
            for item in _items(data["definitions"])
        ),
        references=tuple(
            _text(item, "starter notebook cell reference")
            for item in _items(data["references"])
        ),
        upstream=tuple(
            CellRef.parse(_text(item, "starter notebook upstream cell"))
            for item in _items(data["upstream"])
        ),
        downstream=tuple(
            CellRef.parse(_text(item, "starter notebook downstream cell"))
            for item in _items(data["downstream"])
        ),
        config=_cell_config(data["config"]),
        has_output_expression=has_output_expression,
        may_display_output=may_display_output,
        markdown=_optional_text(
            data["markdown"],
            "starter notebook cell markdown",
            empty=True,
        ),
        code=_text(data["code"], "starter notebook cell code", empty=True),
    )


def _source_span(value: object) -> SourceSpan:
    data = _record(
        value,
        {"start_line", "end_line", "start_column", "end_column"},
        "starter notebook source span",
    )
    coordinates = tuple(data[field] for field in data)
    if any(type(coordinate) is not int for coordinate in coordinates):
        raise ValueError("Starter notebook source span coordinates must be integers")
    return SourceSpan(
        start_line=cast(int, data["start_line"]),
        end_line=cast(int, data["end_line"]),
        start_column=cast(int, data["start_column"]),
        end_column=cast(int, data["end_column"]),
    )


def _cell_config(value: object) -> CellConfigSpec:
    data = _record(
        value,
        {"column", "disabled", "hide_code"},
        "starter notebook cell config",
    )
    column = data["column"]
    if column is not None and type(column) is not int:
        raise ValueError("Starter notebook cell column must be an integer or null")
    if type(data["disabled"]) is not bool or type(data["hide_code"]) is not bool:
        raise ValueError("Starter notebook cell config flags must be booleans")
    return CellConfigSpec(
        column=column,
        disabled=data["disabled"],
        hide_code=data["hide_code"],
    )


def _starter_cell_target(value: object) -> StarterCellTarget:
    data = _record(value, {"cell", "target"}, "starter cell target")
    return StarterCellTarget(
        cell=CellRef.parse(_text(data["cell"], "starter target cell")),
        target=_text(data["target"], "starter cell target"),
    )


def inspection_payload(inspection: ProjectInspection) -> dict[str, object]:
    return inspection.to_dict()


def build_result_payload(result: BuildResult) -> dict[str, object]:
    return {
        "document": result.document.as_posix() if result.document is not None else None,
        "diagnostics": [item.to_dict() for item in result.diagnostics],
        "output_sizes": {
            source.as_posix(): {
                target: {"width": size.width, "height": size.height}
                for target, size in sizes.items()
            }
            for source, sizes in result.output_sizes.items()
        },
    }


def render_result_payload(result: RenderResult) -> dict[str, object]:
    return {
        "files": [
            {"path": item.path.as_posix(), "media_type": item.media_type}
            for item in result.files
        ],
        "main": result.main.as_posix() if result.main is not None else None,
        "preview": result.preview.as_posix() if result.preview is not None else None,
        "diagnostics": [item.to_dict() for item in result.diagnostics],
        "regions": [item.to_dict() for item in result.regions],
    }


def project_from_payload(value: object) -> ViewProject:
    data = _record(
        value,
        {"name", "root", "manifest", "provider", "options"},
        "provider project",
    )
    options = data["options"]
    if not isinstance(options, dict) or not all(
        isinstance(key, str) for key in options
    ):
        raise ValueError("Provider project options must be a JSON object")
    return ViewProject(
        _text(data["name"], "provider project name"),
        Path(_text(data["root"], "provider project root")),
        Path(_text(data["manifest"], "provider project manifest")),
        _text(data["provider"], "provider project provider"),
        cast(Mapping[str, JsonValue], options),
    )


def inspection_from_payload(value: object) -> ProjectInspection:
    data = _record(
        value,
        {"schema", "documents", "inputs", "sites", "diagnostics", "renders"},
        "provider inspection",
    )
    if data["schema"] != 5:
        raise ValueError("Provider inspection schema is unsupported")
    return ProjectInspection(
        tuple(_source_document(item) for item in _items(data["documents"])),
        tuple(_build_input(item) for item in _items(data["inputs"])),
        tuple(_site(item) for item in _items(data["sites"])),
        tuple(_diagnostic(item) for item in _items(data["diagnostics"])),
        tuple(_render(item) for item in _items(data["renders"])),
    )


def build_result_from_payload(value: object) -> BuildResult:
    data = _record(
        value, {"document", "diagnostics", "output_sizes"}, "provider build result"
    )
    raw_document = data["document"]
    document = (
        None
        if raw_document is None
        else PurePosixPath(_text(raw_document, "provider build document"))
    )
    measured = data["output_sizes"]
    if not isinstance(measured, dict):
        raise ValueError("Provider output sizes must be a JSON object")
    return BuildResult(
        document,
        tuple(_diagnostic(item) for item in _items(data["diagnostics"])),
        {
            PurePosixPath(_text(source, "provider render source")): _sizes(sizes)
            for source, sizes in measured.items()
        },
    )


def _sizes(value: object) -> dict[str, Size]:
    if not isinstance(value, dict):
        raise ValueError("Provider output sizes must be a JSON object")
    return {
        _text(target, "provider output size target"): _size(item)
        for target, item in value.items()
    }


def render_result_from_payload(value: object) -> RenderResult:
    data = _record(
        value,
        {"files", "main", "preview", "diagnostics", "regions"},
        "provider render result",
    )

    def path(item: object, label: str) -> PurePosixPath | None:
        return None if item is None else PurePosixPath(_text(item, label))

    files = []
    for item in _items(data["files"]):
        record = _record(item, {"path", "media_type"}, "provider rendered file")
        files.append(
            RenderFile(
                PurePosixPath(_text(record["path"], "provider rendered file path")),
                _text(record["media_type"], "provider rendered file media type"),
            )
        )
    return RenderResult(
        tuple(files),
        path(data["main"], "provider rendered main file"),
        path(data["preview"], "provider rendered preview file"),
        tuple(_diagnostic(item) for item in _items(data["diagnostics"])),
        tuple(_region(item) for item in _items(data["regions"])),
    )


def _region(value: object) -> RenderRegion:
    data = _record(
        value,
        {"file", "rect", "reads", "page", "start", "end", "source", "label"},
        "provider render region",
    )
    rect = _record(data["rect"], {"x", "y", "width", "height"}, "provider region rect")
    page = data["page"]
    if page is not None and type(page) is not int:
        raise ValueError("Provider region page must be an integer")
    source = data["source"]
    return RenderRegion(
        PurePosixPath(_text(data["file"], "provider region file")),
        Rect(
            *(
                _number(rect[field], "provider region rect")
                for field in ("x", "y", "width", "height")
            )
        ),
        reads=tuple(
            _text(item, "provider region read") for item in _items(data["reads"])
        ),
        page=page,
        start=None if data["start"] is None else _number(data["start"], "region start"),
        end=None if data["end"] is None else _number(data["end"], "region end"),
        source=None if source is None else _source_location(source),
        label=_optional_text(data["label"], "provider region label"),
    )


def _number(value: object, label: str) -> float:
    if type(value) not in (int, float):
        raise ValueError(f"{label.capitalize()} must be a number")
    return float(cast("int | float", value))


def _size(value: object) -> Size:
    data = _record(value, {"width", "height"}, "provider output size")
    try:
        return Size(
            cast("float | None", data["width"]), cast("float | None", data["height"])
        )
    except (TypeError, ValueError) as error:
        raise ValueError(f"Provider output size is invalid: {error}") from error


def _source_document(value: object) -> SourceDocument:
    data = _record(value, {"path", "language", "access", "label"}, "source document")
    access = _text(data["access"], "source document access")
    label = data["label"]
    if label is not None:
        label = _text(label, "source document label")
    return SourceDocument(
        PurePosixPath(_text(data["path"], "source document path")),
        _text(data["language"], "source document language"),
        cast(Literal["edit", "read"], access),
        label,
    )


def _build_input(value: object) -> BuildInput:
    data = _record(value, {"path", "kind"}, "project input")
    return BuildInput(
        PurePosixPath(_text(data["path"], "project input path")),
        cast(Literal["file", "directory"], _text(data["kind"], "project input kind")),
    )


def _source_location(value: object) -> SourceLocation:
    data = _record(value, {"path", "line", "column"}, "source location")
    line = data["line"]
    column = data["column"]
    if type(line) is not int or type(column) is not int:
        raise ValueError("Source location coordinates must be integers")
    return SourceLocation(
        PurePosixPath(_text(data["path"], "source location path")),
        line,
        column,
    )


def _accept(value: object, label: str) -> tuple[str, ...]:
    return tuple(_text(item, label) for item in _items(value))


def _site(value: object) -> ProjectionSite:
    data = _record(
        value,
        {"kind", "targets", "source", "offset", "accept", "notebook"},
        "projection site",
    )
    raw_targets = data["targets"]
    targets: tuple[str, ...] | Literal["*"] = (
        "*"
        if raw_targets == "*"
        else tuple(
            _text(item, "projection site target") for item in _items(raw_targets)
        )
    )
    offset = data["offset"]
    if type(offset) is not int:
        raise ValueError("Projection site offset must be an integer")
    return ProjectionSite(
        cast(ProjectionKind, _text(data["kind"], "projection site kind")),
        targets,
        _source_location(data["source"]),
        offset,
        _accept(data["accept"], "projection site media type"),
        _optional_text(data["notebook"], "projection site notebook"),
    )


def _render_value(value: object) -> RenderValue:
    data = _record(value, {"target", "source", "notebook"}, "render value")
    return RenderValue(
        _text(data["target"], "render value target"),
        _source_location(data["source"]),
        _optional_text(data["notebook"], "render value notebook"),
    )


def _render_output(value: object) -> RenderOutput:
    data = _record(value, {"target", "source", "accept", "notebook"}, "render output")
    return RenderOutput(
        _text(data["target"], "render output target"),
        _source_location(data["source"]),
        _accept(data["accept"], "render output media type"),
        _optional_text(data["notebook"], "render output notebook"),
    )


def _render_cell(value: object) -> RenderCell:
    data = _record(value, {"target", "source", "accept", "notebook"}, "render cell")
    return RenderCell(
        _text(data["target"], "render cell target"),
        _source_location(data["source"]),
        _accept(data["accept"], "render cell media type"),
        _optional_text(data["notebook"], "render cell notebook"),
    )


def _render(value: object) -> Render:
    data = _record(value, {"source", "values", "outputs", "cells"}, "render")
    return Render(
        PurePosixPath(_text(data["source"], "render source")),
        tuple(_render_value(item) for item in _items(data["values"])),
        tuple(_render_output(item) for item in _items(data["outputs"])),
        tuple(_render_cell(item) for item in _items(data["cells"])),
    )


def media_payload(media: Mapping[str, Representation]) -> dict[str, object]:
    """Encode render outputs or cells for a provider process."""
    return {
        target: {
            "media_type": item.media_type,
            "data": base64.b64encode(item.data).decode("ascii"),
            "width": item.width,
            "height": item.height,
        }
        for target, item in media.items()
    }


def media_from_payload(value: object, label: str) -> dict[str, Representation]:
    """Decode render outputs or cells written by ``media_payload``."""
    if not isinstance(value, dict):
        raise ValueError(f"{label.capitalize()} must map targets to media")
    media: dict[str, Representation] = {}
    for target, item in value.items():
        data = _record(item, {"media_type", "data", "width", "height"}, label)
        media[_text(target, f"{label} target")] = Representation(
            _text(data["media_type"], f"{label} media type"),
            base64.b64decode(_text(data["data"], f"{label} data"), validate=True),
            cast("int | None", data["width"]),
            cast("int | None", data["height"]),
        )
    return media


def _diagnostic(value: object) -> ProjectDiagnostic:
    data = _record(
        value,
        {"code", "severity", "message", "hint", "source"},
        "provider diagnostic",
    )
    return ProjectDiagnostic(
        _text(data["code"], "provider diagnostic code"),
        cast(
            Literal["warning", "error"],
            _text(data["severity"], "provider diagnostic severity"),
        ),
        _text(data["message"], "provider diagnostic message", empty=True),
        _text(data["hint"], "provider diagnostic hint", empty=True),
        None if data["source"] is None else _source_location(data["source"]),
    )


def _record(value: object, fields: set[str], label: str) -> dict[str, object]:
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError(f"{label.capitalize()} has invalid fields")
    return cast(dict[str, object], value)


def _items(value: object) -> list[object]:
    if not isinstance(value, list):
        raise ValueError("Provider operation collection must be an array")
    return cast(list[object], value)


def _optional_text(value: object, label: str, *, empty: bool = False) -> str | None:
    return None if value is None else _text(value, label, empty=empty)


def _text(value: object, label: str, *, empty: bool = False) -> str:
    if not isinstance(value, str) or (not empty and not value):
        raise ValueError(f"{label.capitalize()} must be a string")
    return value


def _read_blob(path: Path, expected_size: int) -> bytes:
    try:
        content = FileTree(path.parent).read(path, max_bytes=expected_size).content
    except ConcurrentChangeError as error:
        raise ValueError("Provider starter blob changed while read") from error
    except (UnsafePathError, FileTooLargeError) as error:
        raise ValueError("Provider starter blob size does not match") from error
    if len(content) != expected_size:
        raise ValueError("Provider starter blob size does not match")
    return content
