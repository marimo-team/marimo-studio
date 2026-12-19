"""Stop a provider's worker that hangs, within the budget it is spending.

The worker's runner stops the commands of a request. These tests cover the
launcher's own limit, which stops a worker that hangs in the provider's code. A
scripted worker reports its activity through the log the launcher reads, and
spends the seconds of its script on a fake clock.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import marimo_studio._providers.host.operations.process as process_module
from marimo_studio._processes.cancellation import (
    ProviderActivity,
    ProviderOperationControl,
    observe_provider_activity,
    provider_cancellation,
)
from marimo_studio._processes.supervisor import ProcessResult
from marimo_studio._providers.host.operations.codec import ACTIVITY_LOG
from marimo_studio._providers.host.operations.process import (
    ProviderOperationError,
    ProviderProcessSpec,
    availability_in_provider_process,
    build_in_provider_process,
)
from marimo_studio.view_providers import ProviderCancellation, ViewProject

from ..provider_test_support import inspection, provider_build_request

SPEC = ProviderProcessSpec("test/limit", "limit", "test", "1", "json:loads")
HANG = math.inf
Script = list[tuple[ProviderActivity, float]]


class Worker:
    """A worker that spends each `(activity, seconds)` of `script` in turn, then
    exits without an answer."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, script: Script) -> None:
        self.now = 0.0
        self.finished = False
        self._script = script
        monkeypatch.setattr(process_module, "monotonic", lambda: self.now)
        monkeypatch.setattr(process_module, "ProcessSupervisor", lambda: self)
        monkeypatch.setattr(process_module, "_ACTIVITY_POLL", 0.001)
        self._relayed: list[ProviderActivity] = []
        self.observer = self._relayed.append

    def cancel(self) -> None:
        return

    def run(
        self, _command: list[str], ran_out: Callable[[], bool], *, cwd: Path, **_: Any
    ) -> ProcessResult:
        current: ProviderActivity = "building"
        for activity, seconds in self._script:
            if activity != current:
                self._report(cwd / ACTIVITY_LOG, activity)
                current = activity
            spent = 0.0
            while spent < seconds:
                if ran_out():
                    return ProcessResult(-9, b"", b"", timed_out=True)
                self.now += 1
                spent += 1
        self.finished = True
        return ProcessResult(0, b"", b"")

    def _report(self, log: Path, activity: ProviderActivity) -> None:
        """Append `activity`, and wait until the launcher read it."""
        seen = len(self._relayed)
        with log.open("a", encoding="utf-8") as stream:
            stream.write(f"{activity}\n")
        deadline = time.monotonic() + 10
        while len(self._relayed) == seen:
            assert time.monotonic() < deadline, "The launcher read no activity"
            time.sleep(0.001)


def build(worker: Worker, tmp_path: Path) -> str:
    """Build with a 120 second budget, and return why it failed."""
    root = tmp_path / "view"
    root.mkdir()
    (root / "view.toml").write_text("schema = 2\n", encoding="utf-8")
    project = ViewProject("dashboard", root, root / "view.toml", SPEC.key, {})
    request = provider_build_request(
        project, inspection(), tmp_path / "staging", command_timeout=120.0
    )
    with observe_provider_activity(worker.observer):
        control = ProviderOperationControl()
    with (
        provider_cancellation(control),
        pytest.raises(ProviderOperationError) as error,
    ):
        build_in_provider_process(SPEC, request)
    return str(error.value)


@pytest.mark.parametrize(
    ("script", "stopped", "message"),
    [
        ([("building", HANG)], 130, "Provider operation exceeded its 130 second"),
        ([("downloading", HANG)], 610, "downloads ran past their 610 second"),
        (
            [("building", 20), ("downloading", 500), ("building", HANG)],
            630,
            "Provider operation exceeded its 130 second",
        ),
        (
            [
                ("downloading", 300),
                ("building", 60),
                ("downloading", 300),
                ("building", 60),
                ("downloading", HANG),
            ],
            730,
            "downloads ran past their 610 second",
        ),
    ],
    ids=["own code", "download", "own code after a download", "alternating"],
)
def test_a_worker_that_hangs_ends_with_the_budget_it_spends(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    script: Script,
    stopped: float,
    message: str,
) -> None:
    worker = Worker(monkeypatch, script)

    assert message in build(worker, tmp_path)
    assert worker.now == stopped


def test_a_build_that_alternates_gets_each_budget_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    turns: Script = [("downloading", 100), ("building", 20)]
    worker = Worker(monkeypatch, turns * 6)

    assert "before returning a complete result" in build(worker, tmp_path)
    assert (worker.finished, worker.now) == (True, 720)


def test_an_operation_without_commands_gets_no_time_for_downloads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = Worker(monkeypatch, [("downloading", HANG)])
    with observe_provider_activity(worker.observer):
        control = ProviderOperationControl()

    with (
        provider_cancellation(control),
        pytest.raises(ProviderOperationError, match="exceeded its 10 second limit"),
    ):
        availability_in_provider_process(SPEC, ProviderCancellation())
    assert worker.now == 10
