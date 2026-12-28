"""Serve the Studio API for a notebook until interrupted."""

from __future__ import annotations

import shutil
from functools import partial
from pathlib import Path
from typing import Literal

import anyio
import click

from marimo_studio._attach import HostStoppedError
from marimo_studio._cli.diagnostics import diagnostics, json_option
from marimo_studio._cli.help import ColoredCommand
from marimo_studio._cli.options import (
    MarimoCommand,
    attach_option,
    marimo_option,
)
from marimo_studio._cli.output import echo_json, render_served
from marimo_studio._cli.signals import until_signal
from marimo_studio._composition import Assembly, Lacking, compose_host
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._serving import serving
from marimo_studio._upstream.port import Launch
from marimo_studio._workspace.locations import STUDIO_NAME

HOST_POLL = 0.25
"""Seconds between two checks that the marimo host's process runs."""


@click.command("open", cls=MarimoCommand)
@click.argument("notebook", type=click.Path(exists=True, path_type=Path))
@attach_option
@marimo_option
@json_option
def open_(
    notebook: Path,
    attach: dict[str | None, NotebookRef],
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

    NOTEBOOK can also be a studio.toml, or its folder, whose views read the
    notebooks it names.
    """
    target = notebook.resolve()
    folder = target.is_dir() and not (target / STUDIO_NAME).is_file()
    if folder and attach:
        raise click.UsageError("--attach needs a notebook file.")
    anyio.run(
        partial(
            _serve,
            target,
            Launch(command, marimo_arguments),
            "json" if json_output else "text",
            attach=attach,
        )
    )


@click.command(cls=ColoredCommand)
@click.option(
    "--multi-notebook",
    is_flag=True,
    help="Create studio-coin-lab, whose views read two notebooks.",
)
@json_option
def demo(multi_notebook: bool, json_output: bool) -> None:
    """Create an editable dashboard in studio-demo and start Studio with uvx."""
    if shutil.which("uvx") is None:
        raise click.ClickException(
            "Install uv to run the demo: https://docs.astral.sh/uv/"
        )
    package = Path(__file__).parents[2]
    if multi_notebook:
        template = package / "_static" / "coin-lab"
        folder = target = Path.cwd() / "studio-coin-lab"
        created = "studio-coin-lab with two notebooks and their views"
    else:
        template = package / "_cli" / "demo"
        folder = Path.cwd() / "studio-demo"
        target = folder / "analysis.py"
        created = "studio-demo/analysis.py and its dashboard"
    try:
        shutil.copytree(template, folder)
        for notebook in folder.glob("*.py.in"):
            notebook.rename(notebook.with_suffix(""))
    except FileExistsError:
        raise click.ClickException(
            f"{folder.name} already exists. Run the demo in another directory "
            "or reopen your project with "
            f'uvx --with "marimo>=0.26.0" marimo-studio open '
            f"{target.relative_to(Path.cwd()).as_posix()}"
        ) from None
    except OSError as error:
        raise click.ClickException(f"Could not create {folder}: {error}") from error
    if not json_output:
        click.echo(f"Created {created}. Starting Studio…")
    anyio.run(
        _serve,
        target,
        Launch(("uvx", "--from", "marimo>=0.26.0", "marimo")),
        "json" if json_output else "demo",
    )


_LACKING: dict[Lacking, tuple[str, str]] = {
    "results": ("notebook-without-results", "This notebook has no results yet."),
    "runtime": (
        "notebook-without-runtime",
        "This notebook has stopped, so pages show its saved cell outputs, and "
        "values, renders, and controls cannot work.",
    ),
}
"""What `open` warns of a running notebook, by what its pages lack."""


def _warn_lacking(lacking: Lacking, *, source: str | None) -> None:
    """Warn of a notebook that waits for the author to run it in marimo."""
    code, message = _LACKING[lacking]
    message += " Run it in marimo."
    _warn(code, message, source=source)


def _warn(code: str, message: str, *, source: str | None) -> None:
    if source is not None:
        message = f"{source}: {message}"
    if not diagnostics().emit(
        code=code,
        message=message,
        severity="warning",
        details=None if source is None else {"source": source},
    ):
        click.echo(message, err=True)


async def _serve(
    target: Path,
    launch: Launch,
    output: Literal["text", "demo", "json"],
    *,
    attach: dict[str | None, NotebookRef] | None = None,
) -> None:
    async with (
        until_signal() as interrupt,
        compose_host(target, launch, serve=serving, attach=attach) as assembly,
    ):
        record = assembly.record
        if record is not None:
            await anyio.to_thread.run_sync(record.write)
        if output == "demo":
            click.echo(f"Open Studio at {assembly.studio}")
            folder = target if target.is_dir() else target.parent
            click.echo(f"Press Ctrl+C to stop. Your edits stay in {folder.name}/.")
        elif output == "json":
            echo_json(_opened(assembly))
        else:
            render_served(
                assembly.studio,
                [(link.view, link.url) for link in assembly.views],
                editors=assembly.editors,
                attach=assembly.attached,
                api=assembly.url,
                record=None if record is None else record.path,
            )
        for source, lacking in assembly.lacking.items():
            _warn_lacking(lacking, source=source)
        for source, limits in assembly.limits.items():
            _warn("notebook-limited", limits, source=source)
        interrupted = False
        while assembly.alive() and not interrupted:
            with anyio.move_on_after(HOST_POLL) as waiting:
                await interrupt.wait()
            interrupted = not waiting.cancelled_caught
    if not interrupted:
        raise HostStoppedError(target, started=None in assembly.editors)


def _opened(assembly: Assembly) -> dict[str, object]:
    """What `open --json` prints. The notebooks a workspace names beside its
    own appear when it has some."""
    default = assembly.attached.get(None)
    named = {
        name: {"attach": str(reference), "notebook": assembly.editors.get(name)}
        for name, reference in assembly.attached.items()
        if name is not None
    }
    return {
        "api": assembly.url,
        "record": None if assembly.record is None else str(assembly.record.path),
        "origins": {"studio": assembly.studio_origin},
        "studio": assembly.studio,
        "notebook": assembly.editors.get(None),
        "attach": None if default is None else str(default),
        **({"sources": named} if named else {}),
        "controls": assembly.controls,
        "views": [
            {"view": link.view, "origin": link.origin, "url": link.url}
            for link in assembly.views
        ],
    }
