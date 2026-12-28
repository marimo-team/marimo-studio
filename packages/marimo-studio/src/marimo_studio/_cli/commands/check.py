"""Check a notebook's views, and what they read from a notebook run."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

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
    ignored,
    marimo_option,
    names,
    runtime_timeout_option,
    sandbox_option,
)
from marimo_studio._cli.output import echo_json, render_check, warn
from marimo_studio._cli.sandbox import with_sandbox
from marimo_studio._cli.targets import (
    resolve_environment_target,
    resolve_workspace,
)
from marimo_studio._composition import create_notebook_runner
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._upstream.port import Launch
from marimo_studio._views.validation.workspace import validate_workspace


@click.command("check", cls=MarimoCommand)
@names(optional="VIEW")
@click.option(
    "--runtime",
    is_flag=True,
    help="Also check the results the views read, from the notebook as it runs.",
)
@runtime_timeout_option
@click.option(
    "--strict", is_flag=True, help="Whether warnings return a non-zero exit code."
)
@sandbox_option
@attach_option
@marimo_option
@json_option
def check(
    notebook: Path | None,
    view: str | None,
    runtime: bool,
    runtime_timeout: float,
    strict: bool,
    sandbox: bool | None,
    attach: dict[str | None, NotebookRef],
    command: tuple[str, ...],
    json_output: bool,
    args: tuple[str, ...],
) -> None:
    """Check a notebook's views.

    Finds cells and values a page names that the notebook does not have, and
    pages that do not build.

    \b
    Example:
        marimo-studio check notebook.py --runtime
    """
    given = {"--attach": attach, "--sandbox": sandbox, "Arguments after --": args}
    for option, value in given.items():
        if value and not runtime:
            raise click.UsageError(f"{option} needs --runtime.")
    path = resolve_workspace(notebook)
    environment = resolve_environment_target(notebook, path)
    if provider_bootstrap_required(environment):
        raise click.exceptions.Exit(run_in_environment(environment, sys.argv[1:]))
    launch = Launch(command, arguments=args)
    if runtime:
        launch = with_sandbox(launch, sandbox, path, attach)
    running: dict[str | None, None] = {}
    with activity(diagnostics(), phase="check", view=view):
        report = asyncio.run(
            validate_workspace(
                path,
                view=view,
                runtime_timeout=runtime_timeout,
                run_notebook=(
                    create_notebook_runner(
                        launch,
                        path,
                        attach=attach,
                        as_it_runs=lambda source: running.update({source: None}),
                    )
                    if runtime
                    else None
                ),
            )
        )
    for source in running:
        if unused := ignored(source, launch):
            warn(*unused)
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
        render_check(report)
    if not report.ok or (strict and report.issues):
        raise click.exceptions.Exit(1)
