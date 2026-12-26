"""Render CLI results as human text or stable JSON."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from marimo_studio._cli.diagnostics import diagnostics
from marimo_studio._cli.environment import (
    pixi_run_command,
    shell_command,
)
from marimo_studio._cli.print import echo, green, light_blue, red, yellow
from marimo_studio._delivery.export import ExportResult
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._notebook.records import CellRun, InspectionResult
from marimo_studio._protocol.workspace import NotebookSource, SourceItem
from marimo_studio._upstream.port import Target
from marimo_studio._views.overview import StudioOverview
from marimo_studio._views.records import (
    ViewCatalog,
    ViewDocument,
    ViewInspection,
    ViewSetupResult,
)
from marimo_studio._views.validation.records import ValidationReport
from marimo_studio._workspace.python_project import project_environment


def _location(path: object, line: int | None, column: int | None) -> str:
    """Return ``path:line:column`` with only the parts a diagnostic knows."""
    parts = [str(path)]
    if line is not None:
        parts.append(str(line))
        if column is not None:
            parts.append(str(column))
    return ":".join(parts)


def _uvx_command(
    requirements: tuple[str, ...],
    arguments: list[str],
    *,
    executable_requirement: str | None = None,
) -> str:
    command = ["uvx"]
    if executable_requirement is not None:
        command.extend(["--from", executable_requirement])
    for requirement in requirements:
        if requirement == executable_requirement:
            continue
        command.extend(["--with", requirement])
    command.extend(arguments)
    return shell_command(command)


def echo_error(message: str) -> None:
    """Write a human error to stderr."""
    echo(red(message), err=True)


def echo_json(value: Any) -> None:
    """Write a deterministic JSON result to stdout."""
    diagnostics().write_result(json.dumps(value, indent=2, sort_keys=True))


def attach_text(source: str | None, reference: NotebookRef) -> str:
    """What `--attach` takes to name `reference`."""
    return str(reference) if source is None else f"{source}={reference}"


def render_served(
    studio: str | None,
    views: Sequence[tuple[str, str]],
    *,
    editors: Mapping[str | None, str],
    attach: Mapping[str | None, NotebookRef],
    api: str | None,
    record: Path | None,
) -> None:
    """Write the link that opens the Studio shell, the link that opens each
    view alone, the marimo editor of each host Studio started, what `--attach`
    takes for each notebook, and where the Studio API answers."""
    if studio is not None:
        echo(f"{green('Open')} Studio at {studio}")
    for name, url in views:
        echo(f"  {light_blue('view')} {name} {url}")
    for source, url in editors.items():
        echo(f"  {light_blue('notebook')} {' '.join(filter(None, (source, url)))}")
    for source, reference in attach.items():
        echo(f"  {light_blue('attach')} {attach_text(source, reference)}")
    if api is not None:
        echo(f"{green('Serving')} the Studio API at {api}")
        echo(f"  {light_blue('record')} {record}")
    echo("Press Ctrl+C to stop.", err=True)


def render_running_notebooks(targets: Sequence[Target]) -> None:
    """Write running notebooks as `--attach` names them."""
    if not targets:
        echo("No running notebooks found. Start a local marimo host and try again.")
        return
    for target in targets:
        location = f" {target.path}" if target.path is not None else ""
        echo(f"{light_blue(target.name)} {target.ref}{location}")


def render_notebook_results(
    notebooks: Sequence[NotebookSource],
    reference: Callable[[NotebookSource, SourceItem], str],
) -> None:
    """Write each notebook with the results a page can show."""
    for notebook in notebooks:
        running = notebook.running
        path = notebook.path or (None if running is None else running.path)
        name = " ".join(part for part in (notebook.name, path) if part is not None)
        echo(f"{light_blue(name)} {notebook.status}")
        for item in notebook.items:
            preview = " ".join(item.preview.split())
            echo(
                "  ".join(
                    ("", reference(notebook, item), item.kind, item.status, preview)
                ).rstrip()
            )


def render_readers(
    url: str,
    views: Sequence[tuple[str, str]],
    *,
    listening: str,
    password: Path | None,
    max_readers: int,
    idle_timeout: float,
) -> None:
    """Write where readers open the views, how they sign in, and how many
    reader hosts may run."""
    echo(f"{green('Serving')} the views to readers at {url}")
    for name, address in views:
        echo(f"  {light_blue('view')} {name} {address}")
    echo(f"  {light_blue('listening')} {listening}")
    if password is None:
        echo(f"  {light_blue('sign in')} none: anyone who reaches {url} reads")
    else:
        echo(f"  {light_blue('sign in')} the password in {password}")
    echo(
        f"  {light_blue('readers')} at most {max_readers}, each reclaimed after "
        f"{idle_timeout:g} s without a page open"
    )
    echo("Press Ctrl+C to stop.", err=True)


def render_export(result: ExportResult) -> None:
    """Write where an export is, what it holds, and how to open it."""
    echo(
        f"{green('Exported')} {result.view or ', '.join(result.views)} to "
        f"{result.output} "
        f"({result.files} files, {result.size:,} bytes)"
    )
    for warning in result.warnings:
        place = "".join(f"{name} " for name in (warning.place or {}).values())
        echo(f"  {yellow('warning')} {place}{warning.code}: {warning.message}")
    echo(
        "Serve the folder over HTTP to open it, for example with "
        f"`python -m http.server --directory {result.output}`."
    )


def _echo_next_command(action: str, command: str) -> None:
    if diagnostics().emit(
        code="next-command",
        message=command,
        severity="info",
        details={"action": action},
    ):
        return
    echo(f"  {light_blue(action)} {command}", err=True)


def render_view_setup(result: ViewSetupResult) -> None:
    """Write a view setup result in human text."""
    verb = "Would create" if result.dry_run else "Created"
    echo(f"{green(verb)} view {result.name} at {result.root}")
    for path in result.created:
        echo(f"  {light_blue('create')} {path}")
    for path in result.updated:
        echo(f"  {light_blue('update')} {path}")
    for key, before, after in result.header_changes:
        echo(f"    {key}: {before!r} -> {after!r}")


def render_view_inspection(result: ViewInspection) -> None:
    """Write view authoring state in human text."""
    echo(result.view)
    echo(f"  {light_blue('provider')} {result.provider or 'unavailable'}")
    echo(f"  {light_blue('root')} {result.root}")
    echo(f"  {light_blue('source')} {result.project_revision or 'incomplete'}")
    echo(f"  build {result.freshness}")
    hold = result.publication_hold
    if hold is not None:
        echo(f"  publication {hold.status} · {hold.owner} · expires {hold.expiry}")
    echo(f"  {light_blue('documents')}")
    for document in result.documents:
        echo(
            f"    {document.access:<4} {document.language:<18} "
            f"{document.path.as_posix()}"
        )
    echo(f"  {light_blue('diagnostics')}")
    for diagnostic in result.diagnostics:
        source = (
            f" · {_location(diagnostic.path, diagnostic.line, diagnostic.column)}"
            if diagnostic.path is not None
            else ""
        )
        echo(
            f"    {diagnostic.severity} {diagnostic.code}: {diagnostic.message}{source}"
        )
        if diagnostic.hint:
            echo(f"      {light_blue('repair')} {diagnostic.hint}")
    if not result.diagnostics:
        echo(
            "    none from source inspection. The build's errors are under latest "
            "attempt."
            if result.latest_build.phase == "failed"
            else "    none"
        )
    if result.build is not None:
        echo(
            f"  {light_blue('published')} {result.build.profile} "
            f"{result.build.revision}"
        )
        echo(f"    source {result.published_project_revision}")
    echo(f"  {light_blue('latest attempt')} {result.latest_build.phase}")
    for diagnostic in result.latest_build.diagnostics:
        echo(f"    {diagnostic.severity} {diagnostic.code}: {diagnostic.message}")
        if diagnostic.hint:
            echo(f"      {light_blue('repair')} {diagnostic.hint}")


def render_status(result: StudioOverview) -> None:
    """Write Studio workspace state in human text."""
    echo(f"{result.path} · {result.state}")
    if result.config_path is not None:
        source = f" {result.config_source}" if result.config_source is not None else ""
        echo(f"  {light_blue('config')}{source} {result.config_path}")
    echo(f"  {light_blue('views')} {result.view_root}")
    echo(f"  {light_blue('build state')} {result.state_root}")
    if result.default_host is not None:
        echo(f"  {light_blue('host')} {result.default_host}")
    for name, source in result.sources.items():
        place = source.reference or "runs elsewhere"
        echo(f"  {light_blue('notebook')} {name} {place}")
    for view in result.views:
        suffix = " (default)" if view.default else ""
        echo(f"  {light_blue(view.name)}{suffix}\n    {view.path}")
    view = "dashboard" if result.state == "unconfigured" else result.default_view
    if result.state in {"unconfigured", "needs-view"} and view is not None:
        _echo_next_command(
            "create",
            _studio_command(
                result, ["view", "create", view, "--target", str(result.path)]
            ),
        )


def _studio_command(result: StudioOverview, arguments: list[str]) -> str:
    """Return the Studio command for the notebook's pixi workspace or uvx."""
    project = project_environment(result.path)
    if project is not None and project.manager == "pixi":
        # Studio refuses to run outside the pixi workspace that owns a notebook.
        return shell_command(pixi_run_command(project, ["marimo-studio", *arguments]))
    return _uvx_command(
        result.launch_requirements,
        ["marimo-studio", *arguments],
        executable_requirement=result.launch_requirements[0],
    )


