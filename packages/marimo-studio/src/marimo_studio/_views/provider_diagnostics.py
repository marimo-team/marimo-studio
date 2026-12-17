"""Inspect installed provider registrations with a notebook's tools."""

from dataclasses import dataclass
from pathlib import Path

from marimo_studio._providers.host.registry import (
    ProviderDiagnostic,
    provider_registry,
)
from marimo_studio._workspace.tools import notebook_tools
from marimo_studio.errors import ConfigurationError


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
    provider: str | None = None, notebook: Path | None = None
) -> ProviderReport:
    """Return finalized provider diagnostics, optionally for one key.

    With ``notebook``, availability includes the tools its pixi metadata
    declares.
    """
    with notebook_tools(notebook):
        records = provider_registry().diagnostics()
    selected = tuple(
        record
        for record in records
        if provider is None or record.provider_key == provider
    )
    if provider is not None and not selected:
        raise ConfigurationError(f"Unknown view provider {provider!r}")
    return ProviderReport(selected)
