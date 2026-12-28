"""Build named Studio views and export them as static files."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import cast

import click

from marimo_studio._cli.activity import activity
from marimo_studio._cli.diagnostics import diagnostics, json_option, run_in_environment
from marimo_studio._cli.environment import provider_bootstrap_required
from marimo_studio._cli.help import ColoredCommand
from marimo_studio._cli.options import (
    MarimoCommand,
    attach_option,
    marimo_option,
    target_option,
    view_name_argument,
)
from marimo_studio._cli.output import echo_json, render_export
from marimo_studio._cli.print import yellow
from marimo_studio._cli.targets import resolve_environment_target, resolve_workspace
from marimo_studio._composition import export_views
from marimo_studio._delivery.recording import RECORD_TIMEOUT
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._upstream.port import Launch
from marimo_studio._views.build import build_view
from marimo_studio.view_providers import BuildProfile


def _bootstrap_provider_environment(target: Path | None, path: Path) -> None:
    environment = resolve_environment_target(target, path)
    if provider_bootstrap_required(environment):
        raise click.exceptions.Exit(run_in_environment(environment, sys.argv[1:]))


@click.command("build", cls=ColoredCommand)
@view_name_argument
@target_option
@click.option(
    "--profile",
    type=click.Choice(("development", "production")),
    default="development",
    show_default=True,
)
@json_option
def build(
    view_name: str,
    target: Path | None,
    profile: str,
    json_output: bool,
) -> None:
    """Build one view's browser page for development or production.

    When needed, Studio reruns the command through uv with requirements derived
    from the target's saved views and Python metadata. uv may resolve and install
    packages before provider code loads. Reviewed provider code then runs with
    the current user's filesystem, environment, and network authority.
    """
    path = resolve_workspace(target)
    _bootstrap_provider_environment(target, path)
    result = asyncio.run(
        build_view(
            path,
            view_name,
            profile=cast(BuildProfile, profile),
        )
    )
    if json_output:
        echo_json(result.to_dict())
        return
    click.echo(f"Built {result.view} for {result.profile} use ({result.revision})")
    for issue in result.issues:
        if issue.severity == "warning":
            click.echo(f"  {yellow('warning')} {issue.code}: {issue.message}")


@click.command("export", cls=MarimoCommand)
@click.argument("view_name", required=False, metavar="[VIEW]")
@target_option
@click.option(
    "-o",
    "--output",
    type=click.Path(path_type=Path, file_okay=False),
    required=True,
    help="Write the exported view to this directory.",
)
@click.option("--force", is_flag=True, help="Replace a directory that is not empty.")
@click.option(
    "--record-timeout",
    type=click.FloatRange(min=0, min_open=True),
    default=RECORD_TIMEOUT,
    show_default=True,
    metavar="SECONDS",
    help="Fail when recording one state takes longer.",
)
@attach_option
@marimo_option
@json_option
def export(
    view_name: str | None,
    target: Path | None,
    output: Path,
    force: bool,
    record_timeout: float,
    attach: dict[str | None, NotebookRef],
    command: tuple[str, ...],
    marimo_arguments: tuple[str, ...],
    json_output: bool,
) -> None:
    """Export VIEW, or every view, as a folder of static files.

    Studio builds the view for production, starts marimo for the export
    alone, even when another host serves the notebook, on a private copy of
    the notebook's folder that shares the notebook's cell cache, runs its
    cells, and records what the view's page reads with marimo-export's
    recorder: the notebook's cells, the outputs of the cells the page shows,
    the values its hosts declare, and its controls' values. It records them
    again for each state the recording plan in the view's states.yaml, or
    states.NAME.yaml for a notebook the configuration names, declares, setting
    the controls it names. The folder is a marimo-export
    recording with the view's page beside it, and shows those results from
    any static file server, below any path, with no Python running. A
    control the plan names switches the page to the state recorded for its
    new value, and other controls cannot change. Open the folder over HTTPS
    or from localhost: the page checks each recorded file's SHA-256 with Web
    Crypto, which browsers offer only there.

    With --attach, Studio records the state a running notebook has and runs
    none of its cells. A plan that sets controls is refused, and so is a page
    that shows outdated results or a file the running marimo does not serve
    to Studio.

    The folder replaces OUTPUT only once it is complete. OUTPUT must be
    empty unless --force is given.
    """
    path = resolve_workspace(target)
    _bootstrap_provider_environment(target, path)
    launch = Launch(command, marimo_arguments)
    with activity(diagnostics(), phase="export", view=view_name) as progress:
        result = asyncio.run(
            export_views(
                path,
                output,
                launch,
                view=view_name,
                force=force,
                attach=attach,
                progress=progress,
                record_timeout=record_timeout,
            )
        )
    stream = diagnostics()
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
        return
    render_export(result)