def render_view_document(document: ViewDocument) -> None:
    """Write one revision-bound source document."""
    echo(f"{document.path.as_posix()} · {document.revision}")
    echo(document.content)


def render_document_write(document: ViewDocument) -> None:
    """Write a completed source mutation."""
    echo(f"{green('Updated')} {document.path.as_posix()}")
    echo(f"  {light_blue('revision')} {document.revision}")


def emit_view_catalog(
    catalog: ViewCatalog,
    view: str,
    verb: str,
    subject: str,
    *,
    json_output: bool,
) -> None:
    """Write a completed view catalog change as JSON or human text."""
    if json_output:
        echo_json({**catalog.to_dict(), "view": view})
        return
    echo(f"{green(verb)} {subject} in {catalog.path}")
    echo(f"  {light_blue('default')} {catalog.default_view}")
    echo(f"  {light_blue('views')} {', '.join(catalog.views)}")


def render_inspection(result: InspectionResult) -> None:
    """Write selected notebook cells in human text."""
    notebook = result.notebook
    echo(f"{notebook.path} · {len(notebook.cells)} cells")
    for position, cell in enumerate(result.cells):
        if position:
            echo()
        name = cell.name or f"cell {cell.index}"
        kind = "output" if cell.may_display_output else "compute"
        echo(f"{cell.index:>3}  {kind:<7} line {cell.source.start_line:<4} {name}")
        echo(f"     {cell.ref}")
        if cell.definitions:
            echo(f"     defines: {', '.join(cell.definitions)}")
        if result.runtime is not None:
            _render_cell_run(result.runtime.cells.get(cell.ref))


