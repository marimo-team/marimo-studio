"""Serialize workspace and notebook mutations across processes."""

from __future__ import annotations

import hashlib
import os
import stat
import tempfile
import threading
from collections.abc import Callable, Collection, Generator
from contextlib import AbstractContextManager, ExitStack, contextmanager, nullcontext
from pathlib import Path
from typing import TypeAlias
from weakref import WeakValueDictionary

from marimo_studio._filesystem._entry import is_link
from marimo_studio._filesystem.errors import UnsafePathError
from marimo_studio._filesystem.files import FileTree
from marimo_studio._filesystem.ignore import ignore_generated_directory
from marimo_studio._workspace.models import VIEW_PATTERN
from marimo_studio.errors import ConfigurationError

RequireSaved: TypeAlias = Callable[[Path], None]
"""Raises `NotebookUnsavedError` for a notebook whose marimo editor holds
unsaved changes. Rewriting the file could drop them."""

_THREAD_LOCKS_GUARD = threading.Lock()
_THREAD_LOCKS: WeakValueDictionary[Path, threading.RLock] = WeakValueDictionary()
_THREAD_LOCKS_PID = os.getpid()
_HELD = threading.local()


def _thread_lock(path: Path) -> threading.RLock:
    global _THREAD_LOCKS, _THREAD_LOCKS_PID
    with _THREAD_LOCKS_GUARD:
        if os.getpid() != _THREAD_LOCKS_PID:
            _THREAD_LOCKS = WeakValueDictionary()
            _THREAD_LOCKS_PID = os.getpid()
        lock = _THREAD_LOCKS.get(path)
        if lock is None:
            lock = threading.RLock()
            _THREAD_LOCKS[path] = lock
        return lock


def _held_paths() -> set[Path]:
    pid = os.getpid()
    if getattr(_HELD, "pid", None) != pid:
        _HELD.pid = pid
        _HELD.paths = set()
    return _HELD.paths


@contextmanager
def _mutation_lock(
    view_root: Path,
    filename: str,
    *,
    blocking: bool = True,
) -> Generator[bool, None, None]:
    root = view_root.absolute()
    lock_path = root / ".locks" / filename
    # The anchored tree starts at the nearest existing ancestor and refuses a
    # link above it. Windows addresses paths directly, so its ancestors' reparse
    # metadata is checked here.
    boundary = root.parent
    while not boundary.is_dir() and boundary != boundary.parent:
        boundary = boundary.parent
    for ancestor in (*reversed(boundary.parents), boundary):
        if is_link(ancestor.lstat()):
            raise UnsafePathError(f"Path is a symlink: {ancestor}")
    tree = FileTree(boundary, anchored=True)
    thread_lock = _thread_lock(lock_path)
    if not thread_lock.acquire(blocking=blocking):
        yield False
        return
    try:
        held = _held_paths()
        if lock_path in held:
            yield True
            return
        with ExitStack() as owner:
            try:
                # A lock file removed or replaced while held no longer
                # excluded other processes from this mutation.
                acquired = owner.enter_context(
                    tree.lock(lock_path, blocking=blocking, require_held=True)
                )
            except ConfigurationError:
                raise
            except OSError as error:
                failure = ConfigurationError(
                    f"Could not open view mutation lock {lock_path}: "
                    f"{error.strerror or type(error).__name__}"
                )
                if isinstance(error, PermissionError):
                    # Opening the lock creates its missing parents, so the
                    # nearest existing one is the directory that refused.
                    refused = lock_path.parent
                    while not refused.is_dir() and refused != boundary:
                        refused = refused.parent
                    failure.public_hint = (
                        f"Make {refused} writable for the user running Studio."
                    )
                raise failure from error
            if not acquired:
                yield False
                return
            # Lock files stay in the authored catalog, where every process
            # that changes it finds them, so the directory ignores itself.
            ignore_generated_directory(tree, lock_path.parent)
            held.add(lock_path)
            try:
                yield True
            finally:
                held.discard(lock_path)
    finally:
        thread_lock.release()


@contextmanager
def workspace_catalog_lock(view_root: Path) -> Generator[None]:
    """Lock the configured view catalog before acquiring individual views."""
    root = view_root.absolute()
    catalog = root / ".locks" / ".catalog.lock"
    held = _held_paths()
    if catalog not in held and any(
        path.parent == catalog.parent and path != catalog for path in held
    ):
        raise RuntimeError("Acquire the workspace catalog lock before view locks")
    with _mutation_lock(root, catalog.name):
        yield


