"""Protect the build budget and the download limit of provider commands.

A provider marks the commands that download its dependencies. Those spend the
download limit, and every other command spends the build budget, so a slow
first download leaves the build its whole budget while a build that never
finishes still stops within that budget.
"""

from __future__ import annotations

import sys
import time
from dataclasses import replace
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any

import pytest

import marimo_studio._processes.provider_runner as provider_runner_module
import marimo_studio._providers.host.registry as providers_module
import marimo_studio._views.build as build_module
from marimo_studio._artifacts.repository import read_artifact_state
from marimo_studio._processes.cancellation import (
    ProviderActivity,
    ProviderOperationControl,
    observe_provider_activity,
    provider_cancellation,
)
from marimo_studio._processes.provider_runner import create_provider_runner
from marimo_studio._providers.host.registry import ProviderCandidate, ProviderRegistry
from marimo_studio._views.build import build_view_project_sync
from marimo_studio._workspace.config import load_studio
from marimo_studio._workspace.project_manifest import encode_view_manifest
from marimo_studio.errors import ViewProjectError
from marimo_studio.view_providers import (
    BuildRequest,
    BuildResult,
    JsonValue,
    ProviderCommandError,
    ViewProject,
)

from ..app_helpers import configured
from ..process_test_support import kill_survivors, wait_until_dead
from ..provider_test_support import ProviderStub, inspection, provider_build_request

pytestmark = pytest.mark.native_process

# The build budget the tests give a request, and how long a slow download takes.
_BUDGET = 1.5
_SLOW_DOWNLOAD = 3.0


def _python(code: str) -> list[str]:
    return [sys.executable, "-c", code]


class _SlowDownloadProvider(ProviderStub):
    """Download for `delay` seconds, then build in a moment."""

    def build(self, request: BuildRequest) -> BuildResult:
        delay = float(str(request.project.options["delay"]))
        request.runner.run(
            _python(f"import time; time.sleep({delay})"),
            cwd=request.project.root,
            downloads=True,
        )
        request.runner.run(_python("pass"), cwd=request.project.root)
        return super().build(request)


class _EndlessBuildProvider(ProviderStub):
    """Download in a moment, then run a compiler, with a child, that never ends.

    Each process appends its identity to the `marker` option's file."""

    def build(self, request: BuildRequest) -> BuildResult:
        request.runner.run(_python("pass"), cwd=request.project.root, downloads=True)
        marker = str(request.project.options["marker"])
        request.runner.run(
            _python(
                "import pathlib, subprocess, sys, time, psutil\n"
                "child = subprocess.Popen([sys.executable, '-c', "
                "'import time; time.sleep(60)'])\n"
                f"with pathlib.Path({marker!r}).open('a') as stream:\n"
                "    for process in (psutil.Process(), psutil.Process(child.pid)):\n"
                "        stream.write(f'{process.pid}_{process.create_time()!r}\\n')\n"
                "while True:\n"
                "    time.sleep(0.05)\n"
            ),
            cwd=request.project.root,
        )
        return super().build(request)


slow_download_provider = _SlowDownloadProvider("test-limits/slow-download", "default")
endless_build_provider = _EndlessBuildProvider("test-limits/endless-build", "default")


def _registry(name: str, attribute: str, *, isolated: bool) -> ProviderRegistry:
    return ProviderRegistry(
        (
            ProviderCandidate(
                registration=name,
                distribution="test-limits",
                version="1.0.0",
                entry_point=EntryPoint(
                    name=name,
                    value=f"{__name__}:{attribute}",
                    group="marimo_studio.view_provider",
                ),
            ),
        ),
        isolate_operations=isolated,
    )


def _project(tmp_path: Path, provider: str, **options: JsonValue) -> ViewProject:
    root = tmp_path / "view"
    root.mkdir()
    manifest = root / "view.toml"
    manifest.write_text("schema = 2\n", encoding="utf-8")
    (root / "index.html").write_text("<main></main>", encoding="utf-8")
    return ViewProject("dashboard", root, manifest, provider, options)


