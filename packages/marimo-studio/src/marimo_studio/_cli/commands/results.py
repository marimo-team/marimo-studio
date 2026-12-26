"""List what a page can show from running notebooks."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from pathlib import Path

import click

from marimo_studio._cli.diagnostics import json_option
from marimo_studio._cli.help import ColoredCommand
from marimo_studio._cli.options import attach_option, names
from marimo_studio._cli.output import echo_json, render_results
from marimo_studio._cli.targets import resolve_workspace
from marimo_studio._composition import notebook_results
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._host.references import Reference
from marimo_studio._protocol.workspace import NotebookSource, SourceItem
from marimo_studio.errors import ConfigurationError


@click.command("results", cls=ColoredCommand)
@names()
@attach_option
@json_option
def results(
    notebook: Path | None,
    attach: dict[str | None, NotebookRef],
    json_output: bool,
) -> None:
    """List the cells and values a page can show.

    Reads the notebook as it runs in marimo, and runs nothing.

    \b
    Example:
        marimo-studio results notebook.py
    """
    found = asyncio.run(notebook_results(resolve_workspace(notebook), attach))
    for source in found.sources:
        if source.name in attach and source.running is None:
            raise ConfigurationError(
                "No running marimo serves a notebook with the ID "
                f"{attach[source.name]}. `marimo pair list` prints the ID of each "
                "running notebook."
            )
    alone = len(found.sources) == 1

    def written(source: NotebookSource, item: SourceItem) -> str:
        return str(Reference(None if alone else source.name, item.name))

    read = any(source.status == "connected" for source in found.sources)
    if not json_output:
        render_results(found.sources, written)
    else:
        _write(found.sources, written)
    if not read:
        raise click.exceptions.Exit(1)


def _write(
    sources: Sequence[NotebookSource],
    written: Callable[[NotebookSource, SourceItem], str],
) -> None:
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
                for source in sources
            ],
        }
    )
