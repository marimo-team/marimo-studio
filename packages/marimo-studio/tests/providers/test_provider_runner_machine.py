"""Model a provider request's commands against its two time budgets.

Each rule runs one command, a download or a build command, that takes a drawn
time on a fake clock. The model charges it to its budget and predicts whether
it completes, hits its own limit, or runs its budget out, which ends the
request. A second caller tries to start a command while another one runs, and
while a download reports that it starts or ends.
The operation's observer sees `downloading` while a download runs and the
final activity once a budget runs out.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

import marimo_studio._processes.provider_runner as provider_runner_module
from marimo_studio._processes.cancellation import (
    ProviderActivity,
    ProviderOperationControl,
    observe_provider_activity,
)
from marimo_studio._processes.provider_runner import create_provider_runner
from marimo_studio._processes.supervisor import ProcessResult
from marimo_studio.view_providers import ProviderCommandError

BUDGET = 120.0
DOWNLOADS = provider_runner_module.PROVIDER_DOWNLOAD_TIMEOUT
_ROOT = Path(__file__).parent


def _seconds(least: int, most: int) -> st.SearchStrategy[float]:
    """Draw eighths of a second, which the clock adds and subtracts exactly."""
    return st.integers(8 * least, 8 * most).map(lambda eighths: eighths / 8)


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class _Supervisor:
    """Run a command for the duration its first argument names, on the clock.

    A command named `hold` waits for `release` before it ends."""

    clock: _Clock
    started = threading.Event()
    release = threading.Event()

    def __init__(self, **_kwargs: Any) -> None:
        return

    def run(self, command: list[str], timeout: float, **_kwargs: Any) -> ProcessResult:
        if command[0] == "hold":
            _Supervisor.started.set()
            assert _Supervisor.release.wait(5)
            return ProcessResult(0, b"", b"")
        duration = float(command[0])
        elapsed = min(duration, timeout)
        _Supervisor.clock.now += elapsed
        return ProcessResult(0, b"", b"", timed_out=duration > timeout)

    def cancel(self) -> None:
        return


class ProviderRequest(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.patch = pytest.MonkeyPatch()
        _Supervisor.clock = clock = _Clock()
        self.patch.setattr(provider_runner_module, "monotonic", clock)
        self.patch.setattr(provider_runner_module, "ProcessSupervisor", _Supervisor)
        self.seen: list[ProviderActivity] = []
        with observe_provider_activity(self.seen.append):
            self.control = ProviderOperationControl()
        self.before_report: Callable[[], None] | None = None
        self.runner = create_provider_runner(
            _ROOT, self.control.cancellation, BUDGET, report=self._report
        )
        self.remaining = {"building": BUDGET, "downloading": DOWNLOADS}
        self.ran_out: str | None = None
        self.expected: list[ProviderActivity] = []

    def teardown(self) -> None:
        self.patch.undo()

    def _report(self, activity: ProviderActivity) -> None:
        if self.before_report is not None:
            self.before_report()
        self.control.report(activity)

    def _run(self, downloads: bool, command: str, timeout: float | None) -> object:
        try:
            return self.runner.run(
                [command], cwd=_ROOT, timeout=timeout, downloads=downloads
            )
        except ProviderCommandError as error:
            return error

    @rule(
        downloads=st.booleans(),
        duration=_seconds(0, 700),
        timeout=st.none() | _seconds(1, 300),
    )
    def run_command(
        self, downloads: bool, duration: float, timeout: float | None
    ) -> None:
        self.run(downloads, duration, timeout)

    def run(self, downloads: bool, duration: float, timeout: float | None) -> None:
        phase = "downloading" if downloads else "building"
        outcome = self._run(downloads, repr(duration), timeout)
        if self.ran_out is not None:
            assert isinstance(outcome, ProviderCommandError)
            assert outcome.timed_out
            return
        remaining = self.remaining[phase]
        limit = remaining if timeout is None else min(timeout, remaining)
        by_budget = timeout is None or remaining <= timeout
        if remaining <= 0:
            self.ran_out = phase
            self.expected.append(
                "downloads-exhausted" if downloads else "build-exhausted"
            )
            assert isinstance(outcome, ProviderCommandError)
            return
        if downloads:
            self.expected.append("downloading")
        self.remaining[phase] = max(0.0, remaining - min(duration, limit))
        if duration > limit:
            assert isinstance(outcome, ProviderCommandError)
            assert outcome.timed_out
            if by_budget:
                self.ran_out = phase
                self.expected.append(
                    "downloads-exhausted" if downloads else "build-exhausted"
                )
                return
        else:
            assert not isinstance(outcome, ProviderCommandError)
        if downloads:
            self.expected.append("building")

    @rule(downloads=st.booleans())
    def spend_a_budget_exactly(self, downloads: bool) -> None:
        """Run a command that ends as its budget does, without a timeout."""
        self.run(
            downloads, self.remaining["downloading" if downloads else "building"], None
        )

    @rule(duration=_seconds(0, 700), second=_seconds(0, 700))
    def run_while_a_download_reports(self, duration: float, second: float) -> None:
        """Start a build command each time a download is about to report."""
        outcomes: list[object] = []

        def start_second() -> None:
            caller = threading.Thread(
                target=lambda: outcomes.append(self._run(False, repr(second), None))
            )
            caller.start()
            caller.join(5)
            assert not caller.is_alive()

        self.before_report = start_second
        try:
            self.run(True, duration, None)
        finally:
            self.before_report = None
        for outcome in outcomes:
            assert isinstance(outcome, ProviderCommandError)
            assert "one at a time" in str(outcome)

    @rule()
    def run_while_another_runs(self) -> None:
        if self.ran_out is None and self.remaining["building"] <= 0:
            # The held command is the one that finds its budget spent.
            self.ran_out = "building"
            self.expected.append("build-exhausted")
        _Supervisor.started.clear()
        _Supervisor.release.clear()
        first: list[object] = []
        holder = threading.Thread(
            target=lambda: first.append(self._run(False, "hold", None))
        )
        holder.start()
        try:
            if self.ran_out is None:
                assert _Supervisor.started.wait(5)
            second = self._run(False, repr(0.0), None)
            assert isinstance(second, ProviderCommandError)
            if self.ran_out is None:
                assert "one at a time" in str(second)
        finally:
            _Supervisor.release.set()
            holder.join(5)
        assert not holder.is_alive()
        if self.ran_out is None:
            assert not isinstance(first[0], ProviderCommandError)

    @invariant()
    def activity_follows_the_commands(self) -> None:
        assert self.seen == self.expected

    @invariant()
    def a_budget_that_ran_out_ends_the_request(self) -> None:
        final = {
            None: "building",
            "downloading": "downloads-exhausted",
            "building": "build-exhausted",
        }
        assert self.control.activity == final[self.ran_out]


ProviderRequest.TestCase.settings = settings(
    max_examples=80, stateful_step_count=20, deadline=None
)
test_provider_request = ProviderRequest.TestCase
