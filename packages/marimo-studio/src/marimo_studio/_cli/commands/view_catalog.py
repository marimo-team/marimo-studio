"""List, create, rename, choose, and remove views."""

from __future__ import annotations

import asyncio
import sys
from functools import partial
from pathlib import Path

import click

from marimo_studio._cli.diagnostics import json_option, run_in_environment
from marimo_studio._cli.environment import (
    include_provider_ids,
    provider_bootstrap_required,
)
from marimo_studio._cli.help import ColoredCommand
from marimo_studio._cli.options import (
    names,
)
from marimo_studio._cli.output import (
    echo_json,
    emit_view_catalog,
    render_starters,
    render_view_setup,
    render_views,
)
from marimo_studio._cli.targets import (
    resolve_environment_target,
    resolve_tools_notebook,
    resolve_workspace,
)
from marimo_studio._composition import require_saved
from marimo_studio._processes.cancellation import run_provider_operation
from marimo_studio._providers.host.identity import DEFAULT_STARTER_ID
from marimo_studio._views.catalog import (
    require_possible_starter,
    starter_settings,
    starters,
)
from marimo_studio._views.create import create_view
from marimo_studio._views.default_view import set_default_view
from marimo_studio._views.overview import overview
from marimo_studio._views.provider_diagnostics import (
    ProviderReport,
    diagnose_providers,
)
from marimo_studio._views.records import Starter, ViewCatalog, ViewChoices
from marimo_studio._views.remove import delete_view
from marimo_studio._views.rename import rename_view
from marimo_studio._workspace.config import load_studio, load_studio_definition


def _stdin_is_interactive() -> bool:
    # Embedded interpreters may run without stdin, and a closed stdin raises.
    try:
        return sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


def _starter_provider_id(starter: str | None) -> str | None:
    if starter is None:
        return None
    provider_id, separator, local_key = starter.rpartition(":")
    distribution, provider_separator, registration = provider_id.partition("/")
    if not (
        separator and local_key and distribution and provider_separator and registration
    ):
        return None
    return provider_id


def _setting_values(
    values: tuple[str, ...], starter: str | None
) -> dict[str, str | bool]:
    switches = (
        {
            setting.key
            for setting in starter_settings(starter or DEFAULT_STARTER_ID)
            if setting.kind == "boolean"
        }
        if values
        else set()
    )
    settings: dict[str, str | bool] = {}
    for value in values:
        key, separator, text = value.partition("=")
        if not separator or not key:
            raise click.BadParameter(
                f"expected KEY=VALUE, got {value!r}", param_hint="--setting"
            )
        if key not in switches:
            settings[key] = text
        elif text in {"true", "false"}:
            settings[key] = text == "true"
        else:
            raise click.BadParameter(
                f"{key} is a switch, so write {key}=true or {key}=false",
                param_hint="--setting",
            )
    return settings


@click.command("list", cls=ColoredCommand)
@names()
@json_option
def list_(notebook: Path | None, json_output: bool) -> None:
    """List a notebook's views."""
    path = resolve_workspace(notebook)
    environment = resolve_environment_target(notebook, path)
    if provider_bootstrap_required(environment):
        raise click.exceptions.Exit(run_in_environment(environment, sys.argv[1:]))
    result = asyncio.run(run_provider_operation(partial(overview, path)))
    if json_output:
        echo_json(result.to_dict())
        return
    render_views(result)


@click.command("starters", cls=ColoredCommand)
@names()
@json_option
def list_starters(notebook: Path | None, json_output: bool) -> None:
    """List what a new view can start from.

    With NOTEBOOK, looks for the tools its environment brings.
    """
    tools = None if notebook is None else resolve_tools_notebook(notebook)

    async def read() -> tuple[tuple[Starter, ...], ProviderReport]:
        return (
            await run_provider_operation(partial(starters, tools)),
            await run_provider_operation(partial(diagnose_providers, notebook=tools)),
        )

    found, providers = asyncio.run(read())
    if json_output:
        echo_json(
            {
                **providers.to_dict(),
                "starters": [starter.to_dict() for starter in found],
            }
        )
        return
    render_starters(found, providers)


