"""Child-process entry point for one installed provider call."""

from __future__ import annotations

import json
import os
import signal
import sys
import threading
import time
from collections.abc import Callable, Sequence
from importlib.machinery import ModuleSpec, SourceFileLoader
from importlib.metadata import EntryPoint
from pathlib import Path, PurePosixPath
from types import CodeType, ModuleType
from typing import cast

from marimo_studio._processes.cancellation import (
    ProviderActivity,
    provider_cancellation,
)
from marimo_studio._processes.operation import ProviderCommandError
from marimo_studio._processes.provider_runner import create_provider_runner
from marimo_studio._providers.host.conformance import (
    ProviderConformance,
    provider_methods,
)
from marimo_studio._providers.host.starters import (
    validate_starter_context,
    validate_starter_plan,
    validate_starters,
)
from marimo_studio.errors import MarimoStudioError
from marimo_studio.view_providers import (
    BuildProfile,
    BuildRequest,
    BuildResult,
    InspectionRequest,
    JsonValue,
    ProjectInspection,
    ProviderCancellation,
    RenderProvider,
    RenderRequest,
    RenderResult,
    ViewProvider,
)

from .codec import (
    ACTIVITY_LOG,
    LAUNCHER_PROCESS_ENV,
    availability_payload,
    build_result_payload,
    inspection_from_payload,
    inspection_payload,
    media_from_payload,
    project_from_payload,
    provider_description_payload,
    render_result_payload,
    starter_context_from_payload,
    starter_from_payload,
    starter_plan_payload,
    starters_payload,
)


def _record(value: object, fields: set[str], label: str) -> dict[str, object]:
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError(f"{label} has invalid fields")
    return cast(dict[str, object], value)


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} must be a string")
    return value


def _number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a number")
    return float(value)


class _SourceLoader(SourceFileLoader):
    def get_code(self, fullname: str) -> CodeType:
        path = self.get_filename(fullname)
        return self.source_to_code(self.get_data(path), path)


class _WorkingTreeFinder:
    """Compile modules beneath a working-tree provider's paths from source.

    Python accepts cached bytecode whose recorded source size and whole-second
    modification time match, so an edit of the same size within one second
    would otherwise run the earlier code under the edit's build identity.
    """

    def __init__(self, roots: tuple[Path, ...]) -> None:
        self._roots = roots

    def find_spec(
        self,
        name: str,
        path: Sequence[str] | None = None,
        target: ModuleType | None = None,
    ) -> ModuleSpec | None:
        for finder in sys.meta_path:
            if finder is self or not hasattr(finder, "find_spec"):
                continue
            spec = finder.find_spec(name, path, target)
            if spec is not None:
                break
        else:
            return None
        loader = spec.loader
        if isinstance(loader, SourceFileLoader) and any(
            Path(loader.path).is_relative_to(root) for root in self._roots
        ):
            spec.loader = _SourceLoader(loader.name, loader.path)
            spec.cached = None
        return spec


def _load_provider(
    value: object,
) -> tuple[ViewProvider, ProviderConformance]:
    provider_data = _record(
        value,
        {"key", "registration", "distribution", "version", "entry_point", "source"},
        "provider",
    )
    source = provider_data["source"]
    if not isinstance(source, list):
        raise ValueError("Provider source must be a list")
    roots = tuple(Path(_text(item, "Provider source path")) for item in source)
    if roots:
        sys.meta_path.insert(0, _WorkingTreeFinder(roots))
    key = _text(provider_data["key"], "Provider key")
    registration = _text(provider_data["registration"], "Provider registration")
    distribution = _text(provider_data["distribution"], "Provider distribution")
    version = _text(provider_data["version"], "Provider version")
    implementation = cast(
        ViewProvider,
        EntryPoint(
            name=registration,
            value=_text(provider_data["entry_point"], "Provider entry point"),
            group="marimo_studio.view_provider",
        ).load(),
    )
    provider_methods(implementation)
    return implementation, ProviderConformance(
        key,
        getattr(implementation, "info", None),
        distribution=distribution,
        version=version,
    )


_Report = Callable[[ProviderActivity], None]


def _activity_log(path: Path) -> _Report:
    def report(activity: ProviderActivity) -> None:
        with path.open("a", encoding="utf-8") as log:
            log.write(f"{activity}\n")

    return report


def _invoke(
    payload: object,
    transfer_root: Path,
    cancellation: ProviderCancellation,
    report: _Report,
) -> object:
    root = _record(payload, {"schema", "operation", "provider", "request"}, "request")
    if root["schema"] != 1:
        raise ValueError("Provider operation schema is unsupported")
    implementation, conformance = _load_provider(root["provider"])
    request_data = cast(dict[str, object], root["request"])
    operation = root["operation"]
    if operation == "describe":
        _record(request_data, set(), "provider description")
        return provider_description_payload(
            conformance.info,
            provider_methods(implementation),
        )
    if operation == "availability":
        _record(request_data, set(), "provider availability")
        return availability_payload(
            conformance.validate_availability(implementation.availability())
        )
    if operation == "starters":
        _record(request_data, set(), "provider starters")
        return starters_payload(
            validate_starters(conformance.key, implementation.starters())
        )
    if operation == "create":
        data = _record(
            request_data,
            {"starter", "context"},
            "provider starter creation",
        )
        starter = validate_starters(
            conformance.key,
            (starter_from_payload(data["starter"]),),
        )[0]
        context = validate_starter_context(
            conformance.key,
            starter_context_from_payload(data["context"]),
            starter,
        )
        plan = validate_starter_plan(
            conformance.key,
            starter,
            context,
            implementation.create(
                starter,
                context,
            ),
        )
        return starter_plan_payload(plan, transfer_root)
    if operation == "inspect":
        return inspection_payload(
            _inspect(implementation, conformance, request_data, cancellation, report)
        )
    if operation == "build":
        return build_result_payload(
            _build(implementation, conformance, request_data, cancellation, report)
        )
    if operation == "render":
        return render_result_payload(
            _render(implementation, conformance, request_data, cancellation, report)
        )
    raise ValueError("Provider operation is unsupported")


