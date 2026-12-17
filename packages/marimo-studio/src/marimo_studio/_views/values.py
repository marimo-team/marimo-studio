"""The values and rules a view project's `view.toml` declares.

`load_values` reads `[values.NAME]` entries and `rules` with the sources of
the files they name, as a build publishes them. `_host.values` describes the
entries.
"""

from __future__ import annotations

from pathlib import Path

from marimo_studio._host.values import (
    VALUES_INVALID,
    DeclarationError,
    Values,
    load_declarations,
)
from marimo_studio._providers.host._shapes import MANIFEST_PATH
from marimo_studio._workspace.toml import read_toml
from marimo_studio.errors import ViewProjectError
from marimo_studio.view_providers import ProjectDiagnostic, SourceLocation

VALUES_HINT = (
    "Fix the [values] entries and rules in view.toml, then build the view again."
)


class ValuesError(ViewProjectError):
    """`view.toml` declares values or rules a read cannot use."""

    code = VALUES_INVALID

    def __init__(self, message: str) -> None:
        self.location = SourceLocation(MANIFEST_PATH, 1, 1)
        super().__init__(
            f"{MANIFEST_PATH}: {message}",
            source=MANIFEST_PATH.as_posix(),
            line=1,
            column=1,
            hint=VALUES_HINT,
        )
        self.summary = message

    @property
    def diagnostic(self) -> ProjectDiagnostic:
        return ProjectDiagnostic(
            self.code, "error", self.summary, self.public_hint, self.location
        )


def load_values(root: Path) -> Values:
    """The values and rules the `view.toml` of the view project at `root`
    declares. Raises `ValuesError` for an entry a read cannot use."""
    try:
        return load_declarations(root, read_toml(root / MANIFEST_PATH.name))
    except DeclarationError as error:
        raise ValuesError(str(error)) from None