@click.command("create", cls=ColoredCommand)
@names("VIEW")
@click.option(
    "--starter",
    default=None,
    metavar="ID",
    help="Start from this example. `view starters` lists them.",
)
@click.option(
    "--title",
    default=None,
    help="Title of the page.",
)
@click.option(
    "--setting",
    "settings",
    multiple=True,
    metavar="KEY=VALUE",
    help="Set one of the starter's settings. Repeat for more.",
)
@click.option(
    "--make-default",
    is_flag=True,
    help="Show this view first.",
)
@click.option("--dry-run", is_flag=True, help="Show what would change.")
@json_option
def create(
    notebook: Path | None,
    view: str,
    starter: str | None,
    title: str | None,
    settings: tuple[str, ...],
    make_default: bool,
    dry_run: bool,
    json_output: bool,
) -> None:
    """Add a view to a notebook.

    \b
    Example:
        marimo-studio view create notebook.py dashboard
    """
    path = resolve_workspace(notebook)
    environment = resolve_environment_target(notebook, path)
    provider_id = _starter_provider_id(starter)
    if starter is not None:
        require_possible_starter(starter)
    if provider_id is not None:
        environment = include_provider_ids(environment, (provider_id,))
    if provider_bootstrap_required(environment):
        raise click.exceptions.Exit(run_in_environment(environment, sys.argv[1:]))
    operation = partial(
        create_view,
        path,
        view,
        starter=starter,
        choices=ViewChoices(title=title, settings=_setting_values(settings, starter)),
        make_default=make_default,
        dry_run=dry_run,
        require_saved=require_saved,
    )
    result = asyncio.run(run_provider_operation(operation))
    if json_output:
        echo_json(result.to_dict())
        return
    render_view_setup(result)


@click.command("remove", cls=ColoredCommand)
@names("VIEW")
@click.option("-y", "--yes", is_flag=True, help="Remove without asking.")
@json_option
def remove(
    notebook: Path | None,
    view: str,
    yes: bool,
    json_output: bool,
) -> None:
    """Remove a view and its files."""
    path = resolve_workspace(notebook)
    load_studio(path).view(view)
    if not yes and (json_output or not _stdin_is_interactive()):
        raise click.UsageError(
            "Pass --yes for machine output or non-interactive input."
        )
    if not yes and not click.confirm(
        f"Remove view {view!r} and its files?",
        default=False,
        err=True,
    ):
        raise click.exceptions.Exit(0)
    studio = asyncio.run(
        run_provider_operation(
            lambda: delete_view(load_studio(path), view, require_saved=require_saved)
        )
    )
    emit_view_catalog(
        ViewCatalog.of(studio),
        view,
        f"Removed {view}.",
        json_output=json_output,
    )


@click.command("rename", cls=ColoredCommand)
@names("VIEW", "NEW_NAME")
@json_option
def rename(
    notebook: Path | None,
    view: str,
    new_name: str,
    json_output: bool,
) -> None:
    """Rename a view."""
    path = resolve_workspace(notebook)
    studio = asyncio.run(
        run_provider_operation(
            lambda: rename_view(
                load_studio(path), view, new_name, require_saved=require_saved
            )
        )
    )
    emit_view_catalog(
        ViewCatalog.of(studio),
        new_name,
        f"Renamed {view} to {new_name}.",
        json_output=json_output,
    )


@click.command("default", cls=ColoredCommand)
@names("VIEW")
@json_option
def default(notebook: Path | None, view: str, json_output: bool) -> None:
    """Show this view first."""
    path = resolve_workspace(notebook)
    studio = asyncio.run(
        run_provider_operation(
            lambda: set_default_view(
                load_studio_definition(path), view, require_saved=require_saved
            )
        )
    )
    emit_view_catalog(
        ViewCatalog.of(studio),
        view,
        f"{view} opens first.",
        json_output=json_output,
    )
