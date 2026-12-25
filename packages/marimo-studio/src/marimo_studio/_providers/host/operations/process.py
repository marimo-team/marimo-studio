"""Run installed provider calls in owned processes."""

from __future__ import annotations

import json
import math
import os
import sys
import threading
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from importlib.machinery import PathFinder
from importlib.metadata import EntryPoint
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TypeVar, cast, get_args

from marimo_studio._filesystem.errors import (
    ConcurrentChangeError,
    FileTooLargeError,
    UnsafePathError,
)
from marimo_studio._filesystem.files import FileTree
from marimo_studio._processes.cancellation import (
    ProviderActivity,
    ProviderOperationControl,
    current_provider_operation,
)
from marimo_studio._processes.provider_runner import PROVIDER_DOWNLOAD_TIMEOUT
from marimo_studio._processes.supervisor import ProcessCleanupError, ProcessSupervisor
from marimo_studio._processes.tools import tool_environment
from marimo_studio.view_providers import (
    BuildRequest,
    BuildResult,
    InspectionRequest,
    ProjectInspection,
    ProviderAvailability,
    ProviderCancellation,
    ProviderInfo,
    ProviderStarter,
    RenderRequest,
    RenderResult,
    StarterContext,
    StarterPlan,
)

from .codec import (
    ACTIVITY_LOG,
    LAUNCHER_PROCESS_ENV,
    availability_from_payload,
    build_result_from_payload,
    inspection_from_payload,
    inspection_payload,
    media_payload,
    project_payload,
    provider_description_from_payload,
    render_result_from_payload,
    starter_context_payload,
    starter_payload,
    starter_plan_from_payload,
    starters_from_payload,
)

_RESULT_LIMIT = 16 * 1024 * 1024
_REQUEST_LIMIT = 128 * 1024 * 1024
_PROVIDER_OPERATION_OVERHEAD = 10.0
_ACTIVITY_POLL = 0.2
_ACTIVITY_READ_LIMIT = 64 * 1024
_ACTIVITIES = frozenset(get_args(ProviderActivity))
_PROJECTION_AUTHORIZATION_ENV = "_MARIMO_STUDIO_PROJECTION_AUTHORIZATION_KEY"
DEFAULT_PROVIDER_EXTENSION_TIMEOUT = 10.0
_Decoded = TypeVar("_Decoded")


class ProviderOperationError(RuntimeError):
    """An isolated provider operation did not reach a valid terminal result."""


class ProviderOperationCancelled(ProviderOperationError):
    """The owner cancelled an isolated provider operation."""


@dataclass(frozen=True)
class ProviderProcessSpec:
    key: str
    registration: str
    distribution: str
    version: str
    entry_point: str
    # Working-tree package paths whose modules the worker compiles from source.
    source: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "registration": self.registration,
            "distribution": self.distribution,
            "version": self.version,
            "entry_point": self.entry_point,
            "source": list(self.source),
        }


def inspect_in_provider_process(
    spec: ProviderProcessSpec,
    request: InspectionRequest,
) -> ProjectInspection:
    payload: dict[str, object] = {
        "schema": 1,
        "operation": "inspect",
        "provider": spec.to_dict(),
        "request": {
            "project": project_payload(request.project),
            "cache_root": str(request.cache_root),
            "command_timeout": request.command_timeout,
        },
    }
    return inspection_from_payload(
        _run_provider_process(
            payload,
            request.cancellation,
            _operation_timeout(request.command_timeout),
        )
    )


def build_in_provider_process(
    spec: ProviderProcessSpec,
    request: BuildRequest,
) -> BuildResult:
    payload: dict[str, object] = {
        "schema": 1,
        "operation": "build",
        "provider": spec.to_dict(),
        "request": {
            "project": project_payload(request.project),
            "inspection": inspection_payload(request.inspection),
            "inputs": [item.as_posix() for item in request.inputs],
            "project_revision": request.project_revision,
            "profile": request.profile,
            "staging_root": str(request.staging_root),
            "template_root": str(request.template_root),
            "work_root": str(request.work_root),
            "cache_root": str(request.cache_root),
            "command_timeout": request.command_timeout,
        },
    }
    return build_result_from_payload(
        _run_provider_process(
            payload,
            request.cancellation,
            _operation_timeout(request.command_timeout),
        )
    )