def _render_cell_run(run: CellRun | None) -> None:
    if run is None:
        absent = yellow("the running notebook holds no cell with this source")
        echo(f"     runtime: {absent}")
        return
    state = run.outcome or run.status or "not run"
    shown = f" · {run.output}" if run.output else ""
    echo(f"     runtime: {state}{shown}")
    for error in run.errors:
        echo(f"     {red('error')}: {error}")
    for variable in run.variables:
        preview = "" if variable.preview is None else f" = {variable.preview}"
        echo(f"     {variable.name}: {variable.type or 'unknown type'}{preview}")


def _render_check(record: object) -> None:
    if not isinstance(record, dict):
        return
    status = record.get("status")
    name = record.get("name")
    message = record.get("message")
    if status not in {"pass", "warn", "fail"}:
        return
    if not isinstance(name, str) or not isinstance(message, str):
        return
    styles = {"pass": green, "warn": yellow, "fail": red}
    notebook = record.get("notebook")
    name = name if notebook is None else f"{notebook} {name}"
    echo(f"{styles[status](f'{status.upper():<4}')} {name}: {message}")
    details = record.get("details")
    if isinstance(details, dict):
        source = details.get("source")
        if isinstance(source, dict):
            path = source.get("path")
            line = source.get("line")
            column = source.get("column")
            if isinstance(path, str) and isinstance(line, int):
                location = f"{path}:{line}"
                if isinstance(column, int):
                    location += f":{column}"
                echo(f"     {location}")
        hint = details.get("hint")
        if isinstance(hint, str):
            echo(f"     {hint}")


def render_validation(report: ValidationReport) -> None:
    """Write validation evidence in human text."""
    state = green("READY") if report.ok else red("NEEDS REPAIR")
    echo(f"{state} {report.path}")
    echo(f"  {light_blue('level')} {report.level}")
    if report.view is not None:
        echo(f"  {light_blue('view')} {report.view}")
    for stage in ("static", "runtime"):
        evidence = report.evidence.get(stage)
        checks = evidence.get("checks") if isinstance(evidence, dict) else None
        if isinstance(checks, list):
            for check in checks:
                _render_check(check)
    if report.issues:
        echo(f"\n{light_blue('Repair queue')}")
        for issue in report.issues:
            place = " ".join(item for item in (issue.notebook, issue.view) if item)
            target = f" [{place}]" if place else ""
            echo(f"  {issue.severity.upper()} {issue.code}{target}: {issue.advice}")
