"""Shared fixtures for source change producer tests."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from marimo_studio._providers.host.registry import provider_registry
from marimo_studio._workspace_api import changes as source_changes


class CountingProvider:
    def __init__(self, provider: Any) -> None:
        self._provider = provider
        self.inspections = 0

    def inspect(self, request: Any) -> Any:
        self.inspections += 1
        return self._provider.inspect(request)

    @property
    def source(self) -> Any:
        return self._provider.source

    def provenance(self) -> Any:
        return self._provider.provenance()


def counting_registry(
    monkeypatch: pytest.MonkeyPatch,
    provider_id: str,
) -> CountingProvider:
    provider = CountingProvider(provider_registry().get(provider_id))
    registry = SimpleNamespace(
        get=lambda selected: provider if selected == provider_id else None,
        validate_project=lambda project: project,
    )
    monkeypatch.setattr(source_changes, "provider_registry", lambda: registry)
    return provider
