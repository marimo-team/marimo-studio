from __future__ import annotations

import inspect
import subprocess
import sys
from collections.abc import Callable
from dataclasses import fields
from importlib import resources
from typing import get_type_hints

import click

import marimo_studio
import marimo_studio.authoring as studio_authoring
import marimo_studio.errors as studio_errors
import marimo_studio.view_providers as providers
import marimo_studio.view_providers.testing as provider_testing
from marimo_studio._cli.main import cli

PARITY = (
    (studio_authoring, "doctor", ("doctor",)),
    (studio_authoring.Workspace, "status", ("status",)),
    (studio_authoring.Workspace, "inspect_notebook", ("notebook", "inspect")),
    (studio_authoring.Workspace, "starters", ("starters",)),
    (studio_authoring.Workspace, "create_view", ("view", "create")),
    (studio_authoring.Workspace, "validate", ("validate",)),
    (studio_authoring.View, "inspect", ("view", "inspect")),
    (studio_authoring.View, "read", ("view", "read")),
    (studio_authoring.View, "write", ("view", "write")),
    (studio_authoring.View, "hold_publication", ("view", "hold")),
    (studio_authoring.View, "release_publication", ("view", "release")),
    (studio_authoring.View, "build", ("view", "build")),
    (studio_authoring.Workspace, "export", ("view", "export")),
    (studio_authoring.View, "export", ("view", "export")),
    (studio_authoring.View, "validate", ("validate",)),
    (studio_authoring.View, "make_default", ("view", "default")),
    (studio_authoring.View, "rename", ("view", "rename")),
    (studio_authoring.View, "remove", ("view", "remove")),
)
# Commands that serve the Studio API until interrupted, not authoring steps.
SERVING = frozenset({("demo",), ("open",), ("serve",)})
# Lists what `--attach` can name and what notebooks show now, for a person to
# choose from.
LISTING = {("notebook", "list"), ("notebook", "results")}


def _leaf_paths(
    group: click.Group, prefix: tuple[str, ...] = ()
) -> set[tuple[str, ...]]:
    paths: set[tuple[str, ...]] = set()
    for name, command in group.commands.items():
        path = (*prefix, name)
        if isinstance(command, click.Group):
            paths.update(_leaf_paths(command, path))
        else:
            paths.add(path)
    return paths


def test_python_and_cli_authoring_operations_stay_in_parity() -> None:
    for owner, member, _path in PARITY:
        assert callable(getattr(owner, member))
    assert _leaf_paths(cli) - SERVING - LISTING == {
        path for _owner, _member, path in PARITY
    }


def test_authoring_has_resolvable_annotations() -> None:
    assert (
        get_type_hints(studio_authoring.open_workspace)["return"]
        is studio_authoring.Workspace
    )
    assert (
        get_type_hints(studio_authoring.Workspace.view)["return"]
        is studio_authoring.View
    )
    assert (
        get_type_hints(studio_authoring.View)["workspace"] is studio_authoring.Workspace
    )
    for owner, member, _path in PARITY:
        assert "return" in get_type_hints(getattr(owner, member))


def test_expected_errors_are_public() -> None:
    assert set(studio_errors.__all__) == {
        "CapabilityInputError",
        "ConfigurationError",
        "DependencyError",
        "ExportError",
        "InvalidViewNameError",
        "LastViewError",
        "MarimoStudioError",
        "NoHostRecordError",
        "NotebookUnsavedError",
        "NotebookSourceError",
        "ProtocolError",
        "ProviderNotFoundError",
        "PublicationHeldError",
        "BrowserConfigurationTooLargeError",
        "RuntimeTimeoutError",
        "SourceConflictError",
        "SourceEncodingError",
        "SourceNotFoundError",
        "SourceTooLargeError",
        "SourceValidationError",
        "StarterNotFoundError",
        "ViewDeletionError",
        "ViewExistsError",
        "ViewGenerationConflictError",
        "ViewInUseError",
        "ViewNotFoundError",
        "ViewProjectError",
        "ViewRenameError",
        "WorkspaceGenerationConflictError",
        "WorkspaceMutationError",
    }
    for name in studio_errors.__all__:
        assert issubclass(getattr(studio_errors, name), studio_errors.MarimoStudioError)
    assert studio_errors.ViewDeletionError.code == "view-deletion-error"
    assert studio_errors.ViewInUseError.code == "view-in-use"


def test_package_root_exports_the_notebook_inspection_api() -> None:
    assert set(marimo_studio.__all__) == {
        "NotebookSpec",
        "inspect_notebook",
    }
    assert resources.files("marimo_studio").joinpath("py.typed").is_file()


