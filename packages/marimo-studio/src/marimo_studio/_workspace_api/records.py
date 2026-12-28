"""Build the workspace API's records from Studio's workspace, views, and
providers."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from marimo_studio._protocol import workspace
from marimo_studio._providers.host.registry import (
    ProviderDiagnostic,
    provider_registry,
)
from marimo_studio._views.records import Starter, ViewDocument
from marimo_studio._workspace.config import discover_studio_definition
from marimo_studio._workspace.generation import unconfigured_catalog_generation
from marimo_studio._workspace.locations import default_view_root
from marimo_studio._workspace.models import StudioDefinition, StudioWorkspace
from marimo_studio.errors import ConfigurationError, MarimoStudioError
from marimo_studio.view_providers import (
    ProjectDiagnostic,
    ProviderAvailability,
    SourceDocument,
    StarterSetting,
    ViewProject,
)


def page_url(name: str) -> str:
    """The path of a view's page on the gateway."""
    return f"/{quote(name)}/"


# Configuration values arrive as TOML document strings, which subclass `str`.
# Records carry plain strings, which the wire encoder accepts.


def workspace_of(
    path: Path, studio: StudioWorkspace | None, editor: str | None
) -> workspace.Workspace:
    """The workspace `path` names, configured as `studio` says or without
    views, whose marimo editor `editor` opens."""
    if studio is not None:
        return _workspace_record(
            path, studio, studio.catalog_generation, editor, studio.default_view
        )
    try:
        definition = discover_studio_definition(path)
    except ConfigurationError:
        definition = None
    if definition is not None:
        return _workspace_record(path, definition, definition.config_generation, editor)
    return workspace.Workspace(
        notebook=str(path),
        editor=editor,
        etag=workspace.Etag(unconfigured_catalog_generation(path)),
        default_view=None,
        view_root=_relative(path, default_view_root(path)),
    )


def _workspace_record(
    path: Path,
    definition: StudioDefinition,
    etag: str,
    editor: str | None,
    default_view: str | None = None,
) -> workspace.Workspace:
    return workspace.Workspace(
        notebook=str(path),
        editor=editor,
        etag=workspace.Etag(str(etag)),
        default_view=None
        if default_view is None
        else workspace.ViewName(str(default_view)),
        view_root=_relative(path, definition.view_root),
    )


def _relative(path: Path, root: Path) -> str:
    try:
        return Path(os.path.relpath(root, path.parent)).as_posix()
    except ValueError:
        # Windows paths on different drives have no relative form.
        return root.as_posix()


def view_record(
    studio: StudioWorkspace, name: str, revision: str | None
) -> workspace.View:
    """The view `name` of `studio`, serving `revision`."""
    return workspace.View(
        name=workspace.ViewName(str(name)),
        etag=workspace.Etag(str(studio.view_generations[name])),
        provider=workspace.ProviderKey(str(studio.views[name].provider)),
        default=studio.default_view == name,
        url=page_url(name),
        revision=None if revision is None else workspace.ViewRevision(revision),
    )


def document_id(view: str, path: PurePosixPath) -> workspace.DocumentId:
    return workspace.DocumentId(f"{view}/{path.as_posix()}")


def document_record(
    view: str, spec: SourceDocument, revision: str | None
) -> workspace.Document:
    return workspace.Document(
        id=document_id(view, spec.path),
        view=workspace.ViewName(view),
        path=workspace.DocumentPath(spec.path.as_posix()),
        language=spec.language,
        access=spec.access,
        label=spec.label,
        revision=None if revision is None else workspace.Etag(revision),
    )


def content_record(
    view: str, document: ViewDocument, label: str | None
) -> workspace.DocumentContent:
    return workspace.DocumentContent(
        id=document_id(view, document.path),
        view=workspace.ViewName(view),
        path=workspace.DocumentPath(document.path.as_posix()),
        language=document.language,
        access=document.access,
        label=label,
        revision=workspace.Etag(document.revision),
        content=document.content,
    )


def diagnostic_record(diagnostic: ProjectDiagnostic) -> workspace.Diagnostic:
    source = diagnostic.source
    return workspace.Diagnostic(
        code=diagnostic.code,
        severity=diagnostic.severity,
        message=diagnostic.message,
        hint=diagnostic.hint,
        source=(
            None
            if source is None
            else workspace.SourceLocation(
                path=source.path.as_posix(),
                line=max(1, source.line),
                column=max(1, source.column),
            )
        ),
    )


def error_diagnostic(error: MarimoStudioError | OSError) -> ProjectDiagnostic:
    """The diagnostic that reports `error` where a provider reported none."""
    if isinstance(error, MarimoStudioError):
        return ProjectDiagnostic(
            code=error.code,
            severity="error",
            message=error.public_message(),
            hint=error.public_hint,
        )
    return ProjectDiagnostic(
        code="view-build-failed", severity="error", message=str(error)
    )


def _availability(availability: ProviderAvailability) -> workspace.Availability:
    return workspace.Availability(
        available=availability.available,
        version=availability.version,
        reason=availability.reason,
        action=availability.action,
    )


def provider_record(provider: ProviderDiagnostic) -> workspace.Provider | None:
    """The record of a provider that loaded, or None for one that did not."""
    info = provider.info
    if provider.provider_key is None or info is None or provider.error is not None:
        return None
    return workspace.Provider(
        key=workspace.ProviderKey(provider.provider_key),
        title=info.title,
        summary=info.summary,
        requirement=info.requirement,
        availability=_availability(
            provider.availability or ProviderAvailability(available=False)
        ),
    )


def snippet_records(
    views: Mapping[str, ViewProject],
) -> tuple[workspace.Snippets, ...]:
    """What shows a result in each of `views`. It leaves out a view whose
    provider is not installed or cannot be loaded."""
    records = []
    for name, project in views.items():
        try:
            snippets = provider_registry().get(project.provider).info.snippets
        except ConfigurationError:
            continue
        records.append(
            workspace.Snippets(
                view=str(name), variable=snippets.variable, cell=snippets.cell
            )
        )
    return tuple(records)


def _setting(
    setting: StarterSetting,
) -> workspace.BooleanSetting | workspace.ChoiceSetting | workspace.TextSetting:
    if isinstance(setting.default, bool):
        return workspace.BooleanSetting(
            key=setting.key,
            label=setting.label,
            help=setting.help,
            default=setting.default,
        )
    if setting.choices:
        return workspace.ChoiceSetting(
            key=setting.key,
            label=setting.label,
            help=setting.help,
            default=setting.default,
            choices=tuple(
                workspace.SettingChoice(value=choice.value, label=choice.label)
                for choice in setting.choices
            ),
        )
    return workspace.TextSetting(
        key=setting.key, label=setting.label, help=setting.help, default=setting.default
    )


def starter_record(starter: Starter) -> workspace.Starter:
    return workspace.Starter(
        id=workspace.StarterId(starter.id),
        title=starter.title,
        summary=starter.summary,
        provider=workspace.ProviderKey(starter.provider),
        documents=tuple(
            workspace.DocumentPath(path.as_posix()) for path in starter.documents
        ),
        availability=_availability(starter.availability),
        format=starter.format,
        icon=starter.icon,
        preview=None if starter.preview is None else workspace.Etag(starter.preview),
        homepage=starter.homepage,
        requirement=starter.requirement,
        settings=tuple(_setting(setting) for setting in starter.settings),
    )
