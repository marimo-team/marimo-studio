"""`Watcher`: report changes below the paths of a watch plan.

The watcher runs a watchdog observer, shared by every watcher of the
process, and calls its owner's `changed` on the event loop once for each
burst of changes to the plan's files and roots, and once when it starts
watching a new plan.
"""

from __future__ import annotations

import os
import queue
import time
from collections.abc import Callable
from pathlib import Path
from threading import Event, Lock
from typing import Any

import anyio
import anyio.from_thread
import anyio.lowlevel
from watchdog.events import (
    DirCreatedEvent,
    DirDeletedEvent,
    DirModifiedEvent,
    DirMovedEvent,
    FileClosedEvent,
    FileCreatedEvent,
    FileDeletedEvent,
    FileModifiedEvent,
    FileMovedEvent,
    FileSystemEventHandler,
)
from watchdog.observers import Observer

from marimo_studio._processes.supervisor import ProcessCleanupError
from marimo_studio._workspace_api.changes import ProjectWatchPlan

_WATCHDOG_JOIN_TIMEOUT = 2.0
_WATCHDOG_DISPATCH_TIMEOUT = 0.25
_MUTATION_EVENTS = frozenset({"closed", "created", "deleted", "modified", "moved"})
_SHARED_WATCHDOG_LOCK = Lock()
_SHARED_WATCHDOG: _WatchdogRegistry | None = None


def _bound_watchdog_dispatch(observer: Any) -> Any:
    events: Any = observer.event_queue
    get = events.get

    def bounded_get(
        block: bool = True,
        timeout: float | None = None,
    ) -> Any:
        selected = _WATCHDOG_DISPATCH_TIMEOUT if block and timeout is None else timeout
        return get(block=block, timeout=selected)

    # Windows can lose the wakeup for Watchdog's queued stop sentinel. A
    # bounded read lets the dispatcher observe its stop flag directly.
    events.get = bounded_get
    return observer


def _new_watchdog_observer() -> Any:
    observer = Observer()
    return _bound_watchdog_dispatch(observer) if os.name == "nt" else observer


def _prepare_windows_emitter_stop(emitter: Any) -> None:
    if os.name != "nt" or not emitter.is_alive():
        return
    native_id = emitter.native_id
    if not isinstance(native_id, int) or native_id <= 0:
        return
    import ctypes
    from ctypes import wintypes

    kernel32 = vars(ctypes)["WinDLL"]("kernel32", use_last_error=True)
    open_thread = kernel32.OpenThread
    open_thread.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    open_thread.restype = wintypes.HANDLE
    cancel_synchronous_io = kernel32.CancelSynchronousIo
    cancel_synchronous_io.argtypes = (wintypes.HANDLE,)
    cancel_synchronous_io.restype = wintypes.BOOL
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL

    # Watchdog closes the directory handle from this owner thread. Cancel the
    # synchronous ReadDirectoryChangesW call in its emitter thread first.
    emitter.stopped_event.set()
    thread = open_thread(0x0001, False, native_id)
    if thread:
        try:
            deadline = time.monotonic() + _WATCHDOG_JOIN_TIMEOUT
            while emitter.is_alive() and time.monotonic() < deadline:
                cancel_synchronous_io(thread)
                emitter.join(timeout=0.05)
        finally:
            close_handle(thread)
    if emitter.is_alive():
        raise ProcessCleanupError(
            f"Watchdog emitter did not stop within {_WATCHDOG_JOIN_TIMEOUT:g} seconds"
        )


def _prepare_watchdog_emitter_stop(emitter: Any) -> None:
    if os.name == "nt":
        _prepare_windows_emitter_stop(emitter)
        return
    emitter.stop()
    try:
        emitter.join(timeout=_WATCHDOG_JOIN_TIMEOUT)
    except RuntimeError:
        return
    if emitter.is_alive():
        raise ProcessCleanupError(
            f"Watchdog emitter did not stop within {_WATCHDOG_JOIN_TIMEOUT:g} seconds"
        )


