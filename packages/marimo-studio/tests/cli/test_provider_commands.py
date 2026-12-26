from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest
from click import unstyle
from click.testing import CliRunner

from marimo_studio._cli.main import cli
from marimo_studio._providers.host.registry import (
    ProviderCandidate,
    ProviderRegistry,
)
from marimo_studio.errors import ConfigurationError

from ..provider_test_support import EntryPointStub, ProviderStub, candidate


def _registry(monkeypatch: pytest.MonkeyPatch, *candidates: ProviderCandidate) -> None:
    registry = ProviderRegistry(candidates)
    for user in ("provider_diagnostics", "catalog"):
        monkeypatch.setattr(
            f"marimo_studio._views.{user}.provider_registry", lambda: registry
        )


def test_starters_name_the_providers_that_could_not_load(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class ImportFailure(EntryPointStub):
        def load(self) -> object:
            raise ImportError("import failed")

    _registry(
        monkeypatch,
        ProviderCandidate(
            registration="INVALID REGISTRATION",
            distribution="broken-package",
            version="1.0.0",
            entry_point=cast(
                Any, EntryPointStub(ProviderStub("example/malformed", "malformed"))
            ),
        ),
        ProviderCandidate(
            registration="report",
            distribution="import-package",
            version="1.0.0",
            entry_point=cast(
                Any, ImportFailure(ProviderStub("example/import", "default"))
            ),
        ),
        candidate("healthy", ProviderStub("example/healthy", "healthy")),
    )

    human = CliRunner().invoke(cli, ["view", "starters"])
    machine = CliRunner().invoke(cli, ["view", "starters", "--json"])

    assert human.exit_code == machine.exit_code == 0, human.output
    records = unstyle(human.output)
    assert records.index("test-healthy/healthy:healthy") < records.index("unavailable")
    assert "import-package/report\n  unavailable: " in records
    assert "import failed" in records
    assert "INVALID REGISTRATION\n  unavailable: " in records
    payload = json.loads(machine.stdout)
    providers = {item["registration"]: item for item in payload["providers"]}
    assert providers["INVALID REGISTRATION"]["key"] is None
    assert providers["report"]["key"] == "import-package/report"
    assert "import failed" in providers["report"]["error"]
    assert {key: item["loaded"] for key, item in providers.items()} == {
        "INVALID REGISTRATION": False,
        "report": False,
        "healthy": True,
    }
    assert [item["id"] for item in payload["starters"]] == [
        "test-healthy/healthy:healthy"
    ]


def test_a_starter_says_why_its_provider_cannot_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = ProviderStub("example/report", "default")
    provider.availability_error = RuntimeError("availability failed")
    _registry(monkeypatch, candidate("report", provider))

    result = CliRunner().invoke(cli, ["view", "starters"])

    assert result.exit_code == 0, result.output
    assert "unavailable: RuntimeError: availability failed" in unstyle(result.output)


def test_starter_human_output_reports_unavailable_recovery_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from marimo_studio._views.catalog import get_starter
    from marimo_studio.view_providers import ProviderAvailability

    action = "Install marimo-studio[deno] in the Python environment that runs Studio."
    starter = replace(
        get_starter("marimo-studio/react:default"),
        availability=ProviderAvailability(
            False,
            reason="deno-package-missing",
            action=action,
        ),
    )

    def records(_notebook):
        return (starter,)

    monkeypatch.setattr(
        "marimo_studio._cli.commands.view_catalog.starters",
        records,
    )

    result = CliRunner().invoke(cli, ["view", "starters"])

    assert result.exit_code == 0, result.output
    assert unstyle(result.output).count(action) == 1
    assert f"  unavailable: deno-package-missing {action}\n" in unstyle(result.output)


def test_starters_report_a_notebook_with_invalid_metadata(tmp_path: Path) -> None:
    notebook = tmp_path / "analysis.py"
    notebook.write_text(
        "# /// script\n"
        '# dependencies = ["marimo"]\n'
        "#\n"
        "# [tool.pixi.dependencies]\n"
        "# tectonic =\n"
        "# ///\n"
        "import marimo\n"
        "app = marimo.App()\n",
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["view", "starters", str(notebook)])

    assert isinstance(result.exception, ConfigurationError)
    assert "Notebook has invalid PEP 723 metadata" in str(result.exception)