def _inspect(
    provider: ViewProvider,
    conformance: ProviderConformance,
    value: object,
    cancellation: ProviderCancellation,
    report: _Report,
) -> ProjectInspection:
    data = _record(value, {"project", "cache_root", "command_timeout"}, "inspection")
    project = project_from_payload(data["project"])
    timeout = _number(data["command_timeout"], "Inspection command timeout")
    request = conformance.validate_inspection_request(
        InspectionRequest(
            project,
            create_provider_runner(
                project.root,
                cancellation,
                timeout,
                report=report,
                owns_process_tree=False,
            ),
            cancellation,
            Path(_text(data["cache_root"], "Inspection cache root")),
            timeout,
        )
    )
    return conformance.inspect(provider, request)


def _build(
    provider: ViewProvider,
    conformance: ProviderConformance,
    value: object,
    cancellation: ProviderCancellation,
    report: _Report,
) -> BuildResult:
    data = _record(
        value,
        {
            "project",
            "inspection",
            "inputs",
            "project_revision",
            "profile",
            "staging_root",
            "template_root",
            "work_root",
            "cache_root",
            "command_timeout",
        },
        "build",
    )
    project = project_from_payload(data["project"])
    timeout = _number(data["command_timeout"], "Build command timeout")
    inputs = data["inputs"]
    if not isinstance(inputs, list):
        raise ValueError("Build inputs must be an array")
    request = conformance.validate_build_request(
        BuildRequest(
            project,
            inspection_from_payload(data["inspection"]),
            tuple(PurePosixPath(_text(item, "Build input")) for item in inputs),
            _text(data["project_revision"], "Project revision"),
            cast(BuildProfile, data["profile"]),
            Path(_text(data["staging_root"], "Build staging root")),
            Path(_text(data["template_root"], "Build template root")),
            Path(_text(data["work_root"], "Build work root")),
            Path(_text(data["cache_root"], "Build cache root")),
            cancellation,
            create_provider_runner(
                project.root,
                cancellation,
                timeout,
                report=report,
                owns_process_tree=False,
            ),
            timeout,
        )
    )
    return conformance.build(provider, request)


def _render(
    provider: ViewProvider,
    conformance: ProviderConformance,
    value: object,
    cancellation: ProviderCancellation,
    report: _Report,
) -> RenderResult:
    data = _record(
        value,
        {
            "source",
            "template_root",
            "values",
            "outputs",
            "cells",
            "output_root",
            "command_timeout",
        },
        "render",
    )
    values = data["values"]
    if not isinstance(values, dict):
        raise ValueError("Render values must be an object")
    template_root = Path(_text(data["template_root"], "Render template root"))
    timeout = _number(data["command_timeout"], "Render command timeout")
    request = conformance.validate_render_request(
        RenderRequest(
            PurePosixPath(_text(data["source"], "Render source")),
            template_root,
            cast(dict[str, JsonValue], values),
            media_from_payload(data["outputs"], "render outputs"),
            media_from_payload(data["cells"], "render cells"),
            Path(_text(data["output_root"], "Render output root")),
            cancellation,
            create_provider_runner(
                template_root,
                cancellation,
                timeout,
                report=report,
                owns_process_tree=False,
            ),
            timeout,
        )
    )
    if not provider_methods(provider):
        raise ValueError("provider has no render()")
    return conformance.render(cast(RenderProvider, provider), request)


def _stop_with_launcher() -> None:
    # The launcher stops this worker's process group when it cancels or exits.
    # A launcher killed without cleanup leaves the worker reparented, so the
    # worker stops its own group, which holds every provider command.
    if os.name != "posix" or os.getpgid(0) != os.getpid():
        return
    pid = os.environ.get(LAUNCHER_PROCESS_ENV, "")
    launcher = int(pid) if pid.isdecimal() else os.getppid()
    if os.getppid() != launcher:
        # The launcher died before this watch started.
        os.killpg(0, signal.SIGKILL)

    def watch() -> None:
        while os.getppid() == launcher:
            time.sleep(0.2)
        os.killpg(0, signal.SIGKILL)

    threading.Thread(target=watch, name="studio-launcher-watch", daemon=True).start()


def main() -> int:
    if len(sys.argv) < 3:
        return 2
    _stop_with_launcher()
    request_path = Path(sys.argv[1])
    response_path = Path(sys.argv[2])
    # Provider source paths are added after Python has loaded Studio's worker.
    sys.path.extend(sys.argv[3:])
    cancellation = ProviderCancellation()
    try:
        with provider_cancellation(cancellation):
            value = _invoke(
                json.loads(request_path.read_text(encoding="utf-8")),
                response_path.parent / "transfer",
                cancellation,
                _activity_log(response_path.parent / ACTIVITY_LOG),
            )
        response: dict[str, object] = {"schema": 1, "ok": True, "value": value}
    except BaseException as error:
        message = (
            str(error)
            or "Provider operation failed. Check its implementation and retry."
        )
        # Match in-process providers: a command limit or Studio error explains
        # itself, and any other exception is a provider bug whose type helps.
        if not isinstance(error, (ProviderCommandError, MarimoStudioError)):
            message = f"{type(error).__name__}: {message}"
        response = {"schema": 1, "ok": False, "value": message}
    response_path.write_text(
        json.dumps(response, ensure_ascii=True, separators=(",", ":")),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
