"""Export and inspect a studio.toml site."""

from __future__ import annotations

import asyncio
from pathlib import Path

import click

from marimo_studio import _composition
from marimo_studio._cli.diagnostics import json_option
from marimo_studio._cli.help import ColoredCommand, ColoredGroup
from marimo_studio._cli.options import MarimoCommand, marimo_option
from marimo_studio._cli.output import (
    echo_json,
    render_site_export,
    render_site_targets,
)


@click.group("site", cls=ColoredGroup)
def site() -> None:
    """Export a site's pages and list its notebook targets."""


@click.command("export", cls=MarimoCommand)
@click.argument("path", type=click.Path(exists=True, path_type=Path))
@click.option(
    "-o",
    "--output",
    type=click.Path(path_type=Path, file_okay=False),
    required=True,
    help="Write the exported site to this directory.",
)
@click.option("--force", is_flag=True, help="Replace a directory that is not empty.")
@marimo_option
@json_option
def export(
    path: Path,
    output: Path,
    force: bool,
    command: tuple[str, ...],
    marimo_arguments: tuple[str, ...],
    json_output: bool,
) -> None:
    """Export the pages of the site at PATH.

    PATH is a studio.toml file or the directory that holds one. Studio builds
    each page for production, records each source independently, and writes
    the pages into OUTPUT. The folder replaces OUTPUT only once it is
    complete. OUTPUT must be empty unless --force is given.
    """
    target = path.resolve()
    asyncio.run(
        _composition.export_site(
            target,
            output,
            force=force,
            command=command,
            arguments=marimo_arguments,
        )
    )
    if json_output:
        echo_json(
            {
                "schema": 1,
                "site": str(target),
                "output": str(output),
            }
        )
        return
    render_site_export(target, output)


@click.command("targets", cls=ColoredCommand)
@json_option
def targets(json_output: bool) -> None:
    """List running notebooks a site source can bind to."""
    found = asyncio.run(_composition.site_targets())
    if json_output:
        echo_json(
            {
                "schema": 1,
                "targets": [
                    {
                        "host_id": target.host_id,
                        "notebook_id": target.notebook_id,
                        "name": target.name,
                        "path": (None if target.path is None else str(target.path)),
                    }
                    for target in found
                ],
            }
        )
        return
    render_site_targets(found)


site.add_command(export)
site.add_command(targets)
