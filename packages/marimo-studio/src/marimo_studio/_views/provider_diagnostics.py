"""Inspect installed provider registrations with a notebook's tools."""

from dataclasses import dataclass
from pathlib import Path

from marimo_studio._providers.host.registry import (
    ProviderDiagnostic,
    provider_registry,
)
from marimo_studio._workspace.tools import notebook_tools


@dataclass(frozen=True)
class ProviderReport:
    """Describe installed provider registrations and their availability."""

    providers: tuple[ProviderDiagnostic, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": 1,
            "providers": [provider.to_dict() for provider in self.providers],
        }


def diagnose_providers(
    notebook: Path | None = None,
) -> ProviderReport:
    """Return the state of every installed provider.

    With ``notebook``, availability includes the tools its pixi metadata
    declares.
    """
    with notebook_tools(notebook):
        records = provider_registry().diagnostics()
    return ProviderReport(records)
