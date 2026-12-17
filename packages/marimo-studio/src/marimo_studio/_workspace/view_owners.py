"""Persist per-name view incarnations outside provider project trees."""

from __future__ import annotations

import logging
import re
import secrets
import stat
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import TypeAlias

import tomlkit

from marimo_studio._filesystem.errors import UnsafePathError
from marimo_studio._filesystem.files import FileTree, Version
from marimo_studio._filesystem.ignore import IGNORE_ALL, IGNORE_FILE
from marimo_studio._filesystem.names import is_temporary_name, temporary_kind
from marimo_studio._filesystem.paths import validate_portable_path_component
from marimo_studio._workspace.models import (
    RESERVED_VIEW_NAMES,
    VIEW_NAME_MAX_BYTES,
    VIEW_PATTERN,
    StudioWorkspace,
)
from marimo_studio._workspace.mutation_lock import (
    view_mutation_lock,
    workspace_catalog_lock,
)
from marimo_studio._workspace.project_manifest import CatalogProject
from marimo_studio._workspace.toml import parse_toml
from marimo_studio._workspace.transactions import write_file_transaction
from marimo_studio.errors import (
    ConfigurationError,
    ViewGenerationConflictError,
    ViewNotFoundError,
    WorkspaceGenerationConflictError,
)

VIEW_OWNER_DIRECTORY = ".owners"
_VIEW_OWNER_SCHEMA = 1
_VIEW_OWNER_SUFFIX = ".toml"
_VIEW_OWNER_GENERATION = re.compile(r"[0-9a-f]{64}")
_LOGGER = logging.getLogger("marimo.studio")


class _ViewOwnerTransactionInProgress(Exception):
    def __init__(self, path: Path) -> None:
        super().__init__(str(path))
        self.path = path


@dataclass(frozen=True)
class ViewOwner:
    """One durable per-name incarnation and its catalog presence state."""

    generation: str
    present: bool


def view_owner_path(view_root: Path, name: str) -> Path:
    """Return the Studio-owned record for one validated view name."""
    return view_root / VIEW_OWNER_DIRECTORY / f"{name}{_VIEW_OWNER_SUFFIX}"


def encode_view_owner(*, present: bool, generation: str | None = None) -> str:
    """Serialize a fresh view owner or an absent-name tombstone."""
    generation = generation or secrets.token_hex(32)
    if _VIEW_OWNER_GENERATION.fullmatch(generation) is None:
        raise ValueError(
            "View owner generation must be 64 lowercase hexadecimal characters"
        )
    document = tomlkit.document()
    document["schema"] = _VIEW_OWNER_SCHEMA
    document["generation"] = generation
    document["present"] = present
    return tomlkit.dumps(document)


def decode_view_owner(source: str, path: Path) -> ViewOwner:
    """Decode one strict Studio-owned view incarnation record."""
    data = parse_toml(source, path)
    unknown = sorted(set(data) - {"schema", "generation", "present"})
    if unknown:
        raise ConfigurationError(
            f"Unsupported view owner field {unknown[0]!r} in {path}"
        )
    if type(data.get("schema")) is not int or data["schema"] != _VIEW_OWNER_SCHEMA:
        raise ConfigurationError(f"schema must be {_VIEW_OWNER_SCHEMA} in {path}")
    generation = data.get("generation")
    if (
        not isinstance(generation, str)
        or _VIEW_OWNER_GENERATION.fullmatch(generation) is None
    ):
        raise ConfigurationError(
            f"generation must be 64 lowercase hexadecimal characters in {path}"
        )
    present = data.get("present")
    if not isinstance(present, bool):
        raise ConfigurationError(f"present must be a boolean in {path}")
    return ViewOwner(generation, present)


def _validated_record_name(path: Path) -> str:
    if path.suffix != _VIEW_OWNER_SUFFIX:
        raise ConfigurationError(f"Unexpected view owner record: {path}")
    name = path.name.removesuffix(_VIEW_OWNER_SUFFIX)
    try:
        validate_portable_path_component(
            name,
            field="View name",
            max_bytes=VIEW_NAME_MAX_BYTES,
        )
    except ValueError as error:
        raise ConfigurationError(str(error)) from error
    if VIEW_PATTERN.fullmatch(name) is None or name in RESERVED_VIEW_NAMES:
        raise ConfigurationError(f"Invalid Studio view owner name {name!r}: {path}")
    return name


def view_owner_snapshot(
    view_root: Path,
    name: str,
) -> tuple[ViewOwner | None, Version | None]:
    """Read one optional owner and its exact file identity."""
    path = view_owner_path(view_root, name)
    try:
        snapshot = FileTree(view_root.parent).read(path)
    except FileNotFoundError:
        return None, None
    try:
        source = snapshot.content.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ConfigurationError(f"View owner is not UTF-8 text: {path}") from error
    return decode_view_owner(source, path), snapshot.version


