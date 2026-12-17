"""Keep immutable artifact revisions alive for every active reader.

A lease promises that an artifact revision will remain available until its
reader finishes. Browser responses, served views, validation snapshots, and
static exports may therefore keep an older revision after a new build
publishes. That promise also applies across Studio processes, so pruning
skips the revision and view removal or rename rejects while readers are active.

Reads verify manifest membership, size, and digest before bytes reach a
consumer. The lease lets the gateway report a damaged revision and mark
matching publications stale for a rebuild. Studio keeps a revision while a
build profile, browser, served view, or export still uses it, then removes it
after the final lease closes.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import tempfile
import uuid
from collections.abc import Generator, Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from threading import Lock
from types import TracebackType
from typing import BinaryIO

from marimo_studio._artifacts.codec import ArtifactFormatError, profile_state
from marimo_studio._artifacts.lock import artifact_lock
from marimo_studio._artifacts.paths import (
    artifact_base,
    artifact_paths,
    artifact_root,
    assert_secure_path,
    ensure_secure_directory,
    normalized_artifact_path,
    read_secure_bytes,
)
from marimo_studio._artifacts.records import ArtifactFile, ViewArtifact, ViewBuildState
from marimo_studio._artifacts.repository import (
    read_artifact_revision,
    read_profile_state,
    read_published_artifact,
    revision_root,
    write_profile_state,
)
from marimo_studio._filesystem.files import FileTree
from marimo_studio._workspace.mutation_lock import (
    artifact_lease_lock,
    view_mutation_lock,
)
from marimo_studio._workspace.project_manifest import CatalogProject
from marimo_studio.errors import ConfigurationError, ViewInUseError
from marimo_studio.view_providers import (
    BuildProfile,
    ProjectDiagnostic,
)

_LOGGER = logging.getLogger("marimo.studio")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_PIN = re.compile(r"([1-9][0-9]*)-([0-9a-f]{32})")
_QUARANTINE = re.compile(r"([0-9a-f]{64})-([0-9a-f]{32})")
_STREAM_CHUNK_SIZE = 64 * 1024


class ArtifactIntegrityError(ConfigurationError):
    """Published artifact bytes do not match their immutable identity."""

    code = "artifact-integrity-failed"


def _integrity_error(path: PurePosixPath) -> ArtifactIntegrityError:
    return ArtifactIntegrityError(
        f"Artifact file does not match its manifest: {path.as_posix()}"
    )


def _verified_bytes(root: Path, record: ArtifactFile, label: str) -> bytes:
    try:
        payload = read_secure_bytes(root, root.joinpath(*record.path.parts), label)
    except (OSError, ConfigurationError) as error:
        raise _integrity_error(record.path) from error
    if (
        len(payload) != record.size
        or hashlib.sha256(payload).hexdigest() != record.sha256
    ):
        raise _integrity_error(record.path)
    return payload


def _verified_snapshot(
    source: BinaryIO,
    record: ArtifactFile,
) -> BinaryIO:
    # The response owns this descriptor until its final streamed byte closes.
    snapshot = tempfile.TemporaryFile(mode="w+b")  # noqa: SIM115
    digest = hashlib.sha256()
    remaining = record.size
    try:
        while remaining:
            chunk = source.read(min(_STREAM_CHUNK_SIZE, remaining))
            if not chunk:
                raise _integrity_error(record.path)
            snapshot.write(chunk)
            digest.update(chunk)
            remaining -= len(chunk)
        if source.read(1) or digest.hexdigest() != record.sha256:
            raise _integrity_error(record.path)
        snapshot.seek(0)
        return snapshot
    except BaseException:
        snapshot.close()
        raise


def _pins_root(project: CatalogProject) -> Path:
    return artifact_root(project) / ".pins"


def _quarantine_root(project: CatalogProject) -> Path:
    return artifact_root(project) / ".quarantine"


def _project_root_missing(project: CatalogProject) -> bool:
    try:
        project.root.lstat()
    except FileNotFoundError:
        return True
    return False


def _existing_artifact_root(project: CatalogProject) -> Path | None:
    if _project_root_missing(project):
        return None
    assert_secure_path(
        project.root,
        project.root,
        "View project root",
        final_kind="directory",
    )
    root = artifact_root(project)
    try:
        root.lstat()
    except FileNotFoundError:
        return None
    assert_secure_path(
        artifact_base(project),
        root,
        "Artifact control root",
        final_kind="directory",
    )
    return root


def _live_pin_revisions(
    project: CatalogProject,
    *,
    create: bool = True,
) -> dict[str, set[int]]:
    """Map each revision with a live pin to the processes holding its pins."""
    root = _pins_root(project)
    if create:
        ensure_secure_directory(artifact_base(project), root, "Artifact pins directory")
    elif not root.exists() and not root.is_symlink():
        return {}
    else:
        assert_secure_path(
            artifact_base(project),
            root,
            "Artifact pins directory",
            final_kind="directory",
        )
    tree = FileTree(artifact_base(project))
    live: dict[str, set[int]] = {}
    for directory in tree.children(root):
        if _DIGEST.fullmatch(directory.name) is None:
            _skip_foreign_entry(directory)
            continue
        for pin in tree.children(directory):
            holder = _PIN.fullmatch(pin.name)
            if holder is None:
                _skip_foreign_entry(pin)
                continue
            # A pin whose holder exited unlocks, so a lock attempt that
            # succeeds identifies a stale pin.
            with tree.lock(pin, blocking=False, create=False) as stale:
                pass
            if stale:
                tree.remove(pin)
            else:
                live.setdefault(f"sha256:{directory.name}", set()).add(
                    int(holder.group(1))
                )
        with suppress(OSError):
            tree.remove_empty_directory(directory)
    return live


def _skip_foreign_entry(path: Path) -> None:
    # Finder and sync clients drop files such as .DS_Store into any folder.
    # Studio leaves entries it never creates in place and prunes around them.
    _LOGGER.debug("Ignored an entry Studio did not create: %s", path)


def _prune_quarantine_locked(project: CatalogProject) -> None:
    root = _quarantine_root(project)
    if not root.exists() and not root.is_symlink():
        return
    assert_secure_path(
        artifact_base(project),
        root,
        "Artifact quarantine directory",
        final_kind="directory",
    )
    tree = FileTree(artifact_base(project))
    for path in tree.children(root):
        if _QUARANTINE.fullmatch(path.name) is None:
            _skip_foreign_entry(path)
            continue
        try:
            tree.remove(path)
        except OSError:
            # Open Windows descriptors can retain the physical generation.
            # Their lease close retries this cleanup through artifact pruning.
            continue


def quarantine_artifact_revision_locked(
    project: CatalogProject,
    artifact_revision: str,
) -> Path:
    """Move one damaged physical revision aside while its leases drain."""
    digest = artifact_revision.removeprefix("sha256:")
    if _DIGEST.fullmatch(digest) is None:
        raise ConfigurationError(f"Invalid artifact revision: {artifact_revision}")
    source = revision_root(project, artifact_revision)
    assert_secure_path(
        artifact_base(project),
        source,
        "Artifact revision",
        final_kind="directory",
    )
    root = _quarantine_root(project)
    ensure_secure_directory(
        artifact_base(project), root, "Artifact quarantine directory"
    )
    destination = root / f"{digest}-{uuid.uuid4().hex}"
    assert_secure_path(
        artifact_base(project), destination, "Artifact quarantine revision"
    )
    FileTree(artifact_base(project)).replace(source, destination)
    return destination


def prune_artifacts_locked(project: CatalogProject) -> None:
    """Delete revisions with no profile publication or live snapshot owner."""
    try:
        project.root.lstat()
    except FileNotFoundError:
        return
    assert_secure_path(
        project.root,
        project.root,
        "View project root",
        final_kind="directory",
    )
    try:
        protected = set(_live_pin_revisions(project, create=False))
        _prune_quarantine_locked(project)
        for profile in ("development", "production"):
            try:
                state = read_profile_state(project, profile)
            except ArtifactFormatError:
                # Readers treat another format's receipt as unbuilt, so its
                # revision is unreachable until the next build replaces it.
                continue
            except (OSError, ConfigurationError) as error:
                # A damaged receipt has unknown ownership. Keep every revision
                # until that profile builds again and repairs its own state.
                _LOGGER.warning(
                    "Kept every revision of %s because its %s receipt is "
                    "unreadable: %s. Build the view with that profile to repair "
                    "it.",
                    project.root,
                    profile,
                    error,
                )
                return
            if state is not None and state.published is not None:
                protected.add(state.published.artifact_revision)

        revisions = artifact_root(project) / "revisions"
        if not revisions.exists() and not revisions.is_symlink():
            return
        assert_secure_path(
            artifact_base(project),
            revisions,
            "Artifact revisions directory",
            final_kind="directory",
        )
        tree = FileTree(artifact_base(project))
        for path in tree.children(revisions):
            if _DIGEST.fullmatch(path.name) is None:
                _skip_foreign_entry(path)
                continue
            if f"sha256:{path.name}" not in protected:
                tree.remove(path)
    except FileNotFoundError:
        return


def prune_artifacts(project: CatalogProject) -> None:
    """Prune unowned revisions outside view-source mutation locks."""
    if _existing_artifact_root(project) is None:
        return
    with artifact_lock(project, create=False) as acquired:
        if not acquired:
            if _existing_artifact_root(project) is None:
                return
            raise RuntimeError("Blocking artifact lock was not acquired")
        prune_artifacts_locked(project)


@contextmanager
def artifact_exclusion_guard(project: CatalogProject) -> Generator[None]:
    """Block new leases and reject a view move while another process owns one."""
    with (
        view_mutation_lock(project.root.parent, project.name),
        artifact_lease_lock(project.root.parent, project.name),
    ):
        with artifact_lock(project, create=False) as acquired:
            if not acquired:
                if _pins_root(project).exists():
                    raise ConfigurationError(
                        "Artifact publication lock is missing for view "
                        f"{project.name!r}"
                    )
                yield
                return
            if holders := _live_pin_revisions(project, create=False):
                raise ViewInUseError(
                    project.name,
                    tuple(sorted(set().union(*holders.values()))),
                )
        # Windows cannot rename a tree containing this open lock descriptor.
        # The view-name lock remains held and blocks new leases through the move.
        yield


@dataclass
class _ArtifactPin:
    """Filesystem lock retaining one immutable revision directory."""

    project: CatalogProject
    path: Path
    held: ExitStack
    closed: bool = False

    def _release(self) -> None:
        self.held.close()

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            if _project_root_missing(self.project):
                return
            assert_secure_path(
                self.project.root,
                self.project.root,
                "View project root",
                final_kind="directory",
            )
            if not self.path.exists() and not self.path.is_symlink():
                return
            with artifact_lock(self.project, create=False) as acquired:
                if not acquired:
                    return
                assert_secure_path(
                    artifact_base(self.project),
                    self.path,
                    "Artifact pin",
                    final_kind="file",
                )
                self._release()
                tree = FileTree(artifact_base(self.project))
                tree.remove(self.path)
                with suppress(OSError):
                    tree.remove_empty_directory(self.path.parent)
                prune_artifacts_locked(self.project)
        except (ConfigurationError, OSError):
            if not _project_root_missing(self.project):
                raise
        finally:
            self._release()


def _pin_revision_locked(
    project: CatalogProject,
    artifact_revision: str,
) -> _ArtifactPin:
    digest = artifact_revision.removeprefix("sha256:")
    if _DIGEST.fullmatch(digest) is None:
        raise ConfigurationError(f"Invalid artifact revision: {artifact_revision}")
    assert_secure_path(
        artifact_base(project),
        revision_root(project, artifact_revision),
        "Artifact revision",
        final_kind="directory",
    )
    root = _pins_root(project)
    directory = root / digest
    path = directory / f"{os.getpid()}-{uuid.uuid4().hex}"
    assert_secure_path(artifact_base(project), root, "Artifact pins directory")
    assert_secure_path(artifact_base(project), directory, "Artifact revision pins")
    assert_secure_path(artifact_base(project), path, "Artifact pin")
    tree = FileTree(artifact_base(project))
    held = ExitStack()
    try:
        held.enter_context(tree.lock(path))
    except OSError as error:
        with suppress(OSError):
            tree.remove(path)
        if isinstance(error, ConfigurationError):
            raise
        raise ConfigurationError(f"Could not create artifact pin: {path}") from error
    return _ArtifactPin(project, path, held)


@dataclass
class _SharedArtifactPin:
    """Reference-count one cross-process pin inside the current process."""

    pin: _ArtifactPin | None
    owners: int = 1
    lock: Lock = field(default_factory=Lock, repr=False)

    def retain(self) -> None:
        with self.lock:
            if self.pin is None:
                raise RuntimeError("Artifact lease is closed")
            self.owners += 1

    def current(self) -> _ArtifactPin:
        with self.lock:
            if self.pin is None:
                raise RuntimeError("Artifact lease is closed")
            return self.pin

    def close(self) -> None:
        pin = None
        with self.lock:
            if self.pin is None:
                return
            self.owners -= 1
            if self.owners == 0:
                pin = self.pin
                self.pin = None
        if pin is not None:
            pin.close()


@dataclass
class ArtifactLease:
    """Explicit lifetime owner for one verified published artifact."""

    project: CatalogProject
    artifact: ViewArtifact
    _owner: _SharedArtifactPin | None
    _lock: Lock = field(default_factory=Lock, repr=False)

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._owner is None

    def share(self) -> ArtifactLease:
        """Acquire another owner from the verified artifact record."""
        with self._lock:
            if self._owner is None:
                raise RuntimeError("Artifact lease is closed")
            self._ensure_live_locked()
            self._owner.retain()
            owner = self._owner
        return ArtifactLease(self.project, self.artifact, owner)

    def _ensure_live_locked(self) -> None:
        with artifact_lock(self.project, create=False) as acquired:
            # Generated state can outlive a project removed outside Studio.
            if (
                not acquired
                or self._owner is None
                or _project_root_missing(self.project)
            ):
                raise ConfigurationError(
                    f"Artifact project was removed: {self.project.root}"
                )
            pin = self._owner.current()
            assert_secure_path(
                artifact_base(self.project),
                pin.path,
                "Artifact pin",
                final_kind="file",
            )
            assert_secure_path(
                artifact_base(self.project),
                self.artifact.root,
                "Artifact revision files",
                final_kind="directory",
            )

    def _read_locked(self, path: PurePosixPath) -> bytes:
        record = next(
            (item for item in self.artifact.files if item.path == path),
            None,
        )
        if record is None:
            raise ConfigurationError(
                f"Artifact file is absent from its manifest: {path.as_posix()}"
            )
        return _verified_bytes(self.artifact.root, record, "Artifact file")

    def read_bytes(self, path: str | PurePosixPath) -> bytes:
        """Return one manifest-listed file after verifying its size and digest."""
        relative = normalized_artifact_path(path, "Artifact file path")
        with self._lock:
            if self._owner is None:
                raise RuntimeError("Artifact lease is closed")
            self._ensure_live_locked()
            return self._read_locked(relative)

    def copy_template(self, destination: Path) -> None:
        """Copy the verified private render template into a new directory."""
        template = self.artifact.template
        if template is None:
            raise ConfigurationError("Artifact has no render template")
        root = self.artifact.root.parent / "template"
        destination.mkdir()
        with self._lock:
            if self._owner is None:
                raise RuntimeError("Artifact lease is closed")
            self._ensure_live_locked()
            for record in template.files:
                payload = _verified_bytes(root, record, "Artifact template file")
                target = destination.joinpath(*record.path.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(payload)

    def read_text(
        self,
        path: str | PurePosixPath,
        *,
        encoding: str = "utf-8",
    ) -> str:
        """Decode one verified manifest-listed file."""
        try:
            return self.read_bytes(path).decode(encoding)
        except UnicodeDecodeError as error:
            raise ConfigurationError(
                f"Artifact file is not valid {encoding}"
            ) from error

    def open_file(self, path: str | PurePosixPath) -> LeasedArtifactFile:
        """Snapshot one verified manifest-listed file for bounded streaming."""
        relative = normalized_artifact_path(path, "Artifact file path")
        with self._lock:
            if self._owner is None:
                raise RuntimeError("Artifact lease is closed")
            self._ensure_live_locked()
            record = next(
                (item for item in self.artifact.files if item.path == relative),
                None,
            )
            if record is None:
                raise ConfigurationError(
                    f"Artifact file is absent from its manifest: {relative.as_posix()}"
                )
            try:
                with FileTree(self.artifact.root).reader(
                    self.artifact.root.joinpath(*relative.parts)
                ) as (source, _state):
                    snapshot = _verified_snapshot(source, record)
            except ArtifactIntegrityError:
                raise
            except (OSError, ConfigurationError) as error:
                raise _integrity_error(relative) from error
            return LeasedArtifactFile(
                self,
                snapshot,
                relative,
                record.size,
                record.sha256,
            )

    def record_corruption(self, error: ArtifactIntegrityError) -> None:
        """Mark the publications of a damaged revision stale.

        A read can fail on bytes that a build has since repaired, so the
        revision is verified again first. Only a ``published`` receipt turns
        ``stale``. A ``building`` receipt belongs to the build that holds the
        build lock, and a ``failed`` or ``stale`` receipt already asks for a
        rebuild and keeps its own diagnostics.
        """
        revision = self.artifact.artifact_revision
        with self._lock:
            if self._owner is None:
                return
            with artifact_lock(self.project, create=False) as acquired:
                if not acquired or _revision_intact(self.project, revision):
                    return
                for profile in ("development", "production"):
                    try:
                        state = read_profile_state(self.project, profile)
                    except (OSError, ConfigurationError):
                        continue
                    if (
                        state is None
                        or state.build.phase != "published"
                        or state.published is None
                        or state.published.artifact_revision != revision
                    ):
                        continue
                    diagnostic = ProjectDiagnostic(
                        code=error.code,
                        severity="error",
                        message=(
                            "Published artifact bytes failed integrity verification."
                        ),
                        hint=str(error),
                    )
                    build = ViewBuildState(
                        profile=profile,
                        phase="stale",
                        project_revision=state.published.project_revision,
                        artifact_revision=state.published.artifact_revision,
                        diagnostics=(diagnostic,),
                        duration_ms=state.build.duration_ms,
                    )
                    write_profile_state(
                        self.project,
                        profile_state(profile, state.published, build),
                    )

    def _verify_membership_locked(self) -> None:
        expected = tuple(item.path for item in self.artifact.files)
        try:
            actual = artifact_paths(self.artifact.root)
        except ConfigurationError as error:
            raise ArtifactIntegrityError(
                "Artifact file tree does not match its manifest"
            ) from error
        if actual != expected:
            raise ArtifactIntegrityError(
                "Artifact file tree does not match its manifest"
            )

    def verify(self) -> None:
        """Verify membership, sizes, and digests for the leased artifact tree."""
        with self._lock:
            if self._owner is None:
                raise RuntimeError("Artifact lease is closed")
            self._ensure_live_locked()
            expected = tuple(item.path for item in self.artifact.files)
            self._verify_membership_locked()
            for path in expected:
                self._read_locked(path)
            try:
                self._verify_membership_locked()
            except ArtifactIntegrityError as error:
                raise ArtifactIntegrityError(
                    "Artifact file tree changed during verification"
                ) from error

    def close(self) -> None:
        with self._lock:
            owner = self._owner
            self._owner = None
        if owner is not None:
            owner.close()

    def __enter__(self) -> ArtifactLease:
        if self.closed:
            raise RuntimeError("Artifact lease is closed")
        return self

    def __exit__(
        self,
        _exception_type: type[BaseException] | None,
        _exception: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        self.close()


@dataclass
class LeasedArtifactFile:
    """Verified open artifact file retaining its revision lease."""

    lease: ArtifactLease
    stream: BinaryIO
    path: PurePosixPath
    size: int
    sha256: str
    closed: bool = False

    def iter_bytes(self) -> Iterator[bytes]:
        """Yield bounded file chunks and release the artifact on completion."""
        try:
            remaining = self.size
            while remaining:
                chunk = self.stream.read(min(_STREAM_CHUNK_SIZE, remaining))
                if not chunk:
                    raise _integrity_error(self.path)
                remaining -= len(chunk)
                yield chunk
            if self.stream.read(1):
                raise _integrity_error(self.path)
        finally:
            self.close()

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            self.stream.close()
        finally:
            self.lease.close()


def _revision_intact(project: CatalogProject, artifact_revision: str) -> bool:
    try:
        return read_artifact_revision(project, artifact_revision) is not None
    except (OSError, ConfigurationError):
        return False


def lease_artifact_locked(
    project: CatalogProject,
    artifact: ViewArtifact,
) -> ArtifactLease:
    """Acquire a lease for a verified artifact under the publication lock."""
    expected_root = revision_root(project, artifact.artifact_revision) / "files"
    if artifact.root != expected_root:
        raise ConfigurationError("Artifact root does not match its revision")
    pin = _pin_revision_locked(project, artifact.artifact_revision)
    return ArtifactLease(project, artifact, _SharedArtifactPin(pin))


def lease_published_artifact(
    project: CatalogProject,
    profile: BuildProfile,
) -> ArtifactLease | None:
    """Acquire the current profile publication and its immutable revision."""
    with (
        artifact_lease_lock(project.root.parent, project.name),
        artifact_lock(project, create=False) as acquired,
    ):
        if not acquired:
            return None
        artifact = read_published_artifact(project, profile)
        return None if artifact is None else lease_artifact_locked(project, artifact)