def test_view_provider_sdk_exports_its_contract() -> None:
    assert set(providers.__all__) == {
        "RUNTIME_MODULE",
        "BuildInput",
        "BuildInputKind",
        "BuildProfile",
        "BuildRequest",
        "BuildResult",
        "CellConfigSpec",
        "CellKind",
        "CellRef",
        "CellSpec",
        "DocumentAccess",
        "InspectionRequest",
        "JsonValue",
        "NotebookSpec",
        "PackagedStarter",
        "ProjectDiagnostic",
        "ProjectInspection",
        "ProjectionKind",
        "ProjectionSite",
        "ProviderAvailability",
        "ProviderCancellation",
        "ProviderCommandError",
        "ProviderCommandResult",
        "ProviderError",
        "ProviderInfo",
        "ProviderRunner",
        "ProviderStarter",
        "Rect",
        "Render",
        "RenderCell",
        "RenderFile",
        "RenderOutput",
        "RenderProvider",
        "RenderRegion",
        "RenderRequest",
        "RenderResult",
        "RenderValue",
        "Representation",
        "SettingChoice",
        "SettingValue",
        "Size",
        "Snippets",
        "SourceDocument",
        "SourceLocation",
        "SourceSpan",
        "StarterCellTarget",
        "StarterContext",
        "StarterMarkers",
        "StarterPlan",
        "StarterSetting",
        "ViewCapability",
        "ViewProject",
        "ViewProvider",
        "copy_inputs",
        "create_starter",
        "find_tool",
        "host_site",
        "html_sites",
        "parse_accept",
        "probe_tool",
        "project_files",
        "project_path",
        "render_page",
        "script_json",
    }
    assert set(provider_testing.__all__) == {
        "CheckedRender",
        "CheckedView",
        "ProviderCheckError",
        "check_provider",
    }


def test_view_provider_hooks_keep_their_parameters() -> None:
    def parameters(function: Callable[..., object]) -> tuple[str, ...]:
        return tuple(inspect.signature(function).parameters)

    assert parameters(providers.ViewProvider.create) == ("self", "starter", "context")
    assert parameters(providers.RenderProvider.render) == ("self", "request")
    assert parameters(providers.html_sites) == ("path", "source")
    assert parameters(providers.host_site) == (
        "tag",
        "attributes",
        "source",
        "offset",
        "nested",
    )


# Providers construct these records positionally, so field order is public.
_RECORD_FIELDS = {
    providers.ProjectionSite: (
        "kind",
        "targets",
        "source",
        "offset",
        "accept",
    ),
    providers.RenderOutput: ("target", "source", "accept"),
    providers.RenderValue: ("target", "source"),
    providers.RenderCell: ("target", "source", "accept"),
    providers.ProjectInspection: (
        "documents",
        "inputs",
        "sites",
        "diagnostics",
        "renders",
    ),
    providers.Render: ("source", "values", "outputs", "cells"),
    providers.ProviderInfo: (
        "title",
        "summary",
        "options",
        "requirement",
        "snippets",
    ),
    providers.ProviderStarter: (
        "key",
        "title",
        "summary",
        "documents",
        "format",
        "icon",
        "preview",
        "homepage",
        "settings",
        "capabilities",
    ),
    providers.StarterSetting: ("key", "label", "help", "default", "choices"),
    providers.BuildRequest: (
        "project",
        "inspection",
        "inputs",
        "project_revision",
        "profile",
        "staging_root",
        "template_root",
        "work_root",
        "cache_root",
        "cancellation",
        "runner",
        "command_timeout",
    ),
    providers.RenderRequest: (
        "source",
        "template_root",
        "values",
        "outputs",
        "cells",
        "output_root",
        "cancellation",
        "runner",
        "command_timeout",
    ),
    providers.BuildResult: ("document", "diagnostics", "output_sizes"),
    providers.RenderResult: ("files", "main", "preview", "diagnostics", "regions"),
    providers.StarterCellTarget: ("cell", "target"),
    providers.StarterContext: (
        "view_name",
        "notebook_name",
        "notebook",
        "cell_targets",
        "title",
        "settings",
    ),
    providers.StarterPlan: ("files", "cell_targets"),
    providers.CellConfigSpec: ("column", "disabled", "hide_code"),
    providers.CellSpec: (
        "ref",
        "index",
        "kind",
        "name",
        "source",
        "code_sha256",
        "preview",
        "definitions",
        "references",
        "upstream",
        "downstream",
        "config",
        "may_display_output",
        "markdown",
        "code",
    ),
    providers.NotebookSpec: ("path", "revision", "cells", "app_config"),
}


def test_view_provider_records_keep_their_field_order() -> None:
    actual = {
        record: tuple(field.name for field in fields(record))
        for record in _RECORD_FIELDS
    }
    assert actual == _RECORD_FIELDS


_IMPORT_AUDIT = """
import sys
import threading

import agent_plugins


def unavailable(*args, **kwargs):
    raise AssertionError("Importing Studio started runtime or resource activation")


def audit(event, args):
    if event in {"socket.connect", "socket.bind", "subprocess.Popen", "os.system"}:
        unavailable()


sys.addaudithook(audit)
threading.Thread.start = unavailable
read, locate = agent_plugins.read, agent_plugins.locate
agent_plugins.read = agent_plugins.locate = unavailable
import marimo_studio
import marimo_studio.authoring
agent_plugins.read, agent_plugins.locate = read, locate
import marimo_studio.errors
import marimo_studio.view_providers
import marimo_studio.view_providers.testing
"""


def test_importing_the_public_modules_starts_no_runtime() -> None:
    completed = subprocess.run(
        [sys.executable, "-c", _IMPORT_AUDIT],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
