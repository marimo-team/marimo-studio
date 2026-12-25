"""Protect process, pipe, descendant, and supervisor cleanup ownership."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

import marimo_studio._processes.process_owner as process_owner
import marimo_studio._processes.supervisor as process_supervisor

from ..async_test_support import wait_for_event
from ..process_test_support import kill_survivors, live_process, wait_until_dead

pytestmark = pytest.mark.native_process

_POSIX_ONLY = pytest.mark.skipif(
    os.name != "posix",
    reason="POSIX process groups are required",
)


class _ProcessOwnerProxy:
    def __init__(self, owner: process_owner.ProcessOwner) -> None:
        self._owner = owner
        self.launch_environment = owner.launch_environment

    def attach(self, process: subprocess.Popen[bytes]) -> None:
        self._owner.attach(process)

    def terminate(self) -> None:
        self._owner.terminate()

    def close(self) -> None:
        self._owner.close()


class _FakeProcessOwner:
    def __init__(
        self,
        *,
        terminate: Callable[[], None] | None = None,
        close: Callable[[], None] | None = None,
    ) -> None:
        self.launch_environment: dict[str, str] = {}
        self._terminate = terminate
        self._close = close

    def attach(self, _process: object) -> None:
        return

    def terminate(self) -> None:
        if self._terminate is not None:
            self._terminate()

    def close(self) -> None:
        if self._close is not None:
            self._close()


@_POSIX_ONLY
def test_tagged_process_scan_skips_unreadable_same_user_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import psutil

    def unreadable_environment() -> dict[str, str]:
        raise SystemError(
            "proc_environ could not inspect the process"
        ) from PermissionError("process arguments are protected")

    uid = os.getuid()
    unreadable = SimpleNamespace(
        pid=100,
        info={"uids": SimpleNamespace(real=uid)},
        environ=unreadable_environment,
    )
    owned = SimpleNamespace(
        pid=101,
        info={"uids": SimpleNamespace(real=uid)},
        environ=lambda: {"_MARIMO_STUDIO_PROCESS_OWNER": "owner-token"},
    )
    monkeypatch.setattr(psutil, "process_iter", lambda _attrs: [unreadable, owned])

    owner = process_owner._PosixProcessOwner(
        {},
        owner_token="owner-token",
        group_token="group-token",
    )

    assert owner._matching_detached_processes(psutil) == [owned]


@_POSIX_ONLY
def test_tagged_process_scan_reports_an_unexpected_system_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import psutil

    def broken_environment() -> dict[str, str]:
        raise SystemError("unexpected psutil failure")

    process = SimpleNamespace(
        info={"uids": SimpleNamespace(real=os.getuid())},
        environ=broken_environment,
    )
    monkeypatch.setattr(psutil, "process_iter", lambda _attrs: [process])

    owner = process_owner._PosixProcessOwner(
        {},
        owner_token="owner-token",
        group_token="group-token",
    )

    with pytest.raises(SystemError, match="unexpected psutil failure"):
        owner._matching_detached_processes(psutil)


@pytest.mark.parametrize("exit_state", ("exiting", "gone"))
@pytest.mark.parametrize(
    "moment", ("before-listing", "after-listing", "after-counters")
)
@_POSIX_ONLY
def test_tagged_process_scan_finds_a_process_that_daemonizes_during_it(
    monkeypatch: pytest.MonkeyPatch,
    moment: str,
    exit_state: str,
) -> None:
    import psutil

    owned = {"_MARIMO_STUDIO_PROCESS_OWNER": "owner-token"}
    # The environment of each listed process. Process 101 forks 102 and exits
    # at one moment of the first scan. While it exits, its PID stays listed and
    # its environment reads as empty.
    environments = {100: {"PATH": ""}, 101: owned}

    def daemonize(now: str) -> None:
        if now != moment:
            return
        environments[102] = owned
        if exit_state == "gone":
            environments.pop(101, None)
        else:
            environments[101] = {}

    def counters(last_pid: int) -> process_owner._TaskCounters:
        return process_owner._TaskCounters(
            last_pid=last_pid, tasks=50, forks=1000 + last_pid, pid_max=32768
        )

    def read_counters() -> process_owner._TaskCounters:
        read = counters(max(environments))
        daemonize("after-counters")
        return read

    def list_proc(_path: str) -> list[str]:
        daemonize("before-listing")
        names = ["self", "loadavg", *map(str, environments)]
        daemonize("after-listing")
        return names

    def process(pid: int) -> SimpleNamespace:
        if pid not in environments:
            raise psutil.NoSuchProcess(pid)
        return SimpleNamespace(
            pid=pid,
            as_dict=lambda attrs: {"uids": SimpleNamespace(real=os.getuid())},
            environ=lambda: environments[pid],
        )

    owner = process_owner._PosixProcessOwner(
        {},
        owner_token="owner-token",
        group_token="group-token",
        launched=counters(99),
    )
    owner.attach(cast("subprocess.Popen[bytes]", SimpleNamespace(pid=100)))
    monkeypatch.setattr(process_owner, "_task_counters", read_counters)
    monkeypatch.setattr(process_owner.os, "listdir", list_proc)
    monkeypatch.setattr(psutil, "Process", process)

    found = owner._matching_detached_processes(psutil)

    assert [process.pid for process in found] == [102]


@_POSIX_ONLY
def test_tagged_process_scan_ends_while_unrelated_processes_keep_exiting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import psutil

    last = 100
    listings = 0

    def counters() -> process_owner._TaskCounters:
        return process_owner._TaskCounters(
            last_pid=last, tasks=50, forks=1000 + last, pid_max=32768
        )

    def list_proc(_path: str) -> list[str]:
        # Each listing names a new process that is gone before the scan reads it.
        nonlocal last, listings
        listings += 1
        assert listings < 50, "the scan does not end"
        last += 1
        return ["100", str(last)]

    def process(pid: int) -> SimpleNamespace:
        if pid != 100:
            raise psutil.NoSuchProcess(pid)
        return SimpleNamespace(
            pid=pid,
            as_dict=lambda attrs: {"uids": SimpleNamespace(real=os.getuid())},
            environ=lambda: {"PATH": ""},
        )

    owner = process_owner._PosixProcessOwner(
        {},
        owner_token="owner-token",
        group_token="group-token",
        launched=process_owner._TaskCounters(
            last_pid=99, tasks=50, forks=1099, pid_max=32768
        ),
    )
    owner.attach(cast("subprocess.Popen[bytes]", SimpleNamespace(pid=100)))
    monkeypatch.setattr(process_owner, "_task_counters", counters)
    monkeypatch.setattr(process_owner.os, "listdir", list_proc)
    monkeypatch.setattr(psutil, "Process", process)

    assert owner._matching_detached_processes(psutil) == []


def test_process_supervisor_times_out_and_terminates_the_worker() -> None:
    supervisor = process_supervisor.ProcessSupervisor()

    result = supervisor.run(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        timeout=0.05,
    )

    assert result.timed_out
    assert result.returncode != 0


def test_process_supervisor_bounds_stdout_and_stderr() -> None:
    cases = (
        (
            "stderr",
            "import sys; sys.stderr.buffer.write(b'x' * 2_100_000)",
            process_supervisor._MAX_ERROR_BYTES,
        ),
        (
            "stdout",
            "import os; os.write(1, b'x' * 2_100_000)",
            process_supervisor.MAX_PROCESS_STDOUT_BYTES,
        ),
    )

    for stream, script, limit in cases:
        result = process_supervisor.ProcessSupervisor().run(
            [sys.executable, "-c", script],
            timeout=5,
        )

        assert result.output_too_large, stream
        assert len(getattr(result, stream)) == limit, stream


def test_process_supervisor_drains_output_after_worker_exit() -> None:
    supervisor = process_supervisor.ProcessSupervisor()

    result = supervisor.run(
        [
            sys.executable,
            "-c",
            "import os; os.write(1, b'x' * 1_000_000)",
        ],
        timeout=5,
    )

    assert result.returncode == 0
    assert not result.output_too_large
    assert result.stdout == b"x" * 1_000_000


@_POSIX_ONLY
def test_exit_observer_confirms_a_fast_exit_after_a_missed_queue_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import psutil

    process = cast(
        subprocess.Popen[bytes],
        SimpleNamespace(pid=42, returncode=None),
    )

    class Queue:
        @staticmethod
        def control(*_args: object) -> list[object]:
            return []

    observer = object.__new__(process_supervisor._ProcessExitObserver)
    observer._process = process
    observer._exited = False
    observer._queue = Queue()
    monkeypatch.setattr(process_supervisor.os, "waitid", None, raising=False)
    monkeypatch.setattr(
        psutil,
        "Process",
        lambda pid: SimpleNamespace(
            status=lambda: psutil.STATUS_ZOMBIE if pid == process.pid else "running"
        ),
    )

    assert observer.exited()


def test_process_supervisor_cancellation_terminates_the_worker(
    monkeypatch,
) -> None:
    started = threading.Event()
    native_start = process_supervisor._start_process

    def start(*args, **kwargs):
        process = native_start(*args, **kwargs)
        started.set()
        return process

    monkeypatch.setattr(process_supervisor, "_start_process", start)
    supervisor = process_supervisor.ProcessSupervisor()
    results: list[process_supervisor.ProcessResult] = []
    worker = threading.Thread(
        target=lambda: results.append(
            supervisor.run(
                [sys.executable, "-c", "import time; time.sleep(60)"],
                timeout=60,
            )
        )
    )
    worker.start()
    assert started.wait(timeout=2)

    supervisor.cancel()
    worker.join(timeout=5)

    assert not worker.is_alive()
    assert results[0].returncode != 0


@_POSIX_ONLY
def test_process_supervisor_cancellation_does_not_block_asyncio(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(process_supervisor, "_TERMINATION_TIMEOUT", 0.2)
    supervisor = process_supervisor.ProcessSupervisor()
    ready = tmp_path / "ready"

    async def exercise() -> process_supervisor.ProcessResult:
        worker = asyncio.create_task(
            asyncio.to_thread(
                supervisor.run,
                [
                    sys.executable,
                    "-c",
                    (
                        "import pathlib, signal, time; "
                        "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                        f"pathlib.Path({str(ready)!r}).touch(); "
                        "time.sleep(30)"
                    ),
                ],
                60,
            )
        )
        while not ready.exists():
            await asyncio.sleep(0.01)
        supervisor.cancel()
        heartbeat = asyncio.Event()
        asyncio.get_running_loop().call_soon(heartbeat.set)
        await wait_for_event(heartbeat)
        assert not worker.done()
        result = await worker
        return result

    result = asyncio.run(exercise())

    assert result.returncode != 0


def test_process_supervisor_does_not_start_after_early_cancellation(
    monkeypatch,
) -> None:
    def fail_start(*_args, **_kwargs):
        raise AssertionError("cancelled supervisor started a process")

    monkeypatch.setattr(process_supervisor, "_start_process", fail_start)
    supervisor = process_supervisor.ProcessSupervisor()
    supervisor.cancel()

    result = supervisor.run([sys.executable, "-c", "pass"], timeout=1)

    assert result.returncode != 0


def test_process_supervisor_cleans_descendants_after_the_worker_exits() -> None:
    supervisor = process_supervisor.ProcessSupervisor()
    child = ""

    try:
        result = supervisor.run(
            [
                sys.executable,
                "-c",
                (
                    "import psutil, subprocess, sys; "
                    "child = subprocess.Popen([sys.executable, '-c', "
                    "'import time; time.sleep(30)']); "
                    "process = psutil.Process(child.pid); "
                    "print(f'{process.pid}_{process.create_time()!r}', flush=True)"
                ),
            ],
            timeout=5,
        )
        child = result.stdout.decode().strip()

        assert result.returncode == 0
        wait_until_dead((child,), timeout=2)
    finally:
        if child:
            kill_survivors((child,))


def test_process_supervisor_cleans_up_when_exit_observer_setup_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process: subprocess.Popen[bytes] | None = None
    native_start = process_supervisor._start_process
    native_owner_factory = process_supervisor.create_process_owner
    cleanup_calls = 0

    def start(*args, **kwargs):
        nonlocal process
        process = native_start(*args, **kwargs)
        return process

    class CountingOwner(_ProcessOwnerProxy):
        def terminate(self) -> None:
            nonlocal cleanup_calls
            cleanup_calls += 1
            super().terminate()

    def create_owner(*args, **kwargs) -> process_owner.ProcessOwner:
        return CountingOwner(native_owner_factory(*args, **kwargs))

    def fail_observer(_process: object) -> object:
        raise RuntimeError("observer setup failed")

    monkeypatch.setattr(process_supervisor, "_start_process", start)
    monkeypatch.setattr(process_supervisor, "_ProcessExitObserver", fail_observer)
    monkeypatch.setattr(process_supervisor, "create_process_owner", create_owner)

    with pytest.raises(RuntimeError, match="observer setup failed"):
        process_supervisor.ProcessSupervisor().run(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            timeout=30,
        )

    assert process is not None
    assert process.poll() is not None
    assert cleanup_calls == 1
    assert process.stdout is not None and process.stdout.closed
    assert process.stderr is not None and process.stderr.closed


@_POSIX_ONLY
def test_observer_setup_failure_terminates_a_fast_detached_descendant(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    marker = tmp_path / "detached-child.pid"
    child = ""

    def fail_observer(_process: object) -> object:
        _wait_for_process(marker)
        raise RuntimeError("observer setup failed")

    monkeypatch.setattr(process_supervisor, "_ProcessExitObserver", fail_observer)
    try:
        with pytest.raises(RuntimeError, match="observer setup failed"):
            process_supervisor.ProcessSupervisor().run(
                [
                    sys.executable,
                    "-c",
                    (
                        "import pathlib, psutil, subprocess, sys, time; "
                        "child = subprocess.Popen([sys.executable, '-c', "
                        "'import time; time.sleep(30)'], start_new_session=True); "
                        "process = psutil.Process(child.pid); "
                        f"pathlib.Path({str(marker)!r}).write_text("
                        "f'{process.pid}_{process.create_time()!r}'); "
                        "time.sleep(30)"
                    ),
                ],
                timeout=30,
            )
        child = _wait_for_process(marker)
        assert live_process(child) is None
    finally:
        if child:
            kill_survivors((child,))


def test_process_supervisor_cleans_up_partially_started_readers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process: subprocess.Popen[bytes] | None = None
    native_process_start = process_supervisor._start_process
    native_thread_start = threading.Thread.start
    started_readers: list[threading.Thread] = []
    reader_starts = 0

    def start_process(*args, **kwargs):
        nonlocal process
        process = native_process_start(*args, **kwargs)
        return process

    def start_reader(reader: threading.Thread) -> None:
        nonlocal reader_starts
        reader_starts += 1
        if reader_starts == 2:
            raise RuntimeError("reader setup failed")
        native_thread_start(reader)
        started_readers.append(reader)

    monkeypatch.setattr(process_supervisor, "_start_process", start_process)
    monkeypatch.setattr(threading.Thread, "start", start_reader)

    with pytest.raises(RuntimeError, match="reader setup failed"):
        process_supervisor.ProcessSupervisor().run(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            timeout=30,
        )

    assert process is not None
    assert process.poll() is not None
    assert len(started_readers) == 1
    assert not started_readers[0].is_alive()
    assert process.stdout is not None and process.stdout.closed
    assert process.stderr is not None and process.stderr.closed


def test_process_supervisor_surfaces_cleanup_failure_over_setup_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = SimpleNamespace(
        pid=42,
        returncode=None,
        stdout=None,
        stderr=None,
    )
    forced_returncode = -9

    def wait(*, timeout: float) -> int:
        if process.returncode is None:
            raise subprocess.TimeoutExpired("test", timeout)
        return process.returncode

    def kill() -> None:
        process.returncode = forced_returncode

    def fail_observer(_process: object) -> object:
        raise RuntimeError("observer setup failed")

    def fail_cleanup() -> None:
        raise OSError("group cleanup failed")

    process.wait = wait
    process.kill = kill
    process.poll = lambda: process.returncode
    monkeypatch.setattr(
        process_supervisor, "_start_process", lambda *_args, **_kwargs: process
    )
    monkeypatch.setattr(process_supervisor, "_ProcessExitObserver", fail_observer)
    monkeypatch.setattr(
        process_supervisor,
        "create_process_owner",
        lambda *_args, **_kwargs: _FakeProcessOwner(terminate=fail_cleanup),
    )

    with pytest.raises(
        process_supervisor.ProcessCleanupError,
        match="group cleanup failed",
    ) as captured:
        process_supervisor.ProcessSupervisor().run(
            [sys.executable, "-c", "pass"],
            timeout=1,
        )

    assert isinstance(captured.value.__cause__, RuntimeError)
    assert str(captured.value.__cause__) == "observer setup failed"
    assert process.returncode == forced_returncode


def test_process_supervisor_fails_when_final_forced_termination_does_not_exit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kills = 0
    process = SimpleNamespace(
        pid=42,
        returncode=None,
        stdout=None,
        stderr=None,
    )

    def kill() -> None:
        nonlocal kills
        kills += 1

    def fail_observer(_process: object) -> object:
        raise RuntimeError("observer setup failed")

    process.kill = kill
    process.poll = lambda: None
    monkeypatch.setattr(
        process_supervisor, "_start_process", lambda *_args, **_kwargs: process
    )
    monkeypatch.setattr(process_supervisor, "_ProcessExitObserver", fail_observer)
    monkeypatch.setattr(
        process_supervisor,
        "create_process_owner",
        lambda *_args, **_kwargs: _FakeProcessOwner(),
    )
    monkeypatch.setattr(
        process_supervisor,
        "wait_for_exit",
        lambda _process, _timeout: False,
    )

    with pytest.raises(
        process_supervisor.ProcessCleanupError,
        match="alive after final forced termination",
    ) as captured:
        process_supervisor.ProcessSupervisor().run(
            [sys.executable, "-c", "pass"],
            timeout=1,
        )

    assert isinstance(captured.value.__cause__, RuntimeError)
    assert kills == 1


def test_process_supervisor_closes_every_owner_when_wait_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kills = 0
    owner_closed = False
    observer_closed = False
    readers_finished = False
    process = SimpleNamespace(
        pid=42,
        returncode=None,
        stdout=None,
        stderr=None,
    )

    def wait(*, timeout: float) -> int:
        del timeout
        raise OSError("wait failed")

    def kill() -> None:
        nonlocal kills
        kills += 1

    def close_owner() -> None:
        nonlocal owner_closed
        owner_closed = True

    class ExitObserver:
        @staticmethod
        def exited() -> bool:
            return True

        @staticmethod
        def close() -> None:
            nonlocal observer_closed
            observer_closed = True

    def finish_readers(*_args: object) -> None:
        nonlocal readers_finished
        readers_finished = True

    process.wait = wait
    process.kill = kill
    process.poll = lambda: None
    monkeypatch.setattr(
        process_supervisor, "_start_process", lambda *_args, **_kwargs: process
    )
    monkeypatch.setattr(
        process_supervisor, "_ProcessExitObserver", lambda _process: ExitObserver()
    )
    monkeypatch.setattr(
        process_supervisor,
        "create_process_owner",
        lambda *_args, **_kwargs: _FakeProcessOwner(close=close_owner),
    )
    monkeypatch.setattr(process_supervisor, "_start_readers", lambda *_args: ())
    monkeypatch.setattr(process_supervisor, "_finish_readers", finish_readers)

    with pytest.raises(
        process_supervisor.ProcessCleanupError,
        match="wait failed",
    ):
        process_supervisor.ProcessSupervisor().run(
            [sys.executable, "-c", "pass"],
            timeout=1,
        )

    assert kills == 1
    assert owner_closed
    assert readers_finished
    assert observer_closed


@_POSIX_ONLY
def test_process_supervisor_cleans_group_once_before_reaping_leader(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = SimpleNamespace(
        pid=42,
        returncode=None,
        stdout=None,
        stderr=None,
        reaped=False,
    )
    cleanup_calls = 0

    def wait(*, timeout: float) -> int:
        del timeout
        process.reaped = True
        process.returncode = 0
        return 0

    def cleanup() -> None:
        nonlocal cleanup_calls
        assert not process.reaped
        cleanup_calls += 1

    process.wait = wait

    class ExitObserver:
        @staticmethod
        def exited() -> bool:
            return True

        @staticmethod
        def close() -> None:
            return

    monkeypatch.setattr(
        process_supervisor, "_start_process", lambda *_args, **_kwargs: process
    )
    monkeypatch.setattr(
        process_supervisor, "_ProcessExitObserver", lambda _process: ExitObserver()
    )
    monkeypatch.setattr(process_supervisor, "_start_readers", lambda *_args: ())
    monkeypatch.setattr(process_supervisor, "_finish_readers", lambda *_args: None)
    monkeypatch.setattr(
        process_supervisor,
        "create_process_owner",
        lambda *_args, **_kwargs: _FakeProcessOwner(terminate=cleanup),
    )

    result = process_supervisor.ProcessSupervisor().run(
        [sys.executable, "-c", "pass"],
        timeout=1,
    )

    assert result.returncode == 0
    assert cleanup_calls == 1


@_POSIX_ONLY
def test_process_supervisor_terminates_detached_descendant_and_returns(
    tmp_path: Path,
) -> None:
    supervisor = process_supervisor.ProcessSupervisor()
    marker = tmp_path / "detached-child.pid"
    child = ""
    executor = ThreadPoolExecutor(max_workers=1)

    try:
        future = executor.submit(
            supervisor.run,
            [
                sys.executable,
                "-c",
                (
                    "import pathlib, psutil, subprocess, sys; "
                    "child = subprocess.Popen([sys.executable, '-c', "
                    "'import time; time.sleep(30)'], start_new_session=True); "
                    "process = psutil.Process(child.pid); "
                    "identity = f'{process.pid}_{process.create_time()!r}'; "
                    f"pathlib.Path({str(marker)!r}).write_text(identity); "
                    "print(identity, flush=True)"
                ),
            ],
            2,
        )
        result = future.result(timeout=5)
        child = result.stdout.decode().strip()

        assert result.returncode == 0
        wait_until_dead((child,), timeout=2)
    finally:
        if not child and marker.is_file():
            child = marker.read_text(encoding="utf-8")
        if child:
            kill_survivors((child,))
        executor.shutdown(wait=True, cancel_futures=True)


@pytest.mark.parametrize("finish", ("cancel", "timeout"))
@_POSIX_ONLY
def test_process_supervisor_terminates_detached_process_on_early_finish(
    tmp_path: Path,
    finish: str,
) -> None:
    supervisor = process_supervisor.ProcessSupervisor()
    marker = tmp_path / "detached-child.pid"
    executor = ThreadPoolExecutor(max_workers=1)
    child = ""
    try:
        future = executor.submit(
            supervisor.run,
            [
                sys.executable,
                "-c",
                (
                    "import pathlib, psutil, subprocess, sys, time; "
                    "child = subprocess.Popen([sys.executable, '-c', "
                    "'import time; time.sleep(30)'], start_new_session=True); "
                    "process = psutil.Process(child.pid); "
                    f"pathlib.Path({str(marker)!r}).write_text("
                    "f'{process.pid}_{process.create_time()!r}'); "
                    "time.sleep(30)"
                ),
            ],
            # The budget starts at launch, so it must outlast two interpreter starts.
            5 if finish == "timeout" else 30,
        )
        child = _wait_for_process(marker, timeout=15)
        if finish == "cancel":
            supervisor.cancel()
        result = future.result(timeout=30)

        assert result.timed_out is (finish == "timeout")
        wait_until_dead((child,), timeout=2)
    finally:
        if child:
            kill_survivors((child,))
        executor.shutdown(wait=True, cancel_futures=True)


@pytest.mark.parametrize("finish", ("exit", "cancel", "timeout"))
@pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="Linux numbers processes in order",
)
def test_ending_a_command_reads_only_the_processes_it_created(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    finish: str,
) -> None:
    import psutil

    listings: list[str] = []
    native_iter = psutil.process_iter
    native_run = subprocess.run

    def listing_iter(*args, **kwargs):
        listings.append("psutil.process_iter")
        return native_iter(*args, **kwargs)

    def run(command, *args, **kwargs):
        if command[0] == "ps":
            listings.append("ps")
        return native_run(command, *args, **kwargs)

    monkeypatch.setattr(psutil, "process_iter", listing_iter)
    monkeypatch.setattr(process_owner.subprocess, "run", run)
    supervisor = process_supervisor.ProcessSupervisor()
    marker = tmp_path / "detached-child.pid"
    executor = ThreadPoolExecutor(max_workers=1)
    child = ""
    try:
        future = executor.submit(
            supervisor.run,
            [
                sys.executable,
                "-c",
                (
                    "import pathlib, psutil, subprocess, sys, time; "
                    "child = subprocess.Popen([sys.executable, '-c', "
                    "'import time; time.sleep(30)'], start_new_session=True); "
                    "process = psutil.Process(child.pid); "
                    f"pathlib.Path({str(marker)!r}).write_text("
                    "f'{process.pid}_{process.create_time()!r}'); "
                    + ("" if finish == "exit" else "time.sleep(30)")
                ),
            ],
            5 if finish == "timeout" else 30,
        )
        child = _wait_for_process(marker, timeout=15)
        if finish == "cancel":
            supervisor.cancel()
        result = future.result(timeout=30)

        assert result.timed_out is (finish == "timeout")
        wait_until_dead((child,), timeout=2)
        assert listings == []
    finally:
        if child:
            kill_survivors((child,))
        executor.shutdown(wait=True, cancel_futures=True)


def _wait_for_process(marker: Path, timeout: float = 2) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            identity = marker.read_text(encoding="utf-8")
        except FileNotFoundError:
            identity = ""
        if identity:
            return identity
        time.sleep(0.01)
    pytest.fail(f"Process identity was not published to {marker}")
