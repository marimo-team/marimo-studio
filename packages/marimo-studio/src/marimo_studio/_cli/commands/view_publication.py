"""Coordinate publication while source is edited through any filesystem tool."""

from __future__ import annotations

import asyncio
from functools import partial
from pathlib import Path

import click

from marimo_studio._cli.diagnostics import json_option
from marimo_studio._cli.help import ColoredCommand
from marimo_studio._cli.options import (
    finite_timeout,
    names,
)
from marimo_studio._cli.output import echo_json
from marimo_studio._cli.targets import resolve_workspace
from marimo_studio._processes.cancellation import run_provider_operation
from marimo_studio._views.publication_hold import (
    DEFAULT_PUBLICATION_HOLD_SECONDS,
    MAX_PUBLICATION_HOLD_SECONDS,
    hold_view_publication,
    release_view_publication,
)


def _hold_owner(
    _context: click.Context,
    _parameter: click.Parameter,
    value: str,
) -> str:
    if not value.strip() or len(value) > 256:
        raise click.BadParameter("must contain 1 to 256 characters")
    return value


@click.command("hold", cls=ColoredCommand)
@names("VIEW")
@click.option(
    "--owner",
    required=True,
    callback=_hold_owner,
    help="Who holds the view.",
)
@click.option(
    "--ttl",
    type=click.FloatRange(min=0, min_open=True, max=MAX_PUBLICATION_HOLD_SECONDS),
    callback=finite_timeout,
    default=DEFAULT_PUBLICATION_HOLD_SECONDS,
    show_default=True,
    help="Seconds until the hold ends.",
)
@json_option
def hold(
    notebook: Path | None, view: str, owner: str, ttl: float, json_output: bool
) -> None:
    """Keep the current page while you change several files.

    `view release` ends the hold, and it ends on its own after --ttl.
    """
    operation = partial(
        hold_view_publication,
        resolve_workspace(notebook),
        view,
        owner=owner,
        ttl=ttl,
    )
    result = asyncio.run(run_provider_operation(operation))
    if json_output:
        echo_json({"schema": 1, "view": view, **result.to_dict()})
        return
    click.echo(f"Publication held by {result.owner} until {result.expiry}")
    click.echo(f"Release token: {result.token}")


@click.command("release", cls=ColoredCommand)
@names("VIEW")
@click.option("--token", required=True, help="Token that `view hold` printed.")
@json_option
def release(notebook: Path | None, view: str, token: str, json_output: bool) -> None:
    """End a hold, so the next build includes the changes."""
    operation = partial(
        release_view_publication, resolve_workspace(notebook), view, token
    )
    result = asyncio.run(run_provider_operation(operation))
    if json_output:
        echo_json(
            {
                "schema": 1,
                "view": view,
                "hold": result.to_dict() if result else None,
            }
        )
        return
    if result is None:
        click.echo(f"View {view} has no publication hold to release")
        return
    click.echo(f"Publication released for {view}")
