"""Build a view, and inspect, read, and write its files."""

from __future__ import annotations

import asyncio
import sys
from functools import partial
from pathlib import Path
from typing import BinaryIO, cast

import click

from marimo_studio._cli.activity import provider_downloads
from marimo_studio._cli.diagnostics import (
    diagnostics,
    json_option,
    run_in_environment,
)
from marimo_studio._cli.environment import (
    EnvironmentTarget,
    provider_bootstrap_required,
)
from marimo_studio._cli.help import ColoredCommand
from marimo_studio._cli.input import read_source_input
from marimo_studio._cli.options import (
    names,
    owner_generation_type,
)
from marimo_studio._cli.output import (
    echo_json,
    render_document_write,
    render_view_document,
    render_view_inspection,
)
from marimo_studio._cli.print import yellow
from marimo_studio._cli.targets import resolve_environment_target, resolve_workspace
from marimo_studio._processes.cancellation import run_provider_operation
from marimo_studio._views.build import build_view
from marimo_studio._views.inspect import inspect_notebook_view
from marimo_studio._views.sources import (
    admit_source_owner,
    read_document_with_owner,
    source_path,
    write_document_with_owner,
)
from marimo_studio._workspace.config import load_studio_definition
from marimo_studio._workspace.locations import studio_command
from marimo_studio._workspace.project_manifest import (
    VIEW_MANIFEST_PATH,
    load_view_project,
)
from marimo_studio._workspace.view_owners import PresentViewOwner
from marimo_studio.errors import (
    ConfigurationError,
    SourceConflictError,
    ViewGenerationConflictError,
    WorkspaceGenerationConflictError,
)
from marimo_studio.view_providers import BuildProfile


def _bootstrap_provider_environment(environment: EnvironmentTarget) -> None:
    if provider_bootstrap_required(environment):
        raise click.exceptions.Exit(run_in_environment(environment, sys.argv[1:]))


def _manifest_unreadable(path: Path, view: str) -> bool:
    definition = load_studio_definition(path)
    try:
        load_view_project(definition.view_root / view, locations=definition.locations)
    except ConfigurationError:
        return True
    return False


@click.command("build", cls=ColoredCommand)
@names("VIEW")
@click.option(
    "--profile",
    type=click.Choice(("development", "production")),
    default="development",
    show_default=True,
    help="Build for editing or for readers.",
)
@json_option
def build(notebook: Path | None, view: str, profile: str, json_output: bool) -> None:
    """Build a view's page. `open`, `serve`, and `export` build as needed."""
    path = resolve_workspace(notebook)
    _bootstrap_provider_environment(resolve_environment_target(notebook, path))
    with provider_downloads(diagnostics(), view):
        result = asyncio.run(
            build_view(path, view, profile=cast(BuildProfile, profile))
        )
    if json_output:
        echo_json(result.to_dict())
        return
    click.echo(f"Built {result.view}.")
    for issue in result.issues:
        if issue.severity == "warning":
            click.echo(f"{yellow('warning')}[{issue.code}]: {issue.message}")


@click.command("inspect", cls=ColoredCommand)
@names("VIEW")
@json_option
def inspect(
    notebook: Path | None,
    view: str,
    json_output: bool,
) -> None:
    """Show a view's files, problems, and last build."""
    workspace = resolve_workspace(notebook)
    environment = resolve_environment_target(notebook, workspace)
    try:
        _bootstrap_provider_environment(environment)
    except ConfigurationError:
        # A view.toml that fails to load names no provider to install, and
        # inspection reports it as a repair record from this environment.
        if not _manifest_unreadable(workspace, view):
            raise
    result = asyncio.run(inspect_notebook_view(workspace, view))
    if json_output:
        echo_json(result.to_dict())
        return
    render_view_inspection(result)


@click.command("read", cls=ColoredCommand)
@names("VIEW", "PATH")
@json_option
def read(
    notebook: Path | None,
    view: str,
    path: str,
    json_output: bool,
) -> None:
    """Print one of a view's files.

    --json adds the revision and generations that `view write` takes.
    """
    workspace = resolve_workspace(notebook)
    document_path = source_path(path)
    environment = resolve_environment_target(notebook, workspace)
    if document_path != VIEW_MANIFEST_PATH:
        _bootstrap_provider_environment(environment)
    operation = partial(read_document_with_owner, workspace, view, document_path)
    snapshot = asyncio.run(run_provider_operation(operation))
    if json_output:
        echo_json({"schema": 1, **snapshot.to_dict()})
        return
    render_view_document(snapshot.document)


@click.command("write", cls=ColoredCommand)
@names("VIEW", "PATH")
@click.option(
    "--expected-revision",
    required=True,
    metavar="REVISION",
    help="`revision` from `view read --json`.",
)
@click.option(
    "--catalog-generation",
    required=True,
    type=owner_generation_type,
    metavar="GENERATION",
    help="`catalog_generation` from `view read --json`.",
)
@click.option(
    "--view-generation",
    required=True,
    type=owner_generation_type,
    metavar="GENERATION",
    help="`view_generation` from `view read --json`.",
)
@click.option(
    "--from",
    "source",
    required=True,
    type=click.File("rb"),
    metavar="FILE|-",
    help="File with the new text, or '-' for stdin.",
)
@json_option
def write(
    notebook: Path | None,
    view: str,
    path: str,
    expected_revision: str,
    catalog_generation: str,
    view_generation: str,
    source: BinaryIO,
    json_output: bool,
) -> None:
    """Replace one of a view's files, unless it changed since `view read`."""
    workspace = resolve_workspace(notebook)
    document_path = source_path(path)
    environment = resolve_environment_target(notebook, workspace)
    try:
        admit_source_owner(
            workspace,
            view,
            expected_catalog_generation=catalog_generation,
            expected_generation=view_generation,
        )
        if document_path != VIEW_MANIFEST_PATH:
            _bootstrap_provider_environment(environment)
        operation = partial(
            write_document_with_owner,
            workspace,
            view,
            document_path,
            read_source_input(source),
            expected_revision=expected_revision,
            owner=PresentViewOwner(catalog_generation, view_generation),
        )
        written = asyncio.run(run_provider_operation(operation))
    except (
        SourceConflictError,
        ViewGenerationConflictError,
        WorkspaceGenerationConflictError,
    ) as error:
        read = studio_command(
            "view", "read", workspace, view, document_path.as_posix(), "--json"
        )
        error.public_hint = (
            f"Run `{read}` for the current revision and generations, then write again."
        )
        raise
    document = written.document
    if json_output:
        echo_json(
            {
                "schema": 1,
                "path": document.path.as_posix(),
                "revision": document.revision,
                "catalog_generation": written.catalog_generation,
                "view_generation": written.view_generation,
            }
        )
        return
    render_document_write(document)