def load_view_owner(view_root: Path, name: str) -> ViewOwner:
    """Load the required owner for one current view."""
    owner, _identity = view_owner_snapshot(view_root, name)
    if owner is None:
        raise ConfigurationError(
            f"View owner record is missing: {view_owner_path(view_root, name)}"
        )
    return owner


def view_owner_transition(
    view_root: Path,
    name: str,
    *,
    present: bool,
) -> tuple[dict[Path, str], dict[Path, Version | None]]:
    """Plan a fresh incarnation against the current owner identity."""
    path = view_owner_path(view_root, name)
    _owner, identity = view_owner_snapshot(view_root, name)
    writes = {path: encode_view_owner(present=present)}
    expected: dict[Path, Version | None] = {path: identity}
    _ignore_owners(view_root, writes, expected)
    return writes, expected


def _ignore_owners(
    view_root: Path,
    writes: dict[Path, str],
    expected: dict[Path, Version | None],
) -> None:
    """Add the owner directory's ignore file to a write plan when it has none.

    Owner records are local state: a fresh checkout gets new ones, so the
    directory keeps itself out of version control.
    """
    path = view_root / VIEW_OWNER_DIRECTORY / IGNORE_FILE
    if FileTree(view_root.parent).stat(path) is None:
        writes[path] = IGNORE_ALL
        expected[path] = None


def _owner_snapshots(
    view_root: Path,
) -> dict[str, tuple[ViewOwner, Version]]:
    owners_root = view_root / VIEW_OWNER_DIRECTORY
    tree = FileTree(view_root.parent)
    if not tree.exists(owners_root):
        return {}
    if not tree.is_directory(owners_root):
        raise ConfigurationError(f"View owner path is not a directory: {owners_root}")
    owners: dict[str, tuple[ViewOwner, Version]] = {}
    for path in tree.children(owners_root):
        if path.name == IGNORE_FILE:
            continue
        if is_temporary_name(path.name):
            raise _ViewOwnerTransactionInProgress(path)
        try:
            state = tree.stat(path)
        except UnsafePathError as error:
            raise ConfigurationError(f"Unexpected view owner record: {path}") from error
        if state is None:
            raise ConfigurationError(f"View owner changed while it was loaded: {path}")
        if not stat.S_ISREG(state.st_mode):
            raise ConfigurationError(f"Unexpected view owner record: {path}")
        name = _validated_record_name(path)
        owner, identity = view_owner_snapshot(view_root, name)
        if owner is None or identity is None:
            raise ConfigurationError(f"View owner changed while it was loaded: {path}")
        owners[name] = (owner, identity)
    return owners


def reconcile_view_owners(
    view_root: Path,
    names: set[str],
    *,
    refresh_names: Callable[[], set[str]] | None = None,
) -> set[str]:
    """Adopt external names and tombstone names observed as absent."""
    if not view_root.is_dir() and not names:
        return names
    # Outside the catalog lock, a record that is being written or removed
    # sends reconciliation under the lock, where the same checks are final.
    try:
        if not _view_owner_writes(view_root, names)[0]:
            return names
    except (_ViewOwnerTransactionInProgress, ConfigurationError, FileNotFoundError):
        pass
    with workspace_catalog_lock(view_root):
        current_names = refresh_names() if refresh_names is not None else names
        writes, expected = view_owner_writes(view_root, current_names)
        if writes:
            with ExitStack() as locks:
                for path in sorted(writes):
                    if path.name == IGNORE_FILE:
                        continue
                    locks.enter_context(
                        view_mutation_lock(
                            view_root,
                            path.name.removesuffix(_VIEW_OWNER_SUFFIX),
                        )
                    )
                writes, expected = view_owner_writes(
                    view_root,
                    current_names,
                )
                if writes:
                    with write_file_transaction(
                        view_root.parent,
                        writes,
                        expected=expected,
                    ):
                        pass
        return current_names


def view_owner_writes(
    view_root: Path,
    names: set[str],
) -> tuple[dict[Path, str], dict[Path, Version | None]]:
    """Plan owner records for a catalog whose views are exactly ``names``.

    A name without a present owner gets a fresh present owner, and a present
    owner outside ``names`` becomes a fresh tombstone. Run it under the
    workspace catalog lock.
    """
    _remove_interrupted_writes(view_root)
    try:
        return _view_owner_writes(view_root, names)
    except _ViewOwnerTransactionInProgress as error:
        raise ConfigurationError(
            f"Unexpected view owner record: {error.path}"
        ) from error


