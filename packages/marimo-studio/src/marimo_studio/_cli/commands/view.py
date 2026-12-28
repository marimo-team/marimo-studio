"""Register the commands for a notebook's views."""

import click

from marimo_studio._cli.commands.view_catalog import (
    create,
    default,
    list_,
    list_starters,
    remove,
    rename,
)
from marimo_studio._cli.commands.view_publication import hold, release
from marimo_studio._cli.commands.view_source import build, inspect, read, write
from marimo_studio._cli.help import ColoredGroup


@click.group("view", cls=ColoredGroup)
def view() -> None:
    """Create and change a notebook's views."""


for command in (
    list_,
    list_starters,
    create,
    build,
    inspect,
    read,
    write,
    hold,
    release,
    default,
    rename,
    remove,
):
    view.add_command(command)
