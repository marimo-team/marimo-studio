"""Render CLI results as human text or stable JSON."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path, PurePath
from typing import Any

from marimo_studio._cli.diagnostics import diagnostics
from marimo_studio._cli.print import echo, green, light_blue, red, yellow
from marimo_studio._delivery.export import ExportResult
from marimo_studio._protocol.workspace import NotebookSource, SourceItem
from marimo_studio._views.overview import StudioOverview
from marimo_studio._views.provider_diagnostics import ProviderReport
from marimo_studio._views.records import (
    Starter,
    StudioDiagnostic,
    ViewCatalog,
    ViewDocument,
    ViewInspection,
    ViewSetupResult,
)
from marimo_studio._views.validation.records import CheckReport
from marimo_studio._workspace.locations import studio_command
from marimo_studio.view_providers import (
    ProviderAvailability,
    StarterSetting,
)

_INDENT = " " * 8


def echo_error(message: str) -> None:
    """Write a human error to stderr."""
    echo(red(message), err=True)


def warn(code: str, message: str, source: str | None) -> None:
    """Warn on stderr about the notebook of `source`, or the default one."""
    if source is not None:
        message = f"{source}: {message}"
    if not diagnostics().emit(
        code=code,
        message=message,
        severity="warning",
        details=None if source is None else {"source": source},
    ):
        echo(message, err=True)


def echo_json(value: Any) -> None:
    """Write a deterministic JSON result to stdout."""
    diagnostics().write_result(json.dumps(value, indent=2, sort_keys=True))


def shown(path: Path) -> str:
    """`path` from here when it is below, as a person would type it."""
    try:
        return str(path.relative_to(Path.cwd()))
    except ValueError:
        return str(path)


def _place(path: object, line: object, column: object) -> str:
    """`path:line:column` with the parts a diagnostic knows."""
    known = [str(path), *(str(part) for part in (line, column) if part is not None)]
    return ":".join(known)


def _problem(
    severity: str, code: str, message: str, place: str | None, hint: str | None
) -> None:
    """Write one problem as `marimo check` does."""
    paint = red if severity == "error" else yellow
    echo(f"{paint(severity)}[{code}]: {message}")
    if place is not None:
        echo(f" --> {place}")
    if hint:
        echo(f"{light_blue('hint')}: {hint}")
    echo()


def _arrow() -> str:
    try:
        "\u279c".encode(sys.stdout.encoding or "ascii")
    except (LookupError, UnicodeEncodeError):
        return "->"
    return "\u279c"


def render_url(title: str, url: str, *, password: str | None = None) -> None:
    """Write where a server answers, laid out as marimo writes it."""
    echo()
    echo(f"{_INDENT}{green(title)}")
    echo()
    echo(f"{_INDENT}{_arrow()}  {green('URL')}: {url}")
    if password is not None:
        echo(f"{_INDENT}{_arrow()}  {green('Password')}: {password}")
    echo()


def render_results(
    notebooks: Sequence[NotebookSource],
    reference: Callable[[NotebookSource, SourceItem], str],
) -> None:
    """Write what a page can show, one name a line."""
    rows = [
        (reference(notebook, item), item.kind, item.status, item.preview)
        for notebook in notebooks
        for item in notebook.items
    ]
    widths = [max((len(row[part]) for row in rows), default=0) for part in range(3)]
    for name, kind, status, preview in rows:
        echo(
            f"{light_blue(name)}{' ' * (widths[0] - len(name))}  "
            f"{kind:<{widths[1]}}  {status:<{widths[2]}}  "
            f"{' '.join(preview.split())}".rstrip()
        )
    for notebook in notebooks:
        if notebook.items:
            continue
        label = notebook.name if notebook.path is None else shown(Path(notebook.path))
        if notebook.status == "connected":
            echo(f"{label} has no named cells and no results yet.", err=True)
        elif notebook.path is None:
            echo(f"{label} is not running.", err=True)
        else:
            echo(f"{label} is not running. Run `marimo edit {label}`.", err=True)


def render_export(result: ExportResult, hint: str | None) -> None:
    """Write where an export is and how to open it. `hint` says what to do
    about its cells that failed."""
    for severity, found, advice in (
        *(("error", item, hint) for item in result.failures),
        *(("warning", item, None) for item in result.warnings),
    ):
        place = "".join(f"{name}: " for name in (found.place or {}).values())
        _problem(severity, found.code, f"{place}{found.message}", None, advice)
    folder = shown(result.output)
    echo(f"Exported {result.view or ', '.join(result.views)} to {folder}.")
    echo(f"Try it with `python -m http.server --directory {folder}`.")


def render_view_setup(result: ViewSetupResult) -> None:
    """Write what creating a view changed."""
    verb = "Would create" if result.dry_run else "Created"
    echo(f"{verb} {result.name} in {shown(result.root)}.")
    for key, before, after in result.header_changes:
        echo(f"  {shown(result.path)}: {key} {_changed(before, after)}")


def _changed(before: object, after: object) -> str:
    if isinstance(after, list):
        old = before if isinstance(before, list) else []
        added = [str(item) for item in after if item not in old]
        removed = [str(item) for item in old if item not in after]
        return ", ".join(
            (*(f"+ {item}" for item in added), *(f"- {i}" for i in removed))
        )
    return f"= {after}" if before is None else f"{before} -> {after}"


def _found(root: Path, path: str | PurePath) -> str:
    """A problem names a file from the view's folder or from one above it."""
    for folder in (root, *root.parents):
        if (folder / path).is_file():
            return shown(folder / path)
    return str(path)


