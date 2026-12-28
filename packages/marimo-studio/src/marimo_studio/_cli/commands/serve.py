"""Serve a notebook's views to readers until interrupted."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import anyio
import click

from marimo_studio._cli.diagnostics import json_option
from marimo_studio._cli.options import (
    MarimoCommand,
    attach_option,
    marimo_option,
)
from marimo_studio._cli.output import echo_json, render_readers
from marimo_studio._cli.signals import until_signal
from marimo_studio._composition import compose_readers
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._serving import Server
from marimo_studio._upstream.port import Launch

MAX_READERS = 4
IDLE_TIMEOUT = 600.0
MAX_COPY_SIZE = 1000


def _base_url(_context: click.Context, _parameter: click.Parameter, value: str) -> str:
    """`/occupancy` for `/occupancy/` or `occupancy`, and the empty string
    for `/`."""
    path = "/" + value.strip("/")
    if path == "/":
        return ""
    if any(part in {"", ".", ".."} for part in path.split("/")[1:]) or any(
        character in path for character in "?#%\\ "
    ):
        raise click.BadParameter("must be a path such as /occupancy")
    return path


def _idle(_context: click.Context, _parameter: click.Parameter, value: float) -> float:
    if not math.isfinite(value):
        raise click.BadParameter("must be a finite number")
    return value


@click.command("serve", cls=MarimoCommand)
@click.argument("notebook", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--host",
    default="127.0.0.1",
    show_default=True,
    help="The address to listen on. Keep the default behind a local proxy.",
)
@click.option(
    "--port",
    type=click.IntRange(0, 65535),
    default=0,
    show_default=True,
    help="The port to listen on. 0 lets the operating system pick one.",
)
@click.option(
    "--origin",
    help=(
        "The origin readers open the views at, such as "
        "https://notebooks.example.com. Defaults to the listening address."
    ),
)
@click.option(
    "--base-url",
    default="/",
    show_default=True,
    callback=_base_url,
    help="The path prefix a reverse proxy keeps when it forwards, such as /occupancy.",
)
@click.option(
    "--token-password-file",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="A file holding the password readers enter once to sign in.",
)
@click.option(
    "--no-token",
    is_flag=True,
    help="Let every browser that reaches the address read without signing in.",
)
@click.option(
    "--max-readers",
    type=click.IntRange(min=1),
    default=MAX_READERS,
    show_default=True,
    help="The most readers with a notebook process at once.",
)
@click.option(
    "--idle-timeout",
    type=click.FloatRange(min=0, min_open=True),
    default=IDLE_TIMEOUT,
    show_default=True,
    callback=_idle,
    help="Seconds a reader's process runs with no page of theirs open.",
)
@click.option(
    "--max-copy-size",
    type=click.IntRange(min=0),
    default=MAX_COPY_SIZE,
    show_default=True,
    help=(
        "Megabytes each reader's copy of the notebook's folder may hold where "
        "the filesystem cannot clone files."
    ),
)
@attach_option
@marimo_option
@json_option
def serve(
    notebook: Path,
    host: str,
    port: int,
    origin: str | None,
    base_url: str,
    token_password_file: Path | None,
    no_token: bool,
    max_readers: int,
    idle_timeout: float,
    max_copy_size: int,
    attach: dict[str | None, NotebookRef],
    command: tuple[str, ...],
    marimo_arguments: tuple[str, ...],
    json_output: bool,
) -> None:
    """Serve the views of NOTEBOOK to readers until interrupted.

    Studio builds each view for production unless its publication is
    current, then serves the views on one address. Each reader gets a
    marimo process of their own, `marimo edit` with the --marimo command
    and the arguments after `--`, on a private copy of the notebook's
    folder, so their controls, results, and written files stay theirs.
    Readers cannot edit or save the notebook. Where the filesystem cannot
    clone files, a folder above --max-copy-size megabytes stops serve
    before it listens. A reader's process stops once they have had
    no page open for --idle-timeout seconds, or when a new reader needs its
    place under --max-readers.

    Readers sign in once with the password in --token-password-file. Pass
    --no-token to serve without signing in. Behind a reverse proxy, set
    --origin to the address readers open, and --base-url when the proxy
    keeps a path prefix. GET /health answers while Studio serves.

    NOTEBOOK can also be a studio.toml, or its folder, whose views read the
    notebooks it names. Readers share the results of a notebook with
    delivery = "recorded". --attach records such a notebook from a running
    marimo in the state it has, without running it.
    """
    if (token_password_file is None) == (not no_token):
        raise click.UsageError(
            "Pass --token-password-file with the readers' password, "
            "or --no-token to serve without one."
        )
    password = None
    if token_password_file is not None:
        password = token_password_file.read_text(encoding="utf-8").strip()
        if not password:
            raise click.BadParameter(
                f"{token_password_file} holds no password",
                param_hint="--token-password-file",
            )
    anyio.run(
        _serve,
        notebook.resolve(),
        _Settings(
            host=host,
            port=port,
            origin=origin,
            base=base_url,
            password=password,
            password_file=token_password_file,
            limit=max_readers,
            idle=idle_timeout,
            copy_limit=max_copy_size * 1_000_000,
            attach=attach,
            launch=Launch(command, marimo_arguments),
            json_output=json_output,
        ),
    )


@dataclass(frozen=True)
class _Settings:
    host: str
    port: int
    origin: str | None
    base: str
    password: str | None
    password_file: Path | None
    limit: int
    idle: float
    copy_limit: int
    attach: dict[str | None, NotebookRef]
    launch: Launch
    json_output: bool


async def _serve(notebook: Path, settings: _Settings) -> None:
    async with (
        until_signal() as interrupt,
        compose_readers(
            notebook,
            settings.launch,
            host=settings.host,
            port=settings.port,
            origin=settings.origin,
            base=settings.base,
            password=settings.password,
            limit=settings.limit,
            idle=settings.idle,
            copy_limit=settings.copy_limit,
            attach=settings.attach,
        ) as assembly,
    ):
        server = Server(assembly.listener.app)
        sock = assembly.listener.sock
        address = sock.getsockname()
        listening = (
            f"[{address[0]}]:{address[1]}"
            if sock.family.name == "AF_INET6"
            else f"{address[0]}:{address[1]}"
        )
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(server.serve, [sock])
            await server.listening.wait()
            views = [(link.view, link.url) for link in assembly.views]
            if settings.json_output:
                echo_json(
                    {
                        "url": assembly.url,
                        "listening": listening,
                        "health": f"http://{listening}{settings.base}/health",
                        "authentication": (
                            "none" if settings.password is None else "password"
                        ),
                        "max_readers": settings.limit,
                        "idle_timeout": settings.idle,
                        "views": [{"view": name, "url": url} for name, url in views],
                    }
                )
            else:
                render_readers(
                    assembly.url,
                    views,
                    listening=listening,
                    password=settings.password_file,
                    max_readers=settings.limit,
                    idle_timeout=settings.idle,
                )
            await interrupt.wait()
            # Stop accepting, then end every request and stream. Leaving
            # compose_readers then stops each reader's process and removes
            # its copy.
            server.should_exit = True
            await assembly.gateway.aclose()
