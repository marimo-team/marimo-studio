"""Export and inspect a studio.toml site."""

from __future__ import annotations

import asyncio
from pathlib import Path

import click
import msgspec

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
    command: tuple[str, ...] | None,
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
    result = asyncio.run(
        _composition.export_site(
            target,
            output,
            force=force,
            command=command or ("marimo",),
            arguments=marimo_arguments,
        )
    )
    if json_output:
        echo_json(result.to_dict())
        return
    render_site_export(result)


@click.command("targets", cls=ColoredCommand)
@click.argument("path", type=click.Path(exists=True, path_type=Path), required=False)
@json_option
def targets(path: Path | None, json_output: bool) -> None:
    """List running notebooks a site source can bind to.

    The list holds the notebooks of local marimo hosts and, with PATH, of
    the hosts that site's studio.toml configures. PATH is a studio.toml file
    or the directory that holds one. A notebook a running Studio relays from
    another host is marked as a Studio gateway. Exits with status 1 when a
    configured host refuses.
    """
    probed = asyncio.run(
        _composition.site_targets(None if path is None else path.resolve())
    )
    found, refused = probed.targets, probed.refused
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
                        "gateway": target.gateway,
                    }
                    for target in found
                ],
                "refused": [
                    {
                        "host_id": host_id,
                        "status": status,
                        "cause": probed.causes.get(host_id),
                    }
                    for host_id, status in refused.items()
                ],
            }
        )
    else:
        render_site_targets(found, refused, probed.causes)
    if refused:
        raise click.exceptions.Exit(1)


@click.command("sources", cls=ColoredCommand)
@click.argument("path", type=click.Path(exists=True, path_type=Path), default=".")
@click.option(
    "--bind",
    "bindings",
    nargs=3,
    multiple=True,
    metavar="NAME HOST_ID NOTEBOOK_ID",
    help="Inspect this running notebook under NAME.",
)
@json_option
def sources(
    path: Path, bindings: tuple[tuple[str, str, str], ...], json_output: bool
) -> None:
    """List variables, named cells and their latest host previews.

    PATH selects a notebook or a studio.toml site. Inspection reads the
    running hosts' snapshots and leaves offline notebooks stopped.
    """
    bound = {name: (host, notebook) for name, host, notebook in bindings}
    if len(bound) != len(bindings):
        raise click.BadParameter("Use each source name once.", param_hint="--bind")
    result = asyncio.run(_composition.site_sources(path.resolve(), bound))
    if json_output:
        echo_json({"schema": 1, **msgspec.to_builtins(result)})
        return
    for source in result.sources:
        click.echo(f"{source.alias or source.path} ({source.status})")
        for item in source.items:
            preview = " ".join(item.preview.splitlines())
            click.echo(f"  {item.kind} {item.name}  {item.status}  {preview}".rstrip())
    if result.available:
        click.echo("Available notebooks")
        for target in result.available:
            click.echo(
                f"  {target.path or target.name}  "
                f"{target.host_id}  {target.notebook_id}"
            )


site.add_command(sources)
site.add_command(export)
site.add_command(targets)
