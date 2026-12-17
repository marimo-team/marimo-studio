"""Command-line options for the distribution tests that `scripts/package.ts` runs."""

from __future__ import annotations

from pathlib import Path

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("distribution")
    group.addoption(
        "--distributions",
        type=Path,
        help="Directory that holds the built wheel and source distribution.",
    )
    group.addoption(
        "--expected-version",
        help="Version that the installed marimo-studio must report.",
    )
    group.addoption(
        "--studio-wheel",
        type=Path,
        help="The marimo-studio wheel under test.",
    )
    group.addoption(
        "--provider-wheel",
        type=Path,
        help="The wheel of the external provider in apps/e2e/fixtures-provider.",
    )
    group.addoption(
        "--export-wheel",
        type=Path,
        help="The marimo-export wheel that uv.lock pins.",
    )


def _option(request: pytest.FixtureRequest, name: str) -> object:
    value = request.config.getoption(name)
    if value is None:
        raise pytest.UsageError(f"{name} is required")
    return value


@pytest.fixture(scope="session")
def dist(request: pytest.FixtureRequest) -> Path:
    return Path(str(_option(request, "--distributions")))


@pytest.fixture(scope="session")
def expected_version(request: pytest.FixtureRequest) -> str:
    return str(_option(request, "--expected-version"))


@pytest.fixture(scope="session")
def studio_wheel(request: pytest.FixtureRequest) -> Path:
    return Path(str(_option(request, "--studio-wheel")))


@pytest.fixture(scope="session")
def provider_wheel(request: pytest.FixtureRequest) -> Path:
    return Path(str(_option(request, "--provider-wheel")))


@pytest.fixture(scope="session")
def export_wheel(request: pytest.FixtureRequest) -> Path:
    return Path(str(_option(request, "--export-wheel")))
