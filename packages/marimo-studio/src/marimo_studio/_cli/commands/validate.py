"""Validate the saved notebook, view projects, and projections, and check the
projections against a notebook run."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import cast

import click

from marimo_studio._cli.activity import activity
from marimo_studio._cli.diagnostics import (
    diagnostics,
    json_option,
    run_in_environment,
)
from marimo_studio._cli.environment import provider_bootstrap_required
from marimo_studio._cli.options import (
    MarimoCommand,
    attach_option,
    marimo_option,
    runtime_timeout_option,
    target_option,
)
from marimo_studio._cli.output import echo_json, render_validation
from marimo_studio._cli.targets import (
    load_studio_target,
    resolve_environment_target,
    resolve_notebook,
)
from marimo_studio._composition import create_notebook_runner
from marimo_studio._upstream.port import Launch, NotebookRef
from marimo_studio._views.validation.notebook import validate_notebook
from marimo_studio._views.validation.records import ValidationLevel


@click.command("validate", cls=MarimoCommand)
@click.argument("view_name", required=False, metavar="[VIEW]")
@target_option
@click.option(
    "--level",
    type=click.Choice(("static", "runtime")),
    default="static",
    show_default=True,
    help="Check saved source, or also the projections against a notebook run.",
)
@runtime_timeout_option
@attach_option
@marimo_option
@json_option
def validate(
    view_name: str | None,
    target: Path | None,
    level: str,
    runtime_timeout: float,
    attach: NotebookRef | None,
    command: tuple[str, ...],
    json_output: bool,
    marimo_arguments: tuple[str, ...],
) -> None:
    """Validate every configured view or one selected view.

    The runtime level checks the results of a running marimo host that serves
    the notebook as they are. When its cells have not run in a live runtime,
    Studio runs them on a private copy of its folder. When no host serves it,
    Studio runs them in place on a host of its own. When several running hosts
    serve it, --attach selects one. Studio starts marimo with the --marimo
    command, `marimo edit`, and the arguments after `--`. Notebook code runs
    with the current user's filesystem, environment, and network authority.

    When needed, Studio reruns the command through uv with requirements derived
    from the target's saved views and Python metadata. uv may resolve and install
    packages before provider code loads. Reviewed provider code then runs with
    the current user's filesystem, environment, and network authority.
    """
    if attach is not None and level != "runtime":
        raise click.UsageError("--attach needs --level runtime.")
    notebook = resolve_notebook(target)
    environment = resolve_environment_target(target, notebook)
    if provider_bootstrap_required(environment):
        raise click.exceptions.Exit(run_in_environment(environment, sys.argv[1:]))
    studio = load_studio_target(target)
    with activity(diagnostics(), phase=f"validate:{level}", view=view_name):
        report = asyncio.run(
            validate_notebook(
                studio.notebook,
                level=cast(ValidationLevel, level),
                view=view_name,
                runtime_timeout=runtime_timeout,
                run_notebook=(
                    create_notebook_runner(
                        Launch(command, marimo_arguments),
                        reference=attach,
                    )
                    if level == "runtime"
                    else None
                ),
            )
        )
    stream = diagnostics()
    for issue in report.issues:
        stream.emit(
            code=issue.code,
            message=issue.message,
            severity=issue.severity,
            status="fail" if issue.severity == "error" else "warn",
            details=issue.to_dict(),
        )
    if json_output:
        echo_json(report.to_dict())
    else:
        render_validation(report)
    if not report.ok:
        raise click.exceptions.Exit(1)