def render_in_provider_process(
    spec: ProviderProcessSpec,
    request: RenderRequest,
) -> RenderResult:
    payload: dict[str, object] = {
        "schema": 1,
        "operation": "render",
        "provider": spec.to_dict(),
        "request": {
            "source": request.source.as_posix(),
            "template_root": str(request.template_root),
            "values": dict(request.values),
            "outputs": media_payload(request.outputs),
            "cells": media_payload(request.cells),
            "output_root": str(request.output_root),
            "command_timeout": request.command_timeout,
        },
    }
    return render_result_from_payload(
        _run_provider_process(
            payload,
            request.cancellation,
            _operation_timeout(request.command_timeout),
        )
    )


def describe_in_provider_process(
    spec: ProviderProcessSpec,
    cancellation: ProviderCancellation,
    timeout: float = DEFAULT_PROVIDER_EXTENSION_TIMEOUT,
) -> tuple[ProviderInfo, bool]:
    return provider_description_from_payload(
        _run_provider_process(
            {
                "schema": 1,
                "operation": "describe",
                "provider": spec.to_dict(),
                "request": {},
            },
            cancellation,
            timeout,
        )
    )


def availability_in_provider_process(
    spec: ProviderProcessSpec,
    cancellation: ProviderCancellation,
    timeout: float = DEFAULT_PROVIDER_EXTENSION_TIMEOUT,
) -> ProviderAvailability:
    return availability_from_payload(
        _run_provider_process(
            {
                "schema": 1,
                "operation": "availability",
                "provider": spec.to_dict(),
                "request": {},
            },
            cancellation,
            timeout,
        )
    )


def starters_in_provider_process(
    spec: ProviderProcessSpec,
    cancellation: ProviderCancellation,
    timeout: float = DEFAULT_PROVIDER_EXTENSION_TIMEOUT,
) -> tuple[ProviderStarter, ...]:
    return starters_from_payload(
        _run_provider_process(
            {
                "schema": 1,
                "operation": "starters",
                "provider": spec.to_dict(),
                "request": {},
            },
            cancellation,
            timeout,
        )
    )


def create_in_provider_process(
    spec: ProviderProcessSpec,
    starter: ProviderStarter,
    context: StarterContext,
    cancellation: ProviderCancellation,
    timeout: float = DEFAULT_PROVIDER_EXTENSION_TIMEOUT,
) -> StarterPlan:
    value = _run_provider_process(
        {
            "schema": 1,
            "operation": "create",
            "provider": spec.to_dict(),
            "request": {
                "starter": starter_payload(starter),
                "context": starter_context_payload(context),
            },
        },
        cancellation,
        timeout,
        decoder=starter_plan_from_payload,
    )
    return cast(StarterPlan, value)


def _operation_timeout(command_timeout: float) -> float:
    # The worker's commands may spend the build budget and the download limit.
    timeout = command_timeout + PROVIDER_DOWNLOAD_TIMEOUT + _PROVIDER_OPERATION_OVERHEAD
    if not math.isfinite(timeout):
        raise ProviderOperationError(
            "Provider command timeout leaves no room for operation cleanup"
        )
    return timeout


def _provider_environment() -> dict[str, str]:
    environment = tool_environment()
    environment.pop(_PROJECTION_AUTHORIZATION_ENV, None)
    environment[LAUNCHER_PROCESS_ENV] = str(os.getpid())
    return environment


def _provider_paths(pythonpath: str, entry_point: str) -> list[str]:
    module = EntryPoint(name="", value=entry_point, group="").module
    parts = module.split(".")
    selected = []
    for entry in pythonpath.split(os.pathsep):
        if not entry:
            continue
        root = str(Path(entry).resolve())
        search = [root]
        for depth in range(1, len(parts) + 1):
            spec = PathFinder.find_spec(".".join(parts[:depth]), search)
            if spec is None:
                break
            search = list(spec.submodule_search_locations or ())
        else:
            selected.append(root)
    return selected


def _write_request(path: Path, payload: dict[str, object]) -> None:
    encoder = json.JSONEncoder(
        ensure_ascii=False,
        separators=(",", ":"),
    )
    total = 0
    with path.open("wb") as stream:
        for chunk in encoder.iterencode(payload):
            encoded = chunk.encode("utf-8")
            total += len(encoded)
            if total > _REQUEST_LIMIT:
                raise ProviderOperationError(
                    "Provider operation request exceeds the "
                    f"{_REQUEST_LIMIT}-byte limit"
                )
            stream.write(encoded)


