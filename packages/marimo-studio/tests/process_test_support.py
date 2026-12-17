"""Identify processes that tests launch after their PIDs may be reused.

Windows gives a freed PID to a new process within seconds, so a test that
checks or kills a bare PID after the reported process exits can reach a
process that another test worker started. A process identity pairs the PID
with the creation time psutil reports, recorded while the process is alive.
Child scripts that cannot import this module write the same
``f"{pid}_{psutil.Process(pid).create_time()!r}"`` text.
"""

from __future__ import annotations

import time
from collections.abc import Iterable
from contextlib import suppress

import psutil


def process_identity() -> str:
    """Return the identity of the calling process."""
    process = psutil.Process()
    return f"{process.pid}_{process.create_time()!r}"


def identity_pid(identity: str) -> int:
    return int(identity.split("_", 1)[0])


def live_process(identity: str) -> psutil.Process | None:
    """Return the process ``identity`` names while it is running."""
    pid, created = identity.split("_", 1)
    try:
        process = psutil.Process(int(pid))
        if process.create_time() != float(created):
            return None
        if process.status() == psutil.STATUS_ZOMBIE:
            return None
    except psutil.Error:
        return None
    return process


def wait_until_dead(identities: Iterable[str], timeout: float = 5) -> None:
    pending = tuple(identities)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and any(map(live_process, pending)):
        time.sleep(0.01)
    assert [identity for identity in pending if live_process(identity)] == []


def kill_survivors(identities: Iterable[str]) -> None:
    for identity in identities:
        process = live_process(identity)
        if process is not None:
            # psutil checks the creation time again before it signals.
            with suppress(psutil.NoSuchProcess):
                process.kill()
