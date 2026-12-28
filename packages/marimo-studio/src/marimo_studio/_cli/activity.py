"""Keep long CLI operations observable between producer progress events."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from threading import Event, Lock, Thread
from typing import TYPE_CHECKING

from marimo_studio._delivery.progress import StaticExportProgress
from marimo_studio._processes.cancellation import (
    ProviderActivity,
    observe_provider_activity,
)

if TYPE_CHECKING:
    from marimo_studio._cli.diagnostics import DiagnosticStream


@contextmanager
def activity(
    stream: DiagnosticStream,
    *,
    phase: str,
    view: str | None,
    interval: float = 5.0,
) -> Generator[Callable[[StaticExportProgress], None]]:
    started = time.monotonic()
    stopped = Event()
    lock = Lock()
    failures: list[BaseException] = []
    status: dict[str, object] = {"view": view, "phase": phase}
    latest: list[StaticExportProgress] = []

    def progress(event: StaticExportProgress) -> None:
        with lock:
            latest[:] = [event]
            status["phase"] = event.event.kind
            stream.emit_progress(event)

    def heartbeat() -> None:
        try:
            while not stopped.wait(interval):
                with lock:
                    elapsed = time.monotonic() - started
                    details = {**status, "elapsed_seconds": elapsed}
                    doing = latest[0].describe() if latest else f"Running {phase}"
                    message = f"{doing} ({elapsed:.0f} s)"
                    if not stream.emit(
                        code="heartbeat",
                        severity="info",
                        message=message,
                        details=details,
                    ):
                        stream.write_activity(message)
        except BaseException as error:
            failures.append(error)

    worker = Thread(target=heartbeat, name="studio-progress")
    worker.start()
    try:
        yield progress
    finally:
        stopped.set()
        worker.join()
        if failures and sys.exc_info()[0] is None:
            raise failures[0]


@contextmanager
def provider_downloads(stream: DiagnosticStream, view: str | None) -> Generator[None]:
    """Say once when a provider starts downloading the dependencies of `view`,
    or of one of the workspace's views."""
    said = Event()

    def report(activity: ProviderActivity) -> None:
        if activity != "downloading" or said.is_set():
            return
        said.set()
        message = (
            f"Downloading the dependencies of {view or 'a view'}'s provider. "
            "Studio keeps them for later builds."
        )
        if not stream.emit(
            code="provider-downloading",
            severity="info",
            message=message,
            details={} if view is None else {"view": view},
        ):
            stream.write_activity(message)

    with observe_provider_activity(report):
        yield
