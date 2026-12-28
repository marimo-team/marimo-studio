"""Propagate cancellation from async owners into provider threads."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Literal, TypeVar

from marimo_studio._processes.operation import ProviderCancellation
from marimo_studio._processes.ownership import settle_ownership
from marimo_studio._processes.supervisor import find_process_cleanup_error

_T = TypeVar("_T")


class _ProviderCancellationFacade(ProviderCancellation):
    """Expose provider cancellation through its core lifecycle owner."""

    def __init__(self, owner: ProviderOperationControl) -> None:
        super().__init__()
        self._owner = owner

    @property
    def cancelled(self) -> bool:
        return self._owner.cancelled

    def cancel(self) -> None:
        self._owner.cancel()

    def register(self, callback: Callable[[], None]) -> Callable[[], None]:
        return self._owner.register(callback)


ProviderActivity = Literal[
    "building", "downloading", "downloads-exhausted", "build-exhausted"
]
"""What a provider operation spends its time on.

An operation starts `building`. It is `downloading` while a command its
provider marked as a download runs, and returns to `building` when that
command ends. Running out of the download limit or the build budget ends it
in `downloads-exhausted` or `build-exhausted`, which are final.
"""

_ACTIVITY_TRANSITIONS: dict[ProviderActivity, frozenset[ProviderActivity]] = {
    "building": frozenset({"downloading", "build-exhausted", "downloads-exhausted"}),
    "downloading": frozenset({"building", "downloads-exhausted"}),
    "downloads-exhausted": frozenset(),
    "build-exhausted": frozenset(),
}

_ACTIVITY_OBSERVER: ContextVar[Callable[[ProviderActivity], None] | None] = ContextVar(
    "marimo_studio_provider_activity_observer", default=None
)


@contextmanager
def observe_provider_activity(
    observer: Callable[[ProviderActivity], None],
) -> Generator[None]:
    """Send the activity of each provider operation started here to `observer`.

    Operations capture the observer when they start, including operations an
    async task starts, because tasks and worker threads copy the context. The
    observer runs on the thread that reports, so it must be thread-safe.
    """
    token = _ACTIVITY_OBSERVER.set(observer)
    try:
        yield
    finally:
        _ACTIVITY_OBSERVER.reset(token)


class ProviderOperationControl:
    """Own provider cancellation, the operation's activity, and the final commit
    that competes with cancellation."""

    def __init__(self) -> None:
        self._signal = ProviderCancellation()
        self._lock = threading.Lock()
        self.cancellation = _ProviderCancellationFacade(self)
        self._activity: ProviderActivity = "building"
        self._observer = _ACTIVITY_OBSERVER.get()

    @property
    def activity(self) -> ProviderActivity:
        return self._activity

    def report(self, activity: ProviderActivity) -> None:
        """Move the operation to `activity` and tell its observer.

        A report that repeats the current activity, or that a final activity
        no longer allows, changes nothing.
        """
        with self._lock:
            if activity not in _ACTIVITY_TRANSITIONS[self._activity]:
                return
            self._activity = activity
        if self._observer is not None:
            self._observer(activity)

    @property
    def cancelled(self) -> bool:
        return self._signal.cancelled

    def cancel(self) -> None:
        with self._lock:
            self._signal.cancel()

    def register(self, callback: Callable[[], None]) -> Callable[[], None]:
        return self._signal.register(callback)

    def commit_if_active(self, commit: Callable[[], None]) -> bool:
        """Run one final commit when it wins the race with cancellation."""
        with self._lock:
            if self._signal.cancelled:
                return False
            commit()
            return True


_CURRENT_PROVIDER_CANCELLATION: ContextVar[ProviderCancellation | None] = ContextVar(
    "marimo_studio_provider_cancellation",
    default=None,
)
_CURRENT_PROVIDER_OPERATION: ContextVar[ProviderOperationControl | None] = ContextVar(
    "marimo_studio_provider_operation",
    default=None,
)


def current_provider_cancellation() -> ProviderCancellation | None:
    """Return the cancellation owner installed for this provider call."""
    return _CURRENT_PROVIDER_CANCELLATION.get()


def current_provider_operation() -> ProviderOperationControl | None:
    """Return the core lifecycle owner installed for this provider call."""
    return _CURRENT_PROVIDER_OPERATION.get()


@contextmanager
def provider_cancellation(
    control: ProviderOperationControl | ProviderCancellation,
) -> Generator[None]:
    """Install one cancellation owner for a synchronous provider operation."""
    if isinstance(control, ProviderOperationControl):
        operation = control
        cancellation = control.cancellation
    else:
        operation = None
        cancellation = control
    cancellation_token = _CURRENT_PROVIDER_CANCELLATION.set(cancellation)
    operation_token = _CURRENT_PROVIDER_OPERATION.set(operation)
    try:
        yield
    finally:
        _CURRENT_PROVIDER_OPERATION.reset(operation_token)
        _CURRENT_PROVIDER_CANCELLATION.reset(cancellation_token)


async def run_provider_operation(
    operation: Callable[[], _T],
    *,
    discard: Callable[[_T], None] | None = None,
) -> _T:
    """Cancel and drain provider work when its awaiting owner is cancelled."""
    control = ProviderOperationControl()

    def run() -> _T:
        with provider_cancellation(control):
            return operation()

    worker = asyncio.create_task(asyncio.to_thread(run))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError as cancellation:
        control.cancel()
        results, _repeated_cancellation = await settle_ownership(
            asyncio.gather(worker, return_exceptions=True)
        )
        result = results[0]
        if isinstance(result, BaseException):
            cleanup = find_process_cleanup_error(result)
            if cleanup is not None:
                raise cleanup from cancellation
        elif discard is not None:
            discard(result)
        raise cancellation
