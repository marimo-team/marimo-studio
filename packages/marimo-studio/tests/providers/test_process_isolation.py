"""Protect third-party provider deadlines and process-tree ownership."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import replace
from importlib.metadata import EntryPoint
from pathlib import Path, PurePosixPath
from typing import Any

import pytest

import marimo_studio._providers.host.operations.process as process_module
from marimo_studio._cli.environment import SANDBOX_ENV
from marimo_studio._processes.provider_runner import create_provider_runner
from marimo_studio._providers.host.registry import (
    ProviderCandidate,
    ProviderRegistry,
)
from marimo_studio._views.project_inspection import inspection_request
from marimo_studio._workspace.models import StudioWorkspace
from marimo_studio.errors import ConfigurationError, ViewProjectError
from marimo_studio.view_providers import (
    BuildInput,
    BuildRequest,
    BuildResult,
    InspectionRequest,
    JsonValue,
    ProjectDiagnostic,
    ProjectInspection,
    ProjectionSite,
    ProviderAvailability,
    ProviderCancellation,
    ProviderInfo,
    ProviderStarter,
    Rect,
    Render,
    RenderCell,
    RenderFile,
    RenderOutput,
    RenderRegion,
    RenderRequest,
    RenderResult,
    RenderValue,
    Representation,
    Size,
    SourceDocument,
    SourceLocation,
    StarterContext,
    StarterPlan,
    ViewProject,
    copy_inputs,
    render_page,
)

from ..process_test_support import kill_survivors, process_identity, wait_until_dead
from ..provider_test_support import (
    ProviderStub,
    inspection,
    provider_build_request,
    provider_starter_context,
)

pytestmark = pytest.mark.native_process

_PROCESS_START_TIMEOUT = 15.0

_IMPORT_MARKER = os.environ.get("MARIMO_STUDIO_PROVIDER_IMPORT_MARKER")
if _IMPORT_MARKER:
    marker = Path(_IMPORT_MARKER)
    marker.mkdir(parents=True, exist_ok=True)
    (marker / process_identity()).touch()
if os.environ.get("MARIMO_STUDIO_PROVIDER_BLOCK") == "describe":
    threading.Event().wait(30)
_DISCOVERY_BARRIER = os.environ.get("MARIMO_STUDIO_PROVIDER_DISCOVERY_BARRIER")
if _DISCOVERY_BARRIER:
    barrier = Path(_DISCOVERY_BARRIER)
    barrier.mkdir(parents=True, exist_ok=True)
    (barrier / process_identity()).touch()
    deadline = time.monotonic() + _PROCESS_START_TIMEOUT
    while len(tuple(barrier.iterdir())) < 2 and time.monotonic() < deadline:
        threading.Event().wait(0.01)
    if len(tuple(barrier.iterdir())) < 2:
        threading.Event().wait(30)
    threading.Event().wait(
        float(os.environ.get("MARIMO_STUDIO_PROVIDER_DISCOVERY_DELAY", "0"))
    )


def _run_process_tree(request: Any) -> None:
    marker = Path(str(request.project.options["marker"]))
    marker.write_text(f"{process_identity()}\n", encoding="utf-8")
    command = (
        "import os, pathlib, subprocess, sys, time, psutil; "
        "child = subprocess.Popen([sys.executable, '-c', "
        "'import time; time.sleep(30)']); "
        f"marker = pathlib.Path({str(marker)!r}); "
        "stream = marker.open('a'); "
        "stream.write(''.join(f'{process.pid}_{process.create_time()!r}\\n' "
        "for process in (psutil.Process(), psutil.Process(child.pid)))); "
        "stream.flush(); os.fsync(stream.fileno()); stream.close(); "
        "time.sleep(30)"
    )
    request.runner.run(
        [sys.executable, "-c", command],
        cwd=request.project.root,
        timeout=request.command_timeout,
    )


class _ProcessTreeProvider(ProviderStub):
    def inspect(self, request: Any):
        _run_process_tree(request)
        return inspection()


class _BuildProcessTreeProvider(ProviderStub):
    def build(self, request: Any):
        _run_process_tree(request)
        return super().build(request)


class _IgnoringCancellationProvider(ProviderStub):
    def _block(self, project: ViewProject) -> None:
        marker = project.options.get("marker")
        if not isinstance(marker, str):
            raise RuntimeError("Cancellation fixture requires a marker path")
        Path(marker).write_text("entered", encoding="utf-8")
        while True:
            time.sleep(60)

    def inspect(self, request: Any) -> ProjectInspection:
        self._block(request.project)
        raise AssertionError("Unreachable")

    def build(self, request: Any) -> BuildResult:
        self._block(request.project)
        raise AssertionError("Unreachable")


class _DelayedProvider(ProviderStub):
    def inspect(self, request: Any):
        threading.Event().wait(float(request.project.options["delay"]))
        request.runner.run(
            [
                sys.executable,
                "-c",
                f"import time; time.sleep({request.project.options['command']!r})",
            ],
            cwd=request.project.root,
            timeout=request.command_timeout,
        )
        return inspection()


class _CatalogProvider(ProviderStub):
    @staticmethod
    def _record(operation: str) -> None:
        marker = os.environ.get("MARIMO_STUDIO_PROVIDER_CATALOG_MARKER")
        if marker:
            root = Path(marker)
            root.mkdir(parents=True, exist_ok=True)
            root.joinpath(f"{operation}-{process_identity()}").touch()

    @staticmethod
    def _block(operation: str) -> None:
        if os.environ.get("MARIMO_STUDIO_PROVIDER_BLOCK") == operation:
            threading.Event().wait(30)

    def availability(self):
        self._record("availability")
        self._block("availability")
        return super().availability()

    def starters(self):
        self._record("starters")
        self._block("starters")
        return super().starters()

    def create(self, starter: ProviderStarter, context: StarterContext):
        self._record("create")
        self._block("create")
        return super().create(starter, context)


class _ContextProvider(ProviderStub):
    def create(
        self,
        starter: ProviderStarter,
        context: StarterContext,
    ) -> StarterPlan:
        del starter
        payload = json.dumps(
            {
                "notebook": context.notebook.to_dict(),
                "targets": [
                    target.to_dict() for target in context.cell_targets.values()
                ],
            },
            ensure_ascii=False,
            sort_keys=True,
        ).encode()
        return StarterPlan(
            files={PurePosixPath("index.html"): payload},
            cell_targets=tuple(context.cell_targets.values()),
        )


class _EnvironmentProvider(ProviderStub):
    def availability(self) -> ProviderAvailability:
        key_visible = "_MARIMO_STUDIO_PROJECTION_AUTHORIZATION_KEY" in os.environ
        marker_visible = (
            os.environ.get("MARIMO_STUDIO_PROVIDER_ENV_MARKER") == "visible"
        )
        return ProviderAvailability(not key_visible and marker_visible)


class _BlockingDescriptionProvider:
    def __init__(self) -> None:
        self._provider = ProviderStub(
            "test-process/blocking-description",
            "default",
        )

    @property
    def info(self) -> ProviderInfo:
        marker = os.environ.get("MARIMO_STUDIO_PROVIDER_DESCRIPTION_MARKER")
        if marker:
            Path(marker).write_text(process_identity(), encoding="utf-8")
        threading.Event().wait(30)
        raise AssertionError("Unreachable")

    def availability(self):
        return self._provider.availability()

    def starters(self):
        return self._provider.starters()

    def create(self, starter: ProviderStarter, context: StarterContext):
        return self._provider.create(starter, context)

    def inspect(self, request: Any):
        return self._provider.inspect(request)

    def build(self, request: Any):
        return self._provider.build(request)


process_tree_provider = _ProcessTreeProvider("test-process/tree", "default")
build_tree_provider = _BuildProcessTreeProvider(
    "test-process/build-tree",
    "default",
)
delayed_provider = _DelayedProvider("test-process/delayed", "default")


class _RenderingProvider(ProviderStub):
    def inspect(self, request: InspectionRequest) -> ProjectInspection:
        del request
        card = PurePosixPath("card.txt")
        return ProjectInspection(
            documents=(SourceDocument(card, "plaintext", "edit"),),
            inputs=(
                BuildInput(card, "file"),
                BuildInput(PurePosixPath("view.toml"), "file"),
            ),
            sites=(
                ProjectionSite("value", ("total",), SourceLocation(card, 1, 2), 5),
                ProjectionSite("cell", "*", SourceLocation(card, 2, 1), 9),
            ),
            diagnostics=(),
            renders=(
                Render(
                    card,
                    values=(RenderValue('rows["north"]', SourceLocation(card, 3, 4)),),
                    outputs=(
                        RenderOutput(
                            "chart", SourceLocation(card, 3, 20), ("image/svg+xml",)
                        ),
                    ),
                    cells=(
                        RenderCell(
                            "plot", SourceLocation(card, 4, 1), ("image/svg+xml",)
                        ),
                    ),
                ),
            ),
        )

    def build(self, request: BuildRequest) -> BuildResult:
        copy_inputs(request, request.template_root)
        return BuildResult(
            render_page(request, PurePosixPath("card.txt")),
            output_sizes={PurePosixPath("card.txt"): {"chart": Size(120.5, 80)}},
        )

    def render(self, request: RenderRequest) -> RenderResult:
        values = json.dumps(dict(request.values), sort_keys=True)
        reads = (("output", request.outputs), ("cell", request.cells))
        media = json.dumps(
            {
                f"{kind}:{target}": [
                    item.media_type,
                    item.data.decode(),
                    item.width,
                    item.height,
                ]
                for kind, items in reads
                for target, item in items.items()
            }
        )
        request.output_root.joinpath("card.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg">'
            f"<text>{request.source}</text><text>{values}</text><text>{media}</text>"
            "</svg>",
            encoding="utf-8",
        )
        request.output_root.joinpath("poster.png").write_bytes(b"poster")
        return RenderResult(
            (
                RenderFile(PurePosixPath("card.svg"), "image/svg+xml"),
                RenderFile(PurePosixPath("poster.png"), "image/png"),
            ),
            main=PurePosixPath("card.svg"),
            preview=PurePosixPath("poster.png"),
            diagnostics=(
                ProjectDiagnostic(
                    "card-rendered",
                    "warning",
                    "Rendered with defaults",
                    source=SourceLocation(request.source, 1, 1),
                ),
            ),
            regions=(
                RenderRegion(
                    PurePosixPath("card.svg"),
                    Rect(0.25, 0.5, 0.5, 0.25),
                    reads=('rows["north"][1]', "chart"),
                    source=SourceLocation(request.source, 3, 20),
                    label="North chart",
                ),
            ),
        )


rendering_provider = _RenderingProvider("test-process/rendering", "default")
catalog_provider = _CatalogProvider("test-process/catalog", "default")
context_provider = _ContextProvider("test-process/context", "default")
environment_provider = _EnvironmentProvider("test-process/environment", "default")
blocking_description_provider = _BlockingDescriptionProvider()
catalog_provider.plan = {
    PurePosixPath("index.html"): b"<!doctype html>\x00<html></html>"
}
ignoring_cancellation_provider = _IgnoringCancellationProvider(
    "test-isolated/ignoring",
    "default",
)


def _registry(
    name: str,
    provider_name: str,
    *,
    timeout: float = 10,
) -> ProviderRegistry:
    return ProviderRegistry(
        (
            ProviderCandidate(
                registration=name,
                distribution="test-process",
                version="1.0.0",
                entry_point=EntryPoint(
                    name=name,
                    value=f"{__name__}:{provider_name}",
                    group="marimo_studio.view_provider",
                ),
            ),
        ),
        isolate_operations=True,
        extension_timeout=timeout,
    )


def test_isolated_provider_environment_excludes_projection_authorization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parents[2]))
    monkeypatch.setenv(
        "_MARIMO_STUDIO_PROJECTION_AUTHORIZATION_KEY",
        "provider-must-not-inherit-this",
    )
    monkeypatch.setenv("MARIMO_STUDIO_PROVIDER_ENV_MARKER", "visible")
    installed = _registry("environment", "environment_provider").get(
        "test-process/environment"
    )

    assert installed.availability().available


@pytest.mark.parametrize("pythonpath", [False, True])
def test_provider_worker_loads_when_workspace_has_a_studio_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pythonpath: bool
) -> None:
    fixture_source = str(Path(__file__).parents[2])
    shadow = str(tmp_path) + os.pathsep if pythonpath else ""
    monkeypatch.setenv("PYTHONPATH", shadow + fixture_source)
    monkeypatch.setenv("MARIMO_STUDIO_PROVIDER_ENV_MARKER", "visible")
    (tmp_path / "marimo_studio.py").write_text(
        'raise RuntimeError("workspace module imported")\n', encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)

    installed = _registry("environment", "environment_provider").get(
        "test-process/environment"
    )
    assert installed.availability().available


def test_create_process_round_trips_notebook_context_and_targets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:

    from marimo_studio import inspect_notebook
    from marimo_studio._views.creation_plan import starter_context

    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parents[2]))
    notebook = tmp_path / "café.py"
    notebook.write_text(
        """\