def _remove_interrupted_writes(view_root: Path) -> None:
    # Every owner writer holds the catalog lock, so a temporary record seen
    # under it was left by a process that stopped before it committed.
    owners_root = view_root / VIEW_OWNER_DIRECTORY
    tree = FileTree(view_root.parent)
    if not tree.is_directory(owners_root):
        return
    for path in tree.children(owners_root):
        kind = temporary_kind(path.name)
        if kind is None:
            continue
        if kind == "aside":
            raise ConfigurationError(
                f"Studio kept a previous view owner record at {path} after an "
                "interrupted change. Delete that file, then retry. Studio "
                "recreates any owner record it needs."
            )
        tree.remove(path)
        _LOGGER.warning("Removed an interrupted view owner write: %s", path)


def _view_owner_writes(
    view_root: Path,
    names: set[str],
) -> tuple[dict[Path, str], dict[Path, Version | None]]:
    owners = _owner_snapshots(view_root)
    writes: dict[Path, str] = {}
    expected: dict[Path, Version | None] = {}
    for name in sorted(names):
        current = owners.get(name)
        if current is not None and current[0].present:
            continue
        path = view_owner_path(view_root, name)
        writes[path] = encode_view_owner(present=True)
        expected[path] = current[1] if current is not None else None
    for name, (owner, identity) in owners.items():
        if name in names or not owner.present:
            continue
        path = view_owner_path(view_root, name)
        writes[path] = encode_view_owner(present=False)
        expected[path] = identity
    if owners or writes:
        _ignore_owners(view_root, writes, expected)
    return writes, expected


def ensure_present_view_owner(view_root: Path, name: str) -> ViewOwner:
    """Adopt one externally discovered name without reconciling other names."""
    owner, identity = view_owner_snapshot(view_root, name)
    if owner is not None and owner.present:
        return owner
    with workspace_catalog_lock(view_root), view_mutation_lock(view_root, name):
        owner, identity = view_owner_snapshot(view_root, name)
        if owner is not None and owner.present:
            return owner
        path = view_owner_path(view_root, name)
        source = encode_view_owner(present=True)
        writes = {path: source}
        expected: dict[Path, Version | None] = {path: identity}
        _ignore_owners(view_root, writes, expected)
        with write_file_transaction(view_root.parent, writes, expected=expected):
            pass
        return decode_view_owner(source, path)


@dataclass(frozen=True)
class AbsentViewOwner:
    """A catalog generation in which the observed view name was absent."""

    catalog_generation: str

    @property
    def view_generation(self) -> None:
        return None


@dataclass(frozen=True)
class PresentViewOwner:
    """The catalog and view generations for one observed view incarnation."""

    catalog_generation: str
    view_generation: str


ObservedViewOwner: TypeAlias = AbsentViewOwner | PresentViewOwner


def observed_view_owner(
    catalog_generation: str,
    view_generation: str | None,
) -> ObservedViewOwner:
    """Return the owner for a view name observed in one catalog generation."""
    if view_generation is None:
        return AbsentViewOwner(catalog_generation)
    return PresentViewOwner(catalog_generation, view_generation)


def workspace_view_owner(studio: StudioWorkspace, name: str) -> ObservedViewOwner:
    """Capture whether one view name is present in the current workspace."""
    return observed_view_owner(
        studio.catalog_generation,
        studio.view_generations.get(name),
    )


def require_owned_view(
    studio: StudioWorkspace,
    name: str,
    owner: PresentViewOwner | None,
) -> CatalogProject:
    """Return the named view for a catalog change its caller still owns.

    A catalog change checks the catalog generation first, so a stale handle
    reports a workspace conflict and the client reloads the whole catalog.
    Without an owner the change acts on the current catalog.
    """
    if owner is not None:
        if studio.catalog_generation != owner.catalog_generation:
            raise WorkspaceGenerationConflictError()
        generation = studio.view_generations.get(name)
        if generation != owner.view_generation:
            raise ViewGenerationConflictError(name, generation)
    project = studio.views.get(name)
    if project is None:
        raise ViewNotFoundError(name, available=tuple(studio.views))
    return project


def require_view_generations(
    studio: StudioWorkspace,
    view: str | None,
    *,
    expected_catalog_generation: str | None,
    expected_generation: str | None,
) -> None:
    """Check a view operation against its captured generations."""
    if view is not None and expected_generation is not None:
        current_generation = studio.view_generations.get(view)
        if current_generation != expected_generation:
            raise ViewGenerationConflictError(view, current_generation)
    if (
        expected_catalog_generation is not None
        and studio.catalog_generation != expected_catalog_generation
    ):
        raise WorkspaceGenerationConflictError()
