"""Run one render of a published view, and describe the files it made."""

from __future__ import annotations

import shutil
from collections.abc import Mapping
from functools import partial
from pathlib import Path, PurePosixPath
from urllib.parse import quote

import msgspec

from marimo_studio._artifacts.records import ViewArtifact
from marimo_studio._processes.cancellation import current_provider_cancellation
from marimo_studio._processes.operation import ProviderCancellation
from marimo_studio._protocol import workspace
from marimo_studio._providers.host.registry import provider_registry
from marimo_studio._renders.capture import Inputs
from marimo_studio._views.records import DiagnosticsError
from marimo_studio._views.renders import RenderBundle, renderer_missing, run_render
from marimo_studio._workspace.tools import notebook_tools
from marimo_studio._workspace_api.port import Views
from marimo_studio._workspace_api.records import diagnostic_record
from marimo_studio.errors import MarimoStudioError
from marimo_studio.view_providers import JsonValue, ProjectDiagnostic
from marimo_studio.view_providers._artifact_sites import read_sites

RENDERS_PATH = "/_studio/renders/"
"""The path below a view's root that serves rendered files, as
`<bundle id>/<file path>`."""


def render_files(
    views: Views,
    artifact: ViewArtifact,
    template: Path,
    source: PurePosixPath,
    values: Mapping[str, JsonValue],
    inputs: Inputs,
    destination: Path,
) -> RenderBundle:
    """Render `source` of `artifact` from a private copy of its `template` into
    the new directory `destination`. `values` are the canonical values of
    `inputs`. Runs the provider, so call it through `run_provider_operation`.

    Raises `DiagnosticsError` when the render fails.
    """
    cancellation = current_provider_cancellation() or ProviderCancellation()
    try:
        renderer = provider_registry().get(artifact.provider.key)
        if not renderer.can_render:
            raise DiagnosticsError((renderer_missing(),))
        with notebook_tools(views.tools(_tools_source(artifact, source))):
            return run_render(
                renderer,
                partial(shutil.copytree, template, copy_function=shutil.copyfile),
                source,
                read_sites(artifact.sites, source),
                values,
                inputs.outputs,
                inputs.cells,
                cancellation,
                destination,
            )
    except MarimoStudioError as error:
        if cancellation.cancelled or isinstance(error, DiagnosticsError):
            raise
        raise DiagnosticsError(
            (
                ProjectDiagnostic(
                    "render-failed",
                    "error",
                    str(error),
                    f"Fix {source}, then save it to render again.",
                ),
            )
        ) from error


def _tools_source(artifact: ViewArtifact, render: PurePosixPath) -> str | None:
    """The notebook whose environment a render runs in: the only one it reads,
    or None for the tools of the view itself."""
    read = artifact.renders[render] or tuple(artifact.sources)
    return read[0] if len(read) == 1 else None


def bundle_record(bundle: RenderBundle, inputs: Inputs) -> workspace.RenderBundle:
    """The wire record of a stored bundle and the inputs it rendered. File
    URLs resolve against the view's root."""
    base = RENDERS_PATH.removeprefix("/") + bundle.id
    return workspace.RenderBundle(
        id=workspace.BundleId(bundle.id),
        main=bundle.main.as_posix(),
        preview=None if bundle.preview is None else bundle.preview.as_posix(),
        files=tuple(
            workspace.RenderFile(
                path=item.path.as_posix(),
                media_type=item.media_type,
                size=item.size,
                url=f"{base}/{quote(item.path.as_posix())}",
            )
            for item in bundle.files
        ),
        regions=tuple(
            msgspec.convert(region.to_dict(), workspace.RenderRegion)
            for region in bundle.regions
        ),
        warnings=tuple(diagnostic_record(item) for item in bundle.warnings),
        absent=inputs.absent,
        reads=inputs.reads,
    )
