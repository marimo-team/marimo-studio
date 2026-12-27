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
    target_option,
    view_name_argument,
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


@click.command("hold", cls=ColoredCommand, hidden=True)
@view_name_argument
@target_option
@click.option(
    "--owner",
    required=True,
    callback=_hold_owner,
    help="Identify the editor coordinating this hold.",
)
@click.option(
    "--ttl",
    type=click.FloatRange(min=0, min_open=True, max=MAX_PUBLICATION_HOLD_SECONDS),
    callback=finite_timeout,
    default=DEFAULT_PUBLICATION_HOLD_SECONDS,
    show_default=True,
    help="Expire the hold after this many seconds.",
)
@json_option
def hold(
    view_name: str, target: Path | None, owner: str, ttl: float, json_output: bool
) -> None:
    """Retain the published view while editing source files.

    Release with the returned token. Expiry resumes automatic publication even
    when the editing process exits before release. Source files stay on disk.
    """
    operation = partial(
        hold_view_publication,
        resolve_workspace(target),
        view_name,
        owner=owner,
        ttl=ttl,
    )
    result = asyncio.run(run_provider_operation(operation))
    if json_output:
        echo_json({"schema": 1, "view": view_name, **result.to_dict()})
        return
    click.echo(f"Publication held by {result.owner} until {result.expiry}")
    click.echo(f"Release token: {result.token}")


@click.command("release", cls=ColoredCommand, hidden=True)
@view_name_argument
@target_option
@click.option(
    "--token", required=True, help="Release the publication hold with this token."
)
@json_option
def release(view_name: str, target: Path | None, token: str, json_output: bool) -> None:
    """Release the matching publication hold so current source builds."""
    operation = partial(
        release_view_publication, resolve_workspace(target), view_name, token
    )
    result = asyncio.run(run_provider_operation(operation))
    if json_output:
        echo_json(
            {
                "schema": 1,
                "view": view_name,
                "hold": result.to_dict() if result else None,
            }
        )
        return
    if result is None:
        click.echo(f"View {view_name} has no publication hold to release")
        return
    click.echo(f"Publication released for {view_name}")
