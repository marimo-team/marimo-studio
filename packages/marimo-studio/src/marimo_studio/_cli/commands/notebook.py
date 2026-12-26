"""List the results of running notebooks."""

from __future__ import annotations

import asyncio
from pathlib import Path

import click

from marimo_studio._cli.diagnostics import json_option
from marimo_studio._cli.help import ColoredCommand, ColoredGroup
from marimo_studio._cli.options import (
    attach_option,
    target_option,
)
from marimo_studio._cli.output import (
    echo_json,
    render_notebook_results,
)
from marimo_studio._cli.targets import resolve_workspace
from marimo_studio._composition import (
    notebook_results,
)
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._host.references import Reference
from marimo_studio._protocol.workspace import NotebookSource, SourceItem


@click.group("notebook", cls=ColoredGroup)
def notebook() -> None:
    """List what running notebooks show."""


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


notebook.add_command(results)
