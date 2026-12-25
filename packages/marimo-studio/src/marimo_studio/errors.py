"""Give expected Studio failures one meaning across every user surface.

Configuration, source, provider, artifact, protocol, runtime, session, and
workspace failures use the same codes and recovery details in the CLI, HTTP
responses, and agent results. These error types also carry CLI exit codes, HTTP
status, whether retrying may succeed, repair hints, and structured details such
as paths, revisions, and available choices.

Callers can render a human explanation and a machine-readable result from the
same failure. Error types may override ``public_message`` when browser text
must differ from diagnostic detail.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path


class MarimoStudioError(Exception):
    """Base class for expected Studio and runtime failures."""

    code = "marimo-studio-error"
    exit_code = 3
    status_code = 500
    transient = False
    public_hint = ""

    def public_message(self) -> str:
        """Return the error text safe to expose through browser routes."""
        return str(self)

    def diagnostic_details(self) -> dict[str, object]:
        """Return structured repair context for CLI diagnostics."""
        return {}


class ConfigurationError(MarimoStudioError):
    """The Studio configuration or notebook is invalid."""

    code = "configuration-error"


class ViewProjectMissingError(ConfigurationError):
    """A view the catalog names has no project folder on disk."""

    code = "view-project-missing"
    status_code = 404

    def __init__(self, name: str, root: Path) -> None:
        super().__init__(f"View {name!r} has no project folder. {root} was removed.")
        self.name = name
        self.root = root
        self.public_hint = (
            f"Run `marimo-studio view create {name}` to start the view again, or "
            "choose another default view with `marimo-studio view default VIEW`."
        )

    def diagnostic_details(self) -> dict[str, object]:
        return {"view": self.name, "path": str(self.root)}


class ReplacedConfigurationError(ConfigurationError):
    """The notebook or view project uses a setting this release replaced.

    ``hint`` names the exact edit, and ``fields`` the replaced settings in
    ``path``.
    """

    code = "replaced-configuration"

    def __init__(
        self, message: str, *, path: Path, fields: tuple[str, ...], hint: str
    ) -> None:
        super().__init__(message)
        self.path = path
        self.fields = fields
        self.public_hint = hint

    def diagnostic_details(self) -> dict[str, object]:
        return {"path": str(self.path), "fields": list(self.fields)}


class BrowserRequirementError(ConfigurationError):
    """The notebook pins a package version the browser runtime cannot install.

    ``conflicts`` pairs each requirement with the version the runtime
    provides.
    """

    code = "browser-requirement-conflict"

    def __init__(
        self,
        message: str,
        *,
        path: Path,
        runtime: str,
        conflicts: tuple[tuple[str, str], ...],
        hint: str,
    ) -> None:
        super().__init__(message)
        self.path = path
        self.runtime = runtime
        self.conflicts = conflicts
        self.public_hint = hint

    def diagnostic_details(self) -> dict[str, object]:
        return {
            "path": str(self.path),
            "runtime": self.runtime,
            "conflicts": [
                {"requirement": requirement, "provided": provided}
                for requirement, provided in self.conflicts
            ],
        }


class NotebookSourceError(ConfigurationError):
    """The saved notebook source is not a readable marimo notebook.

    ``summary`` names the cause for browsers without filesystem paths, and
    ``hint`` names the repair. ``path`` is the notebook and ``line`` the
    one-based line of the first problem, when one line holds it.
    """

    code = "notebook-source-error"

    def __init__(
        self,
        message: str,
        *,
        summary: str,
        hint: str,
        path: Path,
        line: int | None = None,
    ) -> None:
        super().__init__(message)
        self.summary = summary
        self.public_hint = hint
        self.path = path
        self.line = line

    def public_message(self) -> str:
        return self.summary

    def diagnostic_details(self) -> dict[str, object]:
        source: dict[str, object] = {"path": str(self.path)}
        if self.line is not None:
            source["line"] = self.line
        return {"source": source}


class ViewProjectError(ConfigurationError):
    """A provider project or artifact violates the view contract."""

    code = "view-project-error"
    public_hint = "Fix the provider diagnostic, then build the view again."

    def __init__(
        self,
        message: str,
        *,
        source: Path | str | None = None,
        line: int | None = None,
        column: int | None = None,
        hint: str | None = None,
        diagnostic_code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.source = source
        self.line = line
        self.column = column
        self.diagnostic_code = diagnostic_code
        if hint is not None:
            self.public_hint = hint

    def diagnostic_details(self) -> dict[str, object]:
        details: dict[str, object] = (
            {} if self.diagnostic_code is None else {"diagnostic": self.diagnostic_code}
        )
        if self.source is None:
            return details
        source: dict[str, object] = {"path": str(self.source)}
        if self.line is not None:
            source["line"] = self.line
        if self.column is not None:
            source["column"] = self.column
        return {**details, "source": source}


class ProtocolError(ConfigurationError):
    """A Studio protocol record or installed Marimo runtime is incompatible."""

    code = "protocol-error"
    exit_code = 6


class RuntimeTimeoutError(MarimoStudioError):
    """A notebook run and its value reads did not finish within their deadline."""

    code = "runtime-timeout"
    status_code = 504
    public_hint = (
        "Increase runtime_timeout for expected setup work, or fix the notebook "
        "operation that did not finish. The CLI option is --runtime-timeout."
    )


class CapabilityInputError(MarimoStudioError):
    """A capability request contains an invalid field or value."""

    exit_code = 2
    status_code = 400

    def __init__(self, code: str, field: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.field = field

    def diagnostic_details(self) -> dict[str, object]:
        return {"field": self.field}


class DependencyError(ConfigurationError):
    """The notebook environment could not be prepared."""

    code = "dependency-error"
    exit_code = 7

    def __init__(self, message: str, *, hint: str | None = None) -> None:
        super().__init__(message)
        if hint is not None:
            self.public_hint = hint


class SourceNotFoundError(MarimoStudioError):
    """A requested authored view file is unavailable."""

    code = "source-not-found"
    status_code = 404


class SourceEncodingError(MarimoStudioError):
    """An authored view file is not valid UTF-8 text."""

    code = "invalid-source-encoding"
    status_code = 400


class SourceValidationError(MarimoStudioError):
    """Authored source content violates its document contract."""

    code = "invalid-source-content"
    status_code = 400


class SourceTooLargeError(MarimoStudioError):
    """An authored source document exceeds the supported file boundary."""

    code = "source-too-large"
    status_code = 413


class SourceConflictError(MarimoStudioError):
    """An authored view file changed after the browser loaded it."""

    code = "source-conflict"
    status_code = 412

    def __init__(
        self,
        name: str,
        revision: str | None,
        *,
        external_recovery: str | None = None,
    ) -> None:
        super().__init__(f"{name} changed on disk.")
        self.revision = revision
        self.external_recovery = external_recovery

    def diagnostic_details(self) -> dict[str, object]:
        details: dict[str, object] = {}
        if self.revision is not None:
            details["revision"] = self.revision
        if self.external_recovery is not None:
            details["external_recovery"] = self.external_recovery
        return details


class ViewNotFoundError(MarimoStudioError):
    """A requested Studio view does not exist."""

    code = "view-not-found"
    status_code = 404

    def __init__(self, name: str, *, available: tuple[str, ...] = ()) -> None:
        choices = f" Available views: {', '.join(available)}." if available else ""
        super().__init__(f"View {name!r} does not exist.{choices}")
        self.name = name
        self.available = available

    def diagnostic_details(self) -> dict[str, object]:
        return {"view": self.name, "available_views": list(self.available)}


class ProviderNotFoundError(ConfigurationError):
    """A requested view provider is not installed."""

    code = "provider-not-found"
    status_code = 404

    def __init__(self, key: str, *, available: tuple[str, ...] = ()) -> None:
        choices = f" Installed providers: {', '.join(available)}." if available else ""
        super().__init__(f"View provider {key!r} is not installed.{choices}")
        self.key = key
        self.available = available

    def diagnostic_details(self) -> dict[str, object]:
        return {"provider": self.key, "available_providers": list(self.available)}


class StarterNotFoundError(ConfigurationError):
    """A requested view starter is not installed."""

    code = "starter-not-found"
    status_code = 404

    def __init__(self, key: str, *, available: tuple[str, ...] = ()) -> None:
        super().__init__(
            f"Unknown view starter {key!r}. "
            f"Installed starters: {', '.join(available) or 'none'}"
        )
        self.key = key
        self.available = available

    def diagnostic_details(self) -> dict[str, object]:
        return {"starter": self.key, "available_starters": list(self.available)}


class InvalidViewNameError(ConfigurationError):
    """A requested view name breaks the view name rules."""

    code = "invalid-view-name"
    status_code = 400


class PublicationHeldError(ConfigurationError):
    """A publication hold blocks an operation on its view."""

    code = "publication-held"
    status_code = 409

    def __init__(self, view: str, owner: str, expiry: str, next_step: str) -> None:
        super().__init__(
            f"Publication of view {view!r} is held by {owner!r} until {expiry}. "
            f"{next_step}"
        )
        self.view = view
        self.owner = owner
        self.expiry = expiry

    def diagnostic_details(self) -> dict[str, object]:
        return {"view": self.view, "owner": self.owner, "expiry": self.expiry}


class ViewRenameError(MarimoStudioError):
    """A view project could not move to its new name."""

    code = "view-rename-error"
    status_code = 409

    def __init__(self, name: str, new_name: str, reason: str, *, busy: bool) -> None:
        next_step = (
            "Close programs that use its folder, then retry."
            if busy
            else "Resolve that error, then retry."
        )
        super().__init__(
            f"View {name!r} could not move to {new_name!r}: {reason}. The view "
            f"keeps its old name. {next_step}"
        )
        self.name = name
        self.new_name = new_name
        self.reason = reason
        self.transient = busy

    def diagnostic_details(self) -> dict[str, object]:
        return {"view": self.name, "new_name": self.new_name, "reason": self.reason}


class ViewExistsError(MarimoStudioError):
    """A requested Studio view name already identifies a project."""

    code = "view-exists"
    status_code = 409

    def __init__(self, name: str, *, missing_manifest: bool = False) -> None:
        message = (
            f"A view directory named {name!r} exists without required view.toml."
            if missing_manifest
            else f"A view named {name!r} already exists."
        )
        super().__init__(message)
        self.name = name

    def diagnostic_details(self) -> dict[str, object]:
        return {"view": self.name}


class ViewGenerationConflictError(MarimoStudioError):
    """An operation observed an earlier view incarnation."""

    code = "view-generation-conflict"
    status_code = 409
    transient = True
    public_hint = "Reopen the workspace and reacquire the view before retrying."

    def __init__(self, name: str, current_generation: str | None) -> None:
        super().__init__(f"View {name!r} was replaced before the operation.")
        self.name = name
        self.current_generation = current_generation

    def diagnostic_details(self) -> dict[str, object]:
        return {
            "view": self.name,
            "current_generation": self.current_generation,
        }


class WorkspaceMutationError(MarimoStudioError):
    """A workspace mutation needs a fresh read after filesystem recovery."""

    code = "workspace-mutation-incomplete"
    status_code = 409
    transient = True
    public_hint = "Reload the workspace before retrying the operation."

    def __init__(
        self,
        operation: str,
        *,
        recovery: Path | None,
        write_committed: bool,
    ) -> None:
        super().__init__(f"{operation} did not finish cleanly.")
        self.operation = operation
        self.recovery = recovery
        self.write_committed = write_committed

    def diagnostic_details(self) -> dict[str, object]:
        return {
            "operation": self.operation,
            "recovery": str(self.recovery) if self.recovery is not None else None,
            "write_committed": self.write_committed,
        }


class WorkspaceGenerationConflictError(MarimoStudioError):
    """A workspace handle observed an earlier workspace incarnation."""

    code = "workspace-generation-conflict"
    status_code = 409
    transient = True
    public_hint = "Open the workspace again before retrying the operation."

    def __init__(self) -> None:
        super().__init__("The Studio workspace was replaced before the operation.")


class ViewDeletionError(MarimoStudioError):
    """A view removal failed before or during filesystem cleanup."""

    code = "view-deletion-error"

    def __init__(
        self,
        cleanup: Path | None = None,
        *,
        recovery: Path | None = None,
        committed_workspace: object | None = None,
    ) -> None:
        self.cleanup = cleanup
        self.recovery = recovery
        self.committed_workspace = committed_workspace
        if recovery is not None:
            super().__init__(
                "The view could not be removed because its name was recreated. "
                f"The original project is preserved at {recovery}."
            )
        elif cleanup is None:
            super().__init__(
                "The view could not be removed. Its project and default view were "
                "restored."
            )
        else:
            super().__init__(
                "The view was removed, but filesystem cleanup is incomplete at "
                f"{cleanup}."
            )

    def diagnostic_details(self) -> dict[str, object]:
        return {
            "cleanup": str(self.cleanup) if self.cleanup is not None else None,
            "recovery": str(self.recovery) if self.recovery is not None else None,
        }


class ViewInUseError(MarimoStudioError):
    """A view has artifact readers in another process."""

    code = "view-in-use"
    status_code = 409

    public_hint = (
        "A running `marimo-studio open` or `serve` serves the view. Rename or "
        "remove it from that Studio's shell, which works while it serves, or "
        "stop that process, then retry."
    )

    def __init__(self, name: str, processes: tuple[int, ...]) -> None:
        label = "process" if len(processes) == 1 else "processes"
        holders = ", ".join(str(process) for process in processes)
        super().__init__(
            f"View {name!r} is in use by {label} {holders}, which serve"
            f"{'s' if len(processes) == 1 else ''} its published build."
        )
        self.name = name
        self.processes = processes

    def diagnostic_details(self) -> dict[str, object]:
        return {"view": self.name, "processes": list(self.processes)}


class LastViewError(MarimoStudioError):
    """A notebook must retain one Studio view."""

    code = "last-view"
    status_code = 409

    def __init__(self) -> None:
        super().__init__(
            "Studio keeps at least one view, and this is the only one. Create "
            "the replacement view first, then remove this one."
        )


class ExportError(ConfigurationError):
    """A view could not be exported as static files."""

    code = "export-error"

    def __init__(
        self,
        message: str,
        *,
        hint: str = "",
        details: Mapping[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.public_hint = hint
        self.details = dict(details or {})

    def diagnostic_details(self) -> dict[str, object]:
        return dict(self.details)


class BrowserConfigurationTooLargeError(ExportError):
    """The configuration a `browser` host runs a notebook from, with the
    notebook's source, exceeds the bytes a page loads it with."""

    code = "browser-configuration-too-large"

    def __init__(self, size: int, limit: int) -> None:
        super().__init__(
            f"The browser host configuration has {size:,} bytes, above the "
            f"{limit:,}-byte limit",
            hint="Reduce the notebook's source, or move data it embeds to files "
            "it reads.",
            details={"bytes": size, "limit": limit},
        )


