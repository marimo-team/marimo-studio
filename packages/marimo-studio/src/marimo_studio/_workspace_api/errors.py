"""Failures of workspace API operations that carry the current state.

A stale precondition answers with the record as it now is, so each error
here wraps one of Studio's conflict errors with that record.
"""

from __future__ import annotations

from marimo_studio._protocol import workspace
from marimo_studio.errors import MarimoStudioError


class StaleDocument(MarimoStudioError):
    """The document changed since the client read the revision it sent."""

    code = "source-conflict"
    status_code = 412

    def __init__(self, message: str, current: workspace.DocumentContent | None) -> None:
        super().__init__(message)
        self.current = current


class StaleView(MarimoStudioError):
    """The view changed since the client read the etag it sent."""

    code = "view-generation-conflict"
    status_code = 412

    def __init__(self, message: str, current: workspace.View | None) -> None:
        super().__init__(message)
        self.current = current


class StaleWorkspace(MarimoStudioError):
    """The workspace changed since the client read the etag it sent."""

    code = "workspace-generation-conflict"
    status_code = 412

    def __init__(self, message: str, current: workspace.Workspace) -> None:
        super().__init__(message)
        self.current = current


class ReadOnlyDocument(MarimoStudioError):
    """The view's provider lists the document as read-only."""

    code = "source-read-only"
    status_code = 403
