"""Inspect notebook cells, and list running notebooks and their results."""

from __future__ import annotations

import asyncio
from pathlib import Path

import click

from marimo_studio._cli.diagnostics import json_option
from marimo_studio._cli.help import ColoredCommand, ColoredGroup
from marimo_studio._cli.options import (
    MarimoCommand,
    attach_option,
    marimo_option,
    runtime_timeout_option,
    target_option,
)
from marimo_studio._cli.output import (
    echo_json,
    render_inspection,
    render_notebook_results,
    render_running_notebooks,
)
from marimo_studio._cli.targets import resolve_notebook, resolve_workspace
from marimo_studio._composition import (
    create_notebook_runner,
    notebook_results,
    running_notebooks,
)
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._host.references import Reference
from marimo_studio._notebook.inspection import inspect_notebook_result
from marimo_studio._notebook.records import CellSelector, InspectionContext
from marimo_studio._notebook.runtime_inspection import inspect_runtime
from marimo_studio._protocol.workspace import NotebookSource, SourceItem
from marimo_studio._upstream.port import Launch
from marimo_studio.errors import ConfigurationError


@click.group("notebook", cls=ColoredGroup)
def notebook() -> None:
    """Inspect a notebook's cells, or list running notebooks and results."""


@click.command("inspect", cls=MarimoCommand)
@target_option
@click.option("--include-code", is_flag=True, help="Include complete cell source.")
@click.option(
    "--may-display-output",
    is_flag=True,
    help="Return cells that may display output.",
)
@click.option(
    "--runtime",
    is_flag=True,
    help="Add each cell's latest execution and variables from a marimo host.",
)
@click.option("--limit", type=click.IntRange(min=1), help="Limit cell records.")
@click.option(
    "--cell",
    "cell_selectors",
    multiple=True,
    help="Select a cell by ref, name, or zero-based index. Repeat to select more.",
)
@click.option(
    "--context",
    type=click.Choice(("selected", "upstream")),
    default="selected",
    show_default=True,
    help="Include selected cells or their complete upstream context.",
)
@runtime_timeout_option
@attach_option
@marimo_option
@json_option
def inspect(
    target: Path | None,
    include_code: bool,
    may_display_output: bool,
    runtime: bool,
    limit: int | None,
    cell_selectors: tuple[str, ...],
    context: InspectionContext,
    runtime_timeout: float,
    attach: dict[str | None, NotebookRef],
    command: tuple[str, ...],
    json_output: bool,
    marimo_arguments: tuple[str, ...],
) -> None:
    """Inspect cells in a saved notebook.

    With --runtime, each cell also reports its latest execution and the
    variables it bound. Studio reads the results of a running marimo host that
    serves the notebook as they are. When its cells have not run in a live
    runtime, Studio runs them on a private copy of its folder. When no host
    serves it, Studio runs them in place on a host of its own. When several
    running hosts serve it, --attach selects one. Studio starts marimo with
    the --marimo command, `marimo edit`, and the arguments after `--`.
    """
    if attach and not runtime:
        raise click.UsageError("--attach needs --runtime.")
    if any(name is not None for name in attach):
        raise click.UsageError(
            "Pass the notebook as --target, and --attach NOTEBOOK_ID."
        )
    notebook_path = resolve_notebook(target)
    if not notebook_path.is_file():
        raise ConfigurationError(f"Notebook does not exist: {notebook_path}")
    selectors: tuple[CellSelector, ...] = tuple(
        int(selector) if selector.isdecimal() else selector
        for selector in cell_selectors
    )
    if runtime:
        result = asyncio.run(
            inspect_runtime(
                notebook_path,
                include_code=include_code,
                selectors=selectors,
                may_display_output=may_display_output,
                context=context,
                limit=limit,
                runtime_timeout=runtime_timeout,
                run_notebook=create_notebook_runner(
                    Launch(command, marimo_arguments),
                    notebook_path,
                    attach=attach,
                ),
            )
        )
    else:
        result = inspect_notebook_result(
            notebook_path,
            include_code=include_code,
            selectors=selectors,
            may_display_output=may_display_output,
            context=context,
            limit=limit,
        )
    if json_output:
        echo_json(result.to_dict())
        return
    render_inspection(result)


@click.command("list", cls=ColoredCommand)
@json_option
def list_(json_output: bool) -> None:
    """List the running notebooks --attach can name."""
    found = asyncio.run(running_notebooks())
    if json_output:
        echo_json(
            {
                "schema": 1,
                "notebooks": [
                    {
                        "attach": str(target.ref),
                        "name": target.name,
                        "path": None if target.path is None else str(target.path),
                    }
                    for target in found
                ],
            }
        )
        return
    render_running_notebooks(found)


@click.command("results", cls=ColoredCommand)
@target_option
@attach_option
@json_option
def results(
    target: Path | None,
    attach: dict[str | None, NotebookRef],
    json_output: bool,
) -> None:
    """List what a workspace's notebooks show now.

    Each named cell and variable appears as a page writes it, with its status
    and a preview. The command reads running notebooks and runs nothing.
    """
    found = asyncio.run(notebook_results(resolve_workspace(target), attach))
    alone = len(found.sources) == 1

    def written(source: NotebookSource, item: SourceItem) -> str:
        return str(Reference(None if alone else source.name, item.name))

    if not json_output:
        render_notebook_results(found.sources, written)
        return
    echo_json(
        {
            "schema": 1,
            "notebooks": [
                {
                    "name": source.name,
                    "path": source.path,
                    "status": source.status,
                    "shows": source.results,
                    "attach": None if source.running is None else source.running.attach,
                    "views": source.views,
                    "results": [
                        {
                            "reference": written(source, item),
                            "kind": item.kind,
                            "status": item.status,
                            "preview": item.preview,
                        }
                        for item in source.items
                    ],
                }
                for source in found.sources
            ],
        }
    )


notebook.add_command(inspect)
notebook.add_command(list_)
notebook.add_command(results)