class NotebookUnsavedError(MarimoStudioError):
    """A marimo editor holds unsaved changes to a notebook whose script
    header a command would rewrite."""

    code = "notebook-unsaved"
    status_code = 409
    transient = True
    public_hint = "Save the notebook in marimo's editor, then rerun the command."

    def __init__(self, notebook: Path, hosts: tuple[str, ...]) -> None:
        super().__init__(
            f"marimo's editor holds unsaved changes to {notebook.name}. This "
            "command rewrites the notebook's script header, and an editor "
            "started with --watch reloads the file and drops those changes."
        )
        self.notebook = notebook
        self.hosts = hosts

    def diagnostic_details(self) -> dict[str, object]:
        return {"notebook": str(self.notebook), "hosts": list(self.hosts)}


class NoHostRecordError(MarimoStudioError):
    """The marimo command started for a notebook published no host record."""

    code = "no-host-record"
    public_hint = (
        "Pass --marimo a marimo command that serves the host protocol at "
        "/api/marimo/v1. Studio is tested with marimo 0.26.0."
    )

    def __init__(self, command: str, cause: str) -> None:
        super().__init__(
            f"The marimo command `{command}` failed during discovery. {cause}"
        )
        self.command = command
        self.cause = cause

    def diagnostic_details(self) -> dict[str, object]:
        return {"command": self.command, "cause": self.cause}


__all__ = [
    "BrowserConfigurationTooLargeError",
    "CapabilityInputError",
    "ConfigurationError",
    "DependencyError",
    "ExportError",
    "InvalidViewNameError",
    "LastViewError",
    "MarimoStudioError",
    "NoHostRecordError",
    "NotebookSourceError",
    "NotebookUnsavedError",
    "ProtocolError",
    "ProviderNotFoundError",
    "PublicationHeldError",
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
]