import marimo

__generated_with = "0.0.0"
app = marimo.App(app_title="Résumé")

with app.setup:
    import math

@app.cell
def _():
    import marimo as mo
    return (mo,)

@app.cell
def introduction(mo):
    mo.md("# Résumé")
    return

if __name__ == "__main__":
    app.run()
""",
        encoding="utf-8",
    )
    context = starter_context(
        inspect_notebook(notebook, include_code=True),
        "report",
    )
    installed = _registry("context", "context_provider").get("test-process/context")

    plan = installed.create(installed.starters()[0], context)

    payload = json.loads(plan.files[PurePosixPath("index.html")])
    assert payload == {
        "notebook": context.notebook.to_dict(),
        "targets": [target.to_dict() for target in context.cell_targets.values()],
    }
    assert plan.cell_targets == tuple(context.cell_targets.values())


def test_isolated_provider_round_trips_renders_sizes_and_render_results(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parents[2]))
    installed = _registry("rendering", "rendering_provider").get(
        "test-process/rendering"
    )
    project = _project(tmp_path, "test-process/rendering")
    project.root.joinpath("card.txt").write_text("Total\n\n", encoding="utf-8")
    staging = tmp_path / "staging"
    staging.mkdir()
    output = tmp_path / "output"
    output.mkdir()
    cancellation = ProviderCancellation()
    values: dict[str, JsonValue] = {'rows["north"]': [1, 2.5, None]}

    inspected = installed.inspect(inspection_request(project))
    request = provider_build_request(
        project,
        inspected,
        staging,
        cache_root=tmp_path / "cache",
    )
    built = installed.build(request)
    rendered = installed.render(
        RenderRequest(
            source=PurePosixPath("card.txt"),
            template_root=request.template_root,
            values=values,
            outputs={"chart": Representation("image/svg+xml", b"<svg/>", 40, 20)},
            cells={"plot": Representation("image/svg+xml", b"<svg/>")},
            output_root=output,
            cancellation=cancellation,
            runner=create_provider_runner(project.root, cancellation, 10),
            command_timeout=10,
        )
    )

    assert installed.can_render
    direct = rendering_provider.inspect(inspection_request(project))
    assert inspected == replace(
        direct,
        inputs=(*direct.inputs, BuildInput(PurePosixPath("states.yaml"), "file")),
    )
    assert built.output_sizes == {PurePosixPath("card.txt"): {"chart": Size(120.5, 80)}}
    assert request.template_root.joinpath("card.txt").read_text() == "Total\n\n"
    assert rendered == RenderResult(
        (
            RenderFile(PurePosixPath("card.svg"), "image/svg+xml"),
            RenderFile(PurePosixPath("poster.png"), "image/png"),
        ),
        main=PurePosixPath("card.svg"),
        preview=PurePosixPath("poster.png"),
        diagnostics=(
            ProjectDiagnostic(
                "card-rendered",
                "warning",
                "Rendered with defaults",
                source=SourceLocation(PurePosixPath("card.txt"), 1, 1),
            ),
        ),
        regions=(
            RenderRegion(
                PurePosixPath("card.svg"),
                Rect(0.25, 0.5, 0.5, 0.25),
                reads=('rows["north"][1]', "chart"),
                source=SourceLocation(PurePosixPath("card.txt"), 3, 20),
                label="North chart",
            ),
        ),
    )
    card = output.joinpath("card.svg").read_text(encoding="utf-8")
    assert "<text>card.txt</text>" in card
    assert json.dumps(values, sort_keys=True) in card
    assert (
        json.dumps(
            {
                "output:chart": ["image/svg+xml", "<svg/>", 40, 20],
                "cell:plot": ["image/svg+xml", "<svg/>", None, None],
            }
        )
        in card
    )


def test_create_process_rejects_oversized_request_before_worker_start(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parents[2]))
    installed = _registry("context", "context_provider").get("test-process/context")
    starter = installed.starters()[0]
    context = provider_starter_context(tmp_path)

    def reject_worker_start(*_args, **_kwargs):
        pytest.fail("provider worker started")

    monkeypatch.setattr(process_module, "_REQUEST_LIMIT", 1)
    monkeypatch.setattr(
        process_module.ProcessSupervisor,
        "run",
        reject_worker_start,
    )

    with pytest.raises(ConfigurationError, match="request exceeds"):
        installed.create(starter, context)


def _project(tmp_path: Path, provider: str, **options: JsonValue) -> ViewProject:
    root = tmp_path / "view"
    root.mkdir()
    manifest = root / "view.toml"
    manifest.write_text("schema = 2\n", encoding="utf-8")
    (root / "index.html").write_text("<main></main>", encoding="utf-8")
    return ViewProject("dashboard", root, manifest, provider, options)


def _external_build_studio(
    notebook_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[StudioWorkspace, Path]:
    import marimo_studio._providers.host.registry as providers_module
    from marimo_studio._workspace.config import load_studio
    from marimo_studio._workspace.project_manifest import encode_view_manifest

    from ..app_helpers import configured

    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parents[2]))
    studio = configured(notebook_path)
    marker = tmp_path / "build-pids"
    project = studio.views["dashboard"]
    project.manifest.write_text(
        encode_view_manifest(
            "test-process/build-tree",
            (),
            {"marker": str(marker)},
        ),
        encoding="utf-8",
    )
    registry = _registry("build-tree", "build_tree_provider")
    monkeypatch.setattr(providers_module, "_REGISTRY", registry)
    return load_studio(notebook_path), marker


def _reported_processes(marker: Path) -> tuple[str, ...]:
    try:
        text = marker.read_text(encoding="utf-8")
    except OSError:
        return ()
    # A line counts once its writer has finished it.
    return tuple(text.splitlines()) if text.endswith("\n") else ()


def _wait_for_processes(marker: Path, count: int) -> tuple[str, ...]:
    deadline = time.monotonic() + _PROCESS_START_TIMEOUT
    while time.monotonic() < deadline:
        processes = _reported_processes(marker)
        if len(processes) == count:
            return processes
        threading.Event().wait(0.01)
    raise AssertionError("Provider process tree did not report every process")


def _kill_reported_processes(marker: Path, processes: tuple[str, ...]) -> None:
    kill_survivors(processes or _reported_processes(marker))


@pytest.mark.parametrize("finish", ("cancel", "timeout"))
def test_isolated_provider_owns_its_complete_command_tree(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    finish: str,
) -> None:
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parents[2]))
    registry = _registry("tree", "process_tree_provider")
    installed = registry.get("test-process/tree")
    marker = tmp_path / "pids"
    project = _project(tmp_path, installed.key, marker=str(marker))
    cancellation = ProviderCancellation()
    # The budget starts at launch, so it must outlast two interpreter starts.
    timeout = 5.0 if finish == "timeout" else 30.0
    request = inspection_request(
        project,
        cancellation=cancellation,
        command_timeout=timeout,
    )
    errors: list[BaseException] = []
    operation = threading.Thread(
        target=lambda: _capture_error(errors, installed.inspect, request)
    )
    processes: tuple[str, ...] = ()
    try:
        operation.start()
        processes = _wait_for_processes(marker, 3)
        if finish == "cancel":
            cancellation.cancel()
        operation.join(timeout=_PROCESS_START_TIMEOUT)

        assert not operation.is_alive()
        assert len(errors) == 1
        assert isinstance(errors[0], ViewProjectError)
        expected = ("cancelled",) if finish == "cancel" else ("budget", "exceeded")
        assert any(marker in str(errors[0]).lower() for marker in expected)
        wait_until_dead(processes)
    finally:
        kill_survivors(processes)


@pytest.mark.parametrize(
    "stop",
    [
        "interrupt",
        pytest.param(
            "kill",
            marks=pytest.mark.skipif(
                os.name == "nt",
                reason="a Windows job ends with its owner",
            ),
        ),
    ],
    ids=("sigint-drains", "killed"),
)
def test_stopped_cli_leaves_no_provider_process_tree(
    notebook_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stop: str,
) -> None:
    studio, marker = _external_build_studio(notebook_path, tmp_path, monkeypatch)
    script = (
        "import marimo_studio._providers.host.registry as providers; "
        "from tests.providers.test_process_isolation import _registry; "
        "providers._REGISTRY = _registry('build-tree', 'build_tree_provider'); "
        "from marimo_studio._cli.main import cli; "
        f"cli.main(args=['validate', 'dashboard', '--target', "
        f"{str(studio.notebook)!r}])"
    )
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(Path(__file__).parents[2])
    environment[SANDBOX_ENV] = "1"
    process = subprocess.Popen(
        [sys.executable, "-c", script],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=environment,
    )
    processes: tuple[str, ...] = ()
    try:
        processes = _wait_for_processes(marker, 3)
        if stop == "interrupt":
            os.kill(process.pid, signal.SIGINT)
        else:
            process.kill()
        process.wait(timeout=5)
        wait_until_dead(processes)
        if stop == "interrupt":
            assert process.returncode != 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        _kill_reported_processes(marker, processes)


def _capture_error(
    errors: list[BaseException],
    operation: Any,
    request: object,
) -> None:
    try:
        operation(request)
    except BaseException as error:
        errors.append(error)


class _FifoResponseProvider(ProviderStub):
    def availability(self) -> ProviderAvailability:
        os.mkfifo(sys.argv[2])
        os._exit(0)


fifo_response_provider = _FifoResponseProvider("test-process/fifo", "default")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFOs require POSIX")
def test_isolated_provider_rejects_fifo_response_within_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parents[2]))
    command = (
        "from tests.providers.test_process_isolation import _registry; "
        "registry = _registry('fifo', 'fifo_response_provider'); "
        "provider = registry.get('test-process/fifo'); "
        "result = provider.availability(); "
        "assert not result.available; "
        "assert 'response is invalid' in result.reason"
    )
    # The registry limit also covers the provider's cold start, so it keeps its
    # default. A FIFO read that blocks runs into the subprocess limit instead.
    completed = subprocess.run(
        [sys.executable, "-c", command], capture_output=True, text=True, timeout=30
    )
    assert completed.returncode == 0, completed.stderr


class _FifoActivityProvider(ProviderStub):
    def availability(self) -> ProviderAvailability:
        os.mkfifo(Path(sys.argv[2]).with_name("activity"))
        return ProviderAvailability(True)


fifo_activity_provider = _FifoActivityProvider("test-process/fifo-activity", "default")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFOs require POSIX")
def test_isolated_provider_finishes_with_a_fifo_activity_log(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parents[2]))
    command = (
        "from marimo_studio._processes.cancellation import "
        "ProviderOperationControl, provider_cancellation; "
        "from tests.providers.test_process_isolation import _registry; "
        "registry = _registry('fifo-activity', 'fifo_activity_provider'); "
        "provider = registry.get('test-process/fifo-activity')\n"
        "with provider_cancellation(ProviderOperationControl()):\n"
        "    result = provider.availability()\n"
        "assert result.available, result.reason"
    )
    # Studio reads the log in this process, and an open that waits for a writer
    # runs into the subprocess limit and fails the test.
    completed = subprocess.run(
        [sys.executable, "-c", command], capture_output=True, text=True, timeout=30
    )
    assert completed.returncode == 0, completed.stderr


class _FifoStarterProvider(ProviderStub):
    def create(self, starter: ProviderStarter, context: StarterContext) -> StarterPlan:
        del starter, context
        response = Path(sys.argv[2])
        transfer = response.parent / "transfer"
        transfer.mkdir()
        os.mkfifo(transfer / "00000000.bin")
        digest = "0" * 64
        response.write_text(
            '{"schema": 1, "ok": true, "value": {"cell_targets": [], "files": [{'
            f'"path": "index.html", "blob": "00000000.bin", "size": 0, '
            f'"sha256": "{digest}"}}]}}}}',
            encoding="utf-8",
        )
        os._exit(0)


fifo_starter_provider = _FifoStarterProvider("test-process/fifo-starter", "default")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFOs require POSIX")
def test_isolated_provider_rejects_fifo_starter_blob_within_deadline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parents[2]))
    command = (
        "from pathlib import Path; "
        "from tests.providers.test_process_isolation import _registry; "
        "from tests.provider_test_support import provider_starter_context; "
        "from marimo_studio.errors import ViewProjectError; "
        "registry = _registry('fifo-starter', 'fifo_starter_provider'); "
        "provider = registry.get('test-process/fifo-starter'); "
        f"context = provider_starter_context(Path({str(tmp_path)!r})); "
        "\ntry:\n provider.create(provider.starters()[0], context)"
        "\nexcept ViewProjectError as error:"
        "\n assert 'blob size does not match' in str(error)"
        "\nelse:\n raise AssertionError('Accepted a FIFO starter blob')"
    )
    # The registry limit also covers the provider's cold start, so it keeps its
    # default. Studio decodes the blob in this process, and a FIFO read that
    # blocks there runs into the subprocess limit and fails the test.
    completed = subprocess.run(
        [sys.executable, "-c", command], capture_output=True, text=True, timeout=30
    )
    assert completed.returncode == 0, completed.stderr


class _BrokenResponseProvider(ProviderStub):
    def inspect(self, request: InspectionRequest) -> ProjectInspection:
        del request
        mode = os.environ["MARIMO_STUDIO_PROVIDER_RESPONSE_MODE"]
        if mode == "truncated":
            Path(sys.argv[2]).write_text('{"schema":1,"ok":tr', encoding="utf-8")
            os._exit(9)
        if mode == "missing":
            os._exit(0)
        if mode == "import-error":
            sys.stderr.write("ModuleNotFoundError: No module named 'analyzer'\n")
            sys.stderr.flush()
            os._exit(1)
        raise ValueError("The custom analyzer failed.")


broken_response_provider = _BrokenResponseProvider("test-process/broken", "default")


@pytest.mark.parametrize(
    ("mode", "status"),
    [("missing", 0), ("truncated", 9), ("import-error", 1), ("raises", None)],
    ids=("missing", "truncated", "import-error", "raised"),
)
def test_isolated_provider_reports_incomplete_results_and_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    status: int | None,
) -> None:
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parents[2]))
    monkeypatch.setenv("MARIMO_STUDIO_PROVIDER_RESPONSE_MODE", mode)
    installed = _registry("broken", "broken_response_provider").get(
        "test-process/broken"
    )
    with pytest.raises(ViewProjectError) as error:
        installed.inspect(inspection_request(_project(tmp_path, installed.key)))

    message = str(error.value)
    assert "'test-process/broken'" in message
    assert "'dashboard'" in message
    if status is None:
        assert "ValueError: The custom analyzer failed." in message
    else:
        assert f"status {status}" in message
    if mode == "import-error":
        assert "ModuleNotFoundError: No module named 'analyzer'" in message


@pytest.mark.skipif(os.name != "posix", reason="process groups are POSIX")
def test_a_worker_orphaned_before_its_watch_starts_stops_at_once(
    tmp_path: Path,
) -> None:
    from marimo_studio._providers.host.operations.codec import (
        LAUNCHER_PROCESS_ENV,
    )

    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "marimo_studio._providers.host.operations.worker",
            str(tmp_path / "request.json"),
            str(tmp_path / "response.json"),
        ],
        env={**os.environ, LAUNCHER_PROCESS_ENV: str(os.getpid() + 1_000_000)},
        start_new_session=True,
        capture_output=True,
        timeout=30,
    )

    assert completed.returncode == -signal.SIGKILL
    assert not (tmp_path / "response.json").exists()