def _prepare_watchdog_observer_stop(observer: Any, watch: Any | None = None) -> None:
    for emitter in tuple(getattr(observer, "emitters", ())):
        if watch is None or emitter.watch == watch:
            _prepare_watchdog_emitter_stop(emitter)


def _stop_watchdog_observer(observer: Any) -> None:
    _prepare_watchdog_observer_stop(observer)
    events = getattr(observer, "event_queue", None)
    if events is not None:
        while True:
            try:
                events.get_nowait()
            except queue.Empty:
                break
            else:
                events.task_done()
    for _attempt in range(2):
        observer.stop()
        observer.join(timeout=_WATCHDOG_JOIN_TIMEOUT)
        if not observer.is_alive():
            return
    raise ProcessCleanupError(
        f"Watchdog observer did not stop within {_WATCHDOG_JOIN_TIMEOUT:g} seconds"
    )


class _WatchdogEntry:
    def __init__(self, watch: Any, handler: Any) -> None:
        self.watch = watch
        self.handlers = {handler}
        self.retiring = False


class _WatchdogRegistry:
    """Share one native observer across notebook-scoped project watchers."""

    def __init__(self, observer: Any) -> None:
        self._observer = observer
        self._entries: dict[tuple[Path, bool], _WatchdogEntry] = {}
        self._lock = Lock()
        self._cleanup_pending = False
        self._pending_removals: list[tuple[Path, bool, Any]] = []
        self._started = False

    def start(self) -> None:
        if self._started:
            return
        try:
            self._observer.start()
        except BaseException as start_error:
            try:
                self.close()
            except BaseException as cleanup_error:
                raise cleanup_error from start_error
            raise
        self._started = True

    def add(
        self,
        path: Path,
        recursive: bool,
        handler: Any,
    ) -> tuple[Path, bool, Any]:
        with self._lock:
            key = (path, recursive)
            entry = self._entries.get(key)
            if entry is None:
                watch = self._observer.schedule(
                    handler,
                    str(path),
                    recursive=recursive,
                    # FSEvents keys watches across observers by path, recursion,
                    # and filter. Keep Studio distinct from Marimo's file watcher.
                    event_filter=[
                        FileCreatedEvent,
                        FileDeletedEvent,
                        FileModifiedEvent,
                        FileMovedEvent,
                        FileClosedEvent,
                        DirCreatedEvent,
                        DirDeletedEvent,
                        DirModifiedEvent,
                        DirMovedEvent,
                    ],
                )
                self._entries[key] = _WatchdogEntry(watch, handler)
                return path, recursive, handler
            if entry.retiring:
                raise ProcessCleanupError(
                    f"Watchdog registration for {path} is still retiring"
                )
            self._observer.add_handler_for_watch(handler, entry.watch)
            entry.handlers.add(handler)
            return path, recursive, handler

    def remove(self, registration: tuple[Path, bool, Any]) -> bool:
        path, recursive, handler = registration
        with self._lock:
            key = (path, recursive)
            entry = self._entries.get(key)
            if entry is None or handler not in entry.handlers:
                return not self._entries
            if len(entry.handlers) == 1:
                entry.retiring = True
                _prepare_watchdog_observer_stop(self._observer, entry.watch)
                self._observer.unschedule(entry.watch)
                self._entries.pop(key)
            else:
                self._observer.remove_handler_for_watch(handler, entry.watch)
                entry.handlers.remove(handler)
            return not self._entries

    @property
    def empty(self) -> bool:
        with self._lock:
            return not self._entries

    @property
    def cleanup_pending(self) -> bool:
        return self._cleanup_pending or bool(self._pending_removals)

    def retain_removals(
        self,
        registrations: list[tuple[Path, bool, Any]],
    ) -> None:
        self._pending_removals.extend(
            registration
            for registration in registrations
            if registration not in self._pending_removals
        )

    def retry_cleanup(self) -> None:
        if self._cleanup_pending:
            self.close()
        while self._pending_removals:
            registration = self._pending_removals[0]
            self.remove(registration)
            self._pending_removals.pop(0)
        if self.empty and self._started:
            self.close()

    def close(self) -> None:
        try:
            _stop_watchdog_observer(self._observer)
        except BaseException:
            self._cleanup_pending = True
            raise
        self._cleanup_pending = False
        self._started = False