def _run_provider_process(
    payload: dict[str, object],
    cancellation: ProviderCancellation,
    timeout: float,
    *,
    decoder: Callable[[object, Path], _Decoded] | None = None,
) -> object | _Decoded:
    if cancellation.cancelled:
        raise ProviderOperationCancelled("Provider operation was cancelled")
    supervisor = ProcessSupervisor()
    unregister = cancellation.register(supervisor.cancel)
    try:
        with TemporaryDirectory(prefix="marimo-studio-provider-") as directory:
            root = Path(directory).resolve()
            request_path = root / "request.json"
            response_path = root / "response.json"
            _write_request(request_path, payload)
            environment = _provider_environment()
            provider = cast(dict[str, str], payload["provider"])
            paths = _provider_paths(
                environment.pop("PYTHONPATH", ""), provider["entry_point"]
            )
            try:
                with _relay_activity(root / ACTIVITY_LOG, current_provider_operation()):
                    completed = supervisor.run(
                        [
                            sys.executable,
                            "-m",
                            "marimo_studio._providers.host.operations.worker",
                            str(request_path),
                            str(response_path),
                            *paths,
                        ],
                        timeout,
                        cwd=root,
                        env=environment,
                    )
            except (OSError, ProcessCleanupError) as error:
                if cancellation.cancelled:
                    raise ProviderOperationCancelled(
                        "Provider operation was cancelled"
                    ) from error
                raise ProviderOperationError(str(error)) from error
            if cancellation.cancelled:
                raise ProviderOperationCancelled("Provider operation was cancelled")
            if completed.timed_out:
                raise ProviderOperationError(
                    f"Provider operation exceeded its {timeout:g} second limit"
                )
            if completed.output_too_large:
                raise ProviderOperationError(
                    "Provider operation produced too much output"
                )
            try:
                response = json.loads(_read_response(response_path))
            except (OSError, ValueError) as error:
                stderr = completed.stderr.decode(errors="replace").strip()
                output = "\n".join(stderr.splitlines()[-20:])
                raise ProviderOperationError(
                    f"Provider process exited with status {completed.returncode} "
                    "before returning a complete result. "
                    "Check the provider installation and retry."
                    + (f"\n{output}" if output else "")
                ) from error
            if not isinstance(response, dict) or set(response) != {
                "schema",
                "ok",
                "value",
            }:
                raise ProviderOperationError(
                    "Provider operation returned an invalid response"
                )
            if response["schema"] != 1 or type(response["ok"]) is not bool:
                raise ProviderOperationError(
                    "Provider operation returned an invalid response"
                )
            if not response["ok"]:
                error = response["value"]
                raise ProviderOperationError(
                    error
                    if isinstance(error, str) and error
                    else "Provider operation failed"
                )
            value = response["value"]
            decoded = value if decoder is None else decoder(value, root / "transfer")
            if cancellation.cancelled:
                raise ProviderOperationCancelled("Provider operation was cancelled")
            return decoded
    finally:
        unregister()


@contextmanager
def _relay_activity(
    log: Path, operation: ProviderOperationControl | None
) -> Generator[None]:
    """Report each activity the worker appends to `log` to `operation`, in
    order, while the worker runs and once more after it exits."""
    if operation is None:
        yield
        return
    stopped = threading.Event()
    tree = FileTree(log.parent)
    read = 0

    def relay() -> None:
        nonlocal read
        try:
            # Provider code can write to the log or replace it, so each poll
            # opens a regular file alone and reads a bounded tail of it.
            with tree.open(log) as stream:
                stream.seek(read)
                chunk = stream.read(_ACTIVITY_READ_LIMIT)
        except OSError:
            return
        complete = chunk[: chunk.rfind(b"\n") + 1]
        read += len(complete)
        for line in complete.decode(errors="replace").splitlines():
            if line in _ACTIVITIES:
                operation.report(cast(ProviderActivity, line))

    def poll() -> None:
        while not stopped.wait(_ACTIVITY_POLL):
            relay()

    poller = threading.Thread(target=poll, name="studio-provider-activity")
    poller.start()
    try:
        yield
    finally:
        stopped.set()
        poller.join()
        relay()


def _read_response(path: Path) -> bytes:
    try:
        return FileTree(path.parent).read(path, max_bytes=_RESULT_LIMIT).content
    except ConcurrentChangeError as error:
        raise ProviderOperationError(
            "Provider operation response changed while read"
        ) from error
    except (UnsafePathError, FileTooLargeError) as error:
        raise ProviderOperationError(
            "Provider operation response is invalid"
        ) from error
