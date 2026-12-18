"""Serve the Studio API for a notebook until interrupted."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Literal

import anyio
import click

from marimo_studio import _composition
from marimo_studio._cli.diagnostics import diagnostics, json_option
from marimo_studio._cli.environment import marimo_command
from marimo_studio._cli.help import ColoredCommand
from marimo_studio._cli.options import MarimoCommand, attach_option, marimo_option
from marimo_studio._cli.output import echo_json, render_served, render_site
from marimo_studio._cli.signals import until_signal
from marimo_studio._composition import Assembly, HostStoppedError, compose_host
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
@click.option(
    "--decide",
    "decisions",
    nargs=3,
    multiple=True,
    metavar="NAME DECISION OPTION",
    help="Start a source's runtime on its host, answering the host's question.",
)
@attach_option
@marimo_option
@json_option
def open_(
    notebook: Path,
    bindings: tuple[tuple[str, str, str], ...],
    decisions: tuple[tuple[str, str, str], ...],
    attach: tuple[str, str] | None,
    command: tuple[str, ...] | None,
    marimo_arguments: tuple[str, ...],
    json_output: bool,
) -> None:
    """Open Studio and the views of NOTEBOOK.

    Studio attaches to a running marimo host serving NOTEBOOK or starts
    `marimo edit`. When several running hosts serve NOTEBOOK, --attach
    selects one. Open the printed Studio link to work on the views.
    Press Ctrl+C to stop Studio.

    When NOTEBOOK is a studio.toml site, each page opens on an authoring
    origin. A source that needs a running notebook selects it with
    --bind NAME HOST_ID NOTEBOOK_ID, where HOST_ID is a discovered host's ID
    or the name of a host the site configures. Studio leaves the runtime of
    a running host's notebook alone. To have it start that runtime when the
    host asks a question first, pass --decide NAME DECISION OPTION.
    """
    target = notebook.resolve()
    site = target.name == "studio.toml" or (target / "studio.toml").is_file()
    if (bindings or decisions) and not site:
        raise click.UsageError(
            "--bind and --decide select a source of a studio.toml site."
        )
    if attach is not None and site:
        raise click.UsageError(
            "--attach selects a notebook's host. Select a site source with "
            "--bind NAME HOST_ID NOTEBOOK_ID."
        )
    bound: dict[str, tuple[str, str]] = {}
    for name, host_id, notebook_id in bindings:
        if name in bound:
            raise click.BadParameter(f"duplicate source {name!r}", param_hint="--bind")
        bound[name] = (host_id, notebook_id)
    answers: dict[str, dict[str, str]] = {}
    for name, decision, option in decisions:
        if decision in answers.setdefault(name, {}):
            raise click.BadParameter(
                f"duplicate decision {decision!r} for source {name!r}",
                param_hint="--decide",
            )
        answers[name][decision] = option
    if site:
        anyio.run(
            _serve_site,
            target,
            command or ("marimo",),
            marimo_arguments,
            bound,
            "json" if json_output else "text",
            False,
            answers,
        )
        return
    anyio.run(
        _serve,
        target,
        marimo_command(command, target),
        marimo_arguments,
        "json" if json_output else "text",
        attach,
    )


@click.command(cls=ColoredCommand)
@click.option(
    "--multi-notebook",
    is_flag=True,
    help="Create studio-coin-lab/ and compare results from two live notebooks.",
)
@json_option
def demo(multi_notebook: bool, json_output: bool) -> None:
    """Create and run an editable dashboard or a multi-notebook site.

    By default, Studio creates studio-demo/ with analysis.py and its dashboard.
    Both demos use uvx to start marimo. Press Ctrl+C to stop and keep the files.
    """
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
        for source in folder.glob("*.py.in"):
            source.rename(source.with_suffix(""))
    except FileExistsError:
        raise click.ClickException(
            f"{folder.name} already exists. Run the demo in another directory "
            "or reopen your project with "
            f'uvx --with "marimo>=0.26.0" marimo-studio open '
            f"{target.relative_to(Path.cwd()).as_posix()}"
        ) from None
    except OSError as error:
        raise click.ClickException(f"Could not create {folder}: {error}") from error
    command = ("uvx", "--from", "marimo>=0.26.0", "marimo")
    if multi_notebook:
        if not json_output:
            click.echo(
                "Created studio-coin-lab/. Starting theory.py and lab.py "
                "on separate marimo hosts…"
            )
        anyio.run(
            _serve_site,
            target,
            command,
            (),
            {},
            "json" if json_output else "text",
            True,
        )
        return
    if not json_output:
        click.echo(
            "Created studio-demo/analysis.py and its dashboard. Starting Studio…"
        )
    anyio.run(
        _serve,
        target,
        command,
        (),
        "json" if json_output else "demo",
    )


async def _serve_site(
    target: Path,
    command: tuple[str, ...],
    arguments: tuple[str, ...],
    bindings: dict[str, tuple[str, str]],
    output: Literal["text", "json"],
    demo: bool = False,
    decisions: dict[str, dict[str, str]] | None = None,
) -> None:
    async with (
        until_signal() as interrupt,
        _composition.compose_site(
            target,
            command=command,
            arguments=arguments,
            serve=serving,
            bindings=bindings,
            decisions=decisions,
            start_sources=demo,
        ) as assembly,
    ):
        views = tuple((link.view, link.origin, link.url) for link in assembly.views)
        if output == "json":
            echo_json(
                {
                    "url": assembly.url,
                    "studio": assembly.studio,
                    "views": [
                        {"view": view, "origin": origin, "url": url}
                        for view, origin, url in views
                    ],
                }
            )
        elif demo:
            click.echo(f"Open The Coin Lab at {assembly.studio}")
            click.echo("Move Heads probability to 75%. Compare the two averages.")
            click.echo("Press Ctrl+C to stop. Your edits stay in studio-coin-lab/.")
        else:
            render_site(assembly.studio, [(view, url) for view, _, url in views])
        await interrupt.wait()


async def _serve(
    notebook: Path,
    command: tuple[str, ...],
    arguments: tuple[str, ...],
    output: Literal["text", "demo", "json"],
    attach: tuple[str, str] | None = None,
) -> None:
    stream = diagnostics()
    stopped = False
    async with (
        until_signal() as interrupt,
        compose_host(
            notebook,
            command=command,
            arguments=arguments,
            serve=serving,
            target=attach,
        ) as assembly,
    ):
        await anyio.to_thread.run_sync(assembly.record.write)
        reason = _controls_reason(assembly)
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
                    "controls_reason": reason,
                    "views": [
                        {"view": link.view, "origin": link.origin, "url": link.url}
                        for link in assembly.views
                    ],
                }
            )
            if reason is not None:
                stream.emit(
                    code=reason["code"], message=reason["message"], severity="warning"
                )
        else:
            if reason is not None:
                click.echo(reason["message"], err=True)
            render_served(
                assembly.url,
                assembly.record.path,
                assembly.studio,
                [(link.view, link.url) for link in assembly.views],
                notebook=assembly.notebook,
            )
        async with anyio.create_task_group() as waits:

            async def host_stops() -> None:
                nonlocal stopped
                await assembly.stopped()
                stopped = True
                waits.cancel_scope.cancel()

            async def interrupted() -> None:
                await interrupt.wait()
                waits.cancel_scope.cancel()

            waits.start_soon(host_stops)
            waits.start_soon(interrupted)
    if stopped:
        raise HostStoppedError(notebook, started=assembly.notebook is not None)


def _controls_reason(assembly: Assembly) -> dict[str, str] | None:
    """Why the views' controls are read-only, or None when they are live."""
    if assembly.controls:
        return None
    if assembly.notebook is None:
        return {
            "code": "attached-host",
            "message": (
                "Controls are read-only: Studio attached to a marimo host it did "
                "not start, whose discovery record grants no widget access. Stop "
                "that host and rerun this command to let Studio start marimo."
            ),
        }
    return {
        "code": "host-without-widgets",
        "message": (
            "Controls are read-only: the marimo host offers no operation that "
            "reads or sends widget state."
        ),
    }
