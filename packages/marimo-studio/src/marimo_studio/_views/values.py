"""The values and rules a view project's `view.toml` declares.

`load_values` loads `[values.NAME]` entries and `rules` for the implicit
notebook or one named source, including the Python files they reference.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from marimo_studio._host.values import (
    VALUES_INVALID,
    DeclarationError,
    Values,
    load_declarations,
)
from marimo_studio._providers.host._shapes import MANIFEST_PATH
from marimo_studio.errors import ViewProjectError
from marimo_studio.view_providers import ProjectDiagnostic, SourceLocation

VALUES_HINT = (
    "Fix the value and rule declarations in view.toml, then build the view again."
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


def load_values(
    root: Path, declaration: Mapping[str, object], *, notebook: str | None = None
) -> Values:
    """Load declarations and the files they reference in the view directory."""
    try:
        return load_declarations(root, declaration)
    except DeclarationError as error:
        prefix = "" if notebook is None else f"sources.{notebook}."
        raise ValuesError(f"{prefix}{error}") from None
