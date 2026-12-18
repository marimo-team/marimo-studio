"""Render CLI results as human text or stable JSON."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from marimo_studio._cli.diagnostics import diagnostics
from marimo_studio._cli.environment import (
    pixi_run_command,
    shell_command,
)
from marimo_studio._cli.print import echo, green, light_blue, red, yellow
from marimo_studio._delivery.export import ExportResult
from marimo_studio._delivery.site import SiteExportResult
from marimo_studio._notebook.records import CellRun, InspectionResult
from marimo_studio._upstream.port import HostStatus, Target, refusal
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


def render_served(
    api: str,
    record: Path,
    studio: str | None,
    views: Sequence[tuple[str, str]],
    *,
    notebook: str | None = None,
) -> None:
    """Write the link that opens the Studio shell, the link that opens each
    view alone, the marimo editor of a host Studio started, and where the
    Studio API answers."""
    if studio is not None:
        echo(f"{green('Open')} Studio at {studio}")
    for name, url in views:
        echo(f"  {light_blue('view')} {name} {url}")
    if notebook is not None:
        echo(f"  {light_blue('notebook')} {notebook}")
    echo(f"{green('Serving')} the Studio API at {api}")
    echo(f"  {light_blue('record')} {record}")
    echo("Press Ctrl+C to stop.", err=True)


def render_site(url: str, views: Sequence[tuple[str, str]]) -> None:
    """Write the default site page and each page's launch link."""
    echo(f"{green('Open')} {url}")
    for name, address in views:
        echo(f"  {light_blue('view')} {name} {address}")
    echo("Press Ctrl+C to stop.", err=True)


def render_site_export(result: SiteExportResult) -> None:
    """Write where the site's exported pages were published."""
    output = result.output
    echo(f"{green('Exported')} {result.site} to {output}")
    echo(f"  {light_blue('pages')} {', '.join(result.pages)}")
    echo(f"  {light_blue('files')} {result.files} ({result.size:,} bytes)")
    echo(
        "Serve the folder over HTTP to open it, for example with "
        f"`python -m http.server --bind 127.0.0.1 --directory {output}`."
    )


def render_site_targets(
    targets: Sequence[Target],
    refused: Mapping[str, HostStatus] | None = None,
    causes: Mapping[str, str] | None = None,
) -> None:
    """Write attachable notebooks without host credentials under a header,
    then each configured host that refused, with its cause."""
    if not targets and not refused:
        echo("No running notebooks found. Start a local marimo host and try again.")
    if targets:
        echo("NAME HOST_ID NOTEBOOK_ID PATH")
    for target in targets:
        location = f" {target.path}" if target.path is not None else ""
        relay = " (Studio gateway)" if target.gateway else ""
        echo(
            f"{light_blue(target.name)} {target.host_id} {target.notebook_id}"
            f"{location}{relay}"
        )
    for host_id, status in (refused or {}).items():
        cause = (causes or {}).get(host_id)
        detail = f" {cause}." if cause else ""
        echo(f"{red(status)} {refusal(host_id, status)}{detail}", err=True)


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
        echo(f"  {light_blue('sign in')} with the password in {password}")
    echo(
        f"  {light_blue('readers')} at most {max_readers}, each reclaimed after "
        f"{idle_timeout:g} s without a page open"
    )
    echo("Press Ctrl+C to stop.", err=True)


def render_export(result: ExportResult) -> None:
    """Write where an export is, what it holds, and how to open it."""
    echo(
        f"{green('Exported')} {result.view} to {result.output} "
        f"({result.files} files, {result.size:,} bytes)"
    )
    for warning in result.warnings:
        echo(f"  {yellow('warning')} {warning.code}: {warning.message}")
    echo(
        "Serve the folder over HTTP to open it, for example with "
        f"`python -m http.server --bind 127.0.0.1 --directory {result.output}`."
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
    echo(f"{result.notebook} · {result.state}")
    if result.config_path is not None:
        source = f" {result.config_source}" if result.config_source is not None else ""
        echo(f"  {light_blue('config')}{source} {result.config_path}")
    echo(f"  {light_blue('views')} {result.view_root}")
    echo(f"  {light_blue('build state')} {result.state_root}")
    if result.default_host is not None:
        echo(f"  {light_blue('host')} {result.default_host}")
    if result.hosts:
        echo(f"  {light_blue('hosts')} {', '.join(result.hosts)}")
    for view in result.views:
        suffix = " (default)" if view.default else ""
        echo(f"  {light_blue(view.name)}{suffix}\n    {view.path}")
    view = "dashboard" if result.state == "unconfigured" else result.default_view
    if result.state in {"unconfigured", "needs-view"} and view is not None:
        _echo_next_command(
            "create",
            _studio_command(
                result, ["view", "create", view, "--target", str(result.notebook)]
            ),
        )


def _studio_command(result: StudioOverview, arguments: list[str]) -> str:
    """Return the Studio command for the notebook's pixi workspace or uvx."""
    project = project_environment(result.notebook)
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
    echo(f"{green(verb)} {subject} in {catalog.notebook}")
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
        kind = "output" if cell.has_output_expression else "compute"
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
    echo(f"{state} {report.notebook}")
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
            target = f" [{issue.view}]" if issue.view else ""
            echo(f"  {issue.severity.upper()} {issue.code}{target}: {issue.advice}")
