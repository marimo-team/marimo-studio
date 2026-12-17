"""Serve the Studio API for a notebook until interrupted."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Literal

import anyio
import click

from marimo_studio import _composition
from marimo_studio._cli.diagnostics import json_option
from marimo_studio._cli.help import ColoredCommand
from marimo_studio._cli.options import MarimoCommand, marimo_option
from marimo_studio._cli.output import echo_json, render_served, render_site
from marimo_studio._cli.signals import until_signal
from marimo_studio._composition import compose_host
from marimo_studio._serving import serving


@click.command("open", cls=MarimoCommand)
@click.argument("notebook", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--bind",
    "bindings",
    nargs=3,
    multiple=True,
    metavar="NAME HOST_ID NOTEBOOK_ID",
    help="Serve a named site source from a running host's notebook.",
)
@marimo_option
@json_option
def open_(
    notebook: Path,
    bindings: tuple[tuple[str, str, str], ...],
    command: tuple[str, ...],
    marimo_arguments: tuple[str, ...],
    json_output: bool,
) -> None:
    """Open Studio and the views of NOTEBOOK.

    Studio attaches to a running marimo host serving NOTEBOOK or starts
    `marimo edit`. Open the printed Studio link to work on the views.
    Press Ctrl+C to stop Studio.

    When NOTEBOOK is a studio.toml site, each page opens on an authoring
    origin. A source that needs a running notebook selects it with
    --bind NAME HOST_ID NOTEBOOK_ID.
    """
    target = notebook.resolve()
    site = target.name == "studio.toml" or (target / "studio.toml").is_file()
    if bindings and not site:
        raise click.UsageError("--bind selects a source of a studio.toml site.")
    bound: dict[str, tuple[str, str]] = {}
    for name, host_id, notebook_id in bindings:
        if name in bound:
            raise click.BadParameter(f"duplicate source {name!r}", param_hint="--bind")
        bound[name] = (host_id, notebook_id)
    if site:
        anyio.run(
            _serve_site,
            target,
            command,
            marimo_arguments,
            bound,
            "json" if json_output else "text",
        )
        return
    anyio.run(
        _serve,
        target,
        command,
        marimo_arguments,
        "json" if json_output else "text",
    )


@click.command(cls=ColoredCommand)
@json_option
def demo(json_output: bool) -> None:
    """Create an editable dashboard in studio-demo and start Studio with uvx."""
    if shutil.which("uvx") is None:
        raise click.ClickException(
            "Install uv to run the demo: https://docs.astral.sh/uv/"
        )
    folder = Path.cwd() / "studio-demo"
    notebook = folder / "analysis.py"
    try:
        shutil.copytree(Path(__file__).parents[1] / "demo", folder)
        (folder / "analysis.py.in").rename(notebook)
    except FileExistsError:
        raise click.ClickException(
            "studio-demo already exists. Run the demo in another directory "
            "or reopen your project with "
            'uvx --with "marimo>=0.26.0" marimo-studio open studio-demo/analysis.py'
        ) from None
    except OSError as error:
        raise click.ClickException(f"Could not create {folder}: {error}") from error
    if not json_output:
        click.echo(
            "Created studio-demo/analysis.py and its dashboard. Starting Studio…"
        )
    anyio.run(
        _serve,
        notebook,
        ("uvx", "--from", "marimo>=0.26.0", "marimo"),
        (),
        "json" if json_output else "demo",
    )


async def _serve_site(
    target: Path,
    command: tuple[str, ...],
    arguments: tuple[str, ...],
    bindings: dict[str, tuple[str, str]],
    output: Literal["text", "json"],
) -> None:
    async with (
        until_signal() as interrupt,
        _composition.compose_site(
            target,
            command=command,
            arguments=arguments,
            serve=serving,
            bindings=bindings,
        ) as assembly,
    ):
        views = tuple((link.view, link.origin, link.url) for link in assembly.views)
        if output == "json":
            echo_json(
                {
                    "url": assembly.url,
                    "views": [
                        {"view": view, "origin": origin, "url": url}
                        for view, origin, url in views
                    ],
                }
            )
        else:
            render_site(assembly.url, [(view, url) for view, _, url in views])
        await interrupt.wait()


async def _serve(
    notebook: Path,
    command: tuple[str, ...],
    arguments: tuple[str, ...],
    output: Literal["text", "demo", "json"],
) -> None:
    async with (
        until_signal() as interrupt,
        compose_host(
            notebook, command=command, arguments=arguments, serve=serving
        ) as assembly,
    ):
        await anyio.to_thread.run_sync(assembly.record.write)
        if output == "demo":
            click.echo(f"Open Studio at {assembly.studio}")
            click.echo("Press Ctrl+C to stop. Your edits stay in studio-demo/.")
        elif output == "json":
            echo_json(
                {
                    "api": assembly.url,
                    "record": str(assembly.record.path),
                    "origins": {"studio": assembly.studio_origin},
                    "studio": assembly.studio,
                    "notebook": assembly.notebook,
                    "controls": assembly.controls,
                    "views": [
                        {"view": link.view, "origin": link.origin, "url": link.url}
                        for link in assembly.views
                    ],
                }
            )
        else:
            if assembly.notebook is None and not assembly.controls:
                click.echo(
                    "Controls are read-only on the attached marimo host. "
                    "Stop that host and rerun this command to let Studio start marimo.",
                    err=True,
                )
            render_served(
                assembly.url,
                assembly.record.path,
                assembly.studio,
                [(link.view, link.url) for link in assembly.views],
                notebook=assembly.notebook,
            )
        await interrupt.wait()