def _build(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    attribute: str,
    *,
    isolated: bool,
    **options: JsonValue,
) -> tuple[BuildResult, list[ProviderActivity]]:
    """Build with a `_BUDGET` second budget as a provider operation, and return
    the result and the activity its observer saw."""
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parents[2]))
    name = attribute.removesuffix("_provider").replace("_", "-")
    installed = _registry(name, attribute, isolated=isolated).get(f"test-limits/{name}")
    project = _project(tmp_path, installed.key, **options)
    staging = tmp_path / "staging"
    staging.mkdir()
    seen: list[ProviderActivity] = []
    with observe_provider_activity(seen.append):
        control = ProviderOperationControl()
    request = replace(
        provider_build_request(project, inspection(), staging, command_timeout=_BUDGET),
        cancellation=control.cancellation,
        runner=create_provider_runner(
            project.root, control.cancellation, _BUDGET, report=control.report
        ),
    )
    with provider_cancellation(control):
        return installed.build(request), seen


@pytest.mark.parametrize("isolated", (False, True), ids=("built-in", "installed"))
def test_a_slow_first_download_leaves_the_build_its_whole_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated: bool
) -> None:
    result, seen = _build(
        tmp_path,
        monkeypatch,
        "slow_download_provider",
        isolated=isolated,
        delay=_SLOW_DOWNLOAD,
    )

    assert result.document is not None
    assert seen == ["downloading", "building"]


@pytest.mark.parametrize("isolated", (False, True), ids=("built-in", "installed"))
def test_a_build_that_never_finishes_stops_within_its_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated: bool
) -> None:
    marker = tmp_path / "pids"
    processes: tuple[str, ...] = ()
    started = time.monotonic()
    try:
        with pytest.raises((ProviderCommandError, ViewProjectError), match="budget"):
            _build(
                tmp_path,
                monkeypatch,
                "endless_build_provider",
                isolated=isolated,
                marker=str(marker),
            )
        elapsed = time.monotonic() - started
        processes = tuple(marker.read_text(encoding="utf-8").splitlines())

        assert len(processes) == 2
        # The budget, the worker's start, and cleanup. The download limit is
        # 600 seconds, so a build charged to it would still be running.
        assert elapsed < _BUDGET + 15
        wait_until_dead(processes)
    finally:
        kill_survivors(processes)


def _publish(
    notebook_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    attribute: str,
    **options: JsonValue,
) -> Any:
    """Build view `dashboard` with the provider at `attribute`, in process, and
    return the diagnostics of its failed build."""
    studio = configured(notebook_path)
    name = attribute.removesuffix("_provider").replace("_", "-")
    studio.views["dashboard"].manifest.write_text(
        encode_view_manifest(f"test-limits/{name}", (), options),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        providers_module, "_REGISTRY", _registry(name, attribute, isolated=False)
    )
    project = load_studio(notebook_path).views["dashboard"]
    with pytest.raises(ViewProjectError):
        build_view_project_sync(project)
    return read_artifact_state(project, "development").build.diagnostics


def test_a_build_out_of_download_time_says_the_downloads_are_kept_and_what_to_run(
    notebook_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(provider_runner_module, "PROVIDER_DOWNLOAD_TIMEOUT", 0.5)
    monkeypatch.setattr(build_module, "PROVIDER_DOWNLOAD_TIMEOUT", 0.5)

    first, *_rest = _publish(
        notebook_path, monkeypatch, "slow_download_provider", delay=30
    )

    assert first.code == "provider-download-limit"
    assert "test-limits/slow-download" in first.message
    assert "download" in first.message
    assert "keeps the files that finished downloading" in first.hint
    assert "`marimo-studio view build dashboard`" in first.hint


def test_a_build_out_of_build_time_points_at_source_that_never_finishes(
    notebook_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(build_module, "DEFAULT_PROVIDER_COMMAND_TIMEOUT", _BUDGET)
    marker = tmp_path / "pids"
    processes: tuple[str, ...] = ()
    try:
        first, *_rest = _publish(
            notebook_path,
            monkeypatch,
            "endless_build_provider",
            marker=str(marker),
        )
        processes = tuple(marker.read_text(encoding="utf-8").splitlines())

        assert first.code == "provider-build-limit"
        assert "budget" in first.message
        assert "never finishes" in first.hint
        wait_until_dead(processes)
    finally:
        kill_survivors(processes)
