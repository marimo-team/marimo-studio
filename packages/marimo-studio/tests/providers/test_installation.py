"""Protect the command Studio gives for a provider's missing requirement."""

from __future__ import annotations

import sys
from importlib.metadata import PackageNotFoundError, version
from typing import Any, cast

import pytest

import marimo_studio._providers.host.installation as installation
from marimo_studio._providers.host.registry import ProviderRegistry
from marimo_studio.view_providers import ProviderAvailability

from ..provider_test_support import ProviderStub, candidate


@pytest.fixture
def released(monkeypatch: pytest.MonkeyPatch) -> None:
    """Studio installed from a release, as `uvx` or pip install it."""
    monkeypatch.setattr(installation, "_editable", lambda _name: None)
    monkeypatch.setattr(installation, "version", lambda _name: "0.4.3")


@pytest.mark.usefixtures("released")
def test_studio_started_through_uv_restarts_with_the_extra(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("UV", "/usr/local/bin/uv")
    monkeypatch.setattr(
        sys, "argv", ["/tmp/env/bin/marimo-studio", "open", "forecast.py"]
    )

    action = installation.install_action("marimo-studio[deno]")

    assert action == (
        "Restart Studio with marimo-studio[deno]: "
        "`uvx --from 'marimo-studio[deno]==0.4.3' marimo-studio open forecast.py`"
    )


@pytest.mark.usefixtures("released")
def test_studio_in_an_environment_installs_the_extra_there(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("UV", raising=False)
    monkeypatch.setattr(sys, "argv", ["/env/bin/marimo", "edit", "forecast.py"])

    action = installation.install_action("marimo-studio[typst]")

    assert action.startswith(
        "Install marimo-studio[typst] in the Python environment that runs Studio, "
        "then restart Studio: "
    )
    assert "-m pip install 'marimo-studio[typst]==0.4.3'`" in action
    assert sys.executable in action


def test_an_unavailable_provider_whose_requirement_is_missing_gives_the_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "marimo_studio._providers.host.registry.install_action",
        lambda value: f"Add {value}.",
    )
    provider = ProviderStub("example/deno", "default")
    cast(Any, provider).availability = lambda: ProviderAvailability(
        False, reason="The deno Python package is not installed.", action="Install it."
    )
    registry = ProviderRegistry(
        (candidate("deno", provider, distribution="marimo-studio"),),
        {"marimo-studio/deno": "marimo-studio[no-such-extra]"},
    )

    availability = registry.get(registry.ids[0]).availability()

    assert availability.reason == "The deno Python package is not installed."
    assert availability.action == "Add marimo-studio[no-such-extra]."


def test_an_unavailable_provider_whose_requirement_is_installed_keeps_its_action() -> (
    None
):
    provider = ProviderStub("example/quarto", "default")
    cast(Any, provider).availability = lambda: ProviderAvailability(
        False, reason="Studio cannot find the quarto command.", action="Install Quarto."
    )
    registry = ProviderRegistry(
        (candidate("quarto", provider, distribution="marimo-studio"),),
        {"marimo-studio/quarto": "marimo-studio"},
    )

    assert registry.get(registry.ids[0]).availability().action == "Install Quarto."


@pytest.mark.supported_python
def test_installed_external_extra_requires_bootstrap() -> None:
    assert not installation.requirement_installed(
        f"packaging[provider]=={version('packaging')}"
    )


@pytest.mark.deno
def test_installed_deno_extra_checks_its_exact_dependency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio_version = version("marimo-studio")
    assert installation.requirement_installed(f"marimo-studio[deno]=={studio_version}")
    installed_version = installation.version

    def mismatched_deno(distribution: str) -> str:
        if distribution == "deno":
            return "0"
        return installed_version(distribution)

    monkeypatch.setattr(installation, "version", mismatched_deno)

    assert not installation.requirement_installed(
        f"marimo-studio[deno]=={studio_version}"
    )


@pytest.mark.deno
def test_installed_recommended_extra_checks_the_extras_it_includes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    studio_version = version("marimo-studio")
    installed_version = installation.version

    def without_deno(distribution: str) -> str:
        if distribution == "deno":
            raise PackageNotFoundError(distribution)
        return installed_version(distribution)

    monkeypatch.setattr(installation, "version", without_deno)

    assert not installation.requirement_installed(
        f"marimo-studio[recommended]=={studio_version}"
    )
