"""Compose provider commands with Studio process ownership."""

from __future__ import annotations

import math
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from time import monotonic
from typing import Literal

from marimo_studio._processes.cancellation import ProviderActivity
from marimo_studio._processes.operation import (
    ProviderCancellation,
    ProviderCommandError,
    ProviderCommandResult,
    ProviderRunner,
)
from marimo_studio._processes.supervisor import ProcessCleanupError, ProcessSupervisor
from marimo_studio._processes.tools import tool_environment

DEFAULT_PROVIDER_COMMAND_TIMEOUT = 120.0
PROVIDER_DOWNLOAD_TIMEOUT = 600.0
"""How long the download commands of one provider request may run in all."""

_Phase = Literal["building", "downloading"]
_RunnerState = Literal["idle", "building", "downloading", "exhausted"]
_EXHAUSTED: dict[_Phase, ProviderActivity] = {
    "building": "build-exhausted",
    "downloading": "downloads-exhausted",
}


def _positive_finite_timeout(value: object) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ProviderCommandError(
            "Provider command timeout must be a finite positive number"
        )
    return float(value)


def _limit_message(phase: _Phase, limit: float) -> str:
    if phase == "downloading":
        return f"Provider downloads ran past their {limit:g} second limit"
    return f"Provider build commands ran past their {limit:g} second budget"


class _SupervisedProviderRunner:
    """Run one request's commands one at a time within two time budgets.

    Commands marked as downloads share the download limit, and every other
    command shares the build budget. `_state` is `idle` between commands and
    names the budget of the command that runs until the command's activity is
    reported, so the reports of two commands never interleave. It ends in
    `exhausted` once a budget runs out, after which every command fails with
    that budget's error.
    """

    def __init__(
        self,
        root: Path,
        cancellation: ProviderCancellation,
        command_timeout: float,
        *,
        report: Callable[[ProviderActivity], None] | None,
        owns_process_tree: bool,
    ) -> None:
        self._root = root.resolve()
        self._cancellation = cancellation
        self._limits: dict[_Phase, float] = {
            "building": _positive_finite_timeout(command_timeout),
            "downloading": PROVIDER_DOWNLOAD_TIMEOUT,
        }
        self._remaining = dict(self._limits)
        self._report = report
        self._owns_process_tree = owns_process_tree
        self._lock = threading.Lock()
        self._state: _RunnerState = "idle"
        self._exhausted: ProviderCommandError | None = None

    def run(
        self,
        command: Sequence[str],
        *,
        cwd: Path,
        timeout: float | None = None,
        environment: Mapping[str, str] | None = None,
        downloads: bool = False,
    ) -> ProviderCommandResult:
        if not command or any(
            not isinstance(item, str) or not item for item in command
        ):
            raise ProviderCommandError(
                "Provider command arguments must be non-empty strings"
            )
        working_directory = cwd.resolve()
        try:
            working_directory.relative_to(self._root)
        except ValueError as error:
            raise ProviderCommandError(
                f"Provider working directory is outside the view snapshot: {cwd}"
            ) from error
        requested = None if timeout is None else _positive_finite_timeout(timeout)
        if self._cancellation.cancelled:
            raise ProviderCommandError("Provider operation was cancelled")
        phase: _Phase = "downloading" if downloads else "building"
        selected, budget_limited = self._start(phase, requested)
        supervisor = (
            ProcessSupervisor()
            if self._owns_process_tree
            else ProcessSupervisor(owns_process_tree=False)
        )
        unregister = self._cancellation.register(supervisor.cancel)
        child_environment = (
            tool_environment() if environment is None else dict(environment)
        )
        started = monotonic()
        timed_out = False
        try:
            completed = supervisor.run(
                list(command),
                selected,
                cwd=working_directory,
                env=child_environment,
            )
            timed_out = completed.timed_out
        except (OSError, ProcessCleanupError) as error:
            raise ProviderCommandError(str(error)) from error
        finally:
            unregister()
            self._finish(
                phase, monotonic() - started, exhausted=timed_out and budget_limited
            )
        if timed_out:
            if budget_limited:
                raise _copy(self._exhausted)
            raise ProviderCommandError(
                f"Provider command exceeded its {requested:g} second limit",
                timed_out=True,
            )
        if completed.output_too_large:
            raise ProviderCommandError(
                "Provider command produced more output than Studio accepts"
            )
        if self._cancellation.cancelled:
            raise ProviderCommandError("Provider operation was cancelled")
        return ProviderCommandResult(
            completed.returncode,
            completed.stdout.decode(errors="replace"),
            completed.stderr.decode(errors="replace"),
        )

    def _start(self, phase: _Phase, requested: float | None) -> tuple[float, bool]:
        """Enter `phase` and return the command's time limit, and whether the
        phase's remaining budget sets it."""
        with self._lock:
            if self._state == "exhausted":
                raise _copy(self._exhausted)
            if self._state != "idle":
                raise ProviderCommandError(
                    "Provider commands in one request run one at a time"
                )
            self._state = phase
        remaining = self._remaining[phase]
        if remaining <= 0:
            self._finish(phase, 0.0, exhausted=True)
            raise _copy(self._exhausted)
        if phase == "downloading":
            self._tell("downloading")
        if requested is None or remaining <= requested:
            return remaining, True
        return requested, False

    def _finish(self, phase: _Phase, elapsed: float, *, exhausted: bool) -> None:
        """Charge the command to `phase`, report its end, and leave `phase`."""
        self._remaining[phase] = max(0.0, self._remaining[phase] - elapsed)
        try:
            if exhausted:
                self._tell(_EXHAUSTED[phase])
            elif phase == "downloading":
                self._tell("building")
        finally:
            with self._lock:
                if exhausted:
                    self._state = "exhausted"
                    self._exhausted = ProviderCommandError(
                        _limit_message(phase, self._limits[phase]), timed_out=True
                    )
                else:
                    self._state = "idle"

    def _tell(self, activity: ProviderActivity) -> None:
        if self._report is not None:
            self._report(activity)


def _copy(error: ProviderCommandError | None) -> ProviderCommandError:
    assert error is not None
    return ProviderCommandError(str(error), timed_out=error.timed_out)


def create_provider_runner(
    root: Path,
    cancellation: ProviderCancellation,
    command_timeout: float = DEFAULT_PROVIDER_COMMAND_TIMEOUT,
    *,
    report: Callable[[ProviderActivity], None] | None = None,
    owns_process_tree: bool = True,
) -> ProviderRunner:
    """Create one supervised command runner confined to ``root``.

    ``report`` receives the request's activity as its commands move between
    the download limit and the build budget.
    """
    return _SupervisedProviderRunner(
        root,
        cancellation,
        command_timeout,
        report=report,
        owns_process_tree=owns_process_tree,
    )
