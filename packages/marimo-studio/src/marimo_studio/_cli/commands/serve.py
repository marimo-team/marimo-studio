"""Serve a notebook's views to readers until interrupted."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from pathlib import Path

import anyio
import click

from marimo_studio._cli.browser import show
from marimo_studio._cli.diagnostics import json_option
from marimo_studio._cli.options import (
    MarimoCommand,
    attach_option,
    headless_option,
    marimo_option,
    names,
    sandbox_option,
)
from marimo_studio._cli.output import echo_json, render_url
from marimo_studio._cli.sandbox import with_sandbox
from marimo_studio._cli.signals import until_signal
from marimo_studio._cli.targets import resolve_workspace
from marimo_studio._composition import compose_readers, public_origin
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._serving import Server
from marimo_studio._upstream.port import Launch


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


def _proxy(
    _context: click.Context, _parameter: click.Parameter, value: str | None
) -> str | None:
    """The origin readers open. An address without a scheme is `http`, as
    marimo reads it."""
    if value is None:
        return None
    origin = value if "://" in value else f"http://{value}"
    try:
        return public_origin(origin)
    except ValueError as error:
        if "/" in origin.partition("://")[2].rstrip("/"):
            raise click.BadParameter(
                f"{error}. Pass the path with --base-url."
            ) from None
        raise click.BadParameter(f"{error}.") from None


def _password(token: bool, text: str | None, file: str | None) -> str | None:
    """What readers sign in with, or None to let every reader in."""
    if text is not None and file is not None:
        raise click.UsageError(
            "Pass --token-password or --token-password-file, not both."
        )
    if not token:
        if text is not None or file is not None:
            raise click.UsageError("--no-token takes no password.")
        return None
    if file is not None:
        try:
            with click.open_file(file, encoding="utf-8") as source:
                text = source.read().strip()
        except OSError as error:
            raise click.BadParameter(
                f"Could not read {file}: {error.strerror}",
                param_hint="--token-password-file",
            ) from None
    if text == "":
        raise click.UsageError("The password is empty.")
    return text or secrets.token_urlsafe(16)


@click.command("serve", cls=MarimoCommand)
@names()
@click.option("-p", "--port", type=click.IntRange(0, 65535), help="Port to attach to.")
@click.option(
    "--host", default="127.0.0.1", show_default=True, help="Host to attach to."
)
@click.option(
    "--proxy",
    callback=_proxy,
    help="Address of reverse proxy, such as https://notebooks.example.com.",
)
@click.option(
    "--base-url",
    default="",
    callback=_base_url,
    help="Base URL for the server. Should start with a /.",
)
@headless_option
@click.option(
    "--token/--no-token",
    default=True,
    show_default=True,
    help="Ask readers for a password. A random one is made if you set none.",
)
@click.option("--token-password", help="Password readers sign in with.")
@click.option(
    "--token-password-file",
    help="Path to file containing the password, or '-' for stdin.",
)
@click.option(
    "--session-ttl",
    type=click.IntRange(min=1),
    default=120,
    show_default=True,
    help="Seconds to wait before closing a reader's session.",
)
@click.option(
    "--max-readers",
    type=click.IntRange(min=1),
    default=4,
    show_default=True,
    help="Readers who can run the notebook at once.",
)
@click.option(
    "--max-copy-size",
    type=click.IntRange(min=0),
    default=1000,
    show_default=True,
    help="Megabytes each reader's copy of the folder may hold.",
)
@sandbox_option
@attach_option
@marimo_option
@json_option
def serve(
    notebook: Path | None,
    port: int | None,
    host: str,
    proxy: str | None,
    base_url: str,
    headless: bool,
    token: bool,
    token_password: str | None,
    token_password_file: str | None,
    session_ttl: int,
    max_readers: int,
    max_copy_size: int,
    sandbox: bool | None,
    attach: dict[str | None, NotebookRef],
    command: tuple[str, ...],
    json_output: bool,
    args: tuple[str, ...],
) -> None:
    """Serve a notebook's views to readers.

    Each reader runs the notebook in a private copy of its folder.

    \b
    Example:
        marimo-studio serve notebook.py --port 8080
    """
    path = resolve_workspace(notebook)
    given = token_password is not None or token_password_file is not None
    anyio.run(
        _serve,
        path,
        _Settings(
            host=host,
            port=port or 0,
            origin=proxy,
            base=base_url,
            password=_password(token, token_password, token_password_file),
            made=token and not given,
            limit=max_readers,
            idle=session_ttl,
            copy_limit=max_copy_size * 1_000_000,
            attach=attach,
            launch=with_sandbox(
                Launch(command, arguments=args), sandbox, path, attach, private=True
            ),
            headless=headless,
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
    made: bool
    """Whether Studio made the password, so the person has yet to see it."""
    limit: int
    idle: float
    copy_limit: int
    attach: dict[str | None, NotebookRef]
    launch: Launch
    headless: bool
    json_output: bool


async def _serve(target: Path, settings: _Settings) -> None:
    async with (
        until_signal() as interrupt,
        compose_readers(
            target,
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
        made = settings.password if settings.made else None
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(server.serve, [sock])
            await server.listening.wait()
            if settings.json_output:
                echo_json(
                    {
                        "url": assembly.url,
                        "listening": listening,
                        "health": f"http://{listening}{settings.base}/health",
                        "authentication": (
                            "none" if settings.password is None else "password"
                        ),
                        **({} if made is None else {"password": made}),
                        "max_readers": settings.limit,
                        "session_ttl": settings.idle,
                        "views": [
                            {"view": link.view, "url": link.url}
                            for link in assembly.views
                        ],
                    }
                )
            else:
                title = target.parent if target.suffix == ".toml" else target
                render_url(f"Serving {title.name}", assembly.url, password=made)
                if not settings.headless:
                    show(assembly.url)
            await interrupt.wait()
            # Stop accepting, then end every request and stream. Leaving
            # compose_readers then stops each reader's process and removes
            # its copy.
            server.should_exit = True
            await assembly.gateway.aclose()