@contextmanager
def view_mutation_lock(view_root: Path, view_name: str) -> Generator[None]:
    """Lock one view name outside its replaceable project directory.

    Acquire this after the workspace catalog lock when a transaction changes
    catalog membership. Build and source transactions can acquire it directly.
    """
    if VIEW_PATTERN.fullmatch(view_name) is None:
        raise ConfigurationError(f"Invalid Studio view name {view_name!r}")
    with _mutation_lock(view_root, f"{view_name}.lock"):
        yield


@contextmanager
def artifact_lease_lock(view_root: Path, view_name: str) -> Generator[None]:
    """Block artifact lease creation while a view tree is replaced."""
    if VIEW_PATTERN.fullmatch(view_name) is None:
        raise ConfigurationError(f"Invalid Studio view name {view_name!r}")
    with _mutation_lock(view_root, f"{view_name}.artifacts.lock"):
        yield


@contextmanager
def view_build_lock(
    view_root: Path, view_name: str, *, blocking: bool = True
) -> Generator[bool]:
    """Serialize builds with removal and rename while authored files stay writable.

    Yields ``False`` when ``blocking`` is false and a build holds the lock.
    """
    if VIEW_PATTERN.fullmatch(view_name) is None:
        raise ConfigurationError(f"Invalid Studio view name {view_name!r}")
    with _mutation_lock(
        view_root, f"{view_name}.build.lock", blocking=blocking
    ) as acquired:
        yield acquired


@contextmanager
def view_retirement_lock(
    view_root: Path, view_name: str
) -> Generator[None, None, None]:
    """Own a view name for removal or rename after its in-flight build ends."""
    if VIEW_PATTERN.fullmatch(view_name) is None:
        raise ConfigurationError(f"Invalid Studio view name {view_name!r}")
    while True:
        with (
            workspace_catalog_lock(view_root),
            _mutation_lock(
                view_root, f"{view_name}.build.lock", blocking=False
            ) as acquired,
        ):
            if acquired:
                with view_mutation_lock(view_root, view_name):
                    yield
                return
        # Wait for the build owner before retrying the ordered transaction.
        with view_build_lock(view_root, view_name):
            pass


def _notebook_lock_directory() -> Path:
    """Return the current user's private directory of notebook lock files.

    The directory sits in the system temporary directory, so locking a
    notebook writes nothing beside it. A shared temporary directory holds one
    directory per user, which only that user may own and enter.
    """
    owner = f"-{os.getuid()}" if os.name == "posix" else ""
    directory = Path(tempfile.gettempdir()).resolve() / f"marimo-studio{owner}-locks"
    try:
        directory.mkdir(mode=0o700, exist_ok=True)
        state = directory.lstat()
    except OSError as error:
        raise ConfigurationError(
            f"Could not create the notebook lock directory {directory}: "
            f"{error.strerror or type(error).__name__}"
        ) from error
    if is_link(state) or not stat.S_ISDIR(state.st_mode):
        raise ConfigurationError(
            f"Notebook lock directory must be a regular directory: {directory}"
        )
    if os.name == "posix" and (
        state.st_uid != os.getuid() or stat.S_IMODE(state.st_mode) & 0o077
    ):
        raise ConfigurationError(
            f"Notebook lock directory must be private to its owner: {directory}"
        )
    return directory


@contextmanager
def notebook_file_lock(path: Path) -> Generator[None]:
    """Hold the lock for one notebook until the block exits.

    Every Studio process that writes the notebook locks the same file, named
    by the SHA-256 digest of the notebook's resolved path. The file stays in
    place between writes.
    """
    notebook = os.fsencode(path.expanduser().resolve())
    directory = _notebook_lock_directory()
    lock = directory / f"{hashlib.sha256(notebook).hexdigest()}.lock"
    with FileTree(directory).lock(lock):
        yield


def notebook_write_lock(
    config_path: Path,
    writes: Collection[Path],
    require_saved: RequireSaved | None,
) -> AbstractContextManager[None]:
    """Return a notebook's write lock when ``writes`` rewrites the
    configuration in its script header, after ``require_saved``, when given,
    accepts the rewrite.

    Take it before the transaction moves or stages files, so a refusal leaves
    the view projects as they were. Studio takes it inside the workspace
    catalog lock and never the other way around, so two transactions cannot
    deadlock on the pair.
    """
    if config_path.suffix != ".py" or config_path not in writes:
        return nullcontext()
    if require_saved is not None:
        require_saved(config_path)
    return notebook_file_lock(config_path)
