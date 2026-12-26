"""Shared Click parameters for Studio commands."""

import math
import os
import shlex
from collections.abc import Callable
from pathlib import Path

import click

from marimo_studio._cli.help import ColoredCommand
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._notebook.ports import MAX_RUNTIME_TIMEOUT, RUNTIME_TIMEOUT
from marimo_studio._upstream.port import Launch
from marimo_studio._workspace.locations import STUDIO_NAME


class OwnerGenerationType(click.ParamType[str]):
    """Parse one opaque SHA-256 workspace owner generation."""

    name = "generation"

    def convert(
        self,
        value: object,
        param: click.Parameter | None,
        ctx: click.Context | None,
    ) -> str:
        if (
            isinstance(value, str)
            and len(value) == 64
            and all(character in "0123456789abcdef" for character in value)
        ):
            return value
        self.fail(
            "must be a 64-character lowercase hexadecimal string",
            param,
            ctx,
        )


owner_generation_type = OwnerGenerationType()


def finite_timeout(
    _context: click.Context,
    _parameter: click.Parameter,
    value: float | None,
) -> float | None:
    """Reject non-finite Click float values while preserving an omitted option."""
    if value is None:
        return None
    if not math.isfinite(value):
        raise click.BadParameter("must be a finite number")
    return value


runtime_timeout_option = click.option(
    "--runtime-timeout",
    type=click.FloatRange(min=0, min_open=True, max=MAX_RUNTIME_TIMEOUT),
    callback=finite_timeout,
    default=RUNTIME_TIMEOUT,
    show_default=True,
    help="Seconds the notebook may take to run.",
)


def _marimo_command(
    _context: click.Context, _parameter: click.Parameter, value: str
) -> tuple[str, ...]:
    try:
        command = tuple(shlex.split(value))
    except ValueError as error:
        raise click.BadParameter(str(error)) from None
    if not command:
        raise click.BadParameter("must name a command")
    return command


marimo_option = click.option(
    "--marimo",
    "command",
    default="marimo",
    show_default=True,
    callback=_marimo_command,
    help="Command that runs marimo.",
)


def _attached(
    _context: click.Context, _parameter: click.Parameter, values: tuple[str, ...]
) -> dict[str | None, NotebookRef]:
    """The running notebook each source reads, by its name, or None for the
    default notebook."""
    attached: dict[str | None, NotebookRef] = {}
    for value in values:
        name, separator, text = value.rpartition("=")
        source = name if separator else None
        if source in attached:
            raise click.BadParameter(f"{value} selects a second notebook")
        try:
            attached[source] = NotebookRef.parse(text)
        except ValueError as error:
            raise click.BadParameter(str(error)) from None
    return attached


attach_option = click.option(
    "--attach",
    multiple=True,
    callback=_attached,
    metavar="NOTEBOOK_ID",
    help="Running notebook to use, by its ID in `marimo pair list`.",
)


sandbox_option = click.option(
    "--sandbox/--no-sandbox",
    default=None,
    help="Run the notebook in an isolated environment, or never ask to.",
)


def ignored(source: str | None, launch: Launch) -> tuple[str, str, str | None] | None:
    """The code and message of a warning that options `launch` holds did nothing
    for the notebook of `source`, which a marimo already runs, and the source."""
    given = [*launch.options, *(["the arguments after --"] if launch.arguments else [])]
    if not given:
        return None
    *some, last = given
    listed = f"{', '.join(some)} and {last}" if some else last
    return (
        "options-ignored",
        f"Studio ignored {listed}, because this notebook is already open in marimo. "
        "Stop it there first, then run this command again.",
        source,
    )


headless_option = click.option(
    "--headless", is_flag=True, help="Don't launch a browser."
)


class MarimoCommand(ColoredCommand):
    """A command that may start marimo. The arguments after `--` go to the
    notebook, as marimo passes them, and reach the callback as `args`.

    The command splits its arguments at `--` before Click parses them, since
    Click would give the first of them to an optional VIEW.
    """

    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        split = args.index("--") if "--" in args else len(args)
        remaining = super().parse_args(ctx, args[:split])
        ctx.params["args"] = tuple(args[split + 1 :])
        return remaining

    def collect_usage_pieces(self, ctx: click.Context) -> list[str]:
        return [*super().collect_usage_pieces(ctx), "[-- ARGS]..."]


def _names_notebook(value: str) -> bool:
    """Whether `value` names a notebook or its folder. A view name holds
    neither a dot nor a slash."""
    return (
        "." in value
        or "/" in value
        or os.sep in value
        or (Path(value) / STUDIO_NAME).is_file()
    )


def names(
    *required: str, optional: str | None = None
) -> Callable[[click.decorators.FC], click.decorators.FC]:
    """Take NOTEBOOK first, then the `required` names, then an `optional` one.

    Every command names its notebook this way. NOTEBOOK may be left out in a
    folder whose configuration names it, and reaches the callback as
    `notebook`, a path or None. The others arrive in lower case, such as
    `view` for VIEW.
    """
    expected = [*required, *([] if optional is None else [optional])]

    def split(
        context: click.Context, _parameter: click.Parameter, values: tuple[str, ...]
    ) -> None:
        given = list(values)
        notebook = None
        if given and (len(given) > len(expected) or _names_notebook(given[0])):
            notebook = Path(given.pop(0))
        if len(given) > len(expected):
            raise click.UsageError(f"Got unexpected extra argument ({given[-1]})")
        if len(given) < len(required):
            raise click.UsageError(f"Missing argument '{required[len(given)]}'.")
        if "" in given:
            raise click.UsageError(f"{expected[given.index('')]} must not be empty.")
        context.params["notebook"] = notebook
        for index, name in enumerate(expected):
            context.params[name.lower()] = given[index] if index < len(given) else None

    metavar = " ".join(
        ("[NOTEBOOK]", *required, *(() if optional is None else (f"[{optional}]",)))
    )
    return click.argument(
        "names", nargs=-1, metavar=metavar, callback=split, expose_value=False
    )
