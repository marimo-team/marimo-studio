"""Serve the Studio API for a notebook until interrupted."""

from __future__ import annotations

import shutil
from functools import partial
from pathlib import Path
from typing import Literal

import anyio
import click

from marimo_studio._cli.diagnostics import diagnostics, json_option
from marimo_studio._cli.help import ColoredCommand
from marimo_studio._cli.options import MarimoCommand, attach_option, marimo_option
from marimo_studio._cli.output import echo_json, render_served
from marimo_studio._cli.signals import until_signal
from marimo_studio._composition import compose_host
from marimo_studio._serving import serving
from marimo_studio._upstream.port import Launch, NotebookRef


@click.command("open", cls=MarimoCommand)
@click.argument("notebook", type=click.Path(exists=True, path_type=Path))
@attach_option
@marimo_option
@json_option
def open_(
    notebook: Path,
    attach: NotebookRef | None,
    command: tuple[str, ...],
    marimo_arguments: tuple[str, ...],
    json_output: bool,
) -> None:
    """Open Studio and the views of NOTEBOOK.

    Studio attaches to a running marimo host serving NOTEBOOK or starts
    `marimo edit` and runs every cell once. On a running host the views show
    the results the notebook has as you run it in marimo. When several running
    hosts serve NOTEBOOK, --attach selects one. Open the printed Studio link to
    work on the views. Press Ctrl+C to stop Studio.
    """
    target = notebook.resolve()
    if target.is_dir() and attach is not None:
        raise click.UsageError("--attach needs a notebook file.")
    anyio.run(
        partial(
            _serve,
            target,
            Launch(command, marimo_arguments),
            "json" if json_output else "text",
            reference=attach,
        )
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
        Launch(("uvx", "--from", "marimo>=0.26.0", "marimo")),
        "json" if json_output else "demo",
    )


_LACKING = {
    "results": (
        "notebook-without-results",
        "This notebook has no results yet. Run it in marimo.",
    ),
    "runtime": (
        "notebook-without-runtime",
        "This notebook has stopped, so pages show its saved cell outputs, and "
        "values, renders, and controls cannot work. Run it in marimo.",
    ),
}
"""What `open` warns of a running notebook, by what its views lack."""


async def _serve(
    notebook: Path,
    launch: Launch,
    output: Literal["text", "demo", "json"],
    *,
    reference: NotebookRef | None = None,
) -> None:
    async with (
        until_signal() as interrupt,
        compose_host(notebook, launch, serve=serving, reference=reference) as assembly,
    ):
        await anyio.to_thread.run_sync(assembly.record.write)
        attach = assembly.reference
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
                    "attach": None if attach is None else str(attach),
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
                attach=attach,
            )
        if assembly.lacking is not None:
            code, message = _LACKING[assembly.lacking]
            if not diagnostics().emit(code=code, message=message, severity="warning"):
                click.echo(message, err=True)
        await interrupt.wait()
