"""Open Studio for a notebook, and create the demo."""

from __future__ import annotations

import shutil
from pathlib import Path

import anyio
import click

from marimo_studio._attach import HostStoppedError
from marimo_studio._cli.browser import show
from marimo_studio._cli.diagnostics import json_option
from marimo_studio._cli.help import ColoredCommand
from marimo_studio._cli.options import (
    MarimoCommand,
    attach_option,
    headless_option,
    ignored,
    marimo_option,
    names,
    sandbox_option,
)
from marimo_studio._cli.output import echo_json, render_url, warn
from marimo_studio._cli.sandbox import with_sandbox
from marimo_studio._cli.signals import until_signal
from marimo_studio._cli.targets import resolve_workspace
from marimo_studio._composition import Assembly, Lacking, compose_host
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._serving import serving
from marimo_studio._upstream.port import Launch

HOST_POLL = 0.25
"""Seconds between two checks that the marimo host's process runs."""


@click.command("open", cls=MarimoCommand)
@names()
@headless_option
@sandbox_option
@click.option(
    "--watch",
    is_flag=True,
    help="Watch the file for changes saved in another editor.",
)
@attach_option
@marimo_option
@json_option
def open_(
    notebook: Path | None,
    headless: bool,
    sandbox: bool | None,
    watch: bool,
    attach: dict[str | None, NotebookRef],
    command: tuple[str, ...],
    json_output: bool,
    args: tuple[str, ...],
) -> None:
    """Open a notebook in Studio.

    Studio uses the marimo that already serves the notebook, or starts one.

    \b
    Example:
        marimo-studio open notebook.py
    """
    path = resolve_workspace(notebook)
    launch = Launch(command, ("--watch",) if watch else (), args)
    anyio.run(
        _serve,
        path,
        with_sandbox(launch, sandbox, path, attach),
        json_output,
        headless,
        attach,
    )


@click.command(cls=ColoredCommand)
@click.option(
    "--multi-notebook", is_flag=True, help="Try views that read two notebooks."
)
@headless_option
@json_option
def demo(multi_notebook: bool, headless: bool, json_output: bool) -> None:
    """Create an example dashboard in studio-demo and open it."""
    if shutil.which("uvx") is None:
        raise click.ClickException(
            "Install uv to run the demo: https://docs.astral.sh/uv/"
        )
    package = Path(__file__).parents[2]
    if multi_notebook:
        template = package / "_static" / "coin-lab"
        folder = target = Path.cwd() / "studio-coin-lab"
    else:
        template = package / "_cli" / "demo"
        folder = Path.cwd() / "studio-demo"
        target = folder / "analysis.py"
    try:
        shutil.copytree(template, folder)
        for notebook in folder.glob("*.py.in"):
            notebook.rename(notebook.with_suffix(""))
    except FileExistsError:
        raise click.ClickException(
            f"{folder.name} already exists. Open it with "
            f'uvx --with "marimo>=0.26.0" marimo-studio open '
            f"{target.relative_to(Path.cwd()).as_posix()}, or run the demo in "
            "another folder"
        ) from None
    except OSError as error:
        raise click.ClickException(f"Could not create {folder}: {error}") from error
    if not json_output:
        click.echo(f"Created {folder.name}/. Starting marimo...")
    anyio.run(
        _serve,
        resolve_workspace(target),
        Launch(("uvx", "--from", "marimo>=0.26.0", "marimo")),
        json_output,
        headless,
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


async def _serve(
    target: Path,
    launch: Launch,
    json_output: bool,
    headless: bool,
    attach: dict[str | None, NotebookRef] | None = None,
) -> None:
    async with (
        until_signal() as interrupt,
        compose_host(
            target, launch, serve=serving, attach=attach, report=warn
        ) as assembly,
    ):
        if assembly.record is not None:
            await anyio.to_thread.run_sync(assembly.record.write)
        # A link opens Studio once, so the browser gets one of its own.
        link = assembly.launch()
        if json_output:
            echo_json(_opened(assembly, link))
        else:
            render_url(f"Open {_title(target)} in Studio", link)
            if not headless:
                show(assembly.launch())
        for source in assembly.attached:
            # An editor's link is that of a marimo Studio started.
            if source not in assembly.editors and (unused := ignored(source, launch)):
                warn(*unused)
        for source, lacking in assembly.lacking.items():
            code, message = _LACKING[lacking]
            warn(code, f"{message} Run it in marimo.", source)
        for source, limits in assembly.limits.items():
            warn("notebook-limited", limits, source)
        interrupted = False
        while assembly.alive() and not interrupted:
            with anyio.move_on_after(HOST_POLL) as waiting:
                await interrupt.wait()
            interrupted = not waiting.cancelled_caught
    if not interrupted:
        raise HostStoppedError(target, started=None in assembly.editors)


def _title(target: Path) -> str:
    """The notebook's file, or the folder a studio.toml describes."""
    return target.parent.name if target.suffix == ".toml" else target.name


def _opened(assembly: Assembly, link: str) -> dict[str, object]:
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
        "studio": link,
        "notebook": assembly.editors.get(None),
        "attach": None if default is None else str(default),
        **({"sources": named} if named else {}),
        "controls": assembly.controls,
        "views": [
            {"view": link.view, "origin": link.origin, "url": link.url}
            for link in assembly.views
        ],
    }
