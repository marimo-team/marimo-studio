"""Shared Click parameters for Studio commands."""

import math
import shlex
from pathlib import Path

import click

from marimo_studio._cli.environment import STUDIO_CHOICE_KEY
from marimo_studio._cli.help import ColoredCommand
from marimo_studio._notebook.ports import MAX_RUNTIME_TIMEOUT, RUNTIME_TIMEOUT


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
    help="Seconds the notebook run and its value reads may take.",
)


def _marimo_command(
    _context: click.Context, _parameter: click.Parameter, value: str | None
) -> tuple[str, ...] | None:
    if value is None:
        return None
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
    callback=_marimo_command,
    help=(
        "The command that runs marimo, as one shell-style string. Defaults to "
        "marimo in the environment the notebook's PEP 723 script block "
        "declares when it lists marimo, and to `marimo` on PATH otherwise."
    ),
)


attach_option = click.option(
    "--attach",
    "attach",
    nargs=2,
    metavar="HOST_ID NOTEBOOK_ID",
    help=(
        "Use this running notebook instead of selecting one by path. "
        "`marimo-studio site targets` lists them."
    ),
)


class MarimoCommand(ColoredCommand):
    """A command that may start `marimo edit`. It passes the arguments after
    `--` to its callback as `marimo_arguments`, for `marimo edit`.

    The command splits its arguments at `--` before Click parses them.
    Click hands the arguments after `--` to the command's positional
    arguments in order, so an optional one such as validate's VIEW would
    take the first.
    """

    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        split = args.index("--") if "--" in args else len(args)
        remaining = super().parse_args(ctx, args[:split])
        ctx.params["marimo_arguments"] = tuple(args[split + 1 :])
        return remaining

    def collect_usage_pieces(self, ctx: click.Context) -> list[str]:
        return [*super().collect_usage_pieces(ctx), "[-- MARIMO_ARGS]..."]


target_option = click.option(
    "--target",
    type=click.Path(path_type=Path),
    help=(
        "Select a notebook, project directory, or pyproject.toml. "
        "Defaults to the current Studio configuration."
    ),
)


def _view_name(
    _context: click.Context,
    _parameter: click.Parameter,
    value: str,
) -> str:
    if not value:
        raise click.BadParameter("must name a view")
    return value


view_name_argument = click.argument("view_name", metavar="VIEW", callback=_view_name)


def _select_studio(
    context: click.Context, _parameter: click.Parameter, value: str
) -> None:
    context.find_root().meta[STUDIO_CHOICE_KEY] = value


studio_option = click.option(
    "--studio",
    type=click.Choice(("declared", "invoked")),
    default="declared",
    show_default=True,
    expose_value=False,
    is_eager=True,
    callback=_select_studio,
    help=(
        "Run the Studio the notebook or its project declares, through uv when "
        "it differs from this one, or run this invoked Studio in its own "
        "environment."
    ),
)