class _SharedWatchdogOwner:
    def __init__(
        self,
        registrations: list[tuple[Path, bool, Any]],
        active: Event | None = None,
    ) -> None:
        self._registrations = registrations
        self._active = active

    def stop(self) -> None:
        global _SHARED_WATCHDOG
        if self._active is not None:
            self._active.clear()
        with _SHARED_WATCHDOG_LOCK:
            registry = _SHARED_WATCHDOG
            if registry is None:
                self._registrations = []
                return
            try:
                while self._registrations:
                    registration = self._registrations[0]
                    registry.remove(registration)
                    self._registrations.pop(0)
                if registry.empty:
                    registry.close()
                    if _SHARED_WATCHDOG is registry:
                        _SHARED_WATCHDOG = None
            except BaseException:
                # A later owner of the shared registry retries these removals
                # even when this owner is discarded after the failure.
                if _SHARED_WATCHDOG is registry:
                    registry.retain_removals(list(self._registrations))
                raise

    def join(self) -> None:
        return


def _matches(plan: ProjectWatchPlan, path: Path) -> bool:
    candidate = path.absolute()
    if any(
        candidate == excluded.absolute() or excluded.absolute() in candidate.parents
        for excluded in plan.excluded
    ):
        return False
    for target in plan.files:
        selected = target.absolute()
        if candidate == selected or (
            selected.is_dir() and candidate.parent == selected
        ):
            return True
    return any(
        candidate == root.absolute()
        or root.absolute() in candidate.parents
        or candidate in root.absolute().parents
        for root in plan.roots
    )


def _watchdog_event_is_mutation(event_type: str) -> bool:
    return event_type in _MUTATION_EVENTS


def _nearest_watch_directory(path: Path) -> Path | None:
    candidate = path if path.is_dir() else path.parent
    while not candidate.is_dir() and candidate != candidate.parent:
        candidate = candidate.parent
    return candidate.absolute() if candidate.is_dir() else None


def _watchdog_targets(plan: ProjectWatchPlan) -> tuple[set[Path], set[Path]]:
    recursive = {root.absolute() for root in plan.roots if root.is_dir()}
    shallow = {
        candidate
        for path in plan.files
        if (candidate := _nearest_watch_directory(path)) is not None
    }
    shallow.update(
        candidate
        for root in plan.roots
        if not root.is_dir()
        and (candidate := _nearest_watch_directory(root)) is not None
    )
    recursive = {
        root
        for root in recursive
        if not any(other != root and other in root.parents for other in recursive)
    }
    shallow = {
        root
        for root in shallow
        if not any(root == parent or parent in root.parents for parent in recursive)
    }
    return recursive, shallow


def _watchdog_owner(
    plan: ProjectWatchPlan,
    notify: Callable[[], None],
) -> Any | None:
    active = Event()
    active.set()

    def on_any_event(event: Any) -> None:
        if not active.is_set() or not _watchdog_event_is_mutation(event.event_type):
            return
        candidates = [Path(os.fsdecode(event.src_path))]
        destination = getattr(event, "dest_path", None)
        if destination:
            candidates.append(Path(os.fsdecode(destination)))
        if any(_matches(plan, candidate) for candidate in candidates):
            notify()

    class Handler(FileSystemEventHandler):
        def on_any_event(self, event: Any) -> None:
            on_any_event(event)

    handler = Handler()
    recursive, shallow = _watchdog_targets(plan)
    if not recursive and not shallow:
        return None
    global _SHARED_WATCHDOG
    registrations: list[tuple[Path, bool, Any]] = []
    registry_ready = False
    try:
        with _SHARED_WATCHDOG_LOCK:
            if _SHARED_WATCHDOG is not None and _SHARED_WATCHDOG.cleanup_pending:
                retained = _SHARED_WATCHDOG
                retained.retry_cleanup()
                if retained.empty and _SHARED_WATCHDOG is retained:
                    _SHARED_WATCHDOG = None
            if _SHARED_WATCHDOG is None:
                registry = _WatchdogRegistry(_new_watchdog_observer())
                _SHARED_WATCHDOG = registry
                try:
                    registry.start()
                except BaseException:
                    if not registry.cleanup_pending and _SHARED_WATCHDOG is registry:
                        _SHARED_WATCHDOG = None
                    raise
            registry = _SHARED_WATCHDOG
            registry_ready = True
            for root in sorted(recursive, key=str):
                registrations.append(registry.add(root, True, handler))
            for root in sorted(shallow, key=str):
                registrations.append(registry.add(root, False, handler))
    except BaseException as setup_error:
        if registry_ready:
            try:
                _SharedWatchdogOwner(registrations, active).stop()
            except BaseException as cleanup_error:
                raise cleanup_error from setup_error
        raise
    return _SharedWatchdogOwner(registrations, active)


