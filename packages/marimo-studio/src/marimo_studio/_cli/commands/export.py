"""Export a notebook's views as static files."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import click

from marimo_studio._cli.activity import activity, provider_downloads
from marimo_studio._cli.diagnostics import diagnostics, json_option, run_in_environment
from marimo_studio._cli.environment import provider_bootstrap_required
from marimo_studio._cli.options import (
    MarimoCommand,
    attach_option,
    marimo_option,
    names,
    sandbox_option,
)
from marimo_studio._cli.output import echo_error, echo_json, render_export
from marimo_studio._cli.sandbox import with_sandbox
from marimo_studio._cli.targets import resolve_environment_target, resolve_workspace
from marimo_studio._composition import export_views
from marimo_studio._delivery.recording import RECORD_TIMEOUT
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._upstream.port import Launch
from marimo_studio._workspace.metadata import lacks_listed_package


@click.command("export", cls=MarimoCommand)
@names(optional="VIEW")
@click.option(
    "-o",
    "--output",
    type=click.Path(path_type=Path, file_okay=False),
    required=True,
    help="Folder to save the pages to.",
)
@click.option(
    "-f",
    "--force",
    is_flag=True,
    help="Force overwrite of the output folder if it already exists.",
)
@click.option(
    "--record-timeout",
    type=click.FloatRange(min=0, min_open=True),
    default=RECORD_TIMEOUT,
    show_default=True,
    help="Seconds the notebook may take for each recorded setting.",
)
@sandbox_option
@attach_option
@marimo_option
@json_option
def export(
    notebook: Path | None,
    view: str | None,
    output: Path,
    force: bool,
    record_timeout: float,
    sandbox: bool | None,
    attach: dict[str | None, NotebookRef],
    command: tuple[str, ...],
    json_output: bool,
    args: tuple[str, ...],
) -> None:
    """Run a notebook and export its views as static files.

    Without VIEW, exports every view.

    \b
    Example:
        marimo-studio export notebook.py -o dist
    """
    path = resolve_workspace(notebook)
    environment = resolve_environment_target(notebook, path)
    if provider_bootstrap_required(environment):
        raise click.exceptions.Exit(run_in_environment(environment, sys.argv[1:]))
    launch = with_sandbox(
        Launch(command, arguments=args), sandbox, path, attach, private=True
    )
    with (
        activity(diagnostics(), phase="export", view=view) as progress,
        provider_downloads(diagnostics(), view),
    ):
        result = asyncio.run(
            export_views(
                path,
                output,
                launch,
                view=view,
                force=force,
                attach=attach,
                progress=progress,
                record_timeout=record_timeout,
            )
        )
    hint = (
        "Export again with --sandbox, which installs the packages the notebook's "
        "script header lists."
        if not attach
        and not launch.sandboxed
        and any(
            lacks_listed_package(
                result.notebook, failure.message.partition(" raised ")[2]
            )
            for failure in result.failures
        )
        else None
    )
    stream = diagnostics()
    for failure in result.failures:
        stream.emit(
            code=failure.code,
            message=failure.message,
            severity="error",
            status="fail",
            details={**(failure.place or {}), **({"hint": hint} if hint else {})},
        )
    for warning in result.warnings:
        stream.emit(
            code=warning.code,
            message=warning.message,
            severity="warning",
            status="warn",
            details=warning.place,
        )
    if json_output:
        echo_json(result.to_dict())
    else:
        render_export(result, hint)
    if not result.ok:
        if not json_output:
            echo_error(
                "Error: Export was successful, but some cells failed to execute."
            )
        raise click.exceptions.Exit(1)
