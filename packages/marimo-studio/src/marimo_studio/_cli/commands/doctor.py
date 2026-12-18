"""Diagnose installed view provider registrations."""

from __future__ import annotations

import asyncio
import os
import sys
from functools import partial
from importlib.metadata import version
from pathlib import Path

import click

from marimo_studio._cli.catalog_output import render_provider
from marimo_studio._cli.dependencies import diagnose_dependencies
from marimo_studio._cli.diagnostics import json_option, run_in_environment
from marimo_studio._cli.environment import (
    SANDBOX_ENV,
    StudioRun,
    display_path,
    script_dependencies,
    script_environment_required,
    studio_run,
)
from marimo_studio._cli.help import ColoredCommand
from marimo_studio._cli.options import studio_option
from marimo_studio._cli.output import echo_json
from marimo_studio._cli.targets import (
    resolve_environment_target,
    resolve_notebook,
    resolve_tools_notebook,
)
from marimo_studio._processes.cancellation import run_provider_operation
from marimo_studio._views.provider_diagnostics import diagnose_providers
from marimo_studio._workspace.installation import InvokingDistribution, invoking_studio
from marimo_studio.errors import MarimoStudioError


@click.command("doctor", cls=ColoredCommand)
@click.argument("provider", required=False)
@click.option(
    "--dependencies",
    is_flag=True,
    help="Compare notebook, project, provider, and runtime dependencies.",
)
@click.option(
    "--target",
    type=click.Path(path_type=Path),
    help=(
        "Select a notebook, project directory, or pyproject.toml. Provider "
        "checks include the tools its pixi metadata declares. Defaults to the "
        "current Studio configuration with --dependencies."
    ),
)
@studio_option
@json_option
def doctor(
    provider: str | None, dependencies: bool, target: Path | None, json_output: bool
) -> None:
    """Check frontend integrations and starting points.

    Name a PROVIDER to check one provider. Pass --dependencies instead to
    compare a notebook's declared and installed dependencies. For a notebook
    whose PEP 723 script block lists dependencies, Studio checks the
    environment uv builds from that block, which runs the notebook's kernel.
    Otherwise it checks the Python that runs Studio.
    """
    if dependencies:
        if provider is not None:
            raise click.UsageError("PROVIDER cannot be combined with --dependencies.")
        notebook = resolve_notebook(target)
        environment = resolve_environment_target(target, notebook)
        if script_environment_required(environment):
            raise click.exceptions.Exit(run_in_environment(environment, sys.argv[1:]))
        script = (
            os.environ.get(SANDBOX_ENV) == "1"
            and script_dependencies(notebook) is not None
        )
        result = diagnose_dependencies(
            notebook, environment="script" if script else "current"
        )
        if json_output:
            echo_json(result.to_dict())
        else:
            click.echo(
                "Environment: "
                + (
                    "the notebook's PEP 723 script environment"
                    if script
                    else "the Python that runs Studio"
                )
            )
            click.echo(f"Python: {result.python}")
            click.echo(f"Project: {result.project or 'standalone notebook'}")
            for issue in result.issues:
                hint = f" {issue.hint}" if issue.hint else ""
                click.echo(f"{issue.code}: {issue.message}.{hint}")
            if result.ok:
                click.echo("Dependency declarations and runtime imports agree.")
        if not result.ok:
            raise click.exceptions.Exit(1)
        return
    notebook = resolve_tools_notebook(target) if target is not None else None
    report = asyncio.run(
        run_provider_operation(partial(diagnose_providers, provider, notebook))
    )
    run = _studio_run(target)
    if json_output:
        echo_json({**report.to_dict(), "studio": run.to_dict()})
    else:
        for record in report.providers:
            render_provider(record.to_dict())
        _render_studio(run)
    if provider is not None and not all(
        record.loaded
        and record.availability is not None
        and record.availability.available
        for record in report.providers
    ):
        raise click.exceptions.Exit(1)


def _studio_run(target: Path | None) -> StudioRun:
    """Decide which Studio runs commands for the target, or for the current
    configuration when it names one."""
    try:
        notebook = resolve_notebook(target)
        return studio_run(resolve_environment_target(target, notebook))
    except MarimoStudioError:
        if target is not None:
            raise
    invoked = invoking_studio() or InvokingDistribution(
        "marimo-studio", version("marimo-studio")
    )
    return StudioRun(invoked, None, "installed")


def _render_studio(run: StudioRun) -> None:
    click.echo("Studio")
    invoked = run.to_dict()["invoked"]
    assert isinstance(invoked, dict)
    source = f" from {invoked['source']}" if "source" in invoked else ""
    click.echo(f"  invoked   marimo-studio {invoked['version']}{source}")
    declared = run.declaration
    click.echo(
        "  declared  "
        + (
            "nothing"
            if declared is None
            else f"{display_path(declared.path)}: {declared.entry}"
        )
    )
    click.echo(f"  runs      {run.explanation()}")