class Watcher:
    """Watch one replaceable plan and call `changed` after a change.

    Owner: the development loop, which enters it once and replaces its plan
    as views come and go. `changed` runs on the event loop that entered the
    watcher and must not block. Leaving the context stops watching, and a
    change that arrives later is dropped.
    """

    def __init__(self, changed: Callable[[], None]) -> None:
        self._changed = changed
        self._token: anyio.lowlevel.EventLoopToken | None = None
        self._signature: tuple[tuple[str, str, str], ...] = ()
        self._owner: _SharedWatchdogOwner | None = None
        self._lock = anyio.Lock()

    async def __aenter__(self) -> Watcher:
        self._token = anyio.lowlevel.current_token()
        return self

    async def __aexit__(self, *_exc: object) -> None:
        with anyio.CancelScope(shield=True):
            async with self._lock:
                await self._stop()
                self._token = None

    async def replace(self, plan: ProjectWatchPlan) -> None:
        """Watch `plan` in place of the plan before. A watcher outside its
        context watches nothing, so it ignores the plan.

        A new plan reports one change once its observer starts, because the
        observer cannot report a write that landed before it started. A plan
        whose directories appear or vanish while its observer starts also
        reports one change when the start fails, so the owner plans again
        from what is on disk."""
        selected = ProjectWatchPlan(
            tuple(sorted({path.absolute() for path in plan.files}, key=str)),
            tuple(sorted({path.absolute() for path in plan.roots}, key=str)),
            tuple(sorted({path.absolute() for path in plan.excluded}, key=str)),
        )
        recursive, shallow = _watchdog_targets(selected)
        signature = (
            *(
                (role, str(path), "directory" if path.is_dir() else "file")
                for role, paths in (
                    ("file", selected.files),
                    ("root", selected.roots),
                    ("excluded", selected.excluded),
                )
                for path in paths
            ),
            *(("owner", str(path), "recursive") for path in sorted(recursive, key=str)),
            *(("owner", str(path), "shallow") for path in sorted(shallow, key=str)),
        )
        async with self._lock:
            if self._token is None:
                return
            if signature == self._signature:
                return
            await self._stop()
            try:
                self._owner = await anyio.to_thread.run_sync(
                    _watchdog_owner, selected, self._notify
                )
            except OSError:
                # inotify refuses a directory removed after the targets were
                # chosen. A failure on an unchanged plan, such as an exhausted
                # watch limit, would fail again, so it reports nothing.
                if _watchdog_targets(selected) != (recursive, shallow):
                    self._changed()
                raise
            self._signature = signature
            self._changed()

    def _notify(self) -> None:
        token = self._token
        if token is None:
            return
        try:
            anyio.from_thread.run_sync(self._changed, token=token)
        except RuntimeError:
            # The event loop ended while the observer still reported.
            return

    async def _stop(self) -> None:
        owner, self._owner = self._owner, None
        self._signature = ()
        if owner is not None:
            await anyio.to_thread.run_sync(owner.stop)
