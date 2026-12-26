"""Diagnose installed view provider registrations."""

from __future__ import annotations

import asyncio
from functools import partial
from pathlib import Path

import click

from marimo_studio._cli.catalog_output import render_provider
from marimo_studio._cli.diagnostics import json_option
from marimo_studio._cli.help import ColoredCommand
from marimo_studio._cli.output import echo_json
from marimo_studio._cli.targets import resolve_tools_notebook
from marimo_studio._processes.cancellation import run_provider_operation
from marimo_studio._views.provider_diagnostics import diagnose_providers


@click.command("doctor", cls=ColoredCommand)
@click.argument("provider", required=False)
@click.option(
    "--target",
    type=click.Path(path_type=Path),
    help="Include the tools this notebook's pixi metadata declares.",
)
@json_option
def doctor(provider: str | None, target: Path | None, json_output: bool) -> None:
    """Check frontend integrations and starting points.

    Name a PROVIDER to check one provider.
    """
    notebook = resolve_tools_notebook(target) if target is not None else None
    report = asyncio.run(
        run_provider_operation(partial(diagnose_providers, provider, notebook))
    )
    if json_output:
        echo_json(report.to_dict())
    else:
        for record in report.providers:
            render_provider(record.to_dict())
    if provider is not None and not all(
        record.loaded
        and record.availability is not None
        and record.availability.available
        for record in report.providers
    ):
        raise click.exceptions.Exit(1)