def render_view_inspection(result: ViewInspection) -> None:
    """Write a view's files, problems, and last build."""
    echo(f"{light_blue(result.view)}  {result.provider or 'unavailable'}")
    for document in result.documents:
        path = shown(result.root / document.path)
        echo(f"  {path}{'' if document.access == 'edit' else '  read-only'}")
    hold = result.publication_hold
    if hold is not None:
        echo(f"  {yellow('held')} by {hold.owner} until {hold.expiry}")
    echo(f"  build {result.freshness}")
    problems = [
        *result.diagnostics,
        *(
            item
            for item in result.latest_build.diagnostics
            if item.message not in {found.message for found in result.diagnostics}
        ),
    ]
    if problems:
        echo()
    for item in problems:
        source = item if isinstance(item, StudioDiagnostic) else item.source
        place = (
            None
            if source is None or source.path is None
            else _place(_found(result.root, source.path), source.line, source.column)
        )
        _problem(item.severity, item.code, item.message, place, item.hint)


def render_views(result: StudioOverview) -> None:
    """Write a notebook's views, the one readers see first marked."""
    width = max((len(view.name) for view in result.views), default=0)
    for view in result.views:
        default = "  default" if view.default else ""
        echo(
            f"{light_blue(view.name)}{' ' * (width - len(view.name))}  "
            f"{view.provider}{default}"
        )
    if not result.views:
        name = result.default_view or "dashboard"
        echo(
            f"{shown(result.path)} has no views. Add one with "
            f"`{studio_command('view', 'create', result.path, name)}`."
        )


def render_starters(starters: Sequence[Starter], providers: ProviderReport) -> None:
    """Write each starter, then each provider that could not load."""
    for starter in starters:
        echo(light_blue(starter.id))
        echo(f"  {starter.summary}")
        for setting in starter.settings:
            echo(f"  --setting {_setting_usage(setting)}  {setting.help}")
        _recovery(starter.availability)
    for record in providers.providers:
        if record.loaded:
            continue
        echo(f"{light_blue(record.provider_key or record.registration)}")
        echo(f"  {yellow('unavailable')}: {record.error}")


def _setting_usage(setting: StarterSetting) -> str:
    if setting.kind == "boolean":
        return f"{setting.key}=true|false"
    return f"{setting.key}={'|'.join(item.value for item in setting.choices) or 'TEXT'}"


def _recovery(availability: ProviderAvailability) -> None:
    if availability.available:
        return
    reason = " ".join(
        part for part in (availability.reason, availability.action) if part
    )
    echo(f"  {yellow('unavailable')}: {reason}")


def render_view_document(document: ViewDocument) -> None:
    """Write one of a view's files."""
    echo(document.content)


def render_document_write(document: ViewDocument) -> None:
    """Write a completed change to a view's file."""
    echo(f"Updated {document.path.as_posix()}.")


def emit_view_catalog(
    catalog: ViewCatalog, view: str, message: str, *, json_output: bool
) -> None:
    """Write a completed change to a notebook's views."""
    if json_output:
        echo_json({**catalog.to_dict(), "view": view})
        return
    echo(message)


def render_check(report: CheckReport) -> None:
    """Write what a check found, as `marimo check` does."""
    for issue in report.issues:
        source: Mapping[str, object] = issue.source or {}
        path = source.get("path")
        place = (
            None
            if path is None
            else _place(
                shown(Path(str(path))), source.get("line"), source.get("column")
            )
        )
        _problem(issue.severity, issue.code, issue.message, place, issue.advice)
    count = len(report.issues)
    found = f"{count} issue{'' if count == 1 else 's'}" if count else "no issues"
    echo(f"Found {found}.")
